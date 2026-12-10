"""Offline Graphify 0.9.53 AST code-graph CLI wrapper for BK Plan (0 LLM tokens).

Maintains a gitignored local AST graph at ``.graphify/graphify-out/graph.json``
so agents and contributors can run cross-file impact analysis before editing
shared core functions. Never invokes LLMs, cloud uploads, or ``graphify install``.

Usage:
    uv run python scripts/refresh_graphify.py extract [--force]
    uv run python scripts/refresh_graphify.py affected <symbol> [--depth 2]
    uv run python scripts/refresh_graphify.py path <from_symbol> <to_symbol>
    uv run python scripts/refresh_graphify.py explain <symbol>
    uv run python scripts/refresh_graphify.py god-nodes [--top 15] [--json]
    uv run python scripts/refresh_graphify.py query "<question>" [--budget 2000]
    uv run python scripts/refresh_graphify.py check-fresh
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SOURCE = REPO_ROOT / "src" / "hcmut_planner"
DEFAULT_OUT_DIR = REPO_ROOT / ".graphify"
DEFAULT_GRAPH_PATH = DEFAULT_OUT_DIR / "graphify-out" / "graph.json"
DEFAULT_META_PATH = DEFAULT_OUT_DIR / "meta.json"
WATCHED_SUFFIXES = frozenset({".py", ".js"})


def resolve_graphify_binary() -> Path | None:
    """Locate the installed ``graphify`` executable on PATH or under ``~/.local/bin``."""
    found = shutil.which("graphify")
    if found:
        return Path(found)
    candidates = [
        Path.home() / ".local" / "bin" / "graphify.exe",
        Path.home() / ".local" / "bin" / "graphify",
    ]
    for cand in candidates:
        if cand.is_file():
            return cand
    return None


def offline_graphify_env() -> dict[str, str]:
    """Return a child environment forcing 100% offline AST-only Graphify execution."""
    env = dict(os.environ)
    env.update(
        {
            "GRAPHIFY_NO_AUTO_REFRESH": "1",
            "GRAPHIFY_BACKEND": "none",
            "GRAPHIFY_NO_TIPS": "1",
            "GRAPHIFY_NO_CTA": "1",
            "GRAPHIFY_QUERY_LOG_DISABLE": "1",
            "PYTHONIOENCODING": "utf-8",
        }
    )
    return env


def _iter_source_files(source_dir: Path) -> list[Path]:
    """Collect tracked-style Python/JS source files under ``source_dir`` (skipping caches)."""
    if not source_dir.exists():
        return []
    files: list[Path] = []
    for path in source_dir.rglob("*"):
        if not path.is_file() or path.suffix.lower() not in WATCHED_SUFFIXES:
            continue
        if any(
            part in {"__pycache__", ".venv", ".graphify", "graphify-out"} for part in path.parts
        ):
            continue
        files.append(path)
    return files


def _read_graph_stats(graph_path: Path) -> tuple[int, int]:
    """Return ``(node_count, edge_count)`` from a Graphify ``graph.json`` artifact."""
    data = json.loads(graph_path.read_text(encoding="utf-8"))
    nodes = data.get("nodes") or []
    edges = data.get("links") or data.get("edges") or []
    return len(nodes), len(edges)


def _current_git_head(repo_root: Path = REPO_ROOT) -> str:
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        )
        return proc.stdout.strip() if proc.returncode == 0 else ""
    except OSError:
        return ""


def _is_gitignored(rel_path: str, repo_root: Path = REPO_ROOT) -> bool:
    try:
        proc = subprocess.run(
            ["git", "check-ignore", "-q", rel_path],
            cwd=repo_root,
            capture_output=True,
            check=False,
        )
        return proc.returncode == 0
    except OSError:
        return False


def _run_graphify(args: list[str], *, cwd: Path = REPO_ROOT) -> int:
    binary = resolve_graphify_binary()
    if binary is None:
        print(
            "ERROR: graphify CLI not found on PATH or ~/.local/bin/graphify(.exe).\n"
            "Verify your local Graphify installation before running this helper.",
            file=sys.stderr,
        )
        return 2
    proc = subprocess.run(
        [str(binary), *args],
        cwd=cwd,
        env=offline_graphify_env(),
        check=False,
    )
    return int(proc.returncode)


def cmd_extract(args: argparse.Namespace) -> int:
    source = Path(args.source).resolve()
    out_dir = Path(args.out).resolve()
    graph_path = out_dir / "graphify-out" / "graph.json"
    meta_path = out_dir / "meta.json"

    if not source.exists():
        print(f"ERROR: Source path does not exist: {source}", file=sys.stderr)
        return 2

    if out_dir == DEFAULT_OUT_DIR and not _is_gitignored(".graphify/"):
        print(
            "WARNING: .graphify/ is not matched by .gitignore; add '/.graphify/' before committing.",
            file=sys.stderr,
        )

    out_dir.mkdir(parents=True, exist_ok=True)
    cli_args = [
        "extract",
        str(source),
        "--code-only",
        "--no-cluster",
        "--max-workers",
        str(max(1, int(args.max_workers))),
        "--out",
        str(out_dir),
    ]
    if args.force:
        cli_args.append("--force")

    rc = _run_graphify(cli_args)
    # graphify CLI writes a stray stat-index cache under <source>/graphify-out; clean it so git status stays clean.
    stray_source_out = source / "graphify-out"
    if (
        stray_source_out.exists()
        and stray_source_out.resolve() != (out_dir / "graphify-out").resolve()
    ):
        shutil.rmtree(stray_source_out, ignore_errors=True)
    if rc != 0:
        return rc
    if not graph_path.is_file():
        print(f"ERROR: Expected graph output missing after extract: {graph_path}", file=sys.stderr)
        return 1

    nodes, edges = _read_graph_stats(graph_path)
    meta: dict[str, Any] = {
        "source": str(source),
        "graph_path": str(graph_path),
        "git_head": _current_git_head(),
        "extracted_at": datetime.now(UTC).isoformat(),
        "nodes": nodes,
        "edges": edges,
        "code_files_scanned": len(_iter_source_files(source)),
    }
    meta_path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    print(
        f"OK: Extracted {meta['code_files_scanned']} code files -> "
        f"{nodes} nodes, {edges} edges at {graph_path}"
    )
    return 0


def _ensure_graph_exists(graph_path: Path) -> bool:
    if graph_path.is_file():
        return True
    print(
        f"ERROR: Graph file not found: {graph_path}\n"
        "Run: uv run python scripts/refresh_graphify.py extract",
        file=sys.stderr,
    )
    return False


def cmd_check_fresh(args: argparse.Namespace) -> int:
    source = Path(args.source).resolve()
    graph_path = Path(args.graph).resolve()
    if not _ensure_graph_exists(graph_path):
        return 1

    graph_mtime = graph_path.stat().st_mtime
    newer_files: list[Path] = []
    for src_file in _iter_source_files(source):
        if src_file.stat().st_mtime > graph_mtime + 1e-6:
            newer_files.append(src_file)

    nodes, edges = _read_graph_stats(graph_path)
    if newer_files:
        newer_files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        sample = ", ".join(
            str(p.relative_to(REPO_ROOT)) if p.is_relative_to(REPO_ROOT) else str(p)
            for p in newer_files[:5]
        )
        print(
            f"STALE: {len(newer_files)} source file(s) newer than {graph_path} "
            f"({nodes} nodes, {edges} edges). Sample: {sample}\n"
            "Run: uv run python scripts/refresh_graphify.py extract",
            file=sys.stderr,
        )
        return 1

    print(f"FRESH: {graph_path} ({nodes} nodes, {edges} edges) is up to date with {source}.")
    return 0


def cmd_affected(args: argparse.Namespace) -> int:
    graph_path = Path(args.graph).resolve()
    if not _ensure_graph_exists(graph_path):
        return 1
    cli_args = [
        "affected",
        args.symbol,
        "--depth",
        str(max(1, int(args.depth))),
        "--graph",
        str(graph_path),
    ]
    for rel in args.relation or ():
        cli_args.extend(["--relation", rel])
    return _run_graphify(cli_args)


def cmd_path(args: argparse.Namespace) -> int:
    graph_path = Path(args.graph).resolve()
    if not _ensure_graph_exists(graph_path):
        return 1
    return _run_graphify(
        ["path", args.source_symbol, args.target_symbol, "--graph", str(graph_path)]
    )


def cmd_explain(args: argparse.Namespace) -> int:
    graph_path = Path(args.graph).resolve()
    if not _ensure_graph_exists(graph_path):
        return 1
    return _run_graphify(["explain", args.symbol, "--graph", str(graph_path)])


def cmd_god_nodes(args: argparse.Namespace) -> int:
    graph_path = Path(args.graph).resolve()
    if not _ensure_graph_exists(graph_path):
        return 1
    cli_args = ["god-nodes", "--top", str(max(1, int(args.top))), "--graph", str(graph_path)]
    if args.json:
        cli_args.append("--json")
    return _run_graphify(cli_args)


def cmd_query(args: argparse.Namespace) -> int:
    graph_path = Path(args.graph).resolve()
    if not _ensure_graph_exists(graph_path):
        return 1
    cli_args = [
        "query",
        args.question,
        "--budget",
        str(max(100, int(args.budget))),
        "--graph",
        str(graph_path),
    ]
    if args.dfs:
        cli_args.append("--dfs")
    return _run_graphify(cli_args)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Offline Graphify AST code-graph helper for BK Plan (.graphify/)"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_ext = sub.add_parser(
        "extract", help="Rebuild local AST graph (.graphify/graphify-out/graph.json)"
    )
    p_ext.add_argument("--source", default=str(DEFAULT_SOURCE), help="Source directory to index")
    p_ext.add_argument("--out", default=str(DEFAULT_OUT_DIR), help="Output parent directory")
    p_ext.add_argument("--max-workers", type=int, default=2, help="AST worker process count")
    p_ext.add_argument("--force", action="store_true", help="Force full re-extraction")
    p_ext.set_defaults(func=cmd_extract)

    p_fresh = sub.add_parser(
        "check-fresh", help="Exit 0 iff graph.json is newer than all source files"
    )
    p_fresh.add_argument(
        "--source", default=str(DEFAULT_SOURCE), help="Source directory to compare"
    )
    p_fresh.add_argument("--graph", default=str(DEFAULT_GRAPH_PATH), help="Path to graph.json")
    p_fresh.set_defaults(func=cmd_check_fresh)

    p_aff = sub.add_parser(
        "affected", help="Reverse traversal to list callers/symbols impacted by X"
    )
    p_aff.add_argument("symbol", help="Symbol name to inspect")
    p_aff.add_argument("--depth", type=int, default=2, help="Reverse traversal depth (default: 2)")
    p_aff.add_argument("--relation", action="append", default=[], help="Optional relation filter")
    p_aff.add_argument("--graph", default=str(DEFAULT_GRAPH_PATH), help="Path to graph.json")
    p_aff.set_defaults(func=cmd_affected)

    p_path = sub.add_parser("path", help="Shortest graph path between two symbols")
    p_path.add_argument("source_symbol", help="Start symbol")
    p_path.add_argument("target_symbol", help="Target symbol")
    p_path.add_argument("--graph", default=str(DEFAULT_GRAPH_PATH), help="Path to graph.json")
    p_path.set_defaults(func=cmd_path)

    p_exp = sub.add_parser("explain", help="Inspect node neighbors and call edges for a symbol")
    p_exp.add_argument("symbol", help="Symbol name")
    p_exp.add_argument("--graph", default=str(DEFAULT_GRAPH_PATH), help="Path to graph.json")
    p_exp.set_defaults(func=cmd_explain)

    p_god = sub.add_parser("god-nodes", help="List highest-degree architectural hub symbols")
    p_god.add_argument("--top", type=int, default=15, help="Number of top hubs to display")
    p_god.add_argument("--json", action="store_true", help="Emit JSON output")
    p_god.add_argument("--graph", default=str(DEFAULT_GRAPH_PATH), help="Path to graph.json")
    p_god.set_defaults(func=cmd_god_nodes)

    p_q = sub.add_parser("query", help="Traverse graph.json for a structural question")
    p_q.add_argument("question", help="Query string")
    p_q.add_argument("--budget", type=int, default=2000, help="Output token budget")
    p_q.add_argument("--dfs", action="store_true", help="Use depth-first traversal")
    p_q.add_argument("--graph", default=str(DEFAULT_GRAPH_PATH), help="Path to graph.json")
    p_q.set_defaults(func=cmd_query)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())

"""Run deterministic autonomous-agent boundaries before the full project checks.

The gate infers a feature contract from the diff, enforces change budgets, rejects
new dependency changes by default, and prints a reviewable JSON summary. It has
no network calls, package installation, or interactive prompts.

Usage:
    uv run python scripts/check_harness.py
    BKPLAN_BASE=origin/main uv run python scripts/check_harness.py
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
GENERATED = {
    "src/hcmut_planner/web/app.js",
    "src/hcmut_planner/web/styles.css",
    "src/hcmut_planner/web/bkplan-dkmh-highlighter.user.js",
}
SOURCE_SUFFIXES = {".py", ".js", ".css"}
GENERIC_STEMS = {"common", "helpers", "misc", "shared", "utils"}
DEPENDENCY_FILES = {
    "pyproject.toml",
    "uv.lock",
    "package.json",
    "package-lock.json",
    "pnpm-lock.yaml",
    "yarn.lock",
}
MAX_CHANGED_PATHS = 12
MAX_NEW_SOURCE_FILES = 3
MAX_ADDED_LINES = 600
MAX_SOURCE_LINES = 2000
_LAYER_NAMES = ("domain", "rules", "catalog", "planner", "mybk", "app")
_DEPENDENCY_LINE = re.compile(r"^\s*(?:dependencies|dev)\s*=", re.MULTILINE)


def _run_git(*args: str) -> bytes:
    return subprocess.check_output(["git", *args], cwd=REPO_ROOT, stderr=subprocess.STDOUT)


def _diff_rows(base: str) -> list[tuple[int, int, str]]:
    output = _run_git(
        "diff",
        "--no-renames",
        "--numstat",
        "-z",
        "--merge-base",
        "--end-of-options",
        base,
        "--",
    )
    rows: list[tuple[int, int, str]] = []
    for row in output.decode("utf-8").rstrip("\0").split("\0") if output else []:
        added, removed, name = row.split("\t", 2)
        rows.append(
            (0 if added == "-" else int(added), 0 if removed == "-" else int(removed), name)
        )
    for name in (
        _run_git("ls-files", "--others", "--exclude-standard", "-z")
        .decode("utf-8")
        .rstrip("\0")
        .split("\0")
    ):
        if name:
            path = REPO_ROOT / name
            added = (
                sum(1 for _ in path.open("rb"))
                if path.is_file() and path.suffix in SOURCE_SUFFIXES
                else 0
            )
            rows.append((added, 0, name))
    return rows


def _exists_in_base(base: str, name: str) -> bool:
    try:
        subprocess.check_output(
            ["git", "cat-file", "-e", f"{base}:{name}"],
            cwd=REPO_ROOT,
            stderr=subprocess.DEVNULL,
        )
    except subprocess.CalledProcessError:
        return False
    return True


def _dependency_diff(base: str, name: str) -> list[str]:
    if name not in DEPENDENCY_FILES:
        return []
    try:
        output = _run_git(
            "diff",
            "--no-renames",
            "--unified=0",
            "--merge-base",
            "--end-of-options",
            base,
            "--",
            name,
        ).decode("utf-8")
    except subprocess.CalledProcessError:
        return [f"{name}: unable to inspect dependency diff"]
    added = "\n".join(
        line[1:]
        for line in output.splitlines()
        if line.startswith("+") and not line.startswith("+++")
    )
    if name == "uv.lock" or name.endswith(("lock.json", "lock.yaml")):
        return [f"{name}: dependency lock changes require explicit review"]
    if name == "package.json":
        return [f"{name}: dependency manifest changes require explicit review"]
    if name == "pyproject.toml" and _DEPENDENCY_LINE.search(added):
        return [f"{name}: dependency declarations require explicit review"]
    return []


def _owner_for_path(name: str) -> str | None:
    parts = Path(name).parts
    if parts[:2] == ("src", "hcmut_planner"):
        if len(parts) >= 3 and parts[2] in _LAYER_NAMES:
            return "/".join(parts[2:])
        if len(parts) >= 4 and parts[2] == "web" and parts[3] in {"js", "css", "tm"}:
            return "/".join(parts[2:])
        if parts[2:] == ("web", "sfx.js"):
            return "web/sfx.js"
        if len(parts) >= 3 and parts[2] in {"cli.py", "webapp.py", "__init__.py"}:
            return parts[2]
        return None
    if parts and parts[0] == "tests":
        return "tests/" + (parts[1] if len(parts) > 1 else "")
    if parts and parts[0] == "scripts":
        return "scripts/" + (parts[1] if len(parts) > 1 else "")
    return None


def _source_paths(rows: list[tuple[int, int, str]]) -> list[str]:
    return sorted(
        {
            name
            for _, _, name in rows
            if Path(name).suffix in SOURCE_SUFFIXES
            and name.startswith(("src/", "tests/", "scripts/"))
            and name not in GENERATED
        }
    )


def _validate_rows(base: str, rows: list[tuple[int, int, str]]) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    unique_rows: dict[str, tuple[int, int]] = {}
    for added, removed, name in rows:
        old_added, old_removed = unique_rows.get(name, (0, 0))
        unique_rows[name] = (old_added + added, old_removed + removed)

    tracked = [name for name in unique_rows if name not in {""}]
    owned = [name for name in tracked if name.startswith(("src/", "tests/", "scripts/"))]
    added_lines = sum(unique_rows[name][0] for name in owned)
    new_source = [name for name in _source_paths(rows) if not _exists_in_base(base, name)]

    if len(owned) > MAX_CHANGED_PATHS:
        errors.append(f"{len(owned)} source paths changed; limit is {MAX_CHANGED_PATHS}")
    if added_lines > MAX_ADDED_LINES:
        errors.append(f"{added_lines} source lines added; limit is {MAX_ADDED_LINES}")
    if len(new_source) > MAX_NEW_SOURCE_FILES:
        errors.append(f"{len(new_source)} new source files; limit is {MAX_NEW_SOURCE_FILES}")

    for name in new_source:
        owner = _owner_for_path(name)
        if owner is None:
            errors.append(f"{name}: no known owner; use an existing layer or web source directory")
        if Path(name).stem.removeprefix("test_") in GENERIC_STEMS:
            errors.append(f"{name}: name the capability or extend its existing owner")

    for name, (added, removed) in unique_rows.items():
        if added <= removed or Path(name).suffix not in SOURCE_SUFFIXES or name in GENERATED:
            continue
        path = REPO_ROOT / name
        if not path.is_file() or not name.startswith(("src/", "tests/", "scripts/")):
            continue
        line_count = sum(1 for _ in path.open("rb"))
        if line_count > MAX_SOURCE_LINES:
            errors.append(
                f"{name}: {line_count} lines; extract before growing past {MAX_SOURCE_LINES}"
            )

    for name in tracked:
        errors.extend(_dependency_diff(base, name))

    for name in tracked:
        if not name.startswith("src/hcmut_planner/web/") or name in GENERATED:
            continue
        path = REPO_ROOT / name
        if path.suffix == ".js":
            text = path.read_text(encoding="utf-8")
            if re.search(r"(?m)^\s*(?:import|export)\b|\bimport\s*\(", text):
                errors.append(f"{name}: keep the zero-import ordered bundle; use the manifest")
        elif path.suffix == ".css":
            text = path.read_text(encoding="utf-8")
            if re.search(r"(?m)^\s*@import\b", text):
                errors.append(f"{name}: CSS partials cannot import across ownership boundaries")

    contract = {
        "mode": "autonomous",
        "owner": sorted(
            {owner for name in tracked if (owner := _owner_for_path(name)) is not None}
        ),
        "changed_paths": tracked,
        "proof": ["tests/test_web_bundle_sync.py"],
        "decision": "extend_existing_owner_or_stop",
    }
    if not tracked:
        warnings.append("No tracked source change detected")
    return {
        "base": base,
        "feature_contract": contract,
        "budget": {
            "changed_paths": len(owned),
            "added_lines": added_lines,
            "new_source_files": len(new_source),
        },
        "warnings": warnings,
        "errors": sorted(set(errors)),
    }


def build_report(base: str) -> dict[str, Any]:
    return _validate_rows(base, _diff_rows(base))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--base", default=None, help="Git base ref; defaults to BKPLAN_BASE or HEAD"
    )
    args = parser.parse_args(argv)
    base = args.base or os.environ.get("BKPLAN_BASE", "HEAD")
    try:
        report = build_report(base)
    except (OSError, subprocess.CalledProcessError, ValueError) as exc:
        print(f"harness gate setup error: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    if report["errors"]:
        print("harness gate failed; stop and report the boundary violations", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

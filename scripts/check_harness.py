"""Run deterministic autonomous-agent boundaries before the full project checks.

The gate infers a feature contract from the diff, enforces change budgets, rejects
new dependency changes by default, and prints a reviewable JSON summary. It has
no network calls, package installation, or interactive prompts.

Usage:
    python scripts/check_harness.py
    python scripts/check_harness.py --base origin/main
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tomllib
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
    "uv.toml",
    "package.json",
    "package-lock.json",
    "pnpm-lock.yaml",
    "yarn.lock",
    "Dockerfile",
    "requirements.txt",
}
MAX_CHANGED_PATHS = 12
MAX_NEW_SOURCE_FILES = 3
MAX_ADDED_LINES = 600
MAX_SOURCE_LINES = 2000
MAX_REFACTOR_NEW_SOURCE_FILES = 20
MAX_REFACTOR_CHANGED_PATHS = 32
MAX_REFACTOR_NET_LINES = 1000
_LAYER_NAMES = ("domain", "rules", "catalog", "planner", "mybk", "app")
# First match wins: prefer a specific decision and its consumer over layer checks.
_PROOF_BY_OWNER = {
    "rules/tuition.py": ("hk3_tuition", "hk3_ranking"),
    "domain/schedule.py": ("week_aware_scheduling", "solver"),
    "planner/conflicts.py": ("week_aware_scheduling", "solver"),
    "domain/calendar_math.py": ("wave4_l1_l2_and_legacy_retirement",),
    "planner/calendar_ics.py": ("wave4_l1_l2_and_legacy_retirement",),
    "web/js/10_bkalendar.js": ("wave4_l1_l2_and_legacy_retirement", "wave4_frontend_ssot"),
    "app/routes_public.py": ("campus_news", "webapp_security_hardening"),
    "rules/": ("academic_contracts", "wave4_planner_l3"),
    "domain/": ("week_aware_scheduling",),
    "app/": ("account_isolation", "wave4_backend_l4_l5"),
    "catalog/": ("catalog", "catalog_safety"),
    "planner/": ("solver", "wave4_planner_l3"),
    "mybk/": ("workflow", "scan_error_recovery"),
    "web/js/": ("wave4_frontend_ssot", "rescue_journey"),
    "web/css/": ("wave4_css_partials", "theme_ui_contract"),
    "web/tm/": ("wave4_modular_tampermonkey", "share_modal_tm"),
}


def _run_git(*args: str) -> bytes:
    return subprocess.check_output(["git", *args], cwd=REPO_ROOT, stderr=subprocess.PIPE)


def _resolve_base(base: str) -> str:
    bases = _run_git("merge-base", "--all", "--", "HEAD", base).decode().splitlines()
    if len(bases) != 1:
        raise ValueError(f"expected one merge base with {base}")
    return bases[0]


def _line_count(path: Path) -> int:
    with path.open("rb") as source:
        return sum(1 for _ in source)


def _diff_rows(base: str) -> list[tuple[int, int, str]]:
    output = _run_git(
        "diff",
        "--no-renames",
        "--numstat",
        "-z",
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
            source = path.suffix in SOURCE_SUFFIXES and name not in GENERATED
            added = _line_count(path) if source and not path.is_symlink() and path.is_file() else 0
            rows.append((added, 0, name))
    return rows


def _dependency_settings(text: str) -> tuple[Any, ...]:
    data = tomllib.loads(text)
    project = data.get("project", {})
    tool = data.get("tool", {})
    return (
        data.get("build-system"),
        data.get("dependency-groups"),
        project.get("requires-python"),
        project.get("dependencies"),
        project.get("optional-dependencies"),
        project.get("dynamic"),
        tool.get("uv"),
        tool.get("poetry"),
    )


def _needs_review(base: str, name: str, existing: set[str]) -> bool:
    path = REPO_ROOT / name
    if path.name == "pyproject.toml" and name in existing and path.is_file():
        before = _run_git("show", f"{base}:{name}").decode()
        after = path.read_text(encoding="utf-8")
        return _dependency_settings(before) != _dependency_settings(after)
    return path.name in DEPENDENCY_FILES or path.match("requirements-*.txt")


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
    if parts and parts[0] in {"tests", "scripts"}:
        return name
    return None


def _proof_paths(owners: list[str]) -> list[str]:
    proof = {"tests/test_web_bundle_sync.py"}
    for owner in owners:
        if (
            owner.startswith("tests/")
            and Path(owner).match("test_*.py")
            and (REPO_ROOT / owner).is_file()
        ):
            proof.add(owner)
        for prefix, checks in _PROOF_BY_OWNER.items():
            if owner.startswith(prefix):
                proof.update(f"tests/test_{check}.py" for check in checks)
                break
    return sorted(proof)


def _validate_rows(base: str, rows: list[tuple[int, int, str]]) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    unique_rows: dict[str, tuple[int, int]] = {}
    for added, removed, name in rows:
        old_added, old_removed = unique_rows.get(name, (0, 0))
        unique_rows[name] = (old_added + added, old_removed + removed)

    tracked = sorted(unique_rows)
    owned = [
        name
        for name in tracked
        if name.startswith(("src/", "tests/", "scripts/")) and name not in GENERATED
    ]
    existing = set(_run_git("ls-tree", "-rz", "--name-only", base).decode().split("\0"))
    added_lines = sum(unique_rows[name][0] for name in owned)
    removed_lines = sum(unique_rows[name][1] for name in owned)
    sources = [name for name in owned if Path(name).suffix in SOURCE_SUFFIXES]
    new_source = [name for name in sources if name not in existing]

    refactor_move = (
        removed_lines > 0
        and added_lines - removed_lines <= MAX_REFACTOR_NET_LINES
        and len(new_source) <= MAX_REFACTOR_NEW_SOURCE_FILES
        and len(owned) <= MAX_REFACTOR_CHANGED_PATHS
    )
    growth_lines = added_lines - removed_lines if refactor_move else added_lines
    growth_limit = MAX_REFACTOR_NET_LINES if refactor_move else MAX_ADDED_LINES
    if len(owned) > MAX_CHANGED_PATHS and not refactor_move:
        errors.append(f"{len(owned)} source paths changed; limit is {MAX_CHANGED_PATHS}")
    if growth_lines > growth_limit:
        errors.append(f"{growth_lines} source lines added; limit is {growth_limit}")
    if len(new_source) > MAX_NEW_SOURCE_FILES and not refactor_move:
        errors.append(f"{len(new_source)} new source files; limit is {MAX_NEW_SOURCE_FILES}")

    for name in new_source:
        owner = _owner_for_path(name)
        if owner is None:
            errors.append(f"{name}: no known owner; use an existing layer or web source directory")

    for name in sources:
        added, removed = unique_rows[name]
        path = REPO_ROOT / name
        if added <= removed and name in existing:
            continue
        if re.sub(r"^(?:\d+_|test_)+", "", path.stem.lower()) in GENERIC_STEMS:
            errors.append(f"{name}: name the capability or extend its existing owner")
        if path.is_symlink() or not path.is_file():
            continue
        line_count = _line_count(path)
        if line_count > MAX_SOURCE_LINES:
            errors.append(
                f"{name}: {line_count} lines; extract before growing past {MAX_SOURCE_LINES}"
            )

    for name in tracked:
        path = REPO_ROOT / name
        if path.is_symlink():
            errors.append(f"{name}: review symlinks outside the autonomous workflow")
            continue
        if _needs_review(base, name, existing):
            errors.append(f"{name}: dependency or runtime manifest changes require explicit review")
        if name in GENERATED or not name.startswith("src/hcmut_planner/web/") or not path.is_file():
            continue
        if path.suffix == ".js":
            text = path.read_text(encoding="utf-8")
            if re.search(r"(?m)^\s*(?:import|export)\b|\bimport\s*\(", text):
                errors.append(f"{name}: keep the zero-import ordered bundle; use the manifest")
        elif path.suffix == ".css":
            text = path.read_text(encoding="utf-8")
            if re.search(r"(?m)^\s*@import\b", text):
                errors.append(f"{name}: CSS partials cannot import across ownership boundaries")

    owners = sorted({owner for name in owned if (owner := _owner_for_path(name)) is not None})
    proof = _proof_paths(owners)
    for check in proof:
        if not (REPO_ROOT / check).is_file():
            errors.append(f"{check}: missing owner or consumer test")
    contract = {
        "mode": "autonomous",
        "owner": owners,
        "changed_paths": tracked,
        "proof": proof,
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
            "removed_lines": removed_lines,
            "net_lines": added_lines - removed_lines,
            "new_source_files": len(new_source),
            "refactor_move": refactor_move,
        },
        "warnings": warnings,
        "errors": sorted(set(errors)),
    }


def build_report(base: str) -> dict[str, Any]:
    branch_point = _resolve_base(base)
    return _validate_rows(branch_point, _diff_rows(branch_point))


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

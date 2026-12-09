"""Deterministic zero-dependency bundler assembling ``web/js/*.js`` -> ``web/app.js``.

Usage:
    uv run python scripts/build_web_bundle.py          # rebuild src/hcmut_planner/web/app.js
    uv run python scripts/build_web_bundle.py --check  # exit 1 if web/app.js is out of sync
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
WEB_DIR = REPO_ROOT / "src" / "hcmut_planner" / "web"
JS_MODULES_DIR = WEB_DIR / "js"
BUNDLE_PATH = WEB_DIR / "app.js"

# Explicit ordered manifest of modular frontend sources under src/hcmut_planner/web/js/.
WEB_JS_MODULES: tuple[str, ...] = (
    "01_theme_studio.js",
    "02_state_and_recovery.js",
    "03_api_and_filters.js",
    "04_planner_grid.js",
    "05_dkmh_guide_and_excluded.js",
    "06_gpa_studio.js",
    "07_course_popover_and_flows.js",
    "08_events_and_program_explorer.js",
    "09_course_picker_and_scan.js",
    "10_bkalendar.js",
    "11_custom_slots.js",
    "12_share_and_friend_match.js",
    "13_roadmap_and_diff.js",
    "14_wallpaper_exporter.js",
    "15_mybk_monitor.js",
    "17_seat_radar.js",
    "16_help_updates_and_boot.js",
)

BUNDLE_HEADER = "/* BK Plan — Minimal, Calm, Calendar-First Client */\n\n(() => {\n"
BUNDLE_FOOTER = "})();\n"


def assemble_web_bundle(js_dir: Path = JS_MODULES_DIR) -> str:
    """Assemble ``WEB_JS_MODULES`` deterministically into the unified IIFE bundle string."""
    parts: list[str] = [BUNDLE_HEADER]
    for name in WEB_JS_MODULES:
        mod_path = js_dir / name
        if not mod_path.is_file():
            raise FileNotFoundError(f"Missing frontend source module: {mod_path}")
        chunk = mod_path.read_text(encoding="utf-8").replace("\r\n", "\n")
        if not chunk.endswith("\n"):
            chunk += "\n"
        parts.append(chunk)
    parts.append(BUNDLE_FOOTER)
    return "".join(parts)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Assemble src/hcmut_planner/web/js/*.js into src/hcmut_planner/web/app.js"
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify web/app.js matches web/js/*.js without modifying disk.",
    )
    args = parser.parse_args(argv)

    assembled = assemble_web_bundle()
    if args.check:
        if not BUNDLE_PATH.is_file():
            print(f"ERROR: Missing bundle file: {BUNDLE_PATH}", file=sys.stderr)
            return 1
        current = BUNDLE_PATH.read_text(encoding="utf-8").replace("\r\n", "\n")
        if current != assembled:
            print(
                "ERROR: src/hcmut_planner/web/app.js is out of sync with src/hcmut_planner/web/js/*.js.\n"
                "Run: uv run python scripts/build_web_bundle.py",
                file=sys.stderr,
            )
            return 1
        print(f"OK: {BUNDLE_PATH.name} matches all {len(WEB_JS_MODULES)} modules in web/js/.")
        return 0

    BUNDLE_PATH.write_text(assembled, encoding="utf-8", newline="\n")
    print(
        f"Built {BUNDLE_PATH.relative_to(REPO_ROOT)} from {len(WEB_JS_MODULES)} modules "
        f"({len(assembled.splitlines())} lines)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

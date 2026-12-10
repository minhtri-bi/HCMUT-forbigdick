"""Deterministic zero-dependency bundler assembling ``web/js/*.js`` -> ``web/app.js``.

Usage:
    uv run python scripts/build_web_bundle.py          # rebuild src/hcmut_planner/web/app.js
    uv run python scripts/build_web_bundle.py --check  # exit 1 if web/app.js is out of sync
"""

from __future__ import annotations

import argparse
import re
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

_HTML_ID_RE = re.compile(r'\bid=["\']([^"\']+)["\']')
_JS_DYN_ID_ATTR_RE = re.compile(r'\bid=["\']([^"\'\$]+)["\']')
_JS_DYN_ID_PROP_RE = re.compile(r'\.id\s*=\s*["\']([^"\']+)["\']')
_JS_DOM_ID_LOOKUP_RE = re.compile(
    r'(?:(?<!\w)\$|document\.getElementById)\(\s*["\']([^"\']+)["\']\s*\)'
)


def find_missing_dom_ids(
    web_dir: Path = WEB_DIR,
    js_dir: Path | None = None,
) -> list[tuple[str, int, str]]:
    """Return ``(filename, line_no, dom_id)`` for ``$("...")`` or ``getElementById("...")`` missing from ``index.html``."""
    index_path = web_dir / "index.html"
    if not index_path.is_file():
        return []
    eff_js_dir = js_dir if js_dir is not None else (web_dir / "js")
    known_ids = set(_HTML_ID_RE.findall(index_path.read_text(encoding="utf-8")))
    js_texts: list[tuple[str, str]] = []
    for name in WEB_JS_MODULES:
        mod_path = eff_js_dir / name
        if not mod_path.is_file():
            continue
        text = mod_path.read_text(encoding="utf-8")
        js_texts.append((name, text))
        known_ids.update(_JS_DYN_ID_ATTR_RE.findall(text))
        known_ids.update(_JS_DYN_ID_PROP_RE.findall(text))

    missing: list[tuple[str, int, str]] = []
    for name, text in js_texts:
        for lineno, line in enumerate(text.splitlines(), 1):
            for match in _JS_DOM_ID_LOOKUP_RE.finditer(line):
                dom_id = match.group(1)
                if dom_id not in known_ids:
                    missing.append((name, lineno, dom_id))
    return missing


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
        help="Verify web/app.js matches web/js/*.js and DOM IDs exist without modifying disk.",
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
        missing_ids = find_missing_dom_ids(WEB_DIR, JS_MODULES_DIR)
        if missing_ids:
            details = "\n".join(
                f"  - {name}:{lineno}: $('{dom_id}') not found in index.html"
                for name, lineno, dom_id in missing_ids
            )
            print(
                f"ERROR: Dead DOM ID reference(s) detected in web/js/:\n{details}",
                file=sys.stderr,
            )
            return 1
        print(
            f"OK: {BUNDLE_PATH.name} matches all {len(WEB_JS_MODULES)} modules in web/js/ "
            "(0 missing DOM IDs)."
        )
        return 0

    BUNDLE_PATH.write_text(assembled, encoding="utf-8", newline="\n")
    print(
        f"Built {BUNDLE_PATH.relative_to(REPO_ROOT)} from {len(WEB_JS_MODULES)} modules "
        f"({len(assembled.splitlines())} lines)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Deterministic zero-dependency bundler assembling:
- ``web/js/*.js`` -> ``web/app.js``
- ``web/css/*.css`` -> ``web/styles.css``
- ``web/tm/*`` -> ``web/bkplan-dkmh-highlighter.user.js``

Usage:
    uv run python scripts/build_web_bundle.py          # rebuild app.js, styles.css & userscript
    uv run python scripts/build_web_bundle.py --check  # verify JS/CSS/TM sync, hygiene, tokens, DOM IDs, TDZ
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import NamedTuple

REPO_ROOT = Path(__file__).resolve().parent.parent
WEB_DIR = REPO_ROOT / "src" / "hcmut_planner" / "web"
JS_MODULES_DIR = WEB_DIR / "js"
BUNDLE_PATH = WEB_DIR / "app.js"
CSS_PARTIALS_DIR = WEB_DIR / "css"
STYLES_BUNDLE_PATH = WEB_DIR / "styles.css"
TM_MODULES_DIR = WEB_DIR / "tm"
TM_BUNDLE_PATH = WEB_DIR / "bkplan-dkmh-highlighter.user.js"

# Explicit strictly ordered manifest of modular Tampermonkey userscript sources under web/tm/.
WEB_TM_JS_MODULES: tuple[str, ...] = (
    "01_readonly_guard.js",
    "02_schedule_and_codes.js",
    "03_state_and_bridge.js",
    "04a_dom_surfaces.js",
    "04b_dom_screen1_screen2.js",
    "04c_dom_screen3_assistant.js",
    "04d_dom_screen3_highlighters.js",
    "04e_dom_orchestrator.js",
    "05_hud_ui.js",
)
WEB_TM_SOURCES: tuple[str, ...] = (
    "00_meta.js",
    *WEB_TM_JS_MODULES,
    "styles.css",
)
TM_CSS_PLACEHOLDER = "/* __TM_INLINE_CSS__ */"
_TM_LEGACY_OCEAN_RE = re.compile(
    r"#(?:0b4ea2|1361c4|3b82f6|0f172a)\b|"
    r"rgba?\(\s*(?:11\s*,\s*78\s*,\s*162|59\s*,\s*130\s*,\s*246|37\s*,\s*99\s*,\s*235)\b",
    re.IGNORECASE,
)
_TM_META_VERSION_RE = re.compile(r"^//\s*@version\s+([0-9]+\.[0-9]+\.[0-9]+)\b", re.MULTILINE)
_TM_SCRIPT_VERSION_RE = re.compile(r'const\s+SCRIPT_VERSION\s*=\s*"([0-9]+\.[0-9]+\.[0-9]+)"')
_APP_TM_EXPECTED_VERSION_RE = re.compile(
    r'const\s+TM_EXPECTED_VERSION\s*=\s*"([0-9]+\.[0-9]+\.[0-9]+)"'
)
_TM_STYLE_TEXT_RE = re.compile(r"style\.textContent\s*=\s*`([\s\S]*?)`;")

# Explicit strictly ordered manifest of modular CSS partials under src/hcmut_planner/web/css/.
WEB_CSS_PARTIALS: tuple[str, ...] = (
    "00_tokens.css",
    "01_base_and_shell.css",
    "01_basecomponents_a_popovers.css",
    "01_basecomponents_b_controls.css",
    "01_basecomponents_c_updates.css",
    "01_campus_scene.css",
    "02_landing_and_scan.css",
    "03a_planner_workspace_and_rail.css",
    "03b_planner_stage_and_timetable.css",
    "03c_planner_popovers_and_blocks.css",
    "03d_planner_rescue_and_glow.css",
    "04_dkmh_steps_and_excluded.css",
    "05a_drawers_and_login_modals.css",
    "05b_tctd_and_share_modals.css",
    "05c_wallpaper_exporter_modal.css",
    "06_bkalendar.css",
    "07_gpa_studio.css",
    "08_roadmap_and_zero_credit.css",
    "09_monitor_and_radar.css",
    "10_responsive.css",
    "11_accessibility.css",
)

# Canonical curated themes & custom baselines verified across 00_tokens.css, docs.html, error.html, 01_theme_studio.js
CURATED_THEMES: tuple[tuple[str, str], ...] = (
    ("pure-black", "dark"),
    ("graphite-amber", "dark"),
    ("obsidian-pine", "dark"),
    ("noir-burgundy", "dark"),
    ("warm-paper", "light"),
    ("swiss-ash", "light"),
)
CUSTOM_THEME_SELECTORS: tuple[str, ...] = (
    'html[data-theme="custom"][data-scheme="dark"]',
    'html[data-theme="custom"][data-scheme="light"]',
)
REQUIRED_SHARED_THEME_TOKENS: tuple[str, ...] = (
    "--canvas",
    "--ink",
    "--ink-secondary",
    "--ink-muted",
    "--accent",
    "--accent-hover",
    "--on-accent",
    "--accent-soft",
    "--accent-border",
)
CANONICAL_PALETTE_TOKENS: frozenset[str] = frozenset(
    {
        *REQUIRED_SHARED_THEME_TOKENS,
        "--accent-ink",
        "--emerald",
        "--emerald-soft",
        "--emerald-border",
        "--emerald-ink",
        "--amber",
        "--amber-soft",
        "--amber-border",
        "--amber-ink",
        "--rose",
        "--rose-soft",
        "--rose-border",
        "--rose-ink",
        "--brand-bg",
        "--brand-fg",
        "--brand-border",
        "--brand-arrow",
        "--card-bg",
        "--subcard-bg",
    }
)

# Explicit strictly ordered manifest of modular frontend sources under src/hcmut_planner/web/js/.
WEB_JS_MODULES: tuple[str, ...] = (
    "00_schedule_primitives.js",
    "01_theme_studio.js",
    "01b_campus_scene.js",
    "02_state_and_recovery.js",
    "03_api_and_filters.js",
    "04a_planner_shell.js",
    "04b_rubric_summer_rails.js",
    "04c_solve_variants.js",
    "04d_grid_rendering.js",
    "04e_smart_profile_registration.js",
    "04f_tampermonkey.js",
    "05_dkmh_guide_and_excluded.js",
    "06a_gpa_engine.js",
    "06b_gpa_rendering.js",
    "06c_gpa_audit_and_events.js",
    "07_course_popover_and_flows.js",
    "08_events_and_program_explorer.js",
    "09a_tctd_picker_and_modals.js",
    "09b_scan_flow_and_actions.js",
    "10_bkalendar.js",
    "11_custom_slots.js",
    "12_share_and_friend_match.js",
    "13_roadmap_and_diff.js",
    "14_wallpaper_exporter.js",
    "15_mybk_monitor.js",
    "16_seat_radar.js",
    "17_help_updates_and_boot.js",
)

BUNDLE_HEADER = "/* BK Plan — Minimal, Calm, Calendar-First Client */\n\n(() => {\n"
BUNDLE_FOOTER = "})();\n"

_HTML_ID_RE = re.compile(r'\bid=["\']([^"\']+)["\']')
_JS_DYN_ID_ATTR_RE = re.compile(r'\bid=["\']([^"\'\$]+)["\']')
_JS_DYN_ID_PROP_RE = re.compile(r'\.id\s*=\s*["\']([^"\']+)["\']')
_JS_DOM_ID_LOOKUP_RE = re.compile(
    r'(?:(?<!\w)\$|document\.getElementById)\(\s*["\']([^"\']+)["\']\s*\)'
)

_IDENT_START_RE = re.compile(r"[A-Za-z_$]")
_IDENT_CONT_RE = re.compile(r"[A-Za-z0-9_$]")
_REGEX_PREV_KEYWORDS: frozenset[str] = frozenset(
    {
        "return",
        "case",
        "throw",
        "in",
        "of",
        "typeof",
        "void",
        "delete",
        "new",
        "yield",
        "await",
        "else",
        "do",
    }
)
_REGEX_PREV_PUNCT: frozenset[str] = frozenset(
    {
        "(",
        "[",
        "{",
        "${",
        ",",
        ";",
        ":",
        "?",
        "!",
        "=",
        "==",
        "!=",
        "===",
        "!==",
        "<=",
        ">=",
        "+=",
        "-=",
        "*=",
        "/=",
        "%=",
        "**",
        "&=",
        "|=",
        "^=",
        "&",
        "|",
        "^",
        "~",
        "+",
        "-",
        "*",
        "/",
        "%",
        "<",
        ">",
        "=>",
        "??",
        "&&",
        "||",
        "??=",
        "&&=",
        "||=",
    }
)
_JS_KEYWORDS: frozenset[str] = frozenset(
    {
        "async",
        "await",
        "break",
        "case",
        "catch",
        "class",
        "const",
        "continue",
        "debugger",
        "default",
        "delete",
        "do",
        "else",
        "export",
        "extends",
        "false",
        "finally",
        "for",
        "from",
        "function",
        "if",
        "import",
        "in",
        "instanceof",
        "let",
        "new",
        "null",
        "of",
        "return",
        "static",
        "super",
        "switch",
        "this",
        "throw",
        "true",
        "try",
        "typeof",
        "var",
        "void",
        "while",
        "with",
        "yield",
    }
)


class _JsToken(NamedTuple):
    kind: str  # "ident", "punct", "lit"
    value: str
    line: int
    offset: int = 0


def _tokenize_js(source: str) -> list[_JsToken]:
    """Lightweight JS lexer skipping comments, strings, regexes, and raw template text."""
    tokens: list[_JsToken] = []
    n = len(source)
    i = 0
    line = 1
    # Stack of brace depths for active `${ ... }` template interpolations
    tpl_expr_stack: list[int] = []
    brace_depth = 0

    def _can_start_regex() -> bool:
        if not tokens:
            return True
        prev = tokens[-1]
        if prev.kind == "ident":
            return prev.value in _REGEX_PREV_KEYWORDS
        if prev.kind == "punct":
            return prev.value in _REGEX_PREV_PUNCT
        return False

    while i < n:
        ch = source[i]
        if ch == "\n":
            line += 1
            i += 1
            continue
        if ch in " \t\r\f\v":
            i += 1
            continue

        # Comments
        if ch == "/" and i + 1 < n and source[i + 1] == "/":
            i += 2
            while i < n and source[i] != "\n":
                i += 1
            continue
        if ch == "/" and i + 1 < n and source[i + 1] == "*":
            i += 2
            while i + 1 < n and not (source[i] == "*" and source[i + 1] == "/"):
                if source[i] == "\n":
                    line += 1
                i += 1
            i = min(n, i + 2)
            continue

        # Regex literal
        if ch == "/" and _can_start_regex():
            start_pos = i
            start_line = line
            i += 1
            in_class = False
            while i < n:
                rc = source[i]
                if rc == "\\":
                    i += 2
                    continue
                if rc == "\n":
                    line += 1
                    i += 1
                    break
                if rc == "[":
                    in_class = True
                elif rc == "]":
                    in_class = False
                elif rc == "/" and not in_class:
                    i += 1
                    while i < n and source[i].isalpha():
                        i += 1
                    break
                i += 1
            tokens.append(_JsToken("lit", "/regex/", start_line, start_pos))
            continue

        # Single / double quoted strings
        if ch in ('"', "'"):
            quote = ch
            start_pos = i
            start_line = line
            i += 1
            while i < n:
                sc = source[i]
                if sc == "\\":
                    if i + 1 < n and source[i + 1] == "\n":
                        line += 1
                    i += 2
                    continue
                if sc == "\n":
                    line += 1
                if sc == quote:
                    i += 1
                    break
                i += 1
            tokens.append(_JsToken("lit", "str", start_line, start_pos))
            continue

        # Template literal start or continuation after closing `}` of `${...}`
        if ch == "`":
            start_pos = i
            start_line = line
            i += 1
            while i < n:
                tc = source[i]
                if tc == "\\":
                    if i + 1 < n and source[i + 1] == "\n":
                        line += 1
                    i += 2
                    continue
                if tc == "\n":
                    line += 1
                    i += 1
                    continue
                if tc == "`":
                    i += 1
                    tokens.append(_JsToken("lit", "tpl", start_line, start_pos))
                    break
                if tc == "$" and i + 1 < n and source[i + 1] == "{":
                    tokens.append(_JsToken("lit", "tpl", start_line, start_pos))
                    tokens.append(_JsToken("punct", "${", line, i))
                    brace_depth += 1
                    tpl_expr_stack.append(brace_depth)
                    i += 2
                    break
                i += 1
            continue

        if ch == "}" and tpl_expr_stack and brace_depth == tpl_expr_stack[-1]:
            tpl_expr_stack.pop()
            brace_depth -= 1
            tokens.append(_JsToken("punct", "}", line, i))
            i += 1
            # Resume scanning template literal text
            start_pos = i
            start_line = line
            while i < n:
                tc = source[i]
                if tc == "\\":
                    if i + 1 < n and source[i + 1] == "\n":
                        line += 1
                    i += 2
                    continue
                if tc == "\n":
                    line += 1
                    i += 1
                    continue
                if tc == "`":
                    i += 1
                    tokens.append(_JsToken("lit", "tpl", start_line, start_pos))
                    break
                if tc == "$" and i + 1 < n and source[i + 1] == "{":
                    tokens.append(_JsToken("lit", "tpl", start_line, start_pos))
                    tokens.append(_JsToken("punct", "${", line, i))
                    brace_depth += 1
                    tpl_expr_stack.append(brace_depth)
                    i += 2
                    break
                i += 1
            continue

        # Numbers
        if ch.isdigit():
            start_pos = i
            start_line = line
            i += 1
            while i < n and (source[i].isalnum() or source[i] in "._"):
                i += 1
            tokens.append(_JsToken("lit", "num", start_line, start_pos))
            continue

        # Identifiers / keywords
        if _IDENT_START_RE.match(ch):
            start = i
            start_line = line
            i += 1
            while i < n and _IDENT_CONT_RE.match(source[i]):
                i += 1
            tokens.append(_JsToken("ident", source[start:i], start_line, start))
            continue

        # Multi-char punctuators
        two = source[i : i + 2]
        three = source[i : i + 3]
        if three in ("===", "!==", "...", "??=", "&&=", "||="):
            tokens.append(_JsToken("punct", three, line, i))
            i += 3
            continue
        if two in (
            "=>",
            "?.",
            "??",
            "&&",
            "||",
            "==",
            "!=",
            "<=",
            ">=",
            "++",
            "--",
            "+=",
            "-=",
            "*=",
            "/=",
            "%=",
            "**",
            "&=",
            "|=",
            "^=",
        ):
            tokens.append(_JsToken("punct", two, line, i))
            i += 2
            continue

        if ch == "{":
            brace_depth += 1
        elif ch == "}":
            brace_depth = max(0, brace_depth - 1)
        tokens.append(_JsToken("punct", ch, line, i))
        i += 1

    return tokens


_EXPR_CONT_PUNCT: frozenset[str] = frozenset(
    {
        ".",
        "?.",
        "?",
        ":",
        ",",
        "&&",
        "||",
        "??",
        "+",
        "-",
        "*",
        "/",
        "%",
        "**",
        "=",
        "==",
        "===",
        "!=",
        "!==",
        "<",
        ">",
        "<=",
        ">=",
        "&",
        "|",
        "^",
        "=>",
        "+=",
        "-=",
        "*=",
        "/=",
        "%=",
        "&=",
        "|=",
        "^=",
        "&&=",
        "||=",
        "??=",
    }
)


def _skip_expr_until(
    tokens: Sequence[_JsToken],
    idx: int,
    stop_punct: set[str],
    *,
    end_limit: int | None = None,
    stop_on_asi: bool = False,
) -> int:
    n = len(tokens) if end_limit is None else min(len(tokens), end_limit)
    p_depth = 0
    b_depth = 0
    c_depth = 0
    start_idx = idx
    while idx < n:
        t = tokens[idx]
        if stop_on_asi and idx > start_idx and p_depth == 0 and b_depth == 0 and c_depth == 0:
            prev = tokens[idx - 1]
            if t.line > prev.line:
                prev_can_end = prev.kind in ("ident", "lit") or (
                    prev.kind == "punct" and prev.value in (")", "]", "}", "++", "--")
                )
                t_continues = (t.kind == "punct" and t.value in _EXPR_CONT_PUNCT) or (
                    t.kind == "ident" and t.value in ("in", "of", "instanceof")
                )
                if prev_can_end and not t_continues:
                    return idx
        if t.kind == "punct":
            v = t.value
            if p_depth == 0 and b_depth == 0 and c_depth == 0 and v in stop_punct:
                return idx
            if v == "(":
                p_depth += 1
            elif v == ")":
                if p_depth == 0 and ")" in stop_punct:
                    return idx
                p_depth = max(0, p_depth - 1)
            elif v == "[":
                b_depth += 1
            elif v == "]":
                if b_depth == 0 and "]" in stop_punct:
                    return idx
                b_depth = max(0, b_depth - 1)
            elif v in ("{", "${"):
                c_depth += 1
            elif v == "}":
                if c_depth == 0 and "}" in stop_punct:
                    return idx
                c_depth = max(0, c_depth - 1)
        elif (
            p_depth == 0
            and b_depth == 0
            and c_depth == 0
            and t.kind == "ident"
            and t.value in ("in", "of")
            and ("in" in stop_punct or "of" in stop_punct)
        ):
            return idx
        idx += 1
    return idx


def _find_matching_paren(tokens: Sequence[_JsToken], open_paren_idx: int) -> int:
    n = len(tokens)
    if open_paren_idx >= n or tokens[open_paren_idx].value != "(":
        return open_paren_idx
    depth = 1
    i = open_paren_idx + 1
    while i < n and depth > 0:
        tok = tokens[i]
        if tok.kind == "punct" and tok.value == "(":
            depth += 1
        elif tok.kind == "punct" and tok.value == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return n


def _extract_declarators(
    tokens: Sequence[_JsToken],
    start_idx: int,
    *,
    end_limit: int | None = None,
) -> tuple[list[tuple[list[tuple[str, int]], set[int], int]], int]:
    """Extract per-declarator ``(names, binding_token_indices, decl_end_idx)`` for ``const``/``let``/``var``."""
    n = len(tokens) if end_limit is None else min(len(tokens), end_limit)
    declarators: list[tuple[list[tuple[str, int]], set[int], int]] = []
    i = start_idx

    def _parse_pattern(idx: int, names_out: list[tuple[str, int]], bind_idx_out: set[int]) -> int:
        if idx >= n:
            return idx
        tok = tokens[idx]
        if tok.kind == "ident":
            names_out.append((tok.value, tok.line))
            bind_idx_out.add(idx)
            return idx + 1
        if tok.kind == "punct" and tok.value == "{":
            idx += 1
            while idx < n and not (tokens[idx].kind == "punct" and tokens[idx].value == "}"):
                if tokens[idx].kind == "punct" and tokens[idx].value == "...":
                    idx = _parse_pattern(idx + 1, names_out, bind_idx_out)
                elif tokens[idx].kind == "punct" and tokens[idx].value == "[":
                    # Computed property key `[expr]: pattern` — expr is NOT a declared binding
                    close_b = _skip_expr_until(tokens, idx + 1, {"]"}, end_limit=n)
                    idx = min(n, close_b + 1)
                    if idx < n and tokens[idx].kind == "punct" and tokens[idx].value == ":":
                        idx = _parse_pattern(idx + 1, names_out, bind_idx_out)
                elif tokens[idx].kind == "ident":
                    if (
                        idx + 1 < n
                        and tokens[idx + 1].kind == "punct"
                        and tokens[idx + 1].value == ":"
                    ):
                        idx = _parse_pattern(idx + 2, names_out, bind_idx_out)
                    else:
                        names_out.append((tokens[idx].value, tokens[idx].line))
                        bind_idx_out.add(idx)
                        idx += 1
                elif (
                    tokens[idx].kind == "lit"
                    and idx + 1 < n
                    and tokens[idx + 1].kind == "punct"
                    and tokens[idx + 1].value == ":"
                ):
                    idx = _parse_pattern(idx + 2, names_out, bind_idx_out)
                else:
                    idx += 1
                if idx < n and tokens[idx].kind == "punct" and tokens[idx].value == "=":
                    idx = _skip_expr_until(tokens, idx + 1, {",", "}"}, end_limit=n)
                if idx < n and tokens[idx].kind == "punct" and tokens[idx].value == ",":
                    idx += 1
            return min(n, idx + 1)
        if tok.kind == "punct" and tok.value == "[":
            idx += 1
            while idx < n and not (tokens[idx].kind == "punct" and tokens[idx].value == "]"):
                if tokens[idx].kind == "punct" and tokens[idx].value == ",":
                    idx += 1
                    continue
                if tokens[idx].kind == "punct" and tokens[idx].value == "...":
                    idx = _parse_pattern(idx + 1, names_out, bind_idx_out)
                else:
                    idx = _parse_pattern(idx, names_out, bind_idx_out)
                if idx < n and tokens[idx].kind == "punct" and tokens[idx].value == "=":
                    idx = _skip_expr_until(tokens, idx + 1, {",", "]"}, end_limit=n)
                if idx < n and tokens[idx].kind == "punct" and tokens[idx].value == ",":
                    idx += 1
            return min(n, idx + 1)
        return idx + 1

    while i < n:
        decl_names: list[tuple[str, int]] = []
        decl_indices: set[int] = set()
        i = _parse_pattern(i, decl_names, decl_indices)
        if i < n and tokens[i].kind == "punct" and tokens[i].value == "=":
            i = _skip_expr_until(
                tokens,
                i + 1,
                {",", ";", ")", "}", "in", "of"},
                end_limit=n,
                stop_on_asi=True,
            )
        declarators.append((decl_names, decl_indices, i))
        if i < n and tokens[i].kind == "punct" and tokens[i].value == ",":
            i += 1
            continue
        break
    return declarators, i


def _extract_binding_names(
    tokens: Sequence[_JsToken], start_idx: int, *, end_limit: int | None = None
) -> tuple[list[tuple[str, int]], int]:
    """Extract identifier bindings from a ``const``/``let``/``var`` declaration starting at ``start_idx``."""
    declarators, end_idx = _extract_declarators(tokens, start_idx, end_limit=end_limit)
    names: list[tuple[str, int]] = []
    for d_names, _, _ in declarators:
        names.extend(d_names)
    return names, end_idx


def _extract_param_names(
    tokens: Sequence[_JsToken], open_paren_idx: int
) -> tuple[set[str], set[int], int]:
    """Extract ``(param_names, binding_token_indices, close_paren_idx)`` from ``( ... )``."""
    params: set[str] = set()
    bind_indices: set[int] = set()
    n = len(tokens)
    if open_paren_idx >= n or tokens[open_paren_idx].value != "(":
        return params, bind_indices, open_paren_idx
    close_idx = _find_matching_paren(tokens, open_paren_idx)

    j = open_paren_idx + 1
    while j < close_idx:
        if tokens[j].kind == "punct" and tokens[j].value == ",":
            j += 1
            continue
        if tokens[j].kind == "punct" and tokens[j].value == "...":
            j += 1
        declarators, next_j = _extract_declarators(tokens, j, end_limit=close_idx)
        for d_names, d_indices, _ in declarators:
            for name, _ in d_names:
                params.add(name)
            bind_indices.update(d_indices)
        if next_j <= j:
            j += 1
        else:
            j = next_j
            if j < close_idx and tokens[j].kind == "punct" and tokens[j].value == ",":
                j += 1
    return params, bind_indices, close_idx


def _collect_top_level_tdz_decls(tokens: Sequence[_JsToken]) -> dict[str, int]:
    """Return ``{ident: line}`` for every top-level ``const``/``let``/``class`` declared at brace depth 0."""
    decls: dict[str, int] = {}
    brace_depth = 0
    paren_depth = 0
    i = 0
    n = len(tokens)
    while i < n:
        tok = tokens[i]
        if tok.kind == "punct":
            if tok.value in ("{", "${"):
                brace_depth += 1
            elif tok.value == "}":
                brace_depth = max(0, brace_depth - 1)
            elif tok.value == "(":
                paren_depth += 1
            elif tok.value == ")":
                paren_depth = max(0, paren_depth - 1)
            i += 1
            continue
        if (
            brace_depth == 0
            and paren_depth == 0
            and tok.kind == "ident"
            and tok.value in ("const", "let", "class")
        ):
            prev_is_dot = (
                i > 0 and tokens[i - 1].kind == "punct" and tokens[i - 1].value in (".", "?.")
            )
            if not prev_is_dot:
                names, _ = _extract_binding_names(tokens, i + 1)
                for name, ln in names:
                    if name not in _JS_KEYWORDS and name not in decls:
                        decls[name] = ln
                i += 1
                continue
        i += 1
    return decls


def _register_body_scope(
    toks: Sequence[_JsToken],
    pending_scopes_by_brace: dict[int, set[str]],
    scoped_ranges: list[tuple[int, int, set[str]]],
    body_start_idx: int,
    names: set[str],
) -> None:
    n = len(toks)
    if not names or body_start_idx >= n:
        return
    if toks[body_start_idx].kind == "punct" and toks[body_start_idx].value == "{":
        pending_scopes_by_brace.setdefault(body_start_idx, set()).update(names)
    else:
        stmt_end = _skip_expr_until(toks, body_start_idx, {";", "}"}, stop_on_asi=True)
        scoped_ranges.append((body_start_idx, min(n, stmt_end + 1), set(names)))


def find_tdz_forward_refs(
    js_dir: Path = JS_MODULES_DIR,
    modules: Sequence[str] = WEB_JS_MODULES,
) -> list[tuple[str, int, str, str]]:
    """Return ``(filename, line_no, symbol, declared_in_module)`` for refs to later-module ``const``/``let``/``class``."""
    tokenized: list[tuple[str, list[_JsToken]]] = []
    declared_in: dict[str, tuple[int, str]] = {}

    for idx, name in enumerate(modules):
        mod_path = js_dir / name
        if not mod_path.is_file():
            continue
        toks = _tokenize_js(mod_path.read_text(encoding="utf-8"))
        tokenized.append((name, toks))
        for sym in _collect_top_level_tdz_decls(toks):
            if sym not in declared_in:
                declared_in[sym] = (idx, name)

    violations: list[tuple[str, int, str, str]] = []
    for mod_idx, (mod_name, toks) in enumerate(tokenized):
        future_syms = {
            sym: decl_mod for sym, (decl_idx, decl_mod) in declared_in.items() if decl_idx > mod_idx
        }
        if not future_syms:
            continue

        # Track nested block scopes, exact brace-anchored parameter/for scopes, deferred local bindings,
        # declaration binding indices, and token-range scopes (expression-bodied arrows, single-stmt `for`).
        local_scopes: list[set[str]] = [set()]
        pending_scopes_by_brace: dict[int, set[str]] = {}
        decl_binding_indices: set[int] = set()
        deferred_local_decls: dict[int, list[tuple[int, str]]] = {}
        scoped_ranges: list[tuple[int, int, set[str]]] = []  # (start_idx, end_idx_excl, names)
        for_header_decl_indices: set[int] = set()
        brace_depth = 0
        n = len(toks)
        i = 0

        while i < n:
            # Activate any local declarations whose initializer just completed at token index `i`
            if i in deferred_local_decls:
                for scope_depth, nm in deferred_local_decls.pop(i):
                    if scope_depth < len(local_scopes):
                        local_scopes[scope_depth].add(nm)

            tok = toks[i]

            if tok.kind == "punct":
                if tok.value in ("{", "${"):
                    brace_depth += 1
                    new_scope = set(pending_scopes_by_brace.pop(i, ()))
                    local_scopes.append(new_scope)
                elif tok.value == "}":
                    brace_depth = max(0, brace_depth - 1)
                    if len(local_scopes) > 1:
                        local_scopes.pop()
                elif tok.value == "(":
                    # Check if this `(` begins an arrow parameter list `(...) =>`
                    params, bind_idxs, close_i = _extract_param_names(toks, i)
                    if (
                        close_i + 1 < n
                        and toks[close_i + 1].kind == "punct"
                        and toks[close_i + 1].value == "=>"
                    ):
                        decl_binding_indices.update(bind_idxs)
                        body_idx = close_i + 2
                        if (
                            body_idx < n
                            and toks[body_idx].kind == "punct"
                            and toks[body_idx].value == "{"
                        ):
                            pending_scopes_by_brace.setdefault(body_idx, set()).update(params)
                        else:
                            expr_end = _skip_expr_until(
                                toks,
                                body_idx,
                                {",", ";", ")", "]", "}"},
                                stop_on_asi=True,
                            )
                            scoped_ranges.append((body_idx, expr_end, set(params)))
                i += 1
                continue

            if tok.kind != "ident":
                i += 1
                continue

            prev_tok = toks[i - 1] if i > 0 else None
            next_tok = toks[i + 1] if i + 1 < n else None
            prev_is_dot = (
                prev_tok is not None and prev_tok.kind == "punct" and prev_tok.value in (".", "?.")
            )

            # `for (const/let/var ...)` — scope strictly to loop header (post-initializer) & loop body
            if not prev_is_dot and tok.value == "for":
                open_idx = i + 1
                if (
                    open_idx < n
                    and toks[open_idx].kind == "ident"
                    and toks[open_idx].value == "await"
                ):
                    open_idx += 1
                if open_idx < n and toks[open_idx].kind == "punct" and toks[open_idx].value == "(":
                    close_i = _find_matching_paren(toks, open_idx)
                    decl_kw_idx = open_idx + 1
                    if (
                        decl_kw_idx < close_i
                        and toks[decl_kw_idx].kind == "ident"
                        and toks[decl_kw_idx].value in ("const", "let", "var")
                    ):
                        for_header_decl_indices.add(decl_kw_idx)
                        declarators, decl_end = _extract_declarators(
                            toks, decl_kw_idx + 1, end_limit=close_i
                        )
                        loop_names: set[str] = set()
                        for d_names, d_indices, _ in declarators:
                            decl_binding_indices.update(d_indices)
                            for nm, _ in d_names:
                                loop_names.add(nm)
                        if loop_names:
                            # For `for (const x of expr)`, do NOT shadow `x` inside `expr` (TDZ in JS);
                            # for C-style `for (let i = 0; i < n; i++)`, shadow `i` after the `;`.
                            if (
                                decl_end < close_i
                                and toks[decl_end].kind == "punct"
                                and toks[decl_end].value == ";"
                            ):
                                scoped_ranges.append((decl_end + 1, close_i, set(loop_names)))
                            _register_body_scope(
                                toks,
                                pending_scopes_by_brace,
                                scoped_ranges,
                                close_i + 1,
                                loop_names,
                            )
                i += 1
                continue

            # Local declarations (`const`/`let`/`var`) — defer shadowing until after each declarator's initializer
            if (
                not prev_is_dot
                and tok.value in ("const", "let", "var")
                and i not in for_header_decl_indices
            ):
                declarators, _ = _extract_declarators(tokens=toks, start_idx=i + 1)
                for d_names, d_indices, d_end in declarators:
                    decl_binding_indices.update(d_indices)
                    if brace_depth > 0:
                        target_depth = len(local_scopes) - 1
                        for nm, _ in d_names:
                            deferred_local_decls.setdefault(d_end, []).append((target_depth, nm))
                i += 1
                continue

            if not prev_is_dot and tok.value == "function":
                p_idx = i + 1
                if p_idx < n and toks[p_idx].kind == "punct" and toks[p_idx].value == "*":
                    p_idx += 1
                if p_idx < n and toks[p_idx].kind == "ident":
                    decl_binding_indices.add(p_idx)
                    if brace_depth > 0:
                        local_scopes[-1].add(toks[p_idx].value)
                    p_idx += 1
                if p_idx < n and toks[p_idx].kind == "punct" and toks[p_idx].value == "(":
                    params, bind_idxs, close_i = _extract_param_names(toks, p_idx)
                    decl_binding_indices.update(bind_idxs)
                    _register_body_scope(
                        toks, pending_scopes_by_brace, scoped_ranges, close_i + 1, params
                    )
                i += 1
                continue

            if not prev_is_dot and tok.value == "catch":
                if i + 1 < n and toks[i + 1].kind == "punct" and toks[i + 1].value == "(":
                    params, bind_idxs, close_i = _extract_param_names(toks, i + 1)
                    decl_binding_indices.update(bind_idxs)
                    _register_body_scope(
                        toks, pending_scopes_by_brace, scoped_ranges, close_i + 1, params
                    )
                i += 1
                continue

            # Single-param arrow function `x => ...`
            if (
                not prev_is_dot
                and next_tok is not None
                and next_tok.kind == "punct"
                and next_tok.value == "=>"
            ):
                decl_binding_indices.add(i)
                body_idx = i + 2
                if body_idx < n and toks[body_idx].kind == "punct" and toks[body_idx].value == "{":
                    pending_scopes_by_brace.setdefault(body_idx, set()).add(tok.value)
                else:
                    expr_end = _skip_expr_until(
                        toks, body_idx, {",", ";", ")", "]", "}"}, stop_on_asi=True
                    )
                    scoped_ranges.append((body_idx, expr_end, {tok.value}))
                i += 1
                continue

            # Skip member accesses (`obj.sym`), keywords, and declaration LHS binding positions
            if prev_is_dot or tok.value in _JS_KEYWORDS or i in decl_binding_indices:
                i += 1
                continue

            is_obj_key = (
                next_tok is not None
                and next_tok.kind == "punct"
                and next_tok.value == ":"
                and prev_tok is not None
                and prev_tok.kind == "punct"
                and prev_tok.value in ("{", ",")
            )
            if is_obj_key:
                i += 1
                continue

            if (
                prev_tok is not None
                and prev_tok.kind == "ident"
                and prev_tok.value in ("const", "let", "var", "function", "class")
            ):
                i += 1
                continue

            is_shadowed = any(tok.value in sc for sc in local_scopes) or any(
                start_idx <= i < end_idx and tok.value in names
                for start_idx, end_idx, names in scoped_ranges
            )
            if tok.value in future_syms and not is_shadowed:
                violations.append((mod_name, tok.line, tok.value, future_syms[tok.value]))

            i += 1

    return violations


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


def assemble_css_bundle(css_dir: Path = CSS_PARTIALS_DIR) -> str:
    """Assemble ``WEB_CSS_PARTIALS`` deterministically into ``web/styles.css``."""
    parts: list[str] = []
    for name in WEB_CSS_PARTIALS:
        part_path = css_dir / name
        if not part_path.is_file():
            raise FileNotFoundError(f"Missing CSS partial: {part_path}")
        chunk = part_path.read_text(encoding="utf-8").replace("\r\n", "\n").strip("\n")
        parts.append(chunk)
    return "\n\n".join(parts) + "\n"


def check_css_hygiene(css_text: str) -> list[str]:
    """Validate AGENTS.md CSS hygiene invariants on assembled ``styles.css``."""
    issues: list[str] = []
    if css_text.count("{") != css_text.count("}"):
        issues.append(
            f"Unbalanced CSS braces: {{={css_text.count('{')} vs }}={css_text.count('}')}"
        )
    if re.search(r"font-style\s*:\s*italic", css_text, re.IGNORECASE):
        issues.append("Forbidden `font-style: italic` found in CSS")
    if re.search(r"transition\s*:\s*all\b", css_text, re.IGNORECASE):
        issues.append("Forbidden `transition: all` found in CSS")
    if "http://" in css_text or "https://" in css_text:
        issues.append("Forbidden external URL (`http://` or `https://`) found in CSS")
    subpixel = re.findall(r"font-size\s*:\s*\d+\.5px", css_text, re.IGNORECASE)
    if subpixel:
        issues.append(f"Forbidden .5px subpixel font size(s): {subpixel[:5]}")
    small_fonts = [
        m.group(0)
        for m in re.finditer(r"font-size\s*:\s*(\d+(?:\.\d+)?)px", css_text, re.IGNORECASE)
        if float(m.group(1)) < 11.0
    ]
    if small_fonts:
        issues.append(f"Forbidden < 11px font size(s): {small_fonts[:5]}")
    return issues


def _extract_css_theme_tokens(text: str, selector: str) -> dict[str, str] | None:
    """Extract normalized ``--token: value`` pairs from the first CSS block matching ``selector``."""
    pat = re.compile(rf"{re.escape(selector)}[^{{]*\{{([^}}]+)\}}")
    match = pat.search(text)
    if not match:
        return None
    body = match.group(1)
    return {
        m.group(1): " ".join(m.group(2).strip().split()).lower()
        for m in re.finditer(r"(--[a-z0-9-]+)\s*:\s*([^;]+);", body)
    }


def _extract_head_theme_map(html_text: str) -> dict[str, tuple[str, str]]:
    """Extract anti-FOUC ``var M = { "theme": ["scheme", "#hex"], ... }`` from HTML ``<head>``."""
    m = re.search(r"var\s+M\s*=\s*\{([\s\S]*?)\};", html_text)
    if not m:
        return {}
    out: dict[str, tuple[str, str]] = {}
    for entry in re.finditer(
        r'"([a-z0-9-]+)"\s*:\s*\[\s*"(dark|light)"\s*,\s*"(#[0-9a-f]{6})"\s*\]',
        m.group(1),
        re.IGNORECASE,
    ):
        out[entry.group(1)] = (entry.group(2).lower(), entry.group(3).lower())
    return out


def check_theme_token_sync(
    web_dir: Path = WEB_DIR,
    css_dir: Path | None = None,
    js_dir: Path | None = None,
) -> list[str]:
    """Verify 4-file theme token SSOT sync across ``00_tokens.css``, ``docs.html``, ``error.html``, ``01_theme_studio.js``, and ``index.html``."""
    eff_css_dir = css_dir if css_dir is not None else (web_dir / "css")
    eff_js_dir = js_dir if js_dir is not None else (web_dir / "js")

    tokens_path = eff_css_dir / "00_tokens.css"
    docs_path = web_dir / "docs.html"
    error_path = web_dir / "error.html"
    index_path = web_dir / "index.html"
    theme_js_path = eff_js_dir / "01_theme_studio.js"

    issues: list[str] = []
    for req_path in (tokens_path, docs_path, error_path, index_path, theme_js_path):
        if not req_path.is_file():
            issues.append(f"Missing theme sync file: {req_path}")
    if issues:
        return issues

    ssot_css = tokens_path.read_text(encoding="utf-8")
    docs_html = docs_path.read_text(encoding="utf-8")
    error_html = error_path.read_text(encoding="utf-8")
    index_html = index_path.read_text(encoding="utf-8")
    theme_js = theme_js_path.read_text(encoding="utf-8")

    all_selectors = [f'html[data-theme="{tid}"]' for tid, _ in CURATED_THEMES] + list(
        CUSTOM_THEME_SELECTORS
    )
    ssot_by_sel: dict[str, dict[str, str]] = {}
    for sel in all_selectors:
        toks = _extract_css_theme_tokens(ssot_css, sel)
        if toks is None:
            issues.append(f"00_tokens.css missing theme block: {sel}")
            continue
        ssot_by_sel[sel] = toks
        for req_tok in REQUIRED_SHARED_THEME_TOKENS:
            if req_tok not in toks:
                issues.append(f"00_tokens.css [{sel}] missing required token {req_tok}")

    # 1. Verify docs.html and error.html match 00_tokens.css on every declared canonical palette token
    for surface_name, surface_text in (("docs.html", docs_html), ("error.html", error_html)):
        for sel, ssot_toks in ssot_by_sel.items():
            surf_toks = _extract_css_theme_tokens(surface_text, sel)
            if surf_toks is None:
                issues.append(f"{surface_name} missing theme block: {sel}")
                continue
            for req_tok in REQUIRED_SHARED_THEME_TOKENS:
                if req_tok not in surf_toks:
                    issues.append(f"{surface_name} [{sel}] missing required token {req_tok}")
            for tok_name in sorted(CANONICAL_PALETTE_TOKENS):
                if (
                    tok_name in surf_toks
                    and tok_name in ssot_toks
                    and surf_toks[tok_name] != ssot_toks[tok_name]
                ):
                    issues.append(
                        f"{surface_name} [{sel}] {tok_name} drifted: "
                        f"{surf_toks[tok_name]} != 00_tokens.css {ssot_toks[tok_name]}"
                    )

    # 2. Verify 01_theme_studio.js THEMES array matches 00_tokens.css (scheme, canvas, card-bg, accent)
    js_themes: dict[str, tuple[str, str, list[str]]] = {}
    for m in re.finditer(
        r'id:\s*"([^"]+)"[\s\S]*?scheme:\s*"(dark|light)"[\s\S]*?'
        r'themeColor:\s*"(#[0-9a-f]{6})"[\s\S]*?swatches:\s*\[([^\]]+)\]',
        theme_js,
        re.IGNORECASE,
    ):
        swatches = [s.strip().strip('"').strip("'").lower() for s in m.group(4).split(",")]
        js_themes[m.group(1)] = (m.group(2).lower(), m.group(3).lower(), swatches)

    for tid, expected_scheme in CURATED_THEMES:
        sel = f'html[data-theme="{tid}"]'
        ssot_toks = ssot_by_sel.get(sel)
        if not ssot_toks:
            continue
        if tid not in js_themes:
            issues.append(f"01_theme_studio.js THEMES missing entry for `{tid}`")
            continue
        js_scheme, js_theme_color, js_swatches = js_themes[tid]
        exp_canvas = ssot_toks.get("--canvas", "")
        exp_card = ssot_toks.get("--card-bg", "")
        exp_accent = ssot_toks.get("--accent", "")
        if js_scheme != expected_scheme:
            issues.append(
                f"01_theme_studio.js [{tid}] scheme={js_scheme} != expected {expected_scheme}"
            )
        if js_theme_color != exp_canvas:
            issues.append(
                f"01_theme_studio.js [{tid}] themeColor={js_theme_color} != --canvas {exp_canvas}"
            )
        if js_swatches != [exp_canvas, exp_card, exp_accent]:
            issues.append(
                f"01_theme_studio.js [{tid}] swatches={js_swatches} != "
                f"[{exp_canvas}, {exp_card}, {exp_accent}]"
            )

    # 3. Verify 01_theme_studio.js custom inkMutBase matches 00_tokens.css custom dark/light --ink-muted
    custom_dark_muted = ssot_by_sel.get(CUSTOM_THEME_SELECTORS[0], {}).get("--ink-muted", "")
    custom_light_muted = ssot_by_sel.get(CUSTOM_THEME_SELECTORS[1], {}).get("--ink-muted", "")
    m_mut_base = re.search(
        r'const\s+inkMutBase\s*=.*hexToRgb\("(#[0-9a-f]{6})"\)[\s\S]*?hexToRgb\("(#[0-9a-f]{6})"\)',
        theme_js,
        re.IGNORECASE,
    )
    if not m_mut_base:
        issues.append("01_theme_studio.js missing `const inkMutBase` custom dark/light muted hexes")
    else:
        if m_mut_base.group(1).lower() != custom_dark_muted:
            issues.append(
                f"01_theme_studio.js inkMutBase dark={m_mut_base.group(1).lower()} != "
                f"00_tokens.css custom/dark --ink-muted {custom_dark_muted}"
            )
        if m_mut_base.group(2).lower() != custom_light_muted:
            issues.append(
                f"01_theme_studio.js inkMutBase light={m_mut_base.group(2).lower()} != "
                f"00_tokens.css custom/light --ink-muted {custom_light_muted}"
            )

    # 4. Verify index.html, docs.html, error.html anti-FOUC `var M = {...}` theme maps match 00_tokens.css
    for html_name, html_text in (
        ("index.html", index_html),
        ("docs.html", docs_html),
        ("error.html", error_html),
    ):
        head_map = _extract_head_theme_map(html_text)
        for tid, expected_scheme in CURATED_THEMES:
            exp_canvas = ssot_by_sel.get(f'html[data-theme="{tid}"]', {}).get("--canvas", "")
            if tid not in head_map:
                issues.append(f"{html_name} anti-FOUC map M missing `{tid}`")
            elif head_map[tid] != (expected_scheme, exp_canvas):
                issues.append(
                    f"{html_name} anti-FOUC map M[{tid}]={head_map[tid]} != "
                    f"({expected_scheme}, {exp_canvas})"
                )

    return issues


def assemble_tm_bundle(
    tm_dir: Path = TM_MODULES_DIR,
    js_modules: Sequence[str] = WEB_TM_JS_MODULES,
) -> str:
    """Assemble ``web/tm/*`` deterministically into ``bkplan-dkmh-highlighter.user.js``."""
    meta_path = tm_dir / "00_meta.js"
    css_path = tm_dir / "styles.css"
    if not meta_path.is_file():
        raise FileNotFoundError(f"Missing Tampermonkey metadata file: {meta_path}")
    if not css_path.is_file():
        raise FileNotFoundError(f"Missing Tampermonkey stylesheet file: {css_path}")

    meta_text = meta_path.read_text(encoding="utf-8").replace("\r\n", "\n").strip()
    css_raw = css_path.read_text(encoding="utf-8").replace("\r\n", "\n").strip("\n")
    indented_css = "\n".join(f"      {line}" if line else "" for line in css_raw.splitlines())

    body_chunks: list[str] = []
    placeholder_hits = 0
    for mod_name in js_modules:
        mod_path = tm_dir / mod_name
        if not mod_path.is_file():
            raise FileNotFoundError(f"Missing Tampermonkey module: {mod_path}")
        content = mod_path.read_text(encoding="utf-8").replace("\r\n", "\n").strip("\n")
        if TM_CSS_PLACEHOLDER in content:
            placeholder_hits += content.count(TM_CSS_PLACEHOLDER)
            content = content.replace(TM_CSS_PLACEHOLDER, indented_css)
        body_chunks.append(f"  /* ==== tm/{mod_name} ==== */\n{content}")

    if placeholder_hits != 1:
        raise ValueError(
            f"Expected exactly 1 `{TM_CSS_PLACEHOLDER}` placeholder across web/tm/*.js, "
            f"found {placeholder_hits}."
        )

    return meta_text + '\n\n(() => {\n  "use strict";\n\n' + "\n\n".join(body_chunks) + "\n})();\n"


def _find_js_function_body_span(source: str, fn_name: str) -> tuple[int, int] | None:
    """Locate ``(open_brace_offset, close_brace_offset)`` for ``function <fn_name>(...) { ... }`` via JS lexer."""
    tokens = _tokenize_js(source)
    n = len(tokens)
    for idx in range(n - 3):
        if (
            tokens[idx].kind == "ident"
            and tokens[idx].value == "function"
            and tokens[idx + 1].kind == "ident"
            and tokens[idx + 1].value == fn_name
            and tokens[idx + 2].kind == "punct"
            and tokens[idx + 2].value == "("
        ):
            paren_depth = 1
            cur = idx + 3
            while cur < n and paren_depth > 0:
                if tokens[cur].kind == "punct":
                    if tokens[cur].value == "(":
                        paren_depth += 1
                    elif tokens[cur].value == ")":
                        paren_depth -= 1
                cur += 1
            if cur >= n or tokens[cur].kind != "punct" or tokens[cur].value != "{":
                return None
            body_start = tokens[cur].offset
            depth = 1
            cur += 1
            while cur < n:
                tok = tokens[cur]
                if tok.kind == "punct":
                    if tok.value in ("{", "${"):
                        depth += 1
                    elif tok.value == "}":
                        depth -= 1
                        if depth == 0:
                            return body_start, tok.offset
                cur += 1
            return None
    return None


def check_tm_bundle_invariants(tm_text: str, app_js_text: str) -> list[str]:
    """Verify read-only .click( contract, 3-way version sync, and HUD CSS hygiene."""
    issues: list[str] = []

    click_count = tm_text.count(".click(")
    if click_count != 1:
        issues.append(
            f"Tampermonkey userscript must contain strictly 1 `.click(` call, found {click_count}"
        )
    else:
        body_span = _find_js_function_body_span(tm_text, "safeReadOnlyInteract")
        if body_span is None:
            issues.append("Tampermonkey userscript missing `function safeReadOnlyInteract(`")
        else:
            body_start, body_end = body_span
            click_pos = tm_text.index(".click(")
            if not (body_start < click_pos < body_end):
                issues.append(
                    "The sole `.click(` call must reside strictly inside `safeReadOnlyInteract()`"
                )

    m_meta = _TM_META_VERSION_RE.search(tm_text)
    m_script = _TM_SCRIPT_VERSION_RE.search(tm_text)
    m_expected = _APP_TM_EXPECTED_VERSION_RE.search(app_js_text)
    if not m_meta:
        issues.append("Tampermonkey header missing `@version X.Y.Z`")
    if not m_script:
        issues.append('Tampermonkey body missing `const SCRIPT_VERSION = "X.Y.Z"`')
    if not m_expected:
        issues.append('app.js missing `const TM_EXPECTED_VERSION = "X.Y.Z"`')
    if m_meta and m_script and m_expected:
        v_meta, v_script, v_expected = m_meta.group(1), m_script.group(1), m_expected.group(1)
        if not (v_meta == v_script == v_expected):
            issues.append(
                f"3-way Tampermonkey version mismatch: @version={v_meta}, "
                f"SCRIPT_VERSION={v_script}, TM_EXPECTED_VERSION={v_expected}"
            )

    m_style = _TM_STYLE_TEXT_RE.search(tm_text)
    if not m_style:
        issues.append("Tampermonkey userscript missing injected `style.textContent = `...`;` block")
    else:
        tm_css = m_style.group(1)
        for css_issue in check_css_hygiene(tm_css):
            issues.append(f"TM CSS hygiene: {css_issue}")
        m_ocean = _TM_LEGACY_OCEAN_RE.search(tm_css)
        if m_ocean:
            issues.append(f"TM CSS contains legacy ocean-blue/slate color `{m_ocean.group(0)}`")

    return issues


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Assemble src/hcmut_planner/web/js/*.js -> web/app.js, "
            "src/hcmut_planner/web/css/*.css -> web/styles.css, and "
            "src/hcmut_planner/web/tm/* -> web/bkplan-dkmh-highlighter.user.js"
        )
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help=(
            "Verify web/app.js, web/styles.css, web/bkplan-dkmh-highlighter.user.js, "
            "CSS hygiene, 4-file theme token sync, TM invariants, DOM IDs, and zero TDZ forward-refs."
        ),
    )
    args = parser.parse_args(argv)

    assembled_js = assemble_web_bundle()
    assembled_css = assemble_css_bundle()
    assembled_tm = assemble_tm_bundle()
    if args.check:
        if list(WEB_JS_MODULES) != sorted(WEB_JS_MODULES):
            print(
                "ERROR: WEB_JS_MODULES manifest is not in ascending filename order.",
                file=sys.stderr,
            )
            return 1
        disk_js = sorted(p.name for p in JS_MODULES_DIR.glob("*.js"))
        if disk_js != list(WEB_JS_MODULES):
            print(
                f"ERROR: web/js/ files {disk_js} do not match WEB_JS_MODULES manifest.",
                file=sys.stderr,
            )
            return 1
        if list(WEB_CSS_PARTIALS) != sorted(WEB_CSS_PARTIALS):
            print(
                "ERROR: WEB_CSS_PARTIALS manifest is not in ascending filename order.",
                file=sys.stderr,
            )
            return 1
        disk_css = sorted(p.name for p in CSS_PARTIALS_DIR.glob("*.css"))
        if disk_css != list(WEB_CSS_PARTIALS):
            print(
                f"ERROR: web/css/ files {disk_css} do not match WEB_CSS_PARTIALS manifest.",
                file=sys.stderr,
            )
            return 1
        if list(WEB_TM_JS_MODULES) != sorted(WEB_TM_JS_MODULES):
            print(
                "ERROR: WEB_TM_JS_MODULES manifest is not in ascending filename order.",
                file=sys.stderr,
            )
            return 1
        disk_tm = sorted(p.name for p in TM_MODULES_DIR.iterdir() if p.is_file())
        if disk_tm != sorted(WEB_TM_SOURCES):
            print(
                f"ERROR: web/tm/ files {disk_tm} do not match WEB_TM_SOURCES manifest.",
                file=sys.stderr,
            )
            return 1
        if not BUNDLE_PATH.is_file():
            print(f"ERROR: Missing bundle file: {BUNDLE_PATH}", file=sys.stderr)
            return 1
        current_js = BUNDLE_PATH.read_text(encoding="utf-8").replace("\r\n", "\n")
        if current_js != assembled_js:
            print(
                "ERROR: src/hcmut_planner/web/app.js is out of sync with src/hcmut_planner/web/js/*.js.\n"
                "Run: uv run python scripts/build_web_bundle.py",
                file=sys.stderr,
            )
            return 1
        if not STYLES_BUNDLE_PATH.is_file():
            print(f"ERROR: Missing stylesheet bundle file: {STYLES_BUNDLE_PATH}", file=sys.stderr)
            return 1
        current_css = STYLES_BUNDLE_PATH.read_text(encoding="utf-8").replace("\r\n", "\n")
        if current_css != assembled_css:
            print(
                "ERROR: src/hcmut_planner/web/styles.css is out of sync with src/hcmut_planner/web/css/*.css.\n"
                "Run: uv run python scripts/build_web_bundle.py",
                file=sys.stderr,
            )
            return 1
        if not TM_BUNDLE_PATH.is_file():
            print(f"ERROR: Missing Tampermonkey bundle file: {TM_BUNDLE_PATH}", file=sys.stderr)
            return 1
        current_tm = TM_BUNDLE_PATH.read_text(encoding="utf-8").replace("\r\n", "\n")
        if current_tm != assembled_tm:
            print(
                "ERROR: src/hcmut_planner/web/bkplan-dkmh-highlighter.user.js is out of sync "
                "with src/hcmut_planner/web/tm/*.\n"
                "Run: uv run python scripts/build_web_bundle.py",
                file=sys.stderr,
            )
            return 1
        tm_issues = check_tm_bundle_invariants(current_tm, current_js)
        if tm_issues:
            details = "\n".join(f"  - {issue}" for issue in tm_issues)
            print(f"ERROR: Tampermonkey bundle invariant check failed:\n{details}", file=sys.stderr)
            return 1
        css_issues = check_css_hygiene(current_css)
        if css_issues:
            details = "\n".join(f"  - {issue}" for issue in css_issues)
            print(f"ERROR: CSS hygiene check failed:\n{details}", file=sys.stderr)
            return 1
        token_issues = check_theme_token_sync(WEB_DIR, CSS_PARTIALS_DIR, JS_MODULES_DIR)
        if token_issues:
            details = "\n".join(f"  - {issue}" for issue in token_issues)
            print(f"ERROR: 4-file theme token sync check failed:\n{details}", file=sys.stderr)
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
        tdz_refs = find_tdz_forward_refs(JS_MODULES_DIR, WEB_JS_MODULES)
        if tdz_refs:
            details = "\n".join(
                f"  - {name}:{lineno}: forward-ref to `{sym}` (declared in later module {decl_mod})"
                for name, lineno, sym, decl_mod in tdz_refs
            )
            print(
                f"ERROR: TDZ forward-reference(s) to later-module const/let detected:\n{details}",
                file=sys.stderr,
            )
            return 1
        tm_tdz_refs = find_tdz_forward_refs(TM_MODULES_DIR, WEB_TM_JS_MODULES)
        if tm_tdz_refs:
            details = "\n".join(
                f"  - tm/{name}:{lineno}: forward-ref to `{sym}` (declared in later module tm/{decl_mod})"
                for name, lineno, sym, decl_mod in tm_tdz_refs
            )
            print(
                f"ERROR: TDZ forward-reference(s) detected in web/tm/*.js:\n{details}",
                file=sys.stderr,
            )
            return 1
        print(
            f"OK: {BUNDLE_PATH.name} ({len(WEB_JS_MODULES)} JS modules), "
            f"{STYLES_BUNDLE_PATH.name} ({len(WEB_CSS_PARTIALS)} CSS partials) & "
            f"{TM_BUNDLE_PATH.name} ({len(WEB_TM_SOURCES)} TM sources) synced "
            "(CSS hygiene clean, 4-file theme tokens synced, TM 1-.click(/3-way version OK, "
            "0 missing DOM IDs, 0 TDZ forward-refs)."
        )
        return 0

    BUNDLE_PATH.write_text(assembled_js, encoding="utf-8", newline="\n")
    STYLES_BUNDLE_PATH.write_text(assembled_css, encoding="utf-8", newline="\n")
    TM_BUNDLE_PATH.write_text(assembled_tm, encoding="utf-8", newline="\n")
    print(
        f"Built {BUNDLE_PATH.relative_to(REPO_ROOT)} ({len(WEB_JS_MODULES)} JS modules, "
        f"{len(assembled_js.splitlines())} lines), {STYLES_BUNDLE_PATH.relative_to(REPO_ROOT)} "
        f"({len(WEB_CSS_PARTIALS)} CSS partials, {len(assembled_css.splitlines())} lines), and "
        f"{TM_BUNDLE_PATH.relative_to(REPO_ROOT)} ({len(WEB_TM_SOURCES)} TM sources, "
        f"{len(assembled_tm.splitlines())} lines)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

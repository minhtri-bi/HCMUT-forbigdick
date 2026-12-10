"""Deterministic zero-dependency bundler assembling ``web/js/*.js`` -> ``web/app.js``.

Usage:
    uv run python scripts/build_web_bundle.py          # rebuild src/hcmut_planner/web/app.js
    uv run python scripts/build_web_bundle.py --check  # verify sync, DOM IDs, and zero TDZ forward-refs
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

# Explicit strictly ordered manifest of modular frontend sources under src/hcmut_planner/web/js/.
WEB_JS_MODULES: tuple[str, ...] = (
    "00_schedule_primitives.js",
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
        ",",
        ";",
        ":",
        "?",
        "!",
        "=",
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
            tokens.append(_JsToken("lit", "/regex/", start_line))
            continue

        # Single / double quoted strings
        if ch in ('"', "'"):
            quote = ch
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
            tokens.append(_JsToken("lit", "str", start_line))
            continue

        # Template literal start or continuation after closing `}` of `${...}`
        if ch == "`":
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
                    tokens.append(_JsToken("lit", "tpl", start_line))
                    break
                if tc == "$" and i + 1 < n and source[i + 1] == "{":
                    tokens.append(_JsToken("lit", "tpl", start_line))
                    tokens.append(_JsToken("punct", "${", line))
                    brace_depth += 1
                    tpl_expr_stack.append(brace_depth)
                    i += 2
                    break
                i += 1
            continue

        if ch == "}" and tpl_expr_stack and brace_depth == tpl_expr_stack[-1]:
            tpl_expr_stack.pop()
            brace_depth -= 1
            tokens.append(_JsToken("punct", "}", line))
            i += 1
            # Resume scanning template literal text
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
                    tokens.append(_JsToken("lit", "tpl", start_line))
                    break
                if tc == "$" and i + 1 < n and source[i + 1] == "{":
                    tokens.append(_JsToken("lit", "tpl", start_line))
                    tokens.append(_JsToken("punct", "${", line))
                    brace_depth += 1
                    tpl_expr_stack.append(brace_depth)
                    i += 2
                    break
                i += 1
            continue

        # Numbers
        if ch.isdigit():
            start_line = line
            i += 1
            while i < n and (source[i].isalnum() or source[i] in "._"):
                i += 1
            tokens.append(_JsToken("lit", "num", start_line))
            continue

        # Identifiers / keywords
        if _IDENT_START_RE.match(ch):
            start = i
            start_line = line
            i += 1
            while i < n and _IDENT_CONT_RE.match(source[i]):
                i += 1
            tokens.append(_JsToken("ident", source[start:i], start_line))
            continue

        # Multi-char punctuators
        two = source[i : i + 2]
        three = source[i : i + 3]
        if three in ("===", "!==", "...", "??=", "&&=", "||="):
            tokens.append(_JsToken("punct", three, line))
            i += 3
            continue
        if two in ("=>", "?.", "??", "&&", "||", "==", "!=", "<=", ">=", "++", "--", "+=", "-="):
            tokens.append(_JsToken("punct", two, line))
            i += 2
            continue

        if ch == "{":
            brace_depth += 1
        elif ch == "}":
            brace_depth = max(0, brace_depth - 1)
        tokens.append(_JsToken("punct", ch, line))
        i += 1

    return tokens


def _extract_binding_names(
    tokens: Sequence[_JsToken], start_idx: int
) -> tuple[list[tuple[str, int]], int]:
    """Extract identifier bindings from a ``const``/``let``/``var`` declaration starting at ``start_idx``."""
    names: list[tuple[str, int]] = []
    n = len(tokens)
    i = start_idx

    def _parse_pattern(idx: int) -> int:
        if idx >= n:
            return idx
        tok = tokens[idx]
        if tok.kind == "ident":
            names.append((tok.value, tok.line))
            return idx + 1
        if tok.kind == "punct" and tok.value == "{":
            idx += 1
            while idx < n and not (tokens[idx].kind == "punct" and tokens[idx].value == "}"):
                if tokens[idx].kind == "punct" and tokens[idx].value == "...":
                    idx = _parse_pattern(idx + 1)
                elif tokens[idx].kind == "ident":
                    if (
                        idx + 1 < n
                        and tokens[idx + 1].kind == "punct"
                        and tokens[idx + 1].value == ":"
                    ):
                        idx = _parse_pattern(idx + 2)
                    else:
                        names.append((tokens[idx].value, tokens[idx].line))
                        idx += 1
                else:
                    idx += 1
                # Skip default initializer `= expr` inside destructuring
                if idx < n and tokens[idx].kind == "punct" and tokens[idx].value == "=":
                    idx = _skip_expr_until(idx + 1, {",", "}"})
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
                    idx = _parse_pattern(idx + 1)
                else:
                    idx = _parse_pattern(idx)
                if idx < n and tokens[idx].kind == "punct" and tokens[idx].value == "=":
                    idx = _skip_expr_until(idx + 1, {",", "]"})
                if idx < n and tokens[idx].kind == "punct" and tokens[idx].value == ",":
                    idx += 1
            return min(n, idx + 1)
        return idx + 1

    def _skip_expr_until(idx: int, stop_punct: set[str]) -> int:
        p_depth = 0
        b_depth = 0
        c_depth = 0
        while idx < n:
            t = tokens[idx]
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

    while i < n:
        i = _parse_pattern(i)
        if i < n and tokens[i].kind == "punct" and tokens[i].value == "=":
            i = _skip_expr_until(i + 1, {",", ";", ")", "in", "of"})
        if i < n and tokens[i].kind == "punct" and tokens[i].value == ",":
            i += 1
            continue
        break
    return names, i


def _extract_param_names(tokens: Sequence[_JsToken], open_paren_idx: int) -> tuple[set[str], int]:
    """Extract parameter binding identifiers from ``( ... )`` starting at ``open_paren_idx``."""
    params: set[str] = set()
    n = len(tokens)
    if open_paren_idx >= n or tokens[open_paren_idx].value != "(":
        return params, open_paren_idx
    depth = 1
    i = open_paren_idx + 1
    param_tokens: list[_JsToken] = []
    while i < n and depth > 0:
        tok = tokens[i]
        if tok.kind == "punct" and tok.value == "(":
            depth += 1
        elif tok.kind == "punct" and tok.value == ")":
            depth -= 1
            if depth == 0:
                break
        param_tokens.append(tok)
        i += 1
    close_idx = i

    # Parse comma-separated parameter patterns at top level of param_tokens
    j = 0
    m = len(param_tokens)
    while j < m:
        if param_tokens[j].kind == "punct" and param_tokens[j].value == "...":
            j += 1
        extracted, j = _extract_binding_names(param_tokens, j)
        for name, _ in extracted:
            params.add(name)
        if j < m and param_tokens[j].kind == "punct" and param_tokens[j].value == ",":
            j += 1
        else:
            j += 1
    return params, close_idx


def _collect_top_level_tdz_decls(tokens: Sequence[_JsToken]) -> dict[str, int]:
    """Return ``{ident: line}`` for every top-level ``const``/``let`` declared at brace depth 0."""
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
                # Advance through the rest of the statement cleanly, keeping brace/paren depth accurate
                i += 1
                continue
        i += 1
    return decls


def find_tdz_forward_refs(
    js_dir: Path = JS_MODULES_DIR,
    modules: Sequence[str] = WEB_JS_MODULES,
) -> list[tuple[str, int, str, str]]:
    """Return ``(filename, line_no, symbol, declared_in_module)`` for refs to later-module ``const``/``let``."""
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

        # Track nested local scopes so local vars/params shadowing a future global name aren't flagged.
        local_scopes: list[set[str]] = [set()]
        pending_scope_names: set[str] = set()
        # Track expression-bodied single-param arrow `x => expr` scope until statement/comma terminator
        expr_arrow_scopes: list[tuple[set[str], int, int]] = []  # (names, brace_depth, paren_depth)
        brace_depth = 0
        paren_depth = 0
        n = len(toks)
        i = 0

        while i < n:
            tok = toks[i]

            # Pop expression-arrow scopes when returning to their outer terminator
            if expr_arrow_scopes and tok.kind == "punct" and tok.value in (";", ",", ")", "]", "}"):
                while expr_arrow_scopes:
                    _, ab, ap = expr_arrow_scopes[-1]
                    if brace_depth <= ab and paren_depth <= ap:
                        expr_arrow_scopes.pop()
                    else:
                        break

            if tok.kind == "punct":
                if tok.value in ("{", "${"):
                    brace_depth += 1
                    new_scope = set(pending_scope_names)
                    pending_scope_names.clear()
                    local_scopes.append(new_scope)
                elif tok.value == "}":
                    brace_depth = max(0, brace_depth - 1)
                    if len(local_scopes) > 1:
                        local_scopes.pop()
                elif tok.value == "(":
                    # Check if this `(` begins an arrow parameter list `(...) =>`
                    params, close_i = _extract_param_names(toks, i)
                    if (
                        close_i + 1 < n
                        and toks[close_i + 1].kind == "punct"
                        and toks[close_i + 1].value == "=>"
                    ):
                        if (
                            close_i + 2 < n
                            and toks[close_i + 2].kind == "punct"
                            and toks[close_i + 2].value == "{"
                        ):
                            pending_scope_names.update(params)
                        else:
                            expr_arrow_scopes.append((params, brace_depth, paren_depth))
                    paren_depth += 1
                elif tok.value == ")":
                    paren_depth = max(0, paren_depth - 1)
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

            # Capture local declarations (`const`/`let`/`var`) & `function`/`catch` parameter scopes
            if not prev_is_dot and tok.value in ("const", "let", "var") and brace_depth > 0:
                names, _ = _extract_binding_names(toks, i + 1)
                for nm, _ in names:
                    local_scopes[-1].add(nm)
                i += 1
                continue

            if not prev_is_dot and tok.value == "function":
                p_idx = i + 1
                if p_idx < n and toks[p_idx].kind == "punct" and toks[p_idx].value == "*":
                    p_idx += 1
                if p_idx < n and toks[p_idx].kind == "ident":
                    if brace_depth > 0:
                        local_scopes[-1].add(toks[p_idx].value)
                    p_idx += 1
                if p_idx < n and toks[p_idx].kind == "punct" and toks[p_idx].value == "(":
                    params, _ = _extract_param_names(toks, p_idx)
                    pending_scope_names.update(params)
                i += 1
                continue

            if not prev_is_dot and tok.value == "catch":
                if i + 1 < n and toks[i + 1].kind == "punct" and toks[i + 1].value == "(":
                    params, _ = _extract_param_names(toks, i + 1)
                    pending_scope_names.update(params)
                i += 1
                continue

            # Single-param arrow function `x => ...`
            if (
                not prev_is_dot
                and next_tok is not None
                and next_tok.kind == "punct"
                and next_tok.value == "=>"
            ):
                if i + 2 < n and toks[i + 2].kind == "punct" and toks[i + 2].value == "{":
                    pending_scope_names.add(tok.value)
                else:
                    expr_arrow_scopes.append(({tok.value}, brace_depth, paren_depth))
                i += 1
                continue

            # Skip object property keys (`{ sym: val }`), member accesses (`obj.sym`), and keywords
            if prev_is_dot or tok.value in _JS_KEYWORDS:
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

            # Skip property/parameter declaration positions directly inside `const/let/var` or `function name`
            if (
                prev_tok is not None
                and prev_tok.kind == "ident"
                and prev_tok.value in ("const", "let", "var", "function", "class")
            ):
                i += 1
                continue

            is_shadowed = (
                tok.value in pending_scope_names
                or any(tok.value in sc for sc in local_scopes)
                or any(tok.value in sc for sc, _, _ in expr_arrow_scopes)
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Assemble src/hcmut_planner/web/js/*.js into src/hcmut_planner/web/app.js"
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify web/app.js matches web/js/*.js, DOM IDs exist, and zero TDZ forward-refs exist.",
    )
    args = parser.parse_args(argv)

    assembled = assemble_web_bundle()
    if args.check:
        if list(WEB_JS_MODULES) != sorted(WEB_JS_MODULES):
            print(
                "ERROR: WEB_JS_MODULES manifest is not in ascending filename order.",
                file=sys.stderr,
            )
            return 1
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
        print(
            f"OK: {BUNDLE_PATH.name} matches all {len(WEB_JS_MODULES)} modules in web/js/ "
            "(0 missing DOM IDs, 0 TDZ forward-refs)."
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

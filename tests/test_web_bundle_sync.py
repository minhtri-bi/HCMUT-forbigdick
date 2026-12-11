"""Tests for modular frontend bundle sync, 6-layer backend DAG, and P0/P1 HTTP/UI contracts."""

from __future__ import annotations

import ast
import importlib.util
import json
import re
import threading
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from hcmut_planner import webapp
from hcmut_planner.domain.models import (
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
    WorkspaceSlot,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
WEB_DIR = REPO_ROOT / "src" / "hcmut_planner" / "web"
BUNDLER_PATH = REPO_ROOT / "scripts" / "build_web_bundle.py"


def _load_bundler_module() -> Any:
    spec = importlib.util.spec_from_file_location("build_web_bundle", BUNDLER_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_web_bundle_matches_modular_js_sources():
    """src/hcmut_planner/web/app.js & styles.css must match web/js/*.js & web/css/*.css byte-for-byte."""
    bundler = _load_bundler_module()
    js_dir = WEB_DIR / "js"
    disk_files = sorted(p.name for p in js_dir.glob("*.js"))
    assert disk_files == sorted(bundler.WEB_JS_MODULES), (
        f"Manifest mismatch: disk={disk_files} vs manifest={list(bundler.WEB_JS_MODULES)}"
    )
    assert list(bundler.WEB_JS_MODULES) == sorted(bundler.WEB_JS_MODULES), (
        f"WEB_JS_MODULES manifest out of numeric order: {list(bundler.WEB_JS_MODULES)}"
    )
    css_dir = WEB_DIR / "css"
    disk_css = sorted(p.name for p in css_dir.glob("*.css"))
    assert disk_css == sorted(bundler.WEB_CSS_PARTIALS), (
        f"CSS manifest mismatch: disk={disk_css} vs manifest={list(bundler.WEB_CSS_PARTIALS)}"
    )
    assert list(bundler.WEB_CSS_PARTIALS) == sorted(bundler.WEB_CSS_PARTIALS), (
        f"WEB_CSS_PARTIALS manifest out of numeric order: {list(bundler.WEB_CSS_PARTIALS)}"
    )
    assert bundler.find_missing_dom_ids(WEB_DIR, js_dir) == []
    assert bundler.find_tdz_forward_refs(js_dir, bundler.WEB_JS_MODULES) == []
    assembled = bundler.assemble_web_bundle(js_dir)
    actual = (WEB_DIR / "app.js").read_text(encoding="utf-8").replace("\r\n", "\n")
    assert actual == assembled, (
        "web/app.js is out of sync with web/js/*.js — run `uv run python scripts/build_web_bundle.py`"
    )
    assembled_css = bundler.assemble_css_bundle(css_dir)
    actual_css = (WEB_DIR / "styles.css").read_text(encoding="utf-8").replace("\r\n", "\n")
    assert actual_css == assembled_css, (
        "web/styles.css is out of sync with web/css/*.css — run `uv run python scripts/build_web_bundle.py`"
    )
    assert bundler.check_css_hygiene(actual_css) == []
    assert bundler.check_theme_token_sync(WEB_DIR, css_dir, js_dir) == []
    tm_dir = WEB_DIR / "tm"
    disk_tm = sorted(p.name for p in tm_dir.iterdir() if p.is_file())
    assert disk_tm == sorted(bundler.WEB_TM_SOURCES), (
        f"TM manifest mismatch: disk={disk_tm} vs manifest={list(bundler.WEB_TM_SOURCES)}"
    )
    assert list(bundler.WEB_TM_JS_MODULES) == sorted(bundler.WEB_TM_JS_MODULES), (
        f"WEB_TM_JS_MODULES manifest out of numeric order: {list(bundler.WEB_TM_JS_MODULES)}"
    )
    assembled_tm = bundler.assemble_tm_bundle(tm_dir)
    actual_tm = (
        (WEB_DIR / "bkplan-dkmh-highlighter.user.js")
        .read_text(encoding="utf-8")
        .replace("\r\n", "\n")
    )
    assert actual_tm == assembled_tm, (
        "web/bkplan-dkmh-highlighter.user.js is out of sync with web/tm/* — "
        "run `uv run python scripts/build_web_bundle.py`"
    )
    assert bundler.check_tm_bundle_invariants(actual_tm, actual) == []
    assert bundler.find_tdz_forward_refs(tm_dir, bundler.WEB_TM_JS_MODULES) == []
    assert bundler.main(["--check"]) == 0


def test_backend_six_layer_acyclic_dag():
    """Verify strict 6-layer acyclic DAG, zero facade_override, and clean root entrypoints."""
    src_root = REPO_ROOT / "src" / "hcmut_planner"

    # 1. Root package modules strictly limited to __init__.py + thin cli.py & webapp.py entrypoints
    root_py = {p.name for p in src_root.glob("*.py")}
    assert root_py == {"__init__.py", "cli.py", "webapp.py"}, (
        f"Unexpected root shim/legacy modules in src/hcmut_planner/: {sorted(root_py)}"
    )
    webapp_src = (src_root / "webapp.py").read_text(encoding="utf-8")
    assert len(webapp_src.splitlines()) <= 30, "webapp.py must stay a thin runnable entrypoint"
    assert 'if __name__ == "__main__":' in webapp_src

    # 2. Zero facade_override usage anywhere in src/hcmut_planner/
    facade_hits: list[str] = []
    all_py = sorted(src_root.rglob("*.py"))
    known_mods: set[str] = set()
    for p in all_py:
        rel = p.relative_to(src_root).with_suffix("")
        parts = rel.parts[:-1] if rel.name == "__init__" else rel.parts
        known_mods.add(".".join(("hcmut_planner", *parts)))
        src_text = p.read_text(encoding="utf-8")
        if "facade_override" in src_text:
            facade_hits.append(str(p.relative_to(REPO_ROOT)))
    assert facade_hits == [], f"Retired facade_override references found in: {facade_hits}"

    # 3. Full AST dependency graph (ImportFrom + Import + relative alias targets)
    graph: dict[str, list[str]] = {}
    for p in all_py:
        rel = p.relative_to(src_root).with_suffix("")
        parts = rel.parts[:-1] if rel.name == "__init__" else rel.parts
        mod = ".".join(("hcmut_planner", *parts))
        deps: set[str] = set()
        tree = ast.parse(p.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.level > 0:
                base = mod.split(".")
                if p.name != "__init__.py":
                    base = base[:-1]
                if node.level > 1:
                    base = base[: -(node.level - 1)]
                target = ".".join([*base, *(node.module.split(".") if node.module else [])])
                sub_hits = [
                    f"{target}.{alias.name}"
                    for alias in node.names
                    if f"{target}.{alias.name}" in known_mods
                ]
                if node.module or len(sub_hits) < len(node.names):
                    deps.add(target)
                deps.update(sub_hits)
            elif (
                isinstance(node, ast.ImportFrom)
                and node.module
                and node.module.startswith("hcmut_planner")
            ):
                deps.add(node.module)
                for alias in node.names:
                    sub_target = f"{node.module}.{alias.name}"
                    if sub_target in known_mods:
                        deps.add(sub_target)
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "hcmut_planner" or alias.name.startswith("hcmut_planner."):
                        deps.add(alias.name)
        graph[mod] = sorted(deps)

    visited: set[str] = set()
    stack: set[str] = set()
    cycles: list[list[str]] = []

    def dfs(u: str, path: list[str]) -> None:
        visited.add(u)
        stack.add(u)
        for v in graph.get(u, []):
            if v in stack:
                cycles.append([*path[path.index(v) :], v])
            elif v not in visited and v in graph:
                dfs(v, [*path, v])
        stack.remove(u)

    for m in graph:
        if m not in visited:
            dfs(m, [m])

    assert cycles == [], f"Circular imports detected: {cycles}"

    layer_rank = {"domain": 0, "rules": 1, "catalog": 2, "planner": 3, "mybk": 4, "app": 5}
    violations: list[str] = []
    entrypoint_leaks: list[str] = []
    for mod, deps in graph.items():
        parts = mod.split(".")
        if len(parts) >= 2 and parts[1] in layer_rank:
            src_rank = layer_rank[parts[1]]
            for d in deps:
                dparts = d.split(".")
                if len(dparts) >= 2 and dparts[1] in layer_rank:
                    dst_rank = layer_rank[dparts[1]]
                    if dst_rank > src_rank:
                        violations.append(f"{mod} (L{src_rank}) -> {d} (L{dst_rank})")
                elif len(dparts) >= 2 and dparts[1] in {"cli", "webapp"}:
                    entrypoint_leaks.append(f"{mod} (L{src_rank}) -> {d}")
    assert violations == [], f"Upward layer DAG violations: {violations}"
    assert entrypoint_leaks == [], f"L0-L5 must never import root entrypoints: {entrypoint_leaks}"


def test_http_aux_catalog_multi_prefix_and_ui_contract(tmp_path: Path):
    """End-to-end HTTP check for mode=aux catalog, multi-prefix solve, and HTML/CSS/JS markers."""
    index_html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
    css_text = (WEB_DIR / "styles.css").read_text(encoding="utf-8")
    js_text = (WEB_DIR / "app.js").read_text(encoding="utf-8")

    # Cache-buster parity across styles.css, sfx.js, app.js
    ver_css = re.search(r"/static/styles\.css\?v=([A-Za-z0-9._-]+)", index_html)
    ver_sfx = re.search(r"/static/sfx\.js\?v=([A-Za-z0-9._-]+)", index_html)
    ver_app = re.search(r"/static/app\.js\?v=([A-Za-z0-9._-]+)", index_html)
    assert ver_css and ver_sfx and ver_app
    assert ver_css.group(1) == ver_sfx.group(1) == ver_app.group(1)

    # New Phase 5 UI markers present in HTML/CSS/JS
    assert 'id="prefixMultiChips"' in index_html
    assert 'data-tctd-mode="aux"' in index_html
    assert ".cp-sec-restriction" in css_text
    assert ".prefix-multi-chips" in css_text
    assert "parsePrefixListValue" in js_text
    assert "track_prefix_presets" in js_text
    assert "restriction_note" in js_text

    # Live local HTTP server tests
    server, state = webapp.create_server(host="127.0.0.1", port=0, root_dir=tmp_path)
    base = f"http://127.0.0.1:{server.server_address[1]}"
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:
        csrf = state.csrf_token

        def _get_json(path: str) -> dict[str, Any]:
            with urlopen(f"{base}{path}", timeout=5) as resp:
                return json.loads(resp.read().decode("utf-8"))

        def _post_json(path: str, payload: dict[str, Any]) -> dict[str, Any]:
            req = Request(
                f"{base}{path}",
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
                method="POST",
            )
            with urlopen(req, timeout=5) as resp:
                return json.loads(resp.read().decode("utf-8"))

        # 1. GET /api/catalog/tctd-search?mode=aux&bucket=sk_skills
        aux_sk = _get_json("/api/catalog/tctd-search?mode=aux&bucket=sk_skills")
        assert aux_sk["mode"] == "aux"
        assert any(it["code"] == "SK1001" for it in aux_sk["items"])
        assert any(b["id"] == "sk_skills" for b in aux_sk["buckets"])
        assert any(f["code"] == "sk_skills" for f in aux_sk["faculties"])

        # 2. Custom unpublished aux code surfaces custom_code_candidate
        aux_custom = _get_json("/api/catalog/tctd-search?mode=aux&q=SK9999")
        assert aux_custom["mode"] == "aux"
        assert aux_custom["custom_code_candidate"] is not None
        assert aux_custom["custom_code_candidate"]["code"] == "SK9999"

        # 3. Load synthetic CNTN workspace with TN + L sections + restriction_note
        ws = WorkspaceData(
            term="HK262",
            program_name="Khoa học Máy tính - Kỹ sư Tài năng (CNTN)",
            student_class="MT24KHTN01",
            detected_prefix="TN",
            target_semester=4,
            earned_credits=45,
            courses=(
                WorkspaceCourse(code="CO2017", name="Hệ điều hành", credits=3, mandatory_term=4),
                WorkspaceCourse(
                    code="SP1031", name="Triết học Mác - Lênin", credits=3, mandatory_term=1
                ),
            ),
            sections=(
                WorkspaceSection(
                    code="CO2017",
                    group="TN01",
                    restriction_note="Chỉ dành cho SV KSTN Khoa KH&KTMT",
                    slots=(WorkspaceSlot(day=2, start=2, end=4, room="H6-301", campus="CS2"),),
                ),
                WorkspaceSection(
                    code="SP1031",
                    group="L01",
                    slots=(WorkspaceSlot(day=3, start=2, end=4, room="H1-101", campus="CS2"),),
                ),
            ),
        )
        loaded = _post_json(
            "/api/workspace/load",
            {"source": "json", "workspace": ws.model_dump(mode="json")},
        )
        assert loaded["ok"] is True
        st_payload = _get_json("/api/state")
        assert st_payload["workspace_meta"]["track_prefix_presets"]
        assert st_payload["workspace_meta"]["default_prefixes"] == ["TN", "L"]

        # Multi-prefix solve (TN + L) succeeds and returns restriction_note
        solved = _post_json(
            "/api/solve",
            {"min_credits": 3, "max_credits": 9, "allowed_prefixes": ["TN", "L"]},
        )
        assert solved["ok"] is True
        assert solved["result"]["clusters"]
        co_secs = solved["result"]["course_sections"]["CO2017"]
        assert co_secs[0]["restriction_note"] == "Chỉ dành cho SV KSTN Khoa KH&KTMT"

        # Invalid course-code prefix like "CI" is still rejected with HTTP 400
        with pytest.raises(HTTPError) as exc_bad:
            _post_json("/api/solve", {"allowed_prefixes": ["CI"]})
        assert exc_bad.value.code == 400

        # Dynamic workspace prefix (e.g. XYZ01 from live MyBK) loads & solves cleanly without HTTP 400
        ws_dyn = WorkspaceData(
            term="HK262",
            detected_prefix="XYZ",
            courses=(WorkspaceCourse(code="CO1007", name="Cấu trúc rời rạc", credits=4),),
            sections=(
                WorkspaceSection(
                    code="CO1007",
                    group="XYZ01",
                    slots=(WorkspaceSlot(day=2, start=2, end=5, room="H6-201", campus="CS2"),),
                ),
            ),
        )
        dyn_loaded = _post_json(
            "/api/workspace/load",
            {"source": "json", "workspace": ws_dyn.model_dump(mode="json")},
        )
        assert dyn_loaded["ok"] is True
        dyn_solved = _post_json(
            "/api/solve",
            {"min_credits": 4, "max_credits": 8, "allowed_prefixes": ["XYZ"]},
        )
        assert dyn_solved["ok"] is True
        assert dyn_solved["result"]["clusters"]
    finally:
        server.shutdown()
        server.server_close()


def test_aux_courses_seed_packaged_and_not_gitignored():
    """Packaged rules/data/aux_courses_seed.json must exist, load cleanly, and never be gitignored."""
    import subprocess

    from hcmut_planner.rules.config import load_aux_courses_seed

    seed_path = REPO_ROOT / "src" / "hcmut_planner" / "rules" / "data" / "aux_courses_seed.json"
    assert seed_path.is_file()
    seed = load_aux_courses_seed()
    for required_code in ("LA0017", "LA0019", "LA1021", "LA1049", "LA4017", "SA0001", "SP1041"):
        assert required_code in seed
    gi = subprocess.run(
        ["git", "check-ignore", str(seed_path.relative_to(REPO_ROOT))],
        check=False,
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )
    assert gi.returncode == 1, f"aux_courses_seed.json is gitignored: {gi.stdout}"

"""BK Plan source boundaries, deterministic bundles, and HTTP/UI contracts."""

from __future__ import annotations

import ast
import importlib.util
import json
import os
import re
import subprocess
import threading
from collections.abc import Iterator
from graphlib import CycleError, TopologicalSorter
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
SRC = REPO_ROOT / "src" / "hcmut_planner"
WEB_DIR = SRC / "web"
BUNDLER_PATH = REPO_ROOT / "scripts" / "build_web_bundle.py"
LAYERS = ("domain", "rules", "catalog", "planner", "mybk", "app")
TRANSPORTS = {
    "urllib.request",
    "http.client",
    "socket",
    "requests",
    "httpx",
    "aiohttp",
    "playwright",
    "webbrowser",
}


def _load_bundler_module() -> Any:
    spec = importlib.util.spec_from_file_location("build_web_bundle", BUNDLER_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _load_harness_module() -> Any:
    spec = importlib.util.spec_from_file_location(
        "check_harness", REPO_ROOT / "scripts" / "check_harness.py"
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_web_bundle_matches_modular_js_sources():
    """The bundler owns ordering, source inventory, output bytes, DOM, TDZ and safety checks."""
    bundler = _load_bundler_module()
    assert bundler.main(["--check"]) == 0
    declared = {
        *(WEB_DIR / "js" / name for name in bundler.WEB_JS_MODULES),
        *(WEB_DIR / "css" / name for name in bundler.WEB_CSS_PARTIALS),
        *(WEB_DIR / "tm" / name for name in bundler.WEB_TM_SOURCES),
        bundler.BUNDLE_PATH,
        bundler.STYLES_BUNDLE_PATH,
        bundler.TM_BUNDLE_PATH,
        WEB_DIR / "sfx.js",
    }
    stray = [
        p.relative_to(REPO_ROOT).as_posix()
        for p in SRC.parent.rglob("*")
        if p.suffix in {".js", ".css", ".mjs", ".ts"} and p not in declared
    ]
    assert not stray, f"Use web/js, web/css or web/tm and register in build_web_bundle.py: {stray}"


# Public requests must not trigger workspace recovery; Calendar owns Google's retry protocol.
FETCH_OWNERS = {
    "02_state_and_recovery.js": ("probeServerHealth",),
    "03_api_and_filters.js": ("apiGet", "apiPost", "pollCampusNews"),
    "10_bkalendar.js": ("fetchGcalWithRetry",),
    "17_help_updates_and_boot.js": ("loadRecentUpdates",),
}


def _check_fetch_owner(bundler: Any, name: str, source: str) -> None:
    if "fetch" not in source:
        return
    spans = [
        span
        for owner in FETCH_OWNERS.get(name, ())
        if (span := bundler._find_js_function_body_span(source, owner))
    ]
    tokens = bundler._tokenize_js(source)
    for i, token in enumerate(tokens):
        if token.kind != "ident" or token.value != "fetch":
            continue
        if i + 1 < len(tokens) and tokens[i + 1].value == "(":
            assert any(start < token.offset < end for start, end in spans), (
                f"{name}:{token.line}: use apiGet/apiPost for session recovery and CSRF handling"
            )


def test_web_fetch_uses_existing_adapters():
    bundler = _load_bundler_module()
    for name in bundler.WEB_JS_MODULES:
        source = (WEB_DIR / "js" / name).read_text(encoding="utf-8")
        _check_fetch_owner(bundler, name, source)


def test_fetch_guard_distinguishes_code_from_strings_and_sibling_functions():
    bundler = _load_bundler_module()
    name = "03_api_and_filters.js"
    adapter = (
        'function apiGet(url) { return fetch(url); } // fetch("comment")\n'
        'function pollCampusNews() { function poll() { return fetch("/feed",'
        ' { credentials: "omit" }); } }\n'
    )
    _check_fetch_owner(bundler, name, adapter + 'const help = "fetch()";')
    with pytest.raises(AssertionError, match="apiGet/apiPost"):
        _check_fetch_owner(bundler, name, adapter + "function draw() { window.fetch('/api'); }")


def _imports(tree: ast.Module, package: str, known: set[str]) -> Iterator[tuple[int, str]]:
    """Resolve aliases, including `from .. import app` and `from urllib import request`."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield node.lineno, alias.name
        elif isinstance(node, ast.ImportFrom):
            target = importlib.util.resolve_name("." * node.level + (node.module or ""), package)
            children = {f"{target}.{alias.name}" for alias in node.names}
            if node.module or not children.issubset(known):
                yield node.lineno, target
            for child in sorted(children):
                if child in known or child in TRANSPORTS:
                    yield node.lineno, child


def _check_backend(root: Path) -> None:
    files: dict[str, Path] = {}
    for path in sorted(root.parent.rglob("*.py")):
        assert path.is_relative_to(root), f"{path}: put Python code in hcmut_planner/{LAYERS}"
        rel = path.relative_to(root)
        if len(rel.parts) > 1:
            assert rel.parts[0] in LAYERS, f"{rel}: choose an owning layer from {LAYERS}"
        name = path.parent if path.name == "__init__.py" else path.with_suffix("")
        module = ".".join(name.relative_to(root.parent).parts)
        assert module not in files, f"{rel} shadows {files.get(module)}"
        files[module] = path

    known = set(files)
    graph: dict[str, set[str]] = {}
    for module, path in files.items():
        text = path.read_text(encoding="utf-8")
        rel = path.relative_to(root)
        assert "facade_override" not in text, f"{rel}: import the owning module directly"
        owner = rel.parts[0]
        package = ".".join(path.parent.relative_to(root.parent).parts)
        deps: set[str] = set()
        graph[module] = deps
        for line, target in _imports(ast.parse(text, filename=str(rel)), package, known):
            where = f"{rel}:{line} imports {target}"
            if target.startswith(root.name + "."):
                layer = target.split(".")[1]
                if owner in LAYERS:
                    assert layer in LAYERS and LAYERS.index(layer) <= LAYERS.index(owner), (
                        f"{where}: {owner} cannot depend on {layer}; pass data from the caller"
                    )
                elif owner == "__init__.py":
                    pytest.fail(f"{where}: keep the package root independent of feature code")
                deps.add(target)
            elif owner in LAYERS[:4] and module != "hcmut_planner.catalog.sync":
                assert not any(target == t or target.startswith(t + ".") for t in TRANSPORTS), (
                    f"{where}: keep transport in mybk/, app/ or catalog/sync.py; pass the result in"
                )
    try:
        TopologicalSorter(graph).prepare()
    except CycleError as exc:
        raise AssertionError("Circular imports: " + " -> ".join(exc.args[1])) from exc


def test_backend_six_layer_acyclic_dag():
    """Verify strict 6-layer acyclic DAG, zero facade_override, and clean root entrypoints."""
    _check_backend(SRC)

    root_py = {p.name for p in SRC.glob("*.py")}
    assert root_py == {"__init__.py", "cli.py", "webapp.py"}, (
        f"Unexpected root shim/legacy modules in src/hcmut_planner/: {sorted(root_py)}"
    )
    webapp_src = (SRC / "webapp.py").read_text(encoding="utf-8")
    assert len(webapp_src.splitlines()) <= 30, "webapp.py must stay a thin runnable entrypoint"
    assert 'if __name__ == "__main__":' in webapp_src


@pytest.mark.parametrize(
    ("source", "violation"),
    [
        ("from .. import app as ui", "cannot depend on app"),
        ("from hcmut_planner import webapp", "cannot depend on webapp"),
        ("import hcmut_planner.planner.solver as solve", "cannot depend on planner"),
        ("def load():\n    from urllib import request as req", "keep transport"),
        ("from . import grade as grades", "Circular imports"),
    ],
)
def test_backend_rejects_indirect_shortcuts(tmp_path: Path, source: str, violation: str):
    root = tmp_path / "hcmut_planner"
    for layer in ("app", "domain", "planner"):
        (root / layer).mkdir(parents=True)
        (root / layer / "__init__.py").touch()
    (root / "webapp.py").touch()
    (root / "domain" / "grade.py").write_text("from .schedule import score", encoding="utf-8")
    schedule = root / "domain" / "schedule.py"
    schedule.write_text(source, encoding="utf-8")
    with pytest.raises(AssertionError, match=violation):
        _check_backend(root)


def test_feature_source_growth():
    report = _load_harness_module().build_report(os.environ.get("BKPLAN_BASE", "HEAD"))
    assert not report["errors"], "\n".join(report["errors"])


def test_harness_selects_consumer_proof_and_excludes_generated_bundles():
    harness = _load_harness_module()
    changes = [(1, 1, "src/hcmut_planner/rules/tuition.py")]
    changes.extend((1000, 0, name) for name in harness.GENERATED)
    report = harness._validate_rows("HEAD", changes)
    assert not report["errors"]
    assert report["budget"]["added_lines"] == report["budget"]["changed_paths"] == 1
    assert {"tests/test_hk3_tuition.py", "tests/test_hk3_ranking.py"} <= set(
        report["feature_contract"]["proof"]
    )
    over = [(1, 0, f"tests/test_feature_{i}.py") for i in range(harness.MAX_CHANGED_PATHS + 1)]
    errors = harness._validate_rows("HEAD", over)["errors"]
    assert any("source paths changed" in error for error in errors)


def test_harness_allows_bounded_source_moves():
    harness = _load_harness_module()
    changes = [(0, 100, "tests/test_app_and_hcmut.py")]
    changes.extend((10, 0, f"tests/test_extracted_{i}.py") for i in range(4))
    report = harness._validate_rows("HEAD", changes)
    assert report["budget"]["net_lines"] == -60
    assert report["budget"]["refactor_move"] is True
    assert not any(
        "new source files" in error or "source paths changed" in error for error in report["errors"]
    )


def test_harness_allows_aggregate_refactor_net_budget():
    harness = _load_harness_module()
    changes = [(1800, 0, "tests/test_extracted.py"), (0, 1000, "tests/test_app_and_hcmut.py")]
    report = harness._validate_rows("HEAD", changes)
    assert report["budget"]["net_lines"] == 800
    assert report["budget"]["refactor_move"] is True
    assert not report["errors"]


def test_harness_uses_branch_point_for_committed_and_local_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    harness = _load_harness_module()
    monkeypatch.setattr(harness, "REPO_ROOT", tmp_path)
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        monkeypatch.delenv(key, raising=False)

    def git(*args: str) -> str:
        command = ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid"]
        return subprocess.check_output([*command, *args], cwd=tmp_path).decode().strip()

    git("init", "-q", "-b", "main")
    manifest = tmp_path / "pyproject.toml"
    original = '[project]\ndependencies = [\n  "first",\n]\n'
    manifest.write_text(original, encoding="utf-8")
    removed = tmp_path / "src/hcmut_planner/web/js/01_page.js"
    removed.parent.mkdir(parents=True)
    removed.write_text("render();\n", encoding="utf-8")
    git("update-index", "--add", "pyproject.toml", "src/hcmut_planner/web/js/01_page.js")
    root = git("commit-tree", git("write-tree"), "-m", "base")
    name = "src/hcmut_planner/web/js/02_utils.js"
    (tmp_path / name).write_text("render();\n", encoding="utf-8")
    git("update-index", "--add", name)
    tree = git("write-tree")
    for ref in ("HEAD", "refs/heads/upstream"):
        git("update-ref", ref, git("commit-tree", tree, "-p", root, "-m", ref))
    removed.unlink()
    (tmp_path / "yarn.lock").touch()
    manifest.write_text(original.replace("first", "second"), encoding="utf-8")
    report = harness.build_report("upstream")
    assert report["base"] == root
    assert report["budget"]["new_source_files"] == 1
    assert any(name in e and "name the capability" in e for e in report["errors"])
    assert any("missing owner or consumer test" in e for e in report["errors"])
    for path in ("pyproject.toml", "yarn.lock"):
        assert any(path in e and "explicit review" in e for e in report["errors"])
    manifest.write_text(original + "[tool.ruff]\nline-length = 100\n", encoding="utf-8")
    large = removed.with_name("03_calendar.js")
    large.write_text("render();\n" * (harness.MAX_SOURCE_LINES + 1), encoding="utf-8")
    errors = harness.build_report("upstream")["errors"]
    assert not any("pyproject.toml" in e for e in errors)
    assert any(large.name in e and "extract before growing" in e for e in errors)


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

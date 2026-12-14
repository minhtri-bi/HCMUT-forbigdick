"""Regression tests for MyBK overload/lag scan resilience and D1 credit-cap recovery UX."""

from __future__ import annotations

import io
import re
import time
from http.client import HTTPMessage
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit
from urllib.request import HTTPCookieProcessor, HTTPSHandler, Request, build_opener
from urllib.response import addinfourl

import pytest

from hcmut_planner.app import session_runner as app_session_runner
from hcmut_planner.app.server import make_handler
from hcmut_planner.app.state import AppState
from hcmut_planner.domain.models import (
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
    WorkspaceSlot,
)
from hcmut_planner.mybk import enrichment as mybk_enrichment
from hcmut_planner.mybk import http_client as mybk_http_client
from hcmut_planner.mybk import scanner as mybk_scanner_mod
from hcmut_planner.mybk.http_client import (
    _DKMH_OVERLOAD_HTTP_TIMEOUT_SECONDS,
    _DKMH_OVERLOAD_SECTION_TIMEOUT_SECONDS,
    _DKMH_SECTION_TIMEOUT_SECONDS,
    ScanProgress,
    _AimdConcurrencyController,
    _is_dkmh_transient_http200,
    _make_dkmh_http_caller,
    _ReadOnlyHttpClient,
    _ReadOnlyRedirectHandler,
    _resolve_dkmh_scan_profile,
    clear_shared_dkmh_cache,
)
from hcmut_planner.mybk.monitor import MybkHealthMonitor
from hcmut_planner.mybk.scanner import _scan_mybk_via_http

_FORM_HTML = (
    "<html><body><table>"
    "<tr onclick='getDanhSachDotDK(this, 710)'><td>Học kỳ 2 (HK262)</td></tr>"
    "</table></body></html>"
)
_DOT_HTML = (
    "<table>"
    "<tr onclick=\"getLichDangKyByDotDKId(this, 901, 555, false, '')\">"
    "<td>HK262_D2 · 08/12/2026 10:00 - 15/12/2026 15:00</td>"
    "</tr></table>"
)
_SEC_HTML = (
    "<table class='gridTable'>"
    "<tr><td>L01</td><td>10 / 40</td><td></td><td></td><td></td><td></td><td></td><td>Chọn</td></tr>"
    "<tr><td colspan='8'><table>"
    "<tr><td>Thứ 2</td><td>2 - 4</td><td>H6-201</td><td>CS2</td><td>GV</td><td>123--6789</td></tr>"
    "</table></td></tr>"
    "</table>"
)


def _ok_resp(url: str, body: str, ctype: str = "text/html; charset=utf-8") -> Any:
    hdrs = HTTPMessage()
    hdrs["Content-Type"] = ctype
    r = addinfourl(io.BytesIO(body.encode("utf-8")), hdrs, url, code=200)
    r.msg = "OK"
    return r


def _make_client_with_handler(
    handler: HTTPSHandler,
    *,
    prog: ScanProgress | None = None,
) -> _ReadOnlyHttpClient:
    storage_state = {
        "cookies": [{"name": "JSESSIONID", "value": "sid-lag", "domain": "mybk.hcmut.edu.vn"}],
        "origins": [],
    }
    client = _ReadOnlyHttpClient(storage_state, prog=prog, timeout=5.0)
    client._opener = build_opener(
        HTTPCookieProcessor(client.jar),
        _ReadOnlyRedirectHandler(prog=prog),
        handler,
    )
    return client


def _make_d1_workspace(credit_list: list[int]) -> WorkspaceData:
    courses: list[WorkspaceCourse] = []
    sections: list[WorkspaceSection] = []
    registered: dict[str, str] = {}
    for idx, tc in enumerate(credit_list):
        code = f"CO30{idx + 1:02d}"
        grp = "L01"
        day = 2 + (idx % 6)
        start = 2 if idx < 6 else 7
        end = start + 2
        courses.append(WorkspaceCourse(code=code, name=f"Môn {code}", credits=tc))
        sections.append(
            WorkspaceSection(
                code=code,
                group=grp,
                registered=10,
                capacity=40,
                slots=(
                    WorkspaceSlot(
                        day=day,
                        start=start,
                        end=end,
                        room="H6-201",
                        campus="CS2",
                        weeks=(1, 2, 3),
                        weeks_raw="123",
                    ),
                ),
            )
        )
        registered[code] = grp
    # Add one extra non-registered candidate course
    courses.append(WorkspaceCourse(code="CO3099", name="Môn mở thêm", credits=3))
    sections.append(
        WorkspaceSection(
            code="CO3099",
            group="L01",
            registered=5,
            capacity=40,
            slots=(
                WorkspaceSlot(
                    day=7,
                    start=10,
                    end=12,
                    room="H6-202",
                    campus="CS2",
                    weeks=(1, 2, 3),
                    weeks_raw="123",
                ),
            ),
        )
    )
    return WorkspaceData(
        term="HK262",
        dot_dk_name="HK262_D2",
        program_name="Khoa học Máy tính",
        detected_prefix="L",
        earned_credits=60,
        courses=tuple(courses),
        registered_d1=registered,
        sections=tuple(sections),
    )


def test_resolve_dkmh_scan_profile_switches_to_sequential_long_timeout_when_degraded() -> None:
    normal = _resolve_dkmh_scan_profile(None, mybk_health="UP")
    assert normal.degraded is False
    assert normal.section_timeout == _DKMH_SECTION_TIMEOUT_SECONDS
    assert normal.max_transient_retries == 2
    assert normal.reprime_wait_timeout == 60.0

    for status in ("DOWN", "SLOW", "CHALLENGE", "DKMH_OK_SSO_DOWN", "down"):
        degraded = _resolve_dkmh_scan_profile(None, mybk_health=status)
        assert degraded.degraded is True
        assert degraded.workers == 1
        assert degraded.http_timeout == _DKMH_OVERLOAD_HTTP_TIMEOUT_SECONDS
        assert degraded.section_timeout == _DKMH_OVERLOAD_SECTION_TIMEOUT_SECONDS
        assert degraded.max_transient_retries == 3
        assert degraded.backoff_cap == 5.0
        assert degraded.reprime_wait_timeout == 90.0


def test_is_dkmh_transient_http200_catches_empty_ketqua_and_vietnamese_overload_phrases() -> None:
    assert _is_dkmh_transient_http200("getKetQuaDangKy.action", "") is True
    assert _is_dkmh_transient_http200("ketQuaDangKyView.action", "   \n") is True
    assert _is_dkmh_transient_http200("getDanhSachMonHocDangKy.action", "") is True
    assert _is_dkmh_transient_http200("searchMonHocDangKy.action", "<div>Hệ thống đang bận</div>")
    assert _is_dkmh_transient_http200(
        "getThongTinNhomLopMonHoc.action", "<html>Gateway Time-out</html>"
    )
    # Legitimate empty registration markup and real panels must NOT be flagged transient
    assert (
        _is_dkmh_transient_http200(
            "getKetQuaDangKy.action", "<div class='ketqua'>Chưa đăng ký môn nào</div>"
        )
        is False
    )
    assert (
        _is_dkmh_transient_http200(
            "getKetQuaDangKy.action",
            "<div class='panel'><div class='panel-title'>CO2017</div></div>",
        )
        is False
    )


def test_dkmh_http_caller_escalates_timeout_mid_scan_and_retries_empty_ketqua() -> None:
    seen_timeouts: list[float] = []
    calls = {"ketqua": 0}

    class _Handler(HTTPSHandler):
        def https_open(self, req: Request) -> Any:
            seen_timeouts.append(float(getattr(req, "timeout", 0.0) or 0.0))
            path = urlsplit(req.full_url).path
            if path == "/dkmh/getKetQuaDangKy.action":
                calls["ketqua"] += 1
                if calls["ketqua"] == 1:
                    return _ok_resp(req.full_url, "")
                return _ok_resp(
                    req.full_url,
                    "<div class='panel'><div class='panel-title'>CO2017 - HĐH</div>"
                    "<table><tr><td>L01</td><td>3</td></tr></table></div>",
                )
            return _ok_resp(req.full_url, "<div>ok</div>")

    client = _make_client_with_handler(_Handler())
    aimd = _AimdConcurrencyController(initial_limit=2, min_limit=1, max_limit=2, base_cooldown=0.0)
    aimd.on_congestion()
    aimd.on_congestion()  # congestion_count == 2 -> escalate timeout
    try:
        _, post_retry = _make_dkmh_http_caller(
            client,
            {"hk_id": "710", "dot_id": "555"},
            aimd=aimd,
            max_transient_retries=2,
            backoff_base=0.0,
            sleep_fn=lambda _s: None,
        )
        body = post_retry("getKetQuaDangKy.action", {}, timeout=12.0)
        assert "CO2017" in body
        assert calls["ketqua"] == 2
        assert seen_timeouts == [
            _DKMH_OVERLOAD_SECTION_TIMEOUT_SECONDS,
            _DKMH_OVERLOAD_SECTION_TIMEOUT_SECONDS,
        ]
    finally:
        client.close()


def test_stage5_fallback_runs_even_with_partial_pass1_errors_and_recovers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When pass 1 has prefix_hits_count == 0 AND 1 prefix errored, sequential fallback still recovers."""
    clear_shared_dkmh_cache()
    monkeypatch.setattr(mybk_http_client, "_dkmh_http_worker_count", lambda _http: 2)
    monkeypatch.setattr(mybk_scanner_mod, "load_local_khmt_enrichment", lambda _r: {})
    monkeypatch.setattr(mybk_enrichment, "match_program_for_workspace", lambda *_a, **_kw: None)
    monkeypatch.setattr(
        mybk_scanner_mod,
        "_fetch_ctdt_and_tkb_via_http",
        lambda *_a, **_kw: (
            {
                "program_name": "Khoa học Máy tính",
                "program_code": "",
                "faculty_name": "",
                "cohort_year": 2024,
                "student_class": "MT24KH01",
                "earned_credits": 60,
                "total_credits_required": 128,
                "gpa_4": 3.4,
                "gpa_10": 8.2,
                "courses": {
                    "CO2017": WorkspaceCourse(code="CO2017", name="Hệ điều hành", credits=3),
                    "MT2013": WorkspaceCourse(code="MT2013", name="XSTK", credits=4),
                    "SP1033": WorkspaceCourse(code="SP1033", name="Kinh tế chính trị", credits=2),
                    "CO2003": WorkspaceCourse(code="CO2003", name="CTDL", credits=4),
                    "CO2011": WorkspaceCourse(code="CO2011", name="Mô hình hóa", credits=3),
                    "CO2039": WorkspaceCourse(code="CO2039", name="Lập trình nâng cao", credits=3),
                    "CO3005": WorkspaceCourse(code="CO3005", name="Nguyên lý NNLT", credits=4),
                    "CO3001": WorkspaceCourse(code="CO3001", name="CNPM", credits=3),
                    "CO3093": WorkspaceCourse(code="CO3093", name="Mạng máy tính", credits=3),
                    "CO3095": WorkspaceCourse(code="CO3095", name="An ninh mạng", credits=3),
                },
                "grades": {},
            },
            {
                "active_term": "HK261",
                "student_class": "MT24KH01",
                "active": [],
                "active_courses": {},
                "detected_prefix": "L",
                "tkb_rows": [],
            },
            "ok",
        ),
    )

    reprimed = {"flag": False}
    seen_prefixes: list[str] = []

    class _PartialContentionHandler(HTTPSHandler):
        def https_open(self, req: Request) -> Any:
            path = urlsplit(req.full_url).path
            body = req.data.decode("utf-8", errors="ignore") if isinstance(req.data, bytes) else ""
            if path == "/dkmh/dangKyMonHocForm.action":
                return _ok_resp(req.full_url, _FORM_HTML)
            if path == "/dkmh/getDanhSachDotDK.action":
                return _ok_resp(req.full_url, _DOT_HTML)
            if path in {
                "/dkmh/ketQuaDangKyView.action",
                "/dkmh/getLichDangKy.action",
                "/dkmh/getDanhSachMonHocDangKy.action",
                "/dkmh/getKetQuaDangKy.action",
            }:
                if path == "/dkmh/getDanhSachMonHocDangKy.action" and seen_prefixes:
                    reprimed["flag"] = True
                return _ok_resp(req.full_url, "<div>ok</div>")
            if path == "/dkmh/searchMonHocDangKy.action":
                msmh = parse_qs(body).get("msmh", [""])[0].upper()
                seen_prefixes.append(msmh)
                if not reprimed["flag"]:
                    # Pass 1: 1 prefix throws transient 503, others return empty table (contention)
                    if msmh.startswith("MT"):
                        raise HTTPError(req.full_url, 503, "Overload", HTTPMessage(), None)
                    return _ok_resp(req.full_url, "<table></table>")
                # Pass 2 (sequential after re-prime): recovers courses cleanly!
                if msmh.startswith("CO2"):
                    return _ok_resp(
                        req.full_url,
                        "<table><tr onclick='getThongTinNhomLopMonHoc(this, 2017)'>"
                        "<td>1</td><td>CO2017</td><td>Hệ điều hành</td><td>3</td></tr></table>",
                    )
                if msmh.startswith("MT"):
                    return _ok_resp(
                        req.full_url,
                        "<table><tr onclick='getThongTinNhomLopMonHoc(this, 2013)'>"
                        "<td>1</td><td>MT2013</td><td>XSTK</td><td>4</td></tr></table>",
                    )
                return _ok_resp(req.full_url, "<table></table>")
            if path == "/dkmh/getThongTinNhomLopMonHoc.action":
                return _ok_resp(req.full_url, _SEC_HTML)
            return _ok_resp(req.full_url, "<div>ok</div>")

    prog = ScanProgress()
    client = _make_client_with_handler(_PartialContentionHandler(), prog=prog)
    try:
        ws = _scan_mybk_via_http(
            mode="session",
            audit_mode="session",
            prog=prog,
            emit=lambda _s, _p, _m: None,
            client=client,
        )
    finally:
        client.close()

    assert reprimed["flag"] is True
    sec_codes = {s.code for s in ws.sections}
    assert {"CO2017", "MT2013"}.issubset(sec_codes)
    assert "MT2013" not in prog.partial_failed_codes


def test_open_dot_zero_sections_raises_and_preserves_existing_workspace(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When an open dot returns 0 sections across target courses, scan raises instead of wiping workspace."""
    clear_shared_dkmh_cache()
    monkeypatch.setattr(mybk_scanner_mod, "load_local_khmt_enrichment", lambda _r: {})
    monkeypatch.setattr(mybk_enrichment, "match_program_for_workspace", lambda *_a, **_kw: None)
    monkeypatch.setattr(
        mybk_scanner_mod,
        "_fetch_ctdt_and_tkb_via_http",
        lambda *_a, **_kw: (
            {
                "program_name": "Khoa học Máy tính",
                "program_code": "",
                "faculty_name": "",
                "cohort_year": 2024,
                "student_class": "MT24KH01",
                "earned_credits": 60,
                "total_credits_required": 128,
                "gpa_4": 3.4,
                "gpa_10": 8.2,
                "courses": {
                    "CO2017": WorkspaceCourse(code="CO2017", name="Hệ điều hành", credits=3),
                    "CO2003": WorkspaceCourse(code="CO2003", name="CTDL", credits=4),
                    "MT2013": WorkspaceCourse(code="MT2013", name="XSTK", credits=4),
                },
                "grades": {},
            },
            {
                "active_term": "HK261",
                "student_class": "MT24KH01",
                "active": [],
                "active_courses": {},
                "detected_prefix": "L",
                "tkb_rows": [],
            },
            "ok",
        ),
    )

    class _AllEmptyOpenDotHandler(HTTPSHandler):
        def https_open(self, req: Request) -> Any:
            path = urlsplit(req.full_url).path
            if path == "/dkmh/dangKyMonHocForm.action":
                return _ok_resp(req.full_url, _FORM_HTML)
            if path == "/dkmh/getDanhSachDotDK.action":
                return _ok_resp(req.full_url, _DOT_HTML)
            if path in {
                "/dkmh/ketQuaDangKyView.action",
                "/dkmh/getLichDangKy.action",
                "/dkmh/getDanhSachMonHocDangKy.action",
                "/dkmh/getKetQuaDangKy.action",
            }:
                return _ok_resp(req.full_url, "<div>ok</div>")
            if path == "/dkmh/searchMonHocDangKy.action":
                return _ok_resp(req.full_url, "<table></table>")
            return _ok_resp(req.full_url, "<div>ok</div>")

    prog = ScanProgress()
    client = _make_client_with_handler(_AllEmptyOpenDotHandler(), prog=prog)
    try:
        with pytest.raises(RuntimeError, match="không trả về nhóm lớp nào"):
            _scan_mybk_via_http(
                mode="session",
                audit_mode="session",
                prog=prog,
                emit=lambda _s, _p, _m: None,
                client=client,
                mybk_health="DOWN",
            )
    finally:
        client.close()

    # Also verify AppState passes monitor health into scan_mybk_readonly and keeps old workspace on error
    existing_ws = _make_d1_workspace([3, 3, 3, 3, 3])
    monitor = MybkHealthMonitor()
    with monitor.lock:
        monitor._status = "DOWN"
    state = AppState(root_dir=tmp_path)
    make_handler(state, monitor=monitor)
    state.load_workspace(existing_ws, save_cache=False)
    state.mybk_storage_state = {
        "cookies": [{"name": "JSESSIONID", "value": "sid-alive", "domain": "mybk.hcmut.edu.vn"}],
        "origins": [],
    }
    captured_health: list[str] = []

    def _failing_scan(**kwargs: Any) -> WorkspaceData:
        captured_health.append(str(kwargs.get("mybk_health") or ""))
        raise RuntimeError("MyBK DKMH không trả về nhóm lớp nào")

    monkeypatch.setattr(app_session_runner, "scan_mybk_readonly", _failing_scan)
    state.start_scan(mode="session")
    deadline = time.monotonic() + 5.0
    while state.scan_status == "running" and time.monotonic() < deadline:
        time.sleep(0.02)

    assert captured_health == ["DOWN"]
    assert state.scan_status == "error"
    assert state.workspace is not None
    assert len(state.workspace.sections) == len(existing_ws.sections)


def test_load_workspace_and_quick_refresh_auto_raise_max_credits_for_d1_over_18(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When student registered >18 TC on MyBK (e.g. 8 courses = 22 TC), auto-raise max_credits so plans solve."""
    ws_22 = _make_d1_workspace([3, 3, 3, 3, 3, 3, 2, 2])  # 8 courses = 22 TC
    state = AppState(root_dir=tmp_path)
    res = state.load_workspace(ws_22, save_cache=False)

    assert state.last_filter.max_credits == 22
    assert res["summary"]["d1_credits"] == 22
    assert res["term_policy"]["default_max_credits"] == 22
    assert len(res["clusters"]) >= 1
    assert all(cl["total_credits"] == 22 for cl in res["clusters"])

    # When registered D1 <= 18 TC, default max_credits stays 18
    ws_12 = _make_d1_workspace([3, 3, 3, 3])  # 12 TC
    state.load_workspace(ws_12, expected_auth_gen=state.session_runner._auth_generation)
    assert state.last_filter.max_credits == 18

    # Quick refresh that discovers newly registered courses pushing D1 above 18 TC also raises max_credits
    state.mybk_storage_state = {
        "cookies": [{"name": "JSESSIONID", "value": "sid-qr", "domain": "mybk.hcmut.edu.vn"}],
        "origins": [],
    }
    monkeypatch.setattr(app_session_runner, "scan_mybk_readonly", lambda **_kw: ws_22)
    state.start_scan(mode="session", only_codes=("CO3001",))
    deadline = time.monotonic() + 5.0
    while state.scan_status == "running" and time.monotonic() < deadline:
        time.sleep(0.02)

    assert state.scan_status == "done"
    assert state.last_filter.max_credits == 22
    assert state.last_result is not None
    assert state.last_result["term_policy"]["default_max_credits"] == 22
    assert len(state.last_result["clusters"]) >= 1


def test_frontend_recovery_banner_and_credit_cap_contract() -> None:
    root = Path(__file__).resolve().parents[1]
    index_html = (root / "src" / "hcmut_planner" / "web" / "index.html").read_text(encoding="utf-8")
    app_js = (root / "src" / "hcmut_planner" / "web" / "app.js").read_text(encoding="utf-8")

    # Credit inputs allow up to 30 TC matching InteractiveFilter backend validation
    assert 'id="inpMinTc" min="0" max="30"' in index_html
    assert 'id="inpMaxTc" min="1" max="30"' in index_html

    # All 3 static asset cache-busters stay identical
    tokens = re.findall(r"/static/(?:styles\.css|sfx\.js|app\.js)\?v=([A-Za-z0-9_.-]+)", index_html)
    assert len(tokens) == 3
    assert len(set(tokens)) == 1

    # Recovery banner & drawer support raising credit cap, reducing CS gap, and showing full classes
    assert 'data-recover="raise_max_credits"' in app_js
    assert 'data-recover="gap0"' in app_js
    assert 'data-recover="include_full"' in app_js
    assert 'action === "raise_max_credits"' in app_js
    assert 'action === "gap0"' in app_js
    assert 'action === "include_full"' in app_js
    assert "vượt trần bộ lọc" in app_js

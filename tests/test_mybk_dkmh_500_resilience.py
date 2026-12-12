"""Focused unit tests for MyBK Stage-4 DKMH HTTP 500 resilience, Struts2 re-prime, and cache isolation."""

from __future__ import annotations

import io
import json
import threading
import time
from http.client import HTTPMessage
from typing import Any
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit
from urllib.request import HTTPCookieProcessor, HTTPSHandler, Request, build_opener
from urllib.response import addinfourl

import pytest

from hcmut_planner.app import session_runner as app_session_runner
from hcmut_planner.domain.models import Grade, WorkspaceCourse
from hcmut_planner.mybk import enrichment as mybk_enrichment
from hcmut_planner.mybk import http_client as mybk_http_client
from hcmut_planner.mybk import parsers as mybk_parsers
from hcmut_planner.mybk import scanner as mybk_scanner_mod
from hcmut_planner.mybk import security as mybk_security
from hcmut_planner.mybk.http_client import (
    ScanProgress,
    _AimdConcurrencyController,
    _make_dkmh_http_caller,
    _ReadOnlyHttpClient,
    _ReadOnlyRedirectHandler,
    clear_shared_dkmh_cache,
)
from hcmut_planner.mybk.scanner import _scan_mybk_via_http

_FORM_HTML = (
    "<html><body><table>"
    "<tr onclick='getDanhSachDotDK(this, 710)'><td>Học kỳ 2 (HK262)</td></tr>"
    "</table></body></html>"
)
_SEC_HTML = (
    "<table class='gridTable'>"
    "<tr><td>L01</td><td>10 / 40</td><td></td><td></td><td></td><td></td><td></td><td>Chọn</td></tr>"
    "<tr><td colspan='8'><table>"
    "<tr><td>Thứ 2</td><td>2 - 4</td><td>H6-201</td><td>CS2</td><td>GV</td><td>12345</td></tr>"
    "</table></td></tr>"
    "</table>"
)
_SEARCH_HTML = (
    "<table>"
    "<tr onclick='getThongTinNhomLopMonHoc(this, 1001)'>"
    "<td>1</td><td>CO2017</td><td>Hệ điều hành</td><td>3</td>"
    "</tr></table>"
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
    cookies: list[dict[str, Any]] | None = None,
    prog: ScanProgress | None = None,
) -> _ReadOnlyHttpClient:
    storage_state = {
        "cookies": cookies
        if cookies is not None
        else [{"name": "JSESSIONID", "value": "sid-test", "domain": "mybk.hcmut.edu.vn"}],
        "origins": [],
    }
    client = _ReadOnlyHttpClient(storage_state, prog=prog, timeout=5.0)
    client._opener = build_opener(
        HTTPCookieProcessor(client.jar),
        _ReadOnlyRedirectHandler(prog=prog),
        handler,
    )
    return client


def test_ensure_dkmh_form_retries_transient_500_and_succeeds() -> None:
    """_ensure_dkmh_form retries HTTP 500 with short backoff and succeeds on next attempt."""
    attempts = {"form": 0}
    sleeps: list[float] = []

    class _Handler(HTTPSHandler):
        def https_open(self, req: Request) -> Any:
            attempts["form"] += 1
            if attempts["form"] == 1:
                raise HTTPError(req.full_url, 500, "Internal Server Error", HTTPMessage(), None)
            return _ok_resp(req.full_url, _FORM_HTML)

    client = _make_client_with_handler(_Handler())
    aimd = _AimdConcurrencyController(initial_limit=2, min_limit=1, max_limit=2, base_cooldown=0.0)
    try:
        ensure_form, _ = _make_dkmh_http_caller(
            client,
            {"hk_id": "", "dot_id": ""},
            aimd=aimd,
            max_transient_retries=2,
            backoff_base=0.1,
            sleep_fn=sleeps.append,
        )
        html = ensure_form()
        assert "getDanhSachDotDK" in html
        assert attempts["form"] == 2
        assert len(sleeps) == 1
        assert aimd.congestion_count == 1
    finally:
        client.close()


def test_post_with_retry_500_reprime_struts_session_and_succeeds() -> None:
    """_post_with_retry re-primes Struts2 session (form + ketQuaDangKyView) on HTTP 500 before retrying."""
    call_log: list[tuple[str, str]] = []
    monhoc_attempts = {"n": 0}

    class _Handler(HTTPSHandler):
        def https_open(self, req: Request) -> Any:
            path = urlsplit(req.full_url).path
            call_log.append((req.get_method().upper(), path))
            if path == "/dkmh/getDanhSachMonHocDangKy.action":
                monhoc_attempts["n"] += 1
                if monhoc_attempts["n"] == 1:
                    raise HTTPError(req.full_url, 500, "Internal Server Error", HTTPMessage(), None)
                return _ok_resp(req.full_url, "<div>ok-after-reprime</div>")
            return _ok_resp(req.full_url, _FORM_HTML)

    client = _make_client_with_handler(_Handler())
    try:
        _, post_retry = _make_dkmh_http_caller(
            client,
            {"hk_id": "710", "dot_id": ""},
            max_transient_retries=2,
            backoff_base=0.0,
            sleep_fn=lambda _s: None,
        )
        out = post_retry("getDanhSachMonHocDangKy.action", {"dotDKId": "555"})
        assert "ok-after-reprime" in out
        assert call_log == [
            ("POST", "/dkmh/getDanhSachMonHocDangKy.action"),
            ("GET", "/dkmh/dangKyMonHocForm.action"),
            ("POST", "/dkmh/ketQuaDangKyView.action"),
            ("POST", "/dkmh/getDanhSachMonHocDangKy.action"),
        ]
    finally:
        client.close()


def test_get_lich_dang_ky_500_degrades_to_dot_label_window() -> None:
    """HTTP 500 on getLichDangKy.action degrades cleanly to chosen_dot['label'] schedule window."""
    clear_shared_dkmh_cache()
    dot_html = (
        "<table>"
        "<tr onclick=\"getLichDangKyByDotDKId(this, 901, 555, false, '')\">"
        "<td>HK262_D2 · 08/12/2026 10:00 - 15/12/2026 15:00</td>"
        "</tr></table>"
    )

    class _Handler(HTTPSHandler):
        def https_open(self, req: Request) -> Any:
            path = urlsplit(req.full_url).path
            if path == "/app/login":
                return _ok_resp(req.full_url, '<html><input id="hid_Token" value="tok"/></html>')
            if path == "/api/v1/student/get-student-info":
                return _ok_resp(
                    req.full_url,
                    json.dumps({"code": "200", "data": {"id": 1, "code": "2550001"}}),
                    "application/json",
                )
            if path.startswith("/api/"):
                return _ok_resp(
                    req.full_url, json.dumps({"code": "200", "data": []}), "application/json"
                )
            if path == "/dkmh/dangKyMonHocForm.action":
                return _ok_resp(req.full_url, _FORM_HTML)
            if path == "/dkmh/getDanhSachDotDK.action":
                return _ok_resp(req.full_url, dot_html)
            if path == "/dkmh/getLichDangKy.action":
                raise HTTPError(req.full_url, 500, "Internal Server Error", HTTPMessage(), None)
            if path in {
                "/dkmh/ketQuaDangKyView.action",
                "/dkmh/getDanhSachMonHocDangKy.action",
                "/dkmh/getKetQuaDangKy.action",
            }:
                return _ok_resp(req.full_url, "<div>ok</div>")
            if path == "/dkmh/searchMonHocDangKy.action":
                return _ok_resp(req.full_url, _SEARCH_HTML)
            if path == "/dkmh/getThongTinNhomLopMonHoc.action":
                return _ok_resp(req.full_url, _SEC_HTML)
            return _ok_resp(req.full_url, "")

    prog = ScanProgress()
    client = _make_client_with_handler(_Handler(), prog=prog)
    try:
        ws = _scan_mybk_via_http(
            mode="session",
            audit_mode="session",
            prog=prog,
            emit=lambda _s, _p, _m: None,
            client=client,
        )
        assert ws.dot_dk_name == "HK262_D2"
        assert ws.dot_start == "08/12/2026 10:00"
        assert ws.dot_end == "15/12/2026 15:00"
    finally:
        client.close()


def test_shared_dkmh_meta_cache_does_not_leak_hv_id_across_users() -> None:
    """Each user session fetches its own getDanhSachDotDK.action and passes its own dotDKHocVienId."""
    clear_shared_dkmh_cache()
    seen_hv_ids: list[str] = []
    dot_calls = {"n": 0}

    def _run_for_user(expected_hv_id: str) -> None:
        dot_html = (
            "<table>"
            f"<tr onclick=\"getLichDangKyByDotDKId(this, {expected_hv_id}, 555, false, '')\">"
            "<td>HK262_D2</td></tr></table>"
        )

        class _Handler(HTTPSHandler):
            def https_open(self, req: Request) -> Any:
                path = urlsplit(req.full_url).path
                body = (
                    req.data.decode("utf-8", errors="ignore") if isinstance(req.data, bytes) else ""
                )
                if path == "/app/login":
                    return _ok_resp(
                        req.full_url, '<html><input id="hid_Token" value="tok"/></html>'
                    )
                if path == "/api/v1/student/get-student-info":
                    return _ok_resp(
                        req.full_url,
                        json.dumps({"code": "200", "data": {"id": 1, "code": "2550001"}}),
                        "application/json",
                    )
                if path.startswith("/api/"):
                    return _ok_resp(
                        req.full_url, json.dumps({"code": "200", "data": []}), "application/json"
                    )
                if path == "/dkmh/dangKyMonHocForm.action":
                    return _ok_resp(req.full_url, _FORM_HTML)
                if path == "/dkmh/getDanhSachDotDK.action":
                    dot_calls["n"] += 1
                    return _ok_resp(req.full_url, dot_html)
                if path == "/dkmh/getLichDangKy.action":
                    qs = parse_qs(body)
                    seen_hv_ids.append(qs.get("dotDKHocVienId", [""])[0])
                    return _ok_resp(req.full_url, "<div>08/12/2026 10:00 - 15/12/2026 15:00</div>")
                if path in {
                    "/dkmh/ketQuaDangKyView.action",
                    "/dkmh/getDanhSachMonHocDangKy.action",
                    "/dkmh/getKetQuaDangKy.action",
                }:
                    return _ok_resp(req.full_url, "<div>ok</div>")
                if path == "/dkmh/searchMonHocDangKy.action":
                    return _ok_resp(req.full_url, _SEARCH_HTML)
                if path == "/dkmh/getThongTinNhomLopMonHoc.action":
                    return _ok_resp(req.full_url, _SEC_HTML)
                return _ok_resp(req.full_url, "")

        prog = ScanProgress()
        client = _make_client_with_handler(_Handler(), prog=prog)
        try:
            _scan_mybk_via_http(
                mode="session",
                audit_mode="session",
                prog=prog,
                emit=lambda _s, _p, _m: None,
                client=client,
            )
        finally:
            client.close()

    _run_for_user("1001")
    _run_for_user("2002")
    assert dot_calls["n"] == 2
    assert seen_hv_ids == ["1001", "2002"]


def test_exhausted_stage4_500_raises_vietnamese_runtime_error_with_action_name() -> None:
    """Exhausted HTTP 500 on Stage-4 setup raises a sanitized Vietnamese RuntimeError with action path."""
    clear_shared_dkmh_cache()
    dot_html = (
        "<table>"
        "<tr onclick=\"getLichDangKyByDotDKId(this, 901, 555, false, '')\">"
        "<td>HK262_D2</td></tr></table>"
    )

    class _Handler(HTTPSHandler):
        def https_open(self, req: Request) -> Any:
            path = urlsplit(req.full_url).path
            if path == "/app/login":
                return _ok_resp(req.full_url, '<html><input id="hid_Token" value="tok"/></html>')
            if path == "/api/v1/student/get-student-info":
                return _ok_resp(
                    req.full_url,
                    json.dumps({"code": "200", "data": {"id": 1, "code": "2550001"}}),
                    "application/json",
                )
            if path.startswith("/api/"):
                return _ok_resp(
                    req.full_url, json.dumps({"code": "200", "data": []}), "application/json"
                )
            if path == "/dkmh/dangKyMonHocForm.action":
                return _ok_resp(req.full_url, _FORM_HTML)
            if path == "/dkmh/getDanhSachDotDK.action":
                return _ok_resp(req.full_url, dot_html)
            if path == "/dkmh/getDanhSachMonHocDangKy.action":
                raise HTTPError(req.full_url, 500, "Internal Server Error", HTTPMessage(), None)
            if path in {"/dkmh/ketQuaDangKyView.action", "/dkmh/getLichDangKy.action"}:
                return _ok_resp(req.full_url, "<div>ok</div>")
            return _ok_resp(req.full_url, "")

    prog = ScanProgress()
    client = _make_client_with_handler(_Handler(), prog=prog)
    try:
        with pytest.raises(RuntimeError) as exc_info:
            _scan_mybk_via_http(
                mode="session",
                audit_mode="session",
                prog=prog,
                emit=lambda _s, _p, _m: None,
                client=client,
            )
        msg = str(exc_info.value)
        assert "/dkmh/getDanhSachMonHocDangKy.action" in msg
        assert "HTTP 500" in msg
        assert "JSESSIONID" not in msg
        assert "<html>" not in msg.lower()
    finally:
        client.close()


def test_get_ket_qua_dang_ky_500_degrades_when_dot_closed() -> None:
    """When dot_is_open is False and getKetQuaDangKy.action returns HTTP 500, degrade gracefully."""
    clear_shared_dkmh_cache()
    dot_html = (
        "<table>"
        "<tr onclick=\"getLichDangKyByDotDKId(this, 901, 555, true, 'Chưa mở')\">"
        "<td>HK262_D2</td></tr></table>"
    )

    class _Handler(HTTPSHandler):
        def https_open(self, req: Request) -> Any:
            path = urlsplit(req.full_url).path
            if path == "/app/login":
                return _ok_resp(req.full_url, '<html><input id="hid_Token" value="tok"/></html>')
            if path == "/api/v1/student/get-student-info":
                return _ok_resp(
                    req.full_url,
                    json.dumps({"code": "200", "data": {"id": 1, "code": "2550001"}}),
                    "application/json",
                )
            if path.startswith("/api/"):
                return _ok_resp(
                    req.full_url, json.dumps({"code": "200", "data": []}), "application/json"
                )
            if path == "/dkmh/dangKyMonHocForm.action":
                return _ok_resp(req.full_url, _FORM_HTML)
            if path == "/dkmh/getDanhSachDotDK.action":
                return _ok_resp(req.full_url, dot_html)
            if path == "/dkmh/getKetQuaDangKy.action":
                raise HTTPError(req.full_url, 500, "Internal Server Error", HTTPMessage(), None)
            if path in {
                "/dkmh/ketQuaDangKyView.action",
                "/dkmh/getLichDangKy.action",
                "/dkmh/getDanhSachMonHocDangKy.action",
            }:
                return _ok_resp(req.full_url, "<div>ok</div>")
            if path == "/dkmh/searchMonHocDangKy.action":
                return _ok_resp(req.full_url, _SEARCH_HTML)
            if path == "/dkmh/getThongTinNhomLopMonHoc.action":
                return _ok_resp(req.full_url, _SEC_HTML)
            return _ok_resp(req.full_url, "")

    prog = ScanProgress()
    client = _make_client_with_handler(_Handler(), prog=prog)
    try:
        ws = _scan_mybk_via_http(
            mode="session",
            audit_mode="session",
            prog=prog,
            emit=lambda _s, _p, _m: None,
            client=client,
        )
        assert ws.dot_is_open is False
        assert ws.registered_d1 == {}
    finally:
        client.close()


def test_stage4_always_refreshes_dkmh_form_after_stage2_3(monkeypatch: pytest.MonkeyPatch) -> None:
    """In credentials mode, Stage 4 must refresh GET /dkmh/dangKyMonHocForm.action after Stage 2-3."""
    clear_shared_dkmh_cache()
    events: list[str] = []
    dot_html = (
        "<table>"
        "<tr onclick=\"getLichDangKyByDotDKId(this, 901, 555, false, '')\">"
        "<td>HK262_D2</td></tr></table>"
    )

    def _fake_cas_login(
        http: _ReadOnlyHttpClient,
        *,
        username: str,
        password: str,
        service_url: str,
    ) -> tuple[int, str, str]:
        events.append("stage1_cas_login")
        return 200, mybk_security.URL_DKMH, _FORM_HTML

    monkeypatch.setattr(mybk_http_client, "_cas_login_via_http", _fake_cas_login)
    monkeypatch.setattr(mybk_scanner_mod, "_cas_login_via_http", _fake_cas_login)

    class _Handler(HTTPSHandler):
        def https_open(self, req: Request) -> Any:
            path = urlsplit(req.full_url).path
            if path == "/app/login":
                events.append("stage2_app_login")
                return _ok_resp(req.full_url, '<html><input id="hid_Token" value="tok"/></html>')
            if path == "/api/v1/student/get-student-info":
                return _ok_resp(
                    req.full_url,
                    json.dumps({"code": "200", "data": {"id": 1, "code": "2550001"}}),
                    "application/json",
                )
            if path.startswith("/api/"):
                return _ok_resp(
                    req.full_url, json.dumps({"code": "200", "data": []}), "application/json"
                )
            if path == "/dkmh/dangKyMonHocForm.action":
                events.append("stage4_dkmh_form")
                return _ok_resp(req.full_url, _FORM_HTML)
            if path == "/dkmh/getDanhSachDotDK.action":
                events.append("stage4_get_dots")
                return _ok_resp(req.full_url, dot_html)
            if path in {
                "/dkmh/ketQuaDangKyView.action",
                "/dkmh/getLichDangKy.action",
                "/dkmh/getDanhSachMonHocDangKy.action",
                "/dkmh/getKetQuaDangKy.action",
            }:
                return _ok_resp(req.full_url, "<div>ok</div>")
            if path == "/dkmh/searchMonHocDangKy.action":
                return _ok_resp(req.full_url, _SEARCH_HTML)
            if path == "/dkmh/getThongTinNhomLopMonHoc.action":
                return _ok_resp(req.full_url, _SEC_HTML)
            return _ok_resp(req.full_url, "")

    prog = ScanProgress()
    client = _make_client_with_handler(_Handler(), prog=prog)
    try:
        _scan_mybk_via_http(
            mode="credentials",
            audit_mode="credentials",
            username="sv.test",
            password="secret",
            prog=prog,
            emit=lambda _s, _p, _m: None,
            client=client,
        )
        assert events[:4] == [
            "stage1_cas_login",
            "stage2_app_login",
            "stage4_dkmh_form",
            "stage4_get_dots",
        ]
    finally:
        client.close()


def test_stage5_contention_fallback_handles_partial_errors_3char_split_and_extra_open(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """M-SCAN-2: Stage-5 fallback handles partial errors safely, splits 3-char >=40 results, and fetches extra_open."""
    clear_shared_dkmh_cache()
    monkeypatch.setattr(mybk_http_client, "_dkmh_http_worker_count", lambda _http: 2)
    monkeypatch.setattr(mybk_scanner_mod, "load_local_khmt_enrichment", lambda _r: {})
    monkeypatch.setattr(mybk_enrichment, "match_program_for_workspace", lambda *_a, **_kw: None)
    # Sparse CTĐT (<10 courses, non-catalog ZZ codes so is_sparse_ctdt=True) across ZZ20/ZZ21 -> adaptive 3-char 'ZZ2'
    monkeypatch.setattr(
        mybk_scanner_mod,
        "_fetch_ctdt_and_tkb_via_http",
        lambda *_a, **_kw: (
            {
                "program_name": "Ngành Kiểm Thử",
                "program_code": "",
                "faculty_name": "",
                "cohort_year": 2024,
                "student_class": "",
                "earned_credits": 40,
                "total_credits_required": 128,
                "gpa_4": 3.4,
                "gpa_10": 8.2,
                "courses": {
                    "ZZ2003": WorkspaceCourse(code="ZZ2003", name="Môn 2003", credits=4),
                    "ZZ2017": WorkspaceCourse(code="ZZ2017", name="Môn 2017", credits=3),
                    "ZZ2105": WorkspaceCourse(code="ZZ2105", name="Môn 2105", credits=3),
                },
                "grades": {
                    "LA1003": Grade(code="LA1003", letter="MT", score=None),
                    "LA1005": Grade(code="LA1005", letter="MT", score=None),
                    "LA1007": Grade(code="LA1007", letter="MT", score=None),
                    "LA1009": Grade(code="LA1009", letter="MT", score=None),
                },
            },
            {
                "active_term": "HK261",
                "student_class": "",
                "active": [],
                "active_courses": {},
                "detected_prefix": "L",
                "tkb_rows": [],
            },
            "ok",
        ),
    )

    valid_sec_html = (
        "<table class='gridTable'>"
        "<tr><td>L01</td><td>10 / 40</td><td></td><td></td><td></td><td></td><td></td><td>Chọn</td></tr>"
        "<tr><td colspan='8'><table>"
        "<tr><td>Thứ 2</td><td>2 - 4</td><td>H6-201</td><td>CS2</td><td>GV</td><td>123--6789</td></tr>"
        "</table></td></tr>"
        "</table>"
    )
    # Build 40 rows for prefix 'ZZ2' (including ZZ2003 + extra ZZ3099, omitting ZZ2105 to trigger 4-char split 'ZZ21')
    rows_40 = [
        "<tr onclick='getThongTinNhomLopMonHoc(this, 2003)'><td>1</td><td>ZZ2003</td><td>Môn 2003</td><td>4</td></tr>",
        "<tr onclick='getThongTinNhomLopMonHoc(this, 3099)'><td>2</td><td>ZZ3099</td><td>Extra Open</td><td>3</td></tr>",
    ]
    for i in range(38):
        code_i = f"ZZ22{i:02d}"
        rows_40.append(
            f"<tr onclick='getThongTinNhomLopMonHoc(this, {4000 + i})'><td>{i + 3}</td><td>{code_i}</td><td>M{i}</td><td>3</td></tr>"
        )
    html_40 = "<table>" + "".join(rows_40) + "</table>"
    html_zz21 = (
        "<table>"
        "<tr onclick='getThongTinNhomLopMonHoc(this, 2105)'><td>1</td><td>ZZ2105</td><td>Môn 2105</td><td>3</td></tr>"
        "</table>"
    )
    dot_html = (
        "<table>"
        "<tr onclick=\"getLichDangKyByDotDKId(this, 901, 555, false, '')\">"
        "<td>HK262_D2</td></tr></table>"
    )

    seen_msmh: list[str] = []
    phase = {"first_pass_done": False}
    lock = threading.Lock()

    class _FallbackSplitHandler(HTTPSHandler):
        def https_open(self, req: Request) -> Any:
            path = urlsplit(req.full_url).path
            body = req.data.decode("utf-8", errors="ignore") if isinstance(req.data, bytes) else ""
            if path == "/dkmh/dangKyMonHocForm.action":
                return _ok_resp(req.full_url, _FORM_HTML)
            if path == "/dkmh/getDanhSachDotDK.action":
                return _ok_resp(req.full_url, dot_html)
            if path in {
                "/dkmh/ketQuaDangKyView.action",
                "/dkmh/getLichDangKy.action",
                "/dkmh/getDanhSachMonHocDangKy.action",
                "/dkmh/getKetQuaDangKy.action",
            }:
                if path == "/dkmh/getDanhSachMonHocDangKy.action" and seen_msmh:
                    phase["first_pass_done"] = True
                return _ok_resp(req.full_url, "<div>ok</div>")
            if path == "/dkmh/searchMonHocDangKy.action":
                msmh = parse_qs(body).get("msmh", [""])[0].upper()
                with lock:
                    seen_msmh.append(msmh)
                    in_fallback = phase["first_pass_done"]
                if not in_fallback:
                    # Simulate Struts2 concurrent contention returning empty table for every prefix
                    return _ok_resp(req.full_url, "<table></table>")
                if msmh == "ZZ2":
                    return _ok_resp(req.full_url, html_40)
                if msmh == "ZZ21":
                    return _ok_resp(req.full_url, html_zz21)
                if msmh == "MT10":
                    # Partial failure on one prefix during fallback must be caught cleanly
                    raise HTTPError(req.full_url, 503, "Transient", HTTPMessage(), None)
                return _ok_resp(req.full_url, "<table></table>")
            if path == "/dkmh/getThongTinNhomLopMonHoc.action":
                if "monHocId=4005" in body:
                    raise HTTPError(req.full_url, 503, "Partial section err", HTTPMessage(), None)
                return _ok_resp(req.full_url, valid_sec_html)
            return _ok_resp(req.full_url, "<div>ok</div>")

    prog = ScanProgress()
    client = _make_client_with_handler(_FallbackSplitHandler(), prog=prog)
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

    sec_codes = {s.code for s in ws.sections}
    assert "ZZ2003" in sec_codes
    assert "ZZ2105" in sec_codes, "Fallback 3-char >=40 split must search ZZ21 and fetch ZZ2105"
    assert "ZZ3099" in sec_codes, "Fallback on sparse CTĐT must fetch extra_open courses"
    assert "ZZ21" in seen_msmh
    assert "ZZ2205" in prog.partial_failed_codes


def test_under_scan_fixes_4char_truncation_d1_exact_rescue_and_partial_retry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify 4-char truncation split, missed D1 exact-code rescue, partial parallel recovery, and 0-sec auto-TCTD filter."""
    import threading

    from hcmut_planner.domain.models import WorkspaceCourse

    clear_shared_dkmh_cache()
    monkeypatch.setattr(mybk_http_client, "_dkmh_http_worker_count", lambda _http: 2)
    monkeypatch.setattr(mybk_scanner_mod, "load_local_khmt_enrichment", lambda _r: {})
    monkeypatch.setattr(mybk_enrichment, "match_program_for_workspace", lambda *_a, **_kw: None)
    monkeypatch.setattr(
        mybk_enrichment, "select_auto_scan_tctd_codes", lambda *_a, **_kw: ("AS1003",)
    )
    monkeypatch.setattr(time, "sleep", lambda _s: None)

    ctdt_courses: dict[str, WorkspaceCourse] = {
        "CI2101": WorkspaceCourse(code="CI2101", name="Cơ kết cấu 1", credits=3),
        "CI2199": WorkspaceCourse(code="CI2199", name="Chuyên đề CI", credits=3),
        "CO2013": WorkspaceCourse(code="CO2013", name="Hệ cơ sở dữ liệu", credits=4),
        "MT2013": WorkspaceCourse(code="MT2013", name="Xác suất thống kê", credits=4),
    }
    for i in range(1, 13):
        code_z = f"ZZ10{i:02d}"
        ctdt_courses[code_z] = WorkspaceCourse(code=code_z, name=f"Môn {code_z}", credits=3)

    monkeypatch.setattr(
        mybk_scanner_mod,
        "_fetch_ctdt_and_tkb_via_http",
        lambda *_a, **_kw: (
            {
                "program_name": "Ngành Kiểm Thử Tổng Hợp",
                "program_code": "",
                "faculty_name": "",
                "cohort_year": 2024,
                "student_class": "",
                "earned_credits": 40,
                "total_credits_required": 128,
                "gpa_4": 3.4,
                "gpa_10": 8.2,
                "courses": ctdt_courses,
                "grades": {},
            },
            {
                "active_term": "HK261",
                "student_class": "",
                "active": [],
                "active_courses": {},
                "detected_prefix": "L",
                "tkb_rows": [],
            },
            "ok",
        ),
    )

    ci21_rows = [
        "<tr onclick='getThongTinNhomLopMonHoc(this, 2101)'><td>1</td><td>CI2101</td><td>Cơ kết cấu 1</td><td>3</td></tr>"
    ]
    for idx_ci in range(30, 65):
        ci21_rows.append(
            f"<tr onclick='getThongTinNhomLopMonHoc(this, {3100 + idx_ci})'><td>{idx_ci}</td><td>CI21{idx_ci}</td><td>CI{idx_ci}</td><td>3</td></tr>"
        )
    html_ci21 = "<table>" + "".join(ci21_rows) + "</table>"
    html_ci2199 = (
        "<table>"
        "<tr onclick='getThongTinNhomLopMonHoc(this, 2199)'><td>1</td><td>CI2199</td><td>Chuyên đề CI</td><td>3</td></tr>"
        "</table>"
    )
    html_mt20 = (
        "<table>"
        "<tr onclick='getThongTinNhomLopMonHoc(this, 20130)'><td>1</td><td>MT2013</td><td>XSTK</td><td>4</td></tr>"
        "</table>"
    )
    html_zz10 = (
        "<table>"
        "<tr onclick='getThongTinNhomLopMonHoc(this, 8001)'><td>1</td><td>ZZ1001</td><td>ZZ1</td><td>3</td></tr>"
        "<tr onclick='getThongTinNhomLopMonHoc(this, 8005)'><td>2</td><td>ZZ1005</td><td>ZZ5</td><td>3</td></tr>"
        "</table>"
    )
    html_as10 = (
        "<table>"
        "<tr onclick='getThongTinNhomLopMonHoc(this, 9099)'><td>1</td><td>AS1003</td><td>AS3</td><td>3</td></tr>"
        "</table>"
    )
    html_co2013 = (
        "<table>"
        "<tr onclick='getThongTinNhomLopMonHoc(this, 20131)'><td>1</td><td>CO2013</td><td>Hệ CSDL</td><td>4</td></tr>"
        "</table>"
    )
    kq_d1_html = (
        "<div class='panel panel-default'>"
        "<div class='panel-heading'><h4 class='panel-title'>CO2013 - Hệ CSDL</h4></div>"
        "<div class='panel-body'><table><tr><th>STT</th><th>Nhóm</th><th>ĐK</th></tr>"
        "<tr><td>1</td><td>L01</td><td>35/50</td></tr></table></div></div>"
    )
    dot_html = (
        "<table>"
        "<tr onclick=\"getLichDangKyByDotDKId(this, 901, 555, false, '')\">"
        "<td>HK262_D2</td></tr></table>"
    )

    state = {"reprimed": False, "dot_list_calls": 0}
    seen_msmh: list[str] = []
    lock = threading.Lock()

    class _UnderScanHandler(HTTPSHandler):
        def https_open(self, req: Request) -> Any:
            path = urlsplit(req.full_url).path
            body = req.data.decode("utf-8", errors="ignore") if isinstance(req.data, bytes) else ""
            if path == "/dkmh/dangKyMonHocForm.action":
                return _ok_resp(req.full_url, _FORM_HTML)
            if path == "/dkmh/getDanhSachDotDK.action":
                return _ok_resp(req.full_url, dot_html)
            if path in {"/dkmh/ketQuaDangKyView.action", "/dkmh/getLichDangKy.action"}:
                return _ok_resp(req.full_url, "<div>ok</div>")
            if path == "/dkmh/getDanhSachMonHocDangKy.action":
                with lock:
                    state["dot_list_calls"] += 1
                    if state["dot_list_calls"] >= 2 and seen_msmh:
                        state["reprimed"] = True
                return _ok_resp(req.full_url, "<div>ok</div>")
            if path == "/dkmh/getKetQuaDangKy.action":
                return _ok_resp(req.full_url, kq_d1_html)
            if path == "/dkmh/searchMonHocDangKy.action":
                msmh = parse_qs(body).get("msmh", [""])[0].upper()
                with lock:
                    seen_msmh.append(msmh)
                    reprimed_now = state["reprimed"]
                if msmh == "CI21":
                    return _ok_resp(req.full_url, html_ci21)
                if msmh in {"CI2199", "CI219"}:
                    return _ok_resp(req.full_url, html_ci2199)
                if msmh == "ZZ10":
                    return _ok_resp(req.full_url, html_zz10)
                if msmh == "AS10":
                    return _ok_resp(req.full_url, html_as10)
                if msmh == "CO20":
                    return _ok_resp(req.full_url, "<table></table>")
                if msmh == "CO2013":
                    return _ok_resp(req.full_url, html_co2013)
                if msmh == "MT20":
                    if not reprimed_now:
                        raise HTTPError(
                            req.full_url, 503, "Partial prefix fail", HTTPMessage(), None
                        )
                    return _ok_resp(req.full_url, html_mt20)
                return _ok_resp(req.full_url, "<table></table>")
            if path == "/dkmh/getThongTinNhomLopMonHoc.action":
                if "monHocId=9099" in body:
                    return _ok_resp(req.full_url, "<table class='gridTable'></table>")
                if "monHocId=8005" in body:
                    with lock:
                        reprimed_now = state["reprimed"]
                    if not reprimed_now:
                        raise HTTPError(req.full_url, 503, "Partial sec fail", HTTPMessage(), None)
                return _ok_resp(req.full_url, _SEC_HTML)
            return _ok_resp(req.full_url, "<div>ok</div>")

    prog = ScanProgress()
    client = _make_client_with_handler(_UnderScanHandler(), prog=prog)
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

    sec_codes = {s.code for s in ws.sections}
    ws_course_codes = {c.code for c in ws.courses}
    assert ws.registered_d1 == {"CO2013": "L01"}
    assert {"CI2101", "CI2199", "CO2013", "MT2013", "ZZ1001", "ZZ1005"}.issubset(sec_codes)
    assert "CO2013" in seen_msmh
    assert "AS1003" not in ws_course_codes
    assert prog.partial_failed_codes == []


def test_under_scan_fixes_grades_outage_ch_grade_early_3xxx_and_same_term_active(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify grades API outage HTML fallback + no poison caching, CH retention, early 3xxx, and same-term active."""
    from hcmut_planner.domain.models import Grade, Rule, WorkspaceCourse

    clear_shared_dkmh_cache()
    monkeypatch.setattr(mybk_enrichment, "match_program_for_workspace", lambda *_a, **_kw: None)

    class _GradesOutageHandler(HTTPSHandler):
        def https_open(self, req: Request) -> Any:
            path = urlsplit(req.full_url).path
            if path == "/app/login":
                return _ok_resp(
                    req.full_url,
                    '<html><body><input id="hid_Token" value="tok-outage"/></body></html>',
                )
            if path == "/api/v1/student/get-student-info":
                return _ok_resp(
                    req.full_url,
                    json.dumps(
                        {
                            "code": "200",
                            "data": {"id": 1, "code": "2410001", "classCode": "MT24KH01"},
                        }
                    ),
                    ctype="application/json",
                )
            if path == "/api/share/ket-qua-hoc-tap/danh-sach-mon-hoc-ctdt/v2":
                return _ok_resp(
                    req.full_url,
                    json.dumps(
                        {
                            "code": "200",
                            "data": [
                                {"mamonhoc": "CO1005", "tenmonhoc": "NMĐT", "sotc": 3},
                                {
                                    "mamonhoc": "CO2003",
                                    "tenmonhoc": "CTDL",
                                    "sotc": 4,
                                },
                                {"mamonhoc": "CO3001", "tenmonhoc": "CNPM", "sotc": 3},
                            ],
                        }
                    ),
                    ctype="application/json",
                )
            if path == "/api/share/ket-qua-hoc-tap/danh-sach-diem-hoc-ky-mon-hoc/v2":
                raise HTTPError(req.full_url, 503, "Grades down", HTTPMessage(), None)
            if path == "/api/v1/semester-year/short":
                return _ok_resp(
                    req.full_url,
                    json.dumps(
                        {"code": "200", "data": [{"semesterYear": "20261", "isCurrent": True}]}
                    ),
                    ctype="application/json",
                )
            if path == "/api/v1/student/schedule":
                return _ok_resp(
                    req.full_url, json.dumps({"code": "200", "data": []}), ctype="application/json"
                )
            if path == "/app/sinh-vien/ket-qua-hoc-tap/chuong-trinh-dao-tao":
                return _ok_resp(req.full_url, "<html><body>Empty HTML fallback</body></html>")
            if path == "/app/he-thong-quan-ly/sinh-vien/tkb":
                return _ok_resp(req.full_url, "<html><body></body></html>")
            if path == "/dkmh/dangKyMonHocForm.action":
                return _ok_resp(req.full_url, _FORM_HTML)
            if path == "/dkmh/getDanhSachDotDK.action":
                return _ok_resp(
                    req.full_url,
                    "<table><tr onclick=\"getLichDangKyByDotDKId(this, 901, 555, false, '')\">"
                    "<td>HK262_D2</td></tr></table>",
                )
            if path in {
                "/dkmh/ketQuaDangKyView.action",
                "/dkmh/getLichDangKy.action",
                "/dkmh/getDanhSachMonHocDangKy.action",
                "/dkmh/getKetQuaDangKy.action",
            }:
                return _ok_resp(req.full_url, "<div>ok</div>")
            if path == "/dkmh/searchMonHocDangKy.action":
                return _ok_resp(req.full_url, _SEARCH_HTML)
            if path == "/dkmh/getThongTinNhomLopMonHoc.action":
                return _ok_resp(req.full_url, _SEC_HTML)
            return _ok_resp(req.full_url, "<div>ok</div>")

    out_cache_box: dict[str, Any] = {}
    client = _make_client_with_handler(_GradesOutageHandler())
    try:
        ctdt_d, _tkb_d, _diag = mybk_scanner_mod._fetch_ctdt_and_tkb_via_http(
            client,
            mode="session",
            need_ctdt=True,
            need_tkb=True,
            emit=lambda _s, _p, _m: None,
        )
        assert ctdt_d.get("grades_unavailable") is True

        _scan_mybk_via_http(
            mode="session",
            audit_mode="session",
            prog=ScanProgress(),
            emit=lambda _s, _p, _m: None,
            client=client,
            ctdt_tkb_out=out_cache_box,
        )
    finally:
        client.close()

    # Gradeless outage CTĐT must NOT be cached into ctdt_tkb_out!
    assert "ctdt_data" not in out_cache_box

    # _prepare_course_enrichment checks
    courses_check = {
        "CO1005": WorkspaceCourse(code="CO1005", name="NMĐT", credits=3),
        "CO2003": WorkspaceCourse(
            code="CO2003",
            name="CTDL",
            credits=4,
            rules=(Rule(kind="prerequisite", code="CO1005"),),
        ),
        "CO2017": WorkspaceCourse(code="CO2017", name="HĐH", credits=3),
        "TR3075": WorkspaceCourse(
            code="TR3075", name="Thực tập KT ô tô", credits=2, mandatory_term=1
        ),
        "CO3005": WorkspaceCourse(code="CO3005", name="PPL", credits=4),
    }
    enr_outage = mybk_enrichment._prepare_course_enrichment(
        ctdt_data={
            "program_name": "Test",
            "student_class": "",
            "earned_credits": None,
            "gpa_4": None,
            "gpa_10": None,
            "grades_unavailable": True,
            "courses": courses_check,
            "grades": {},
        },
        tkb_data={
            "active_term": "HK262",
            "student_class": "",
            "active": ["CO2017"],
            "active_courses": {},
            "detected_prefix": "L",
            "tkb_rows": [],
        },
        registered_d1={},
        enrichment={},
        target_term="HK262",
    )
    # Grades unavailable -> CO2003 (prereq) and CO3005 (3xxx) are NOT pruned, and same-term active CO2017 is kept!
    assert {"CO2003", "CO2017", "TR3075", "CO3005"}.issubset(enr_outage["wanted_codes"])
    assert enr_outage["standing"].active_credits == 0

    enr_grades = mybk_enrichment._prepare_course_enrichment(
        ctdt_data={
            "program_name": "Test",
            "student_class": "",
            "earned_credits": 12,
            "gpa_4": 3.5,
            "gpa_10": 8.5,
            "courses": courses_check,
            "grades": {
                "CO1005": Grade(code="CO1005", letter="A", score=9.0),
                "CO2003": Grade(code="CO2003", letter="CH", score=None),
            },
        },
        tkb_data={
            "active_term": "HK261",
            "student_class": "",
            "active": ["CO2017"],
            "active_courses": {},
            "detected_prefix": "L",
            "tkb_rows": [],
        },
        registered_d1={},
        enrichment={},
        target_term="HK262",
    )
    assert "CO1005" not in enr_grades["wanted_codes"]
    assert "CO2003" in enr_grades["wanted_codes"]  # CH unpassed -> retained!
    assert "TR3075" in enr_grades["wanted_codes"]  # Early 3xxx (mandatory_term=1) -> retained!
    assert "CO2017" not in enr_grades["wanted_codes"]  # Prior-term active HK261 != HK262 -> skipped
    assert "CO3005" not in enr_grades["wanted_codes"]  # Regular 3xxx <55 TCTL -> pruned


def test_dkmh_html_parser_hardening_stt_capacity_child_onclick_and_annotated_code() -> None:
    """Verify STT column in D1 ketqua, capacity note, child onclick, and annotated course codes parse cleanly."""
    kq = (
        "<div class='panel'><div class='panel-title'>CO2013 - CSDL</div>"
        "<table><tr><td>1</td><td>L02</td><td>40/50</td></tr></table></div>"
    )
    assert mybk_parsers.parse_dkmh_ketqua_html(kq) == {"CO2013": "L02"}

    secs = mybk_parsers.parse_dkmh_sections_html(
        "CO2013",
        "<table class='gridTable'>"
        "<tr><td>L02</td><td>25/40 (còn)</td><td>V</td><td>x</td><td>x</td><td>x</td><td>x</td><td>Chọn</td></tr>"
        "<tr><td colspan='8'><table><tr><td>Thứ 2</td><td>2-3</td><td>H6-101</td><td>CS2</td><td>GV</td><td>1-15</td></tr></table></td></tr>"
        "</table>",
    )
    assert len(secs) == 1
    assert secs[0].registered == 25 and secs[0].capacity == 40

    search_html = (
        "<table><tr>"
        "<td>1</td><td>CO2013 (*)</td><td>Hệ CSDL</td><td>4</td>"
        "<td><a onclick=\"getThongTinNhomLopMonHoc(this, '9911', 2)\">Xem</a></td>"
        "</tr></table>"
    )
    assert mybk_parsers._parse_dkmh_search_quick_ids(search_html, ("CO2013",)) == {"CO2013": "9911"}
    assert mybk_parsers._parse_dkmh_search_all_ids(search_html) == {
        "CO2013": ("9911", "Hệ CSDL", 4)
    }


def test_start_scan_carries_over_manual_outside_ctdt_courses_for_same_user_only(
    tmp_path: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AppState.start_scan carries unpassed open outside_ctdt courses on same-user full rescan only."""
    from hcmut_planner.app.state import AppState
    from hcmut_planner.domain.models import (
        Grade,
        ScanAudit,
        WorkspaceCourse,
        WorkspaceData,
        WorkspaceSection,
        WorkspaceSlot,
    )

    captured_extras: list[tuple[str, ...]] = []

    def _fake_scan(**kwargs: Any) -> WorkspaceData:
        captured_extras.append(tuple(kwargs.get("extra_codes") or ()))
        return WorkspaceData(
            term="HK262",
            active_term="HK261",
            courses=(WorkspaceCourse(code="CO2017", name="HĐH", credits=3),),
            sections=(
                WorkspaceSection(
                    code="CO2017",
                    group="L01",
                    registered=10,
                    capacity=40,
                    slots=(WorkspaceSlot(day=2, start=2, end=4, room="H6-201", campus="CS2"),),
                ),
            ),
            scan_audit=ScanAudit(
                source_mode=f"mybk_live_{kwargs.get('mode', 'session')}",
                read_only_verified=True,
                allowed_requests=5,
                blocked_requests=0,
            ),
        )

    monkeypatch.setattr(app_session_runner, "scan_mybk_readonly", _fake_scan)

    st = AppState(root_dir=tmp_path)
    ws_live = WorkspaceData(
        term="HK262",
        active_term="HK261",
        courses=(
            WorkspaceCourse(code="CO2017", name="HĐH", credits=3),
            WorkspaceCourse(code="IM1003", name="KT đại cương", credits=3, outside_ctdt=True),
            WorkspaceCourse(code="GE1013", name="KH trái đất", credits=4, outside_ctdt=True),
            WorkspaceCourse(code="SP1007", name="PL đại cương", credits=2, outside_ctdt=True),
        ),
        grades=(Grade(code="SP1007", letter="A", score=9.0),),
        sections=(
            WorkspaceSection(
                code="CO2017",
                group="L01",
                registered=10,
                capacity=40,
                slots=(WorkspaceSlot(day=2, start=2, end=4, room="H6-201", campus="CS2"),),
            ),
            WorkspaceSection(
                code="IM1003",
                group="L01",
                registered=10,
                capacity=40,
                slots=(WorkspaceSlot(day=3, start=2, end=4, room="H1-101", campus="CS2"),),
            ),
            WorkspaceSection(
                code="SP1007",
                group="L01",
                registered=10,
                capacity=40,
                slots=(WorkspaceSlot(day=4, start=2, end=4, room="H1-102", campus="CS2"),),
            ),
        ),
        scan_audit=ScanAudit(source_mode="mybk_live_credentials", read_only_verified=True),
    )
    st.load_workspace(ws_live, expected_auth_gen=st.session_runner._auth_generation)
    st.mybk_storage_state = {
        "cookies": [{"name": "TGC", "value": "ok", "domain": "sso.hcmut.edu.vn"}],
        "origins": [],
    }
    st._last_username_norm = "2410001"

    import time

    def _wait_scan_done() -> None:
        deadline = time.monotonic() + 5.0
        while st.scan_status == "running" and time.monotonic() < deadline:
            time.sleep(0.02)

    st.start_scan(mode="session")
    _wait_scan_done()
    assert st.scan_status == "done"
    assert captured_extras[-1] == ("IM1003",)

    # Restore ws_live for different-user test
    st.load_workspace(ws_live, expected_auth_gen=st.session_runner._auth_generation)
    st._last_username_norm = "2410001"
    st.start_scan(mode="credentials", username="2419999", password="pw")
    _wait_scan_done()
    assert st.scan_status == "done"
    assert captured_extras[-1] == ()

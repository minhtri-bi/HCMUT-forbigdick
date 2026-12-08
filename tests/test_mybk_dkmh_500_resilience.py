"""Focused unit tests for MyBK Stage-4 DKMH HTTP 500 resilience, Struts2 re-prime, and cache isolation."""

from __future__ import annotations

import io
import json
from http.client import HTTPMessage
from typing import Any
from urllib.error import HTTPError
from urllib.parse import parse_qs
from urllib.request import HTTPCookieProcessor, HTTPSHandler, Request, build_opener
from urllib.response import addinfourl

import pytest

from hcmut_planner import mybk_scanner
from hcmut_planner.mybk_scanner import (
    ScanProgress,
    _AimdConcurrencyController,
    _make_dkmh_http_caller,
    _ReadOnlyHttpClient,
    _ReadOnlyRedirectHandler,
    _scan_mybk_via_http,
    clear_shared_dkmh_cache,
)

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
            path = mybk_scanner.urlsplit(req.full_url).path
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
            path = mybk_scanner.urlsplit(req.full_url).path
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
                path = mybk_scanner.urlsplit(req.full_url).path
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
            path = mybk_scanner.urlsplit(req.full_url).path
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
            path = mybk_scanner.urlsplit(req.full_url).path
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
        return 200, mybk_scanner.URL_DKMH, _FORM_HTML

    monkeypatch.setattr(mybk_scanner, "_cas_login_via_http", _fake_cas_login)

    class _Handler(HTTPSHandler):
        def https_open(self, req: Request) -> Any:
            path = mybk_scanner.urlsplit(req.full_url).path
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
    monkeypatch.setattr(mybk_scanner, "_dkmh_http_worker_count", lambda _http: 2)
    monkeypatch.setattr(mybk_scanner, "load_local_khmt_enrichment", lambda _r: {})
    monkeypatch.setattr(mybk_scanner, "match_program_for_workspace", lambda *_a, **_kw: None)
    # Sparse CTĐT (<10 courses, non-catalog ZZ codes so is_sparse_ctdt=True) across ZZ20/ZZ21 -> adaptive 3-char 'ZZ2'
    monkeypatch.setattr(
        mybk_scanner,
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
                    "ZZ2003": mybk_scanner.WorkspaceCourse(
                        code="ZZ2003", name="Môn 2003", credits=4
                    ),
                    "ZZ2017": mybk_scanner.WorkspaceCourse(
                        code="ZZ2017", name="Môn 2017", credits=3
                    ),
                    "ZZ2105": mybk_scanner.WorkspaceCourse(
                        code="ZZ2105", name="Môn 2105", credits=3
                    ),
                },
                "grades": {
                    "LA1003": mybk_scanner.Grade(code="LA1003", letter="MT", score=None),
                    "LA1005": mybk_scanner.Grade(code="LA1005", letter="MT", score=None),
                    "LA1007": mybk_scanner.Grade(code="LA1007", letter="MT", score=None),
                    "LA1009": mybk_scanner.Grade(code="LA1009", letter="MT", score=None),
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
    lock = mybk_scanner.threading.Lock()

    class _FallbackSplitHandler(HTTPSHandler):
        def https_open(self, req: Request) -> Any:
            path = mybk_scanner.urlsplit(req.full_url).path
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

"""HTTP scan flow, CAS recovery, and student record parsing."""

from __future__ import annotations

import io
import json
import re
from http.client import HTTPMessage
from http.cookiejar import CookieJar
from typing import Any
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPCookieProcessor, HTTPSHandler, Request, build_opener
from urllib.response import addinfourl

import pytest
from hk262_scenarios import _make_full_pure_http_mybk_opener

from hcmut_planner.mybk import http_client as mybk_http_client
from hcmut_planner.mybk import scanner as mybk_scanner_mod
from hcmut_planner.mybk import security as mybk_security
from hcmut_planner.mybk.http_client import (
    ScanProgress,
    _ReadOnlyHttpClient,
    _ReadOnlyRedirectHandler,
    clear_shared_dkmh_cache,
)
from hcmut_planner.mybk.scanner import scan_mybk_readonly
from hcmut_planner.mybk.security import URL_DKMH, has_valid_mybk_cookies


@pytest.fixture(autouse=True)
def _reset_shared_dkmh_cache():
    clear_shared_dkmh_cache()
    yield
    clear_shared_dkmh_cache()


def test_pure_http_allowlist_for_app_and_api_endpoints():
    """Exact positive read-only allowlist covers /app/, /api/, /dkmh/, and CAS login only."""
    check = mybk_http_client._is_http_client_request_allowed

    # Allowed exact /app/ GETs
    for path in mybk_security.ALLOWED_MYBK_APP_GET:
        assert check("GET", f"https://mybk.hcmut.edu.vn{path}") is True
        assert check("POST", f"https://mybk.hcmut.edu.vn{path}") is False
        assert check("GET", f"http://mybk.hcmut.edu.vn{path}") is False

    # Allowed exact /api/ GETs & POSTs
    for path in mybk_security.ALLOWED_MYBK_API_GET:
        assert check("GET", f"https://mybk.hcmut.edu.vn{path}?semesterYear=20261") is True
        assert check("POST", f"https://mybk.hcmut.edu.vn{path}") is False
        assert check("GET", f"http://mybk.hcmut.edu.vn{path}") is False

    for path in mybk_security.ALLOWED_MYBK_API_POST:
        assert check("POST", f"https://mybk.hcmut.edu.vn{path}") is True
        assert check("GET", f"https://mybk.hcmut.edu.vn{path}") is False
        assert check("POST", f"http://mybk.hcmut.edu.vn{path}") is False

    # Allowed CAS login GET & POST only
    assert (
        check(
            "GET",
            "https://sso.hcmut.edu.vn/cas/login?service=https%3A%2F%2Fmybk.hcmut.edu.vn%2Fdkmh%2FdangKyMonHocForm.action",
        )
        is True
    )
    assert check("POST", "https://sso.hcmut.edu.vn/cas/login") is True
    assert check("POST", "https://sso.hcmut.edu.vn/cas/logout") is False
    assert check("POST", "http://sso.hcmut.edu.vn/cas/login") is False

    # Allowed /app/* read-only GETs (without mutation keywords); POST /app/* strictly blocked
    assert check("GET", "https://mybk.hcmut.edu.vn/app/home") is True
    assert check("GET", "https://mybk.hcmut.edu.vn/app/sinh-vien/thong-tin") is True

    # Blocked unlisted / mutation / refresh endpoints
    blocked_cases = [
        ("POST", "https://mybk.hcmut.edu.vn/api/share/ket-qua-hoc-tap/refreshGrades"),
        ("POST", "https://mybk.hcmut.edu.vn/api/share/ket-qua-hoc-tap/refreshCurriculum"),
        ("GET", "https://mybk.hcmut.edu.vn/api/v1/student/refreshGrades"),
        ("GET", "https://mybk.hcmut.edu.vn/api/v1/student/unlisted"),
        ("POST", "https://mybk.hcmut.edu.vn/api/v1/student/update"),
        ("GET", "https://mybk.hcmut.edu.vn/app/dang-ky"),
        ("POST", "https://mybk.hcmut.edu.vn/app/login"),
        ("POST", "https://mybk.hcmut.edu.vn/dkmh/dangKyMonHoc.action"),
        ("GET", "https://evil.example.com/api/v1/student/get-student-info"),
    ]
    prog = ScanProgress()
    client = _ReadOnlyHttpClient({"cookies": [], "origins": []}, prog=prog)
    try:
        for method, url in blocked_cases:
            assert check(method, url) is False, f"Expected blocked: {method} {url}"
            with pytest.raises(ValueError, match="chỉ đọc"):
                client.request(method, url)
        assert prog.blocked_requests == len(blocked_cases)
    finally:
        client.close()


def test_pure_http_full_scan_credentials_session_and_tkb_only_zero_playwright(
    monkeypatch: pytest.MonkeyPatch,
):
    """Credentials, session, and tkb_only scans run 100% over pure HTTP with 0 Playwright."""

    def _forbid_playwright():
        raise AssertionError("Playwright must NEVER be launched for credentials/session HTTP scans")

    monkeypatch.setattr(mybk_scanner_mod, "sync_playwright", _forbid_playwright)

    calls: list[tuple[str, str]] = []
    real_client_cls = _ReadOnlyHttpClient

    def _patched_client(storage_state, *, prog=None, timeout=15.0, opener=None):
        c = real_client_cls(storage_state, prog=prog, timeout=timeout)
        c._opener = _make_full_pure_http_mybk_opener(c.jar, prog or ScanProgress(), calls_log=calls)
        return c

    monkeypatch.setattr(mybk_scanner_mod, "_ReadOnlyHttpClient", _patched_client)

    # 1. Full credentials scan
    sess_out: dict[str, object] = {}
    ws_cred = scan_mybk_readonly(
        mode="credentials",
        username="sv2510001",
        password="secret_pw",
        session_out=sess_out,
    )
    assert ws_cred.scan_audit.source_mode == "mybk_live_credentials"
    assert ws_cred.scan_audit.read_only_verified is True
    assert ws_cred.scan_audit.blocked_requests == 0
    assert any("HTTP trực tiếp (0 Chromium)" in n for n in ws_cred.scan_audit.notes)
    assert ws_cred.student_class == "MT25KH01"
    assert ws_cred.gpa_4 == pytest.approx(3.45)
    assert ws_cred.gpa_10 == pytest.approx(8.2)
    assert ws_cred.active_term == "20261"
    assert "CO2013" in ws_cred.active
    assert len(ws_cred.current_tkb_rows) == 1
    assert ws_cred.current_tkb_rows[0].room == "H6-202"
    grades_by_code = {g.code: g for g in ws_cred.grades}
    assert grades_by_code["CO1005"].letter == "A"
    assert grades_by_code["MT1003"].letter == "B+"
    assert any(s.code == "CO2017" and s.registered == 32 for s in ws_cred.sections)
    assert any(s.code == "CO3029" and s.registered == 50 for s in ws_cred.sections)
    assert has_valid_mybk_cookies(sess_out)

    # 2. Full session scan reusing captured RAM cookies
    sess_out2: dict[str, object] = {}
    ws_sess = scan_mybk_readonly(
        mode="session",
        storage_state=sess_out,
        session_out=sess_out2,
    )
    assert ws_sess.scan_audit.source_mode == "mybk_live_session"
    assert ws_sess.student_class == "MT25KH01"
    assert len(ws_sess.current_tkb_rows) == 1
    assert any(s.code == "CO2017" for s in ws_sess.sections)

    # 3. TKB-only scan via pure HTTP
    ws_tkb = scan_mybk_readonly(
        mode="session",
        storage_state=sess_out,
        tkb_only=True,
    )
    assert ws_tkb.scan_audit.source_mode == "mybk_tkb_session"
    assert any("HTTP trực tiếp (0 Chromium)" in n for n in ws_tkb.scan_audit.notes)
    assert ws_tkb.active_term == "20261"
    assert len(ws_tkb.current_tkb_rows) == 1
    assert ws_tkb.current_tkb_rows[0].code == "CO2013"

    # 4. Bad credentials raises clear Vietnamese SSO error without leaking password
    with pytest.raises(ValueError, match="Sai mật khẩu"):
        scan_mybk_readonly(mode="credentials", username="sv2510001", password="wrong_password")


def test_pure_http_html_fallback_when_hid_token_missing_or_ctdt_api_pending(
    monkeypatch: pytest.MonkeyPatch,
):
    """Falls back cleanly to server-rendered HTML when hid_Token is absent or CTĐT API is pending."""

    def _forbid_playwright():
        raise AssertionError("Playwright must not be launched on HTML fallback")

    monkeypatch.setattr(mybk_scanner_mod, "sync_playwright", _forbid_playwright)
    real_client_cls = _ReadOnlyHttpClient

    # Case A: hid_Token missing on /app/ -> falls back to GET URL_CTDT & GET URL_TKB
    calls_a: list[tuple[str, str]] = []

    def _patched_no_token(storage_state, *, prog=None, timeout=15.0, opener=None):
        c = real_client_cls(storage_state, prog=prog, timeout=timeout)
        c._opener = _make_full_pure_http_mybk_opener(
            c.jar, prog or ScanProgress(), include_hid_token=False, calls_log=calls_a
        )
        return c

    monkeypatch.setattr(mybk_scanner_mod, "_ReadOnlyHttpClient", _patched_no_token)
    ws_a = scan_mybk_readonly(mode="credentials", username="sv2510001", password="secret_pw")
    paths_a = [p for _m, p in calls_a]
    assert "/app/sinh-vien/ket-qua-hoc-tap/chuong-trinh-dao-tao" in paths_a
    assert "/app/he-thong-quan-ly/sinh-vien/tkb" in paths_a
    assert ws_a.student_class == "MT24KH01"
    assert any(g.code == "CO1005" and g.letter == "A" for g in ws_a.grades)
    assert len(ws_a.current_tkb_rows) == 1
    assert ws_a.current_tkb_rows[0].code == "CO2013"

    # Case B: hid_Token present, but CTĐT API returns [{"msg": "pending"}] -> triggers HTML CTĐT fallback
    calls_b: list[tuple[str, str]] = []

    def _patched_pending(storage_state, *, prog=None, timeout=15.0, opener=None):
        c = real_client_cls(storage_state, prog=prog, timeout=timeout)
        c._opener = _make_full_pure_http_mybk_opener(
            c.jar,
            prog or ScanProgress(),
            include_hid_token=True,
            ctdt_api_pending=True,
            calls_log=calls_b,
        )
        return c

    monkeypatch.setattr(mybk_scanner_mod, "_ReadOnlyHttpClient", _patched_pending)
    ws_b = scan_mybk_readonly(mode="credentials", username="sv2510001", password="secret_pw")
    paths_b = [p for _m, p in calls_b]
    assert "/api/share/ket-qua-hoc-tap/danh-sach-mon-hoc-ctdt/v2" in paths_b
    assert "/app/sinh-vien/ket-qua-hoc-tap/chuong-trinh-dao-tao" in paths_b
    # Layer B HTML merges CO1005 without wiping Layer A MT1003 or API GPA 3.45
    assert any(g.code == "CO1005" and g.letter == "A" for g in ws_b.grades)
    assert any(g.code == "MT1003" and g.letter == "B+" for g in ws_b.grades)
    assert ws_b.gpa_4 == pytest.approx(3.45)


def test_pure_http_full_scan_handles_app_http_redirect_query_params_and_stage4_refresh(
    monkeypatch: pytest.MonkeyPatch,
):
    """Full scan upgrades /app/ http:// 302s, sends exact API query params + empty POST body, refreshes DKMH, probes dots sequentially."""

    def _forbid_playwright():
        raise AssertionError("Playwright must not be launched in pure-HTTP scan")

    monkeypatch.setattr(mybk_scanner_mod, "sync_playwright", _forbid_playwright)

    trace: list[tuple[str, str, str, bytes, str]] = []
    probed_hk_order: list[str] = []
    token_val = "jwt-prod-token-777"

    cas_form_html = (
        '<form id="fm1" action="/cas/login" method="post">'
        '<input type="hidden" name="lt" value="LT-PROD"/>'
        '<input type="hidden" name="_eventId" value="submit"/>'
        '<input name="username"/><input name="password" type="password"/></form>'
    )
    app_html = f'<html><body><input id="hid_Token" value="{token_val}"/></body></html>'
    form_html = (
        "<table>"
        "<tr onclick='getDanhSachDotDK(this, 710)'><td>Học kỳ 2 (HK262)</td></tr>"
        "<tr onclick='getDanhSachDotDK(this, 709)'><td>Học kỳ 1 (HK261)</td></tr>"
        "<tr onclick='getDanhSachDotDK(this, 708)'><td>Học kỳ 3 (HK253)</td></tr>"
        "<tr onclick='getDanhSachDotDK(this, 707)'><td>Học kỳ 2 (HK252)</td></tr>"
        "<tr onclick='getDanhSachDotDK(this, 706)'><td>Học kỳ 1 (HK251)</td></tr>"
        "</table>"
    )
    dot_html = (
        "<table><tr onclick=\"getLichDangKyByDotDKId(this, 901, 555, false, '')\">"
        "<td>HK262_D2 Đợt 2</td><td>12/12/2026 08:00 - 15/12/2026 17:00</td></tr></table>"
    )
    lich_html = "<div>12/12/2026 08:00 đến 15/12/2026 17:00</div>"
    ketqua_html = (
        '<div class="panel"><div class="panel-title">CO2017 - Hệ điều hành</div>'
        "<table><tr><td>A01</td><td>3</td></tr></table></div>"
    )
    search_html = (
        "<table>"
        "<tr onclick='getThongTinNhomLopMonHoc(this, 1001)'><td>1</td><td>CO2017</td><td>Hệ điều hành</td><td>3</td></tr>"
        "</table>"
    )
    sec_co2017 = (
        '<table class="gridTable">'
        "<tr><td>A01</td><td>25/40</td><td>3</td><td>x</td><td>x</td><td>x</td><td>x</td><td>Mở</td></tr>"
        "<tr><td colspan='8'><table><tr><td>Thứ 2</td><td>2-4</td><td>H6-201</td><td>CS2</td><td>GV</td><td>1-15</td></tr></table></td></tr>"
        "</table>"
    )

    def _resp(
        url: str,
        status: int,
        body: str,
        *,
        ctype: str = "text/html; charset=utf-8",
        extra_headers: list[tuple[str, str]] | None = None,
    ):
        hdrs = HTTPMessage()
        hdrs["Content-Type"] = ctype
        for k, v in extra_headers or []:
            hdrs.add_header(k, v)
        r = addinfourl(io.BytesIO(body.encode("utf-8")), hdrs, url, code=status)
        r.msg = "OK" if status == 200 else ("Found" if status == 302 else "Error")
        return r

    def _json_resp(url: str, payload: object):
        return _resp(
            url,
            200,
            json.dumps(payload, ensure_ascii=False),
            ctype="application/json; charset=utf-8",
        )

    def _make_prod_opener(jar: CookieJar, prog: ScanProgress):
        class _ProdStubHandler(HTTPSHandler):
            def https_open(self, req: Request):
                url = req.full_url
                method = req.get_method().upper()
                parts = urlsplit(url)
                assert parts.scheme == "https", f"Plaintext HTTP must never hit wire: {url}"
                raw_body = req.data if isinstance(req.data, bytes) else b""
                ctype_in = req.get_header("Content-type") or ""
                trace.append((method, parts.path, parts.query, raw_body, ctype_in))
                body_str = raw_body.decode("utf-8", errors="replace")

                if parts.netloc == "sso.hcmut.edu.vn" and parts.path == "/cas/login":
                    if method == "POST":
                        return _resp(
                            url,
                            302,
                            "",
                            extra_headers=[
                                ("Set-Cookie", "TGC=TGC-PROD; Path=/cas; HttpOnly; Secure"),
                                ("Location", f"{URL_DKMH}?ticket=ST-DKMH-1"),
                            ],
                        )
                    return _resp(url, 200, cas_form_html)

                # Simulate MyBK Spring Boot reverse-proxy emitting http:// Location on /app/ redirects!
                if parts.netloc == "mybk.hcmut.edu.vn" and parts.path == "/app/login":
                    return _resp(
                        url,
                        302,
                        "",
                        extra_headers=[
                            ("Location", "http://mybk.hcmut.edu.vn/app/login/cas?ticket=ST-APP-1")
                        ],
                    )
                if parts.netloc == "mybk.hcmut.edu.vn" and parts.path == "/app/login/cas":
                    return _resp(
                        url,
                        302,
                        "",
                        extra_headers=[
                            ("Set-Cookie", "MYBK_APP=APP-PROD; Path=/; HttpOnly; Secure"),
                            ("Location", "http://mybk.hcmut.edu.vn/app/"),
                        ],
                    )
                if parts.netloc == "mybk.hcmut.edu.vn" and parts.path == "/app/":
                    return _resp(url, 200, app_html)

                if parts.path == "/api/v1/student/get-student-info":
                    return _json_resp(
                        url, {"code": "200", "data": {"id": 42, "classCode": "MT25KH01"}}
                    )
                if parts.path == "/api/share/ket-qua-hoc-tap/thong-tin-mo-ta-ctdt/v2":
                    assert "tuychon=VIEWONLINE" in parts.query
                    assert raw_body == b""
                    assert "application/json" not in ctype_in.lower()
                    return _json_resp(
                        url,
                        {
                            "code": "200",
                            "data": {
                                "tenctdt": "Khoa học Máy tính - DH_MT_7480101_2024",
                                "sotctl": "60/128",
                                "tbtlhe4": 3.5,
                                "tbtlhe10": 8.3,
                            },
                        },
                    )
                if parts.path == "/api/share/ket-qua-hoc-tap/danh-sach-mon-hoc-ctdt/v2":
                    assert raw_body == b""
                    assert "application/json" not in ctype_in.lower()
                    return _json_resp(
                        url,
                        {
                            "code": "200",
                            "data": [
                                {
                                    "mamonhoc": "CO2017",
                                    "tenmonhoc": "Hệ điều hành",
                                    "sotc": 3,
                                    "diemchu": "",
                                    "diemso": None,
                                }
                            ],
                        },
                    )
                if parts.path == "/api/share/ket-qua-hoc-tap/danh-sach-diem-hoc-ky-mon-hoc/v2":
                    assert (
                        "tuychon=BANGDIEM_MONHOC" in parts.query
                        or "tuychon=BANGDIEM_HOCKY" in parts.query
                    )
                    assert raw_body == b""
                    assert "application/json" not in ctype_in.lower()
                    return _json_resp(url, {"code": "200", "data": []})
                if parts.path == "/api/v1/semester-year/short":
                    return _json_resp(
                        url, {"code": "200", "data": [{"semesterYear": "20261", "isCurrent": True}]}
                    )
                if parts.path == "/api/v1/student/schedule":
                    return _json_resp(url, {"code": "200", "data": []})

                if parts.path == "/dkmh/dangKyMonHocForm.action":
                    if "ticket=ST-DKMH-1" in parts.query:
                        return _resp(
                            url,
                            302,
                            "",
                            extra_headers=[
                                ("Set-Cookie", "JSESSIONID=JSESS-PROD; Path=/; HttpOnly; Secure"),
                                ("Location", URL_DKMH),
                            ],
                        )
                    return _resp(url, 200, form_html)

                if parts.path == "/dkmh/getDanhSachDotDK.action":
                    m_hk = re.search(r"hocKyId=(\d+)", body_str)
                    hk_val = m_hk.group(1) if m_hk else ""
                    probed_hk_order.append(hk_val)
                    return _resp(url, 200, dot_html if hk_val == "710" else "<table></table>")
                if parts.path == "/dkmh/ketQuaDangKyView.action":
                    return _resp(url, 200, "<div>ok</div>")
                if parts.path == "/dkmh/getLichDangKy.action":
                    return _resp(url, 200, lich_html)
                if parts.path == "/dkmh/getDanhSachMonHocDangKy.action":
                    return _resp(url, 200, "<div>ok</div>")
                if parts.path == "/dkmh/getKetQuaDangKy.action":
                    return _resp(url, 200, ketqua_html)
                if parts.path == "/dkmh/searchMonHocDangKy.action":
                    return _resp(url, 200, search_html)
                if parts.path == "/dkmh/getThongTinNhomLopMonHoc.action":
                    return _resp(url, 200, sec_co2017)
                return _resp(url, 404, "not found")

        return build_opener(
            HTTPCookieProcessor(jar),
            _ReadOnlyRedirectHandler(prog=prog),
            _ProdStubHandler(),
        )

    real_client_cls = _ReadOnlyHttpClient

    def _patched_client(storage_state, *, prog=None, timeout=15.0, opener=None):
        c = real_client_cls(storage_state, prog=prog, timeout=timeout)
        c._opener = _make_prod_opener(c.jar, prog or ScanProgress())
        return c

    monkeypatch.setattr(mybk_scanner_mod, "_ReadOnlyHttpClient", _patched_client)

    ws = scan_mybk_readonly(mode="credentials", username="sv_prod", password="pw_prod")
    assert ws.scan_audit.blocked_requests == 0
    assert ws.student_class == "MT25KH01"
    assert ws.gpa_4 == pytest.approx(3.5)
    assert ws.dot_dk_name == "HK262_D2"
    assert any(s.code == "CO2017" and s.registered == 25 for s in ws.sections)

    # Verify Stage 4 refreshes DKMH form (GET /dkmh/dangKyMonHocForm.action after Stage 2-3 /api/ calls)
    paths_only = [p for _m, p, _q, _b, _c in trace]
    last_api_idx = max(i for i, p in enumerate(paths_only) if p.startswith("/api/"))
    dkmh_get_indices = [
        i
        for i, (m, p, _q, _b, _c) in enumerate(trace)
        if m == "GET" and p == "/dkmh/dangKyMonHocForm.action"
    ]
    assert dkmh_get_indices
    assert any(i > last_api_idx for i in dkmh_get_indices)

    # Sequential probe in descending hk_id order stops immediately once newest open dot is found
    assert probed_hk_order == ["710"]


def test_app_cas_relogin_fallback_in_credentials_mode_and_diag_note(
    monkeypatch: pytest.MonkeyPatch,
):
    """When /app/login?type=cas lands on SSO login form in credentials mode, re-auths /app/ cleanly and scrubs creds."""

    def _forbid_playwright():
        raise AssertionError("Playwright must not be launched")

    monkeypatch.setattr(mybk_scanner_mod, "sync_playwright", _forbid_playwright)

    jwt_tok = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJzdjEifQ.sig_part_123456"
    cas_posts: list[str] = []
    app_authed = {"ok": False}

    cas_form = (
        '<form id="fm1" action="/cas/login" method="post">'
        '<input type="hidden" name="lt" value="LT-APP"/>'
        '<input type="hidden" name="_eventId" value="submit"/>'
        '<input name="username"/><input name="password" type="password"/></form>'
    )
    app_html_inline_js = f"<script>const headers = {{Authorization: 'Bearer {jwt_tok}'}};</script>"
    form_html = (
        "<table><tr onclick='getDanhSachDotDK(this, 710)'><td>Học kỳ 2 (HK262)</td></tr></table>"
    )
    dot_html = (
        "<table><tr onclick=\"getLichDangKyByDotDKId(this, 901, 555, false, '')\">"
        "<td>HK262_D2 Đợt 2</td><td>12/12/2026 08:00 - 15/12/2026 17:00</td></tr></table>"
    )
    search_html = "<table><tr onclick='getThongTinNhomLopMonHoc(this, 1001)'><td>1</td><td>CO2017</td><td>HĐH</td><td>3</td></tr></table>"
    sec_html = (
        '<table class="gridTable">'
        "<tr><td>A01</td><td>20/40</td><td>3</td><td>x</td><td>x</td><td>x</td><td>x</td><td>Mở</td></tr>"
        "<tr><td colspan='8'><table><tr><td>Thứ 2</td><td>2-4</td><td>H6-201</td><td>CS2</td><td>GV</td><td>1-15</td></tr></table></td></tr>"
        "</table>"
    )

    def _resp(
        url: str,
        status: int,
        body: str,
        *,
        ctype: str = "text/html; charset=utf-8",
        extra_headers: list[tuple[str, str]] | None = None,
    ):
        hdrs = HTTPMessage()
        hdrs["Content-Type"] = ctype
        for k, v in extra_headers or []:
            hdrs.add_header(k, v)
        r = addinfourl(io.BytesIO(body.encode("utf-8")), hdrs, url, code=status)
        r.msg = "OK" if status == 200 else "Found"
        return r

    def _json_resp(url: str, payload: object):
        return _resp(
            url,
            200,
            json.dumps(payload, ensure_ascii=False),
            ctype="application/json; charset=utf-8",
        )

    real_client_cls = _ReadOnlyHttpClient

    def _patched_client(storage_state, *, prog=None, timeout=15.0, opener=None):
        c = real_client_cls(storage_state, prog=prog, timeout=timeout)

        class _Handler(HTTPSHandler):
            def https_open(self, req: Request):
                url = req.full_url
                method = req.get_method().upper()
                parts = urlsplit(url)
                body_str = (req.data or b"").decode("utf-8") if isinstance(req.data, bytes) else ""

                if parts.netloc == "sso.hcmut.edu.vn" and parts.path == "/cas/login":
                    if method == "POST":
                        cas_posts.append(parts.query)
                        assert "username=sv_relogin" in body_str
                        assert "password=pw_relogin_secret" in body_str
                        if "app" in parts.query:
                            app_authed["ok"] = True
                            return _resp(
                                url,
                                302,
                                "",
                                extra_headers=[
                                    ("Set-Cookie", "SESSION=APP-SESS-2; Path=/; HttpOnly; Secure"),
                                    ("Location", "https://mybk.hcmut.edu.vn/app/"),
                                ],
                            )
                        return _resp(
                            url,
                            302,
                            "",
                            extra_headers=[
                                ("Set-Cookie", "JSESSIONID=DKMH-SESS-1; Path=/; HttpOnly; Secure"),
                                ("Location", URL_DKMH),
                            ],
                        )
                    return _resp(url, 200, cas_form)

                if parts.path == "/dkmh/dangKyMonHocForm.action":
                    if not cas_posts:
                        return _resp(
                            url,
                            302,
                            "",
                            extra_headers=[
                                (
                                    "Location",
                                    "https://sso.hcmut.edu.vn/cas/login?service=https%3A%2F%2Fmybk.hcmut.edu.vn%2Fdkmh%2FdangKyMonHocForm.action",
                                )
                            ],
                        )
                    return _resp(url, 200, form_html)

                if parts.path == "/app/login":
                    if not app_authed["ok"]:
                        # Simulate TGC not auto-authenticating /app/ -> bounce to CAS login form
                        return _resp(
                            url,
                            302,
                            "",
                            extra_headers=[
                                (
                                    "Location",
                                    "https://sso.hcmut.edu.vn/cas/login?service=https%3A%2F%2Fmybk.hcmut.edu.vn%2Fapp%2Flogin%3Ftype%3Dcas",
                                )
                            ],
                        )
                    return _resp(url, 200, app_html_inline_js)

                if parts.path == "/app/":
                    return _resp(url, 200, app_html_inline_js)

                if parts.path.startswith("/api/"):
                    assert (req.get_header("Authorization") or "") == f"Bearer {jwt_tok}"
                    if parts.path == "/api/v1/student/get-student-info":
                        return _json_resp(
                            url, {"code": "200", "data": {"id": 10, "classCode": "MT25KH02"}}
                        )
                    if parts.path == "/api/share/ket-qua-hoc-tap/thong-tin-mo-ta-ctdt/v2":
                        return _json_resp(
                            url,
                            {
                                "code": "200",
                                "data": {
                                    "tenctdt": "Khoa học Máy tính - DH_MT_7480101_2024",
                                    "sotctl": "64/128",
                                    "tbtlhe4": 3.62,
                                    "tbtlhe10": 8.5,
                                },
                            },
                        )
                    if parts.path == "/api/share/ket-qua-hoc-tap/danh-sach-mon-hoc-ctdt/v2":
                        return _json_resp(
                            url,
                            {
                                "code": "200",
                                "data": [
                                    {
                                        "mamonhoc": "CO2017",
                                        "tenmonhoc": "Hệ điều hành",
                                        "sotc": 3,
                                        "diemchu": "",
                                        "diemso": None,
                                    }
                                ],
                            },
                        )
                    if parts.path == "/api/share/ket-qua-hoc-tap/danh-sach-diem-hoc-ky-mon-hoc/v2":
                        return _json_resp(url, {"code": "200", "data": []})
                    if parts.path == "/api/v1/semester-year/short":
                        return _json_resp(
                            url,
                            {"code": "200", "data": [{"semesterYear": "20261", "isCurrent": True}]},
                        )
                    if parts.path == "/api/v1/student/schedule":
                        return _json_resp(
                            url,
                            {
                                "code": "200",
                                "data": [
                                    {
                                        "subject": {
                                            "code": "CO2013",
                                            "nameVi": "Hệ CSDL",
                                            "numOfCredits": 4,
                                        },
                                        "classGroup": "A01",
                                        "dayOfWeek": 2,
                                        "startTime": "07:00",
                                        "endTime": "09:50",
                                        "room": {
                                            "code": "H6-201",
                                            "building": {"campus": {"code": "CS2"}},
                                        },
                                        "weekSeriesDisplay": "1|2|3|4|5",
                                    }
                                ],
                            },
                        )

                if parts.path == "/dkmh/getDanhSachDotDK.action":
                    return _resp(url, 200, dot_html)
                if parts.path in {
                    "/dkmh/ketQuaDangKyView.action",
                    "/dkmh/getDanhSachMonHocDangKy.action",
                    "/dkmh/getKetQuaDangKy.action",
                }:
                    return _resp(url, 200, "<div>ok</div>")
                if parts.path == "/dkmh/getLichDangKy.action":
                    return _resp(url, 200, "<div>12/12/2026 08:00 đến 15/12/2026 17:00</div>")
                if parts.path == "/dkmh/searchMonHocDangKy.action":
                    return _resp(url, 200, search_html)
                if parts.path == "/dkmh/getThongTinNhomLopMonHoc.action":
                    return _resp(url, 200, sec_html)
                return _resp(url, 404, "not found")

        c._opener = build_opener(
            HTTPCookieProcessor(c.jar),
            _ReadOnlyRedirectHandler(prog=prog),
            _Handler(),
        )
        return c

    monkeypatch.setattr(mybk_scanner_mod, "_ReadOnlyHttpClient", _patched_client)

    ws = scan_mybk_readonly(
        mode="credentials",
        username="sv_relogin",
        password="pw_relogin_secret",
    )
    assert len(cas_posts) == 2
    assert ws.student_class == "MT25KH02"
    assert ws.gpa_4 == pytest.approx(3.62)
    assert len(ws.current_tkb_rows) == 1
    assert any("MyBK /app/: path=/app/, token=ok, info=ok" in n for n in ws.scan_audit.notes)
    # Zero PII/secret leakage in ScanAudit notes
    notes_joined = " ".join(ws.scan_audit.notes)
    assert "sv_relogin" not in notes_joined
    assert "pw_relogin_secret" not in notes_joined
    assert jwt_tok not in notes_joined


def test_app_cas_bounce_via_http_port80_my_homeso_and_app_login(
    monkeypatch: pytest.MonkeyPatch,
):
    """Handles http://mybk.hcmut.edu.vn:80/my/homeSSO.action -> /app/login -> /app/ bounce with 0 blocks."""
    prog = ScanProgress()
    handler = _ReadOnlyRedirectHandler(prog=prog)
    r_up = handler.redirect_request(
        Request(mybk_security.URL_APP_CAS_LOGIN, method="GET"),
        io.BytesIO(b""),
        302,
        "Found",
        HTTPMessage(),
        "http://mybk.hcmut.edu.vn:80/my/homeSSO.action?ticket=ST-9",
    )
    assert r_up is not None
    assert r_up.full_url == "https://mybk.hcmut.edu.vn/my/homeSSO.action?ticket=ST-9"
    assert prog.blocked_requests == 0

    # End-to-end bounce inside _fetch_ctdt_and_tkb_via_http
    bounce_step = {"app_login_hits": 0}
    token_val = "jwt-bounce-token-555"

    def _resp(
        url: str,
        status: int,
        body: str,
        *,
        ctype: str = "text/html; charset=utf-8",
        extra_headers: list[tuple[str, str]] | None = None,
    ):
        hdrs = HTTPMessage()
        hdrs["Content-Type"] = ctype
        for k, v in extra_headers or []:
            hdrs.add_header(k, v)
        r = addinfourl(io.BytesIO(body.encode("utf-8")), hdrs, url, code=status)
        r.msg = "OK" if status == 200 else "Found"
        return r

    c_prog = ScanProgress()
    client = _ReadOnlyHttpClient(
        {"cookies": [{"name": "TGC", "value": "ok"}], "origins": []}, prog=c_prog
    )

    class _BounceHandler(HTTPSHandler):
        def https_open(self, req: Request):
            parts = urlsplit(req.full_url)
            assert parts.scheme == "https"
            if parts.path == "/app/login":
                bounce_step["app_login_hits"] += 1
                if bounce_step["app_login_hits"] == 1:
                    # 1st hit: 302 to http://mybk.hcmut.edu.vn:80/my/homeSSO.action (upgraded to https)
                    return _resp(
                        req.full_url,
                        302,
                        "",
                        extra_headers=[
                            ("Location", "http://mybk.hcmut.edu.vn:80/my/homeSSO.action")
                        ],
                    )
                # 2nd hit: lands on /app/login (un-redirected), triggering GET URL_APP_HOME
                return _resp(req.full_url, 200, "<html><body>Login shell</body></html>")
            if parts.path == "/my/homeSSO.action":
                return _resp(req.full_url, 200, "<html><body>Legacy home</body></html>")
            if parts.path == "/app/":
                return _resp(
                    req.full_url,
                    200,
                    f'<html><body><input id="hid_Token" value="{token_val}"/></body></html>',
                )
            if parts.path == "/api/v1/student/get-student-info":
                return _resp(
                    req.full_url,
                    200,
                    json.dumps({"code": "200", "data": {"id": 7, "classCode": "MT25KH03"}}),
                    ctype="application/json",
                )
            if parts.path == "/api/v1/semester-year/short":
                return _resp(
                    req.full_url,
                    200,
                    json.dumps(
                        {"code": "200", "data": [{"semesterYear": "20261", "isCurrent": True}]}
                    ),
                    ctype="application/json",
                )
            if parts.path == "/api/v1/student/schedule":
                return _resp(
                    req.full_url,
                    200,
                    json.dumps({"code": "200", "data": []}),
                    ctype="application/json",
                )
            return _resp(
                req.full_url, 200, json.dumps({"code": "200", "data": []}), ctype="application/json"
            )

    client._opener = build_opener(
        HTTPCookieProcessor(client.jar),
        _ReadOnlyRedirectHandler(prog=c_prog),
        _BounceHandler(),
    )
    try:
        ctdt_d, tkb_d, diag = mybk_scanner_mod._fetch_ctdt_and_tkb_via_http(
            client,
            mode="session",
            need_ctdt=True,
            need_tkb=True,
            emit=lambda _s, _p, _m: None,
        )
    finally:
        client.close()

    assert c_prog.blocked_requests == 0
    assert bounce_step["app_login_hits"] == 2
    assert ctdt_d["student_class"] == "MT25KH03"
    assert tkb_d["student_class"] == "MT25KH03"
    assert "token=ok" in diag
    assert "info=ok" in diag


def test_isolated_api_fault_tolerance_404_pending_and_bangdiem_hocky():
    """If ctdt_info returns 404 and ctdt_rows is pending, student_info + BANGDIEM_MONHOC + BANGDIEM_HOCKY still populate workspace."""
    token_val = "jwt-iso-token-333"

    def _resp(url: str, status: int, body: str, ctype: str = "application/json; charset=utf-8"):
        hdrs = HTTPMessage()
        hdrs["Content-Type"] = ctype
        r = addinfourl(io.BytesIO(body.encode("utf-8")), hdrs, url, code=status)
        r.msg = "OK" if status == 200 else "Not Found"
        return r

    c_prog = ScanProgress()
    client = _ReadOnlyHttpClient(
        {"cookies": [{"name": "TGC", "value": "ok"}], "origins": []}, prog=c_prog
    )

    class _IsolatedFaultHandler(HTTPSHandler):
        def https_open(self, req: Request):
            parts = urlsplit(req.full_url)
            if parts.path == "/app/login":
                return _resp(
                    req.full_url,
                    200,
                    f'<html><body><input id="hid_Token" value="{token_val}"/></body></html>',
                    ctype="text/html; charset=utf-8",
                )
            if parts.path == "/app/sinh-vien/ket-qua-hoc-tap/chuong-trinh-dao-tao":
                return _resp(
                    req.full_url, 200, "<html><body>SPA shell</body></html>", ctype="text/html"
                )
            if parts.path == "/api/v1/student/get-student-info":
                return _resp(
                    req.full_url,
                    200,
                    json.dumps(
                        {
                            "code": "200",
                            "data": {
                                "id": 11,
                                "classCode": "MT25KH01",
                                "majorName": "Khoa học Máy tính",
                            },
                        }
                    ),
                )
            if parts.path == "/api/share/ket-qua-hoc-tap/thong-tin-mo-ta-ctdt/v2":
                # 404 JSON envelope must return None without crashing or wiping sibling endpoints
                return _resp(req.full_url, 200, json.dumps({"code": "404", "msg": "not found"}))
            if parts.path == "/api/share/ket-qua-hoc-tap/danh-sach-mon-hoc-ctdt/v2":
                return _resp(
                    req.full_url, 200, json.dumps({"code": "200", "data": [{"msg": "pending"}]})
                )
            if parts.path == "/api/share/ket-qua-hoc-tap/danh-sach-diem-hoc-ky-mon-hoc/v2":
                if "BANGDIEM_HOCKY" in parts.query:
                    return _resp(
                        req.full_url,
                        200,
                        json.dumps(
                            {
                                "code": "200",
                                "data": [
                                    {
                                        "maNamHocHocKy": "20241",
                                        "soTCTLChung": 18,
                                        "diemTBTLChung": 7.9,
                                        "diemTBTLChungHe4": 3.2,
                                    },
                                    {
                                        "maNamHocHocKy": "20252",
                                        "soTCTLChung": 56,
                                        "diemTBTLChung": 8.45,
                                        "diemTBTLChungHe4": 3.52,
                                    },
                                ],
                            }
                        ),
                    )
                return _resp(
                    req.full_url,
                    200,
                    json.dumps(
                        {
                            "code": "200",
                            "data": [
                                {
                                    "maMonHoc": "CO1005",
                                    "tenMonHoc": "Nhập môn điện toán",
                                    "soTinChi": 3,
                                    "diemChu": "A",
                                    "diemSo": 8.8,
                                    "diemDat": True,
                                    "maHocKy": "20241",
                                },
                                {
                                    "maMonHoc": "MT1003",
                                    "tenMonHoc": "Giải tích 1",
                                    "soTinChi": 4,
                                    "diemChu": "B+",
                                    "diemSo": 8.1,
                                    "diemDat": True,
                                    "maHocKy": "20241",
                                },
                            ],
                        }
                    ),
                )
            return _resp(req.full_url, 200, json.dumps({"code": "200", "data": []}))

    client._opener = build_opener(
        HTTPCookieProcessor(client.jar),
        _ReadOnlyRedirectHandler(prog=c_prog),
        _IsolatedFaultHandler(),
    )
    try:
        ctdt_d, _tkb_d, diag = mybk_scanner_mod._fetch_ctdt_and_tkb_via_http(
            client,
            mode="session",
            need_ctdt=True,
            need_tkb=False,
            emit=lambda _s, _p, _m: None,
        )
    finally:
        client.close()

    assert ctdt_d["student_class"] == "MT25KH01"
    assert ctdt_d["program_name"] == "Khoa học Máy tính"
    assert ctdt_d["earned_credits"] == 56
    assert ctdt_d["gpa_10"] == pytest.approx(8.45)
    assert ctdt_d["gpa_4"] == pytest.approx(3.52)
    assert set(ctdt_d["grades"]) == {"CO1005", "MT1003"}
    assert "terms=2" in diag
    assert "grades=2" in diag


def test_post_mybk_api_json_retries_with_empty_json_on_415_and_400():
    """_post_mybk_api_json sends empty body first and retries once with {} JSON on HTTP 415/400 only."""
    for fail_code in (415, 400):
        seen_bodies: list[tuple[bytes, str]] = []
        client = _ReadOnlyHttpClient({"cookies": [], "origins": []})

        class _RetryHandler(HTTPSHandler):
            def https_open(self, req: Request, _fc: int = fail_code, _log=seen_bodies):
                raw = req.data if isinstance(req.data, bytes) else b""
                ctype = req.get_header("Content-type") or ""
                _log.append((raw, ctype))
                if len(_log) == 1:
                    raise HTTPError(req.full_url, _fc, "Unsupported/Bad", HTTPMessage(), None)
                hdrs = HTTPMessage()
                hdrs["Content-Type"] = "application/json; charset=utf-8"
                r = addinfourl(
                    io.BytesIO(json.dumps({"code": "200", "data": {"ok": _fc}}).encode("utf-8")),
                    hdrs,
                    req.full_url,
                    code=200,
                )
                r.msg = "OK"
                return r

        client._opener = build_opener(_RetryHandler())
        try:
            res = mybk_http_client._post_mybk_api_json(
                client, mybk_security.URL_API_CTDT_COURSES, bearer_token="tok"
            )
        finally:
            client.close()

        assert res == {"ok": fail_code}
        assert len(seen_bodies) == 2
        assert seen_bodies[0][0] == b""
        assert "application/json" not in seen_bodies[0][1].lower()
        assert seen_bodies[1][0] == b"{}"
        assert "application/json" in seen_bodies[1][1].lower()

    # With student_code: sends JSON-encoded MSSV first, then falls back to b"" and b"{}" on 400/415
    mssv_bodies: list[tuple[bytes, str]] = []
    client_mssv = _ReadOnlyHttpClient({"cookies": [], "origins": []})

    class _MssvFallbackHandler(HTTPSHandler):
        def https_open(self, req: Request):
            raw = req.data if isinstance(req.data, bytes) else b""
            ctype = req.get_header("Content-type") or ""
            mssv_bodies.append((raw, ctype))
            if len(mssv_bodies) < 3:
                raise HTTPError(req.full_url, 400, "Bad Request", HTTPMessage(), None)
            hdrs = HTTPMessage()
            hdrs["Content-Type"] = "application/json; charset=utf-8"
            r = addinfourl(
                io.BytesIO(json.dumps({"code": "200", "data": {"ok": "fallback"}}).encode("utf-8")),
                hdrs,
                req.full_url,
                code=200,
            )
            r.msg = "OK"
            return r

    client_mssv._opener = build_opener(_MssvFallbackHandler())
    try:
        res_m = mybk_http_client._post_mybk_api_json(
            client_mssv,
            mybk_security.URL_API_CTDT_COURSES,
            bearer_token="tok",
            student_code="2551926",
        )
    finally:
        client_mssv.close()
    assert res_m == {"ok": "fallback"}
    assert [b for b, _ in mssv_bodies] == [b'"2551926"', b"", b"{}"]
    assert "application/json" in mssv_bodies[0][1].lower()

    # Transient HTTP 500 retries ONCE with the SAME body (never switches to {})
    calls_500: list[bytes] = []
    client_500 = _ReadOnlyHttpClient({"cookies": [], "origins": []})

    class _Err500Handler(HTTPSHandler):
        def https_open(self, req: Request):
            calls_500.append(req.data if isinstance(req.data, bytes) else b"")
            raise HTTPError(req.full_url, 500, "Server Error", HTTPMessage(), None)

    client_500._opener = build_opener(_Err500Handler())
    try:
        with pytest.raises(HTTPError):
            mybk_http_client._post_mybk_api_json(
                client_500,
                mybk_security.URL_API_CTDT_COURSES,
                bearer_token="tok",
                student_code="2551926",
            )
    finally:
        client_500.close()
    assert calls_500 == [b'"2551926"', b'"2551926"']

    # HTTP 401/403 must NEVER retry and raises SESSION_EXPIRED immediately
    calls_401 = {"n": 0}
    client_401 = _ReadOnlyHttpClient({"cookies": [], "origins": []})

    class _Err401Handler(HTTPSHandler):
        def https_open(self, req: Request):
            calls_401["n"] += 1
            raise HTTPError(req.full_url, 401, "Unauthorized", HTTPMessage(), None)

    client_401._opener = build_opener(_Err401Handler())
    try:
        with pytest.raises(ValueError, match="SESSION_EXPIRED"):
            mybk_http_client._post_mybk_api_json(
                client_401,
                mybk_security.URL_API_CTDT_COURSES,
                bearer_token="tok",
                student_code="2551926",
            )
    finally:
        client_401.close()
    assert calls_401["n"] == 1


def test_tkb_only_credentials_authenticates_directly_via_app_with_zero_dkmh_requests(
    monkeypatch: pytest.MonkeyPatch,
):
    """tkb_only=True in credentials mode authenticates directly via URL_APP_CAS_LOGIN with 0 /dkmh/ calls."""

    def _forbid_playwright():
        raise AssertionError("Playwright must not be launched for tkb_only credentials scan")

    monkeypatch.setattr(mybk_scanner_mod, "sync_playwright", _forbid_playwright)

    seen_paths: list[tuple[str, str]] = []
    token_val = "jwt-tkb-direct-444"
    cas_form = (
        '<form id="fm1" action="/cas/login" method="post">'
        '<input type="hidden" name="lt" value="LT-TKB"/>'
        '<input type="hidden" name="_eventId" value="submit"/>'
        '<input name="username"/><input name="password" type="password"/></form>'
    )
    app_html = f'<html><body><input id="hid_Token" value="{token_val}"/></body></html>'

    def _resp(
        url: str,
        status: int,
        body: str,
        *,
        ctype: str = "text/html; charset=utf-8",
        extra_headers: list[tuple[str, str]] | None = None,
    ):
        hdrs = HTTPMessage()
        hdrs["Content-Type"] = ctype
        for k, v in extra_headers or []:
            hdrs.add_header(k, v)
        r = addinfourl(io.BytesIO(body.encode("utf-8")), hdrs, url, code=status)
        r.msg = "OK" if status == 200 else "Found"
        return r

    real_client_cls = _ReadOnlyHttpClient

    def _patched_client(storage_state, *, prog=None, timeout=15.0, opener=None):
        c = real_client_cls(storage_state, prog=prog, timeout=timeout)

        class _TkbOnlyHandler(HTTPSHandler):
            def https_open(self, req: Request):
                url = req.full_url
                method = req.get_method().upper()
                parts = urlsplit(url)
                seen_paths.append((method, parts.path))
                assert not parts.path.startswith("/dkmh/"), f"Unexpected /dkmh/ call: {url}"

                if parts.path == "/app/login":
                    return _resp(
                        url,
                        302,
                        "",
                        extra_headers=[
                            (
                                "Location",
                                "https://sso.hcmut.edu.vn/cas/login?service=https%3A%2F%2Fmybk.hcmut.edu.vn%2Fapp%2Flogin%3Ftype%3Dcas",
                            )
                        ],
                    )
                if parts.netloc == "sso.hcmut.edu.vn" and parts.path == "/cas/login":
                    if method == "POST":
                        return _resp(
                            url,
                            302,
                            "",
                            extra_headers=[
                                ("Set-Cookie", "SESSION=APP-TKB-1; Path=/; HttpOnly; Secure"),
                                ("Location", "https://mybk.hcmut.edu.vn/app/"),
                            ],
                        )
                    return _resp(url, 200, cas_form)
                if parts.path == "/app/":
                    return _resp(url, 200, app_html)
                if parts.path == "/api/v1/student/get-student-info":
                    return _resp(
                        url,
                        200,
                        json.dumps({"code": "200", "data": {"id": 55, "classCode": "MT25KH01"}}),
                        ctype="application/json",
                    )
                if parts.path == "/api/v1/semester-year/short":
                    return _resp(
                        url,
                        200,
                        json.dumps(
                            {"code": "200", "data": [{"semesterYear": "20261", "isCurrent": True}]}
                        ),
                        ctype="application/json",
                    )
                if parts.path == "/api/v1/student/schedule":
                    return _resp(
                        url,
                        200,
                        json.dumps(
                            {
                                "code": "200",
                                "data": [
                                    {
                                        "subject": {
                                            "code": "CO2013",
                                            "nameVi": "Hệ CSDL",
                                            "numOfCredits": 4,
                                        },
                                        "classGroup": "A01",
                                        "dayOfWeek": 2,
                                        "startTime": "07:00",
                                        "endTime": "09:50",
                                        "room": {
                                            "code": "H6-201",
                                            "building": {"campus": {"code": "CS2"}},
                                        },
                                        "weekSeriesDisplay": "1|2|3|4|5",
                                    }
                                ],
                            }
                        ),
                        ctype="application/json",
                    )
                return _resp(url, 404, "not found")

        c._opener = build_opener(
            HTTPCookieProcessor(c.jar),
            _ReadOnlyRedirectHandler(prog=prog),
            _TkbOnlyHandler(),
        )
        return c

    monkeypatch.setattr(mybk_scanner_mod, "_ReadOnlyHttpClient", _patched_client)

    ws = scan_mybk_readonly(
        mode="credentials",
        username="sv_tkb",
        password="pw_tkb",
        tkb_only=True,
    )
    assert ws.scan_audit.source_mode == "mybk_tkb_credentials"
    assert ws.active_term == "20261"
    assert len(ws.current_tkb_rows) == 1
    assert ws.current_tkb_rows[0].code == "CO2013"
    assert not any(p.startswith("/dkmh/") for _m, p in seen_paths)
    # No redundant GET /app/login after initial_app_response handoff
    assert sum(1 for m, p in seen_paths if m == "GET" and p == "/app/login") == 1
    assert any("MyBK /app/: path=/app/, token=ok, info=ok" in n for n in ws.scan_audit.notes)


def test_student_info_list_unwrap_and_tkb_previous_semester_fallback():
    """Unwraps 1-element list student_info and falls back to 2nd semester when isCurrent TKB is empty."""
    token_val = "jwt-list-sem-555"
    queried_sems: list[str] = []

    def _resp(url: str, status: int, body: str, ctype: str = "application/json; charset=utf-8"):
        hdrs = HTTPMessage()
        hdrs["Content-Type"] = ctype
        r = addinfourl(io.BytesIO(body.encode("utf-8")), hdrs, url, code=status)
        r.msg = "OK"
        return r

    c_prog = ScanProgress()
    client = _ReadOnlyHttpClient(
        {"cookies": [{"name": "TGC", "value": "ok"}], "origins": []}, prog=c_prog
    )

    class _ListAndSemHandler(HTTPSHandler):
        def https_open(self, req: Request):
            parts = urlsplit(req.full_url)
            if parts.path == "/app/login":
                return _resp(
                    req.full_url,
                    200,
                    f'<html><body><input id="hid_Token" value="{token_val}"/></body></html>',
                    ctype="text/html; charset=utf-8",
                )
            if parts.path == "/api/v1/student/get-student-info":
                return _resp(
                    req.full_url,
                    200,
                    json.dumps(
                        {
                            "code": "200",
                            "data": [
                                {
                                    "id": 88,
                                    "classCode": "MT25KH09",
                                    "majorName": "Khoa học Máy tính",
                                }
                            ],
                        }
                    ),
                )
            if parts.path == "/api/v1/semester-year/short":
                return _resp(
                    req.full_url,
                    200,
                    json.dumps(
                        {
                            "code": "200",
                            "data": [
                                {"semesterYear": "20262", "isCurrent": True},
                                {"semesterYear": "20261", "isCurrent": False},
                                {"semesterYear": "20252", "isCurrent": False},
                            ],
                        }
                    ),
                )
            if parts.path == "/api/v1/student/schedule":
                m_sem = re.search(r"semesterYear=(\d+)", parts.query)
                sem = m_sem.group(1) if m_sem else ""
                queried_sems.append(sem)
                if sem == "20262":
                    return _resp(req.full_url, 200, json.dumps({"code": "200", "data": []}))
                return _resp(
                    req.full_url,
                    200,
                    json.dumps(
                        {
                            "code": "200",
                            "data": [
                                {
                                    "subject": {
                                        "code": "CO2013",
                                        "nameVi": "Hệ cơ sở dữ liệu",
                                        "numOfCredits": 4,
                                    },
                                    "classGroup": "A01",
                                    "dayOfWeek": 3,
                                    "startTime": "07:00",
                                    "endTime": "09:50",
                                    "room": {
                                        "code": "H6-202",
                                        "building": {"campus": {"code": "CS2"}},
                                    },
                                    "weekSeriesDisplay": "1|2|3|4|5",
                                }
                            ],
                        }
                    ),
                )
            return _resp(req.full_url, 200, json.dumps({"code": "200", "data": []}))

    client._opener = build_opener(
        HTTPCookieProcessor(client.jar),
        _ReadOnlyRedirectHandler(prog=c_prog),
        _ListAndSemHandler(),
    )
    try:
        ctdt_d, tkb_d, diag = mybk_scanner_mod._fetch_ctdt_and_tkb_via_http(
            client,
            mode="session",
            need_ctdt=False,
            need_tkb=True,
            emit=lambda _s, _p, _m: None,
        )
    finally:
        client.close()

    assert ctdt_d["student_class"] == "MT25KH09"
    assert tkb_d["student_class"] == "MT25KH09"
    assert tkb_d["active_term"] == "20261"
    assert len(tkb_d["tkb_rows"]) == 1
    assert queried_sems == ["20262", "20261"]
    assert "info=ok" in diag
    assert "tkb=1" in diag


def test_ctdt_post_mssv_json_body_study_schema_and_zero_pii_notes(
    monkeypatch: pytest.MonkeyPatch,
):
    """All 4 CTĐT/grades POSTs send JSON-encoded MSSV bytes b'\"2551926\"', parse study.json schema, and emit zero-PII notes."""

    def _forbid_playwright():
        raise AssertionError("Playwright must not be launched")

    monkeypatch.setattr(mybk_scanner_mod, "sync_playwright", _forbid_playwright)

    bearer_tok = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIyNTUxOTI2In0.mock_sig_987654"
    post_log: list[tuple[str, str, bytes, str, str]] = []

    form_html = (
        "<table><tr onclick='getDanhSachDotDK(this, 710)'><td>Học kỳ 2 (HK262)</td></tr></table>"
    )
    dot_html = (
        "<table><tr onclick=\"getLichDangKyByDotDKId(this, 901, 555, false, '')\">"
        "<td>HK262_D2 Đợt 2</td><td>12/12/2026 08:00 - 15/12/2026 17:00</td></tr></table>"
    )
    search_html = "<table><tr onclick='getThongTinNhomLopMonHoc(this, 1001)'><td>1</td><td>CO2017</td><td>Hệ điều hành</td><td>3</td></tr></table>"
    sec_html = (
        '<table class="gridTable">'
        "<tr><td>A01</td><td>20/40</td><td>3</td><td>x</td><td>x</td><td>x</td><td>x</td><td>Mở</td></tr>"
        "<tr><td colspan='8'><table><tr><td>Thứ 2</td><td>2-4</td><td>H6-201</td><td>CS2</td><td>GV</td><td>1-15</td></tr></table></td></tr>"
        "</table>"
    )

    def _resp(
        url: str,
        status: int,
        body: str,
        *,
        ctype: str = "text/html; charset=utf-8",
    ):
        hdrs = HTTPMessage()
        hdrs["Content-Type"] = ctype
        r = addinfourl(io.BytesIO(body.encode("utf-8")), hdrs, url, code=status)
        r.msg = "OK"
        return r

    def _json_resp(url: str, payload: object):
        return _resp(
            url,
            200,
            json.dumps(payload, ensure_ascii=False),
            ctype="application/json; charset=utf-8",
        )

    real_client_cls = _ReadOnlyHttpClient

    def _patched_client(storage_state, *, prog=None, timeout=15.0, opener=None):
        c = real_client_cls(storage_state, prog=prog, timeout=timeout)

        class _StudyJsonHandler(HTTPSHandler):
            def https_open(self, req: Request):
                url = req.full_url
                method = req.get_method().upper()
                parts = urlsplit(url)
                raw_body = req.data if isinstance(req.data, bytes) else b""
                ctype_in = req.get_header("Content-type") or ""
                auth_in = req.get_header("Authorization") or ""

                if parts.path == "/app/login":
                    return _resp(
                        url,
                        200,
                        f'<html><body><input id="hid_Token" value="{bearer_tok}"/></body></html>',
                    )
                if parts.path == "/api/v1/student/get-student-info":
                    return _json_resp(
                        url,
                        {
                            "code": "200",
                            "data": {
                                "id": 12345,
                                "code": "2551926",
                                "classCode": "MT25VN01",
                                "fullName": "Nguyen Van Test",
                            },
                        },
                    )
                if parts.path.startswith("/api/share/ket-qua-hoc-tap/") and method == "POST":
                    post_log.append((parts.path, parts.query, raw_body, ctype_in, auth_in))
                    if parts.path == "/api/share/ket-qua-hoc-tap/thong-tin-mo-ta-ctdt/v2":
                        return _json_resp(
                            url,
                            {
                                "code": "200",
                                "data": {
                                    "tenctdt": "Khoa học Máy tính - DH_MT_7480101_2024",
                                    "tenkhoa": "Khoa học và Kỹ thuật Máy tính",
                                    "namapdung": "2024",
                                    "mactdt": "DH_MT_7480101_2024",
                                    "sotctl": "50/132",
                                    "tbtlhe10": "7.30/10",
                                    "tbtlhe4": "--",
                                },
                            },
                        )
                    if parts.path == "/api/share/ket-qua-hoc-tap/danh-sach-mon-hoc-ctdt/v2":
                        return _json_resp(
                            url,
                            {
                                "code": "200",
                                "data": [
                                    # Sentinel row without mamonhoc must be safely ignored
                                    {"msg": "processing"},
                                    {
                                        "mamonhoc": "CO1005",
                                        "tenmonhoc": "Nhập môn điện toán",
                                        "sotc": 3,
                                        "diemso": 13,
                                        "diemchu": "MT",
                                        "diemdat": "1",
                                        "hieuluc": "1",
                                        "tamdat": "0",
                                        "tenkhoikienthuc": "Cơ sở ngành",
                                        "khoikienthucbatbuoc": True,
                                    },
                                    {
                                        "mamonhoc": "PH1003",
                                        "tenmonhoc": "Vật lý 1",
                                        "sotc": 4,
                                        "diemso": 13,
                                        "diemchu": "",
                                        "diemdat": "-1",
                                    },
                                    {
                                        "mamonhoc": "MT1003",
                                        "tenmonhoc": "Giải tích 1",
                                        "sotc": 4,
                                        "diemso": 8.5,
                                        "diemchu": "A",
                                        "diemdat": "1",
                                    },
                                    {
                                        "mamonhoc": "CO2017",
                                        "tenmonhoc": "Hệ điều hành",
                                        "sotc": 3,
                                        "diemso": "--",
                                        "diemchu": "--",
                                        "diemdat": "0",
                                    },
                                ],
                            },
                        )
                    if parts.path == "/api/share/ket-qua-hoc-tap/danh-sach-diem-hoc-ky-mon-hoc/v2":
                        if "BANGDIEM_HOCKY" in parts.query:
                            return _json_resp(
                                url,
                                {
                                    "code": "200",
                                    "data": [
                                        {
                                            "maNamHocHocKy": "20252",
                                            "namHocHocKyTen": "HK2 2025-2026",
                                            "diemTBTLHocKy": "7.80",
                                            "diemTBTLChung": "7.30",
                                            "soTCTLHocKy": 16,
                                            "soTCTLChung": 50,
                                        }
                                    ],
                                },
                            )
                        return _json_resp(
                            url,
                            {
                                "code": "200",
                                "data": [
                                    {
                                        "maHocKy": "20241",
                                        "maMonHoc": "MT1003",
                                        "tenMonHoc": "Giải tích 1",
                                        "soTinChi": 4,
                                        "diemSo": 8.5,
                                        "diemChu": "A",
                                        "diemDat": "1",
                                        "nhomTo": "L01",
                                    },
                                    {
                                        # Failed/unpassed row with diemDat="-1" must NOT overwrite passed A!
                                        "maHocKy": "20242",
                                        "maMonHoc": "MT1003",
                                        "tenMonHoc": "Giải tích 1",
                                        "soTinChi": 4,
                                        "diemSo": 17,
                                        "diemChu": "RT",
                                        "diemDat": "-1",
                                        "nhomTo": "L02",
                                    },
                                ],
                            },
                        )
                if parts.path == "/api/v1/semester-year/short":
                    return _json_resp(
                        url, {"code": "200", "data": [{"semesterYear": "20261", "isCurrent": True}]}
                    )
                if parts.path == "/api/v1/student/schedule":
                    return _json_resp(url, {"code": "200", "data": []})
                if parts.path == "/app/he-thong-quan-ly/sinh-vien/tkb":
                    return _resp(url, 200, "<html><body></body></html>")
                if parts.path == "/dkmh/dangKyMonHocForm.action":
                    return _resp(url, 200, form_html)
                if parts.path == "/dkmh/getDanhSachDotDK.action":
                    return _resp(url, 200, dot_html)
                if parts.path in {
                    "/dkmh/ketQuaDangKyView.action",
                    "/dkmh/getDanhSachMonHocDangKy.action",
                    "/dkmh/getKetQuaDangKy.action",
                }:
                    return _resp(url, 200, "<div>ok</div>")
                if parts.path == "/dkmh/getLichDangKy.action":
                    return _resp(url, 200, "<div>12/12/2026 08:00 đến 15/12/2026 17:00</div>")
                if parts.path == "/dkmh/searchMonHocDangKy.action":
                    return _resp(url, 200, search_html)
                if parts.path == "/dkmh/getThongTinNhomLopMonHoc.action":
                    return _resp(url, 200, sec_html)
                return _resp(url, 404, "not found")

        c._opener = build_opener(
            HTTPCookieProcessor(c.jar),
            _ReadOnlyRedirectHandler(prog=prog),
            _StudyJsonHandler(),
        )
        return c

    monkeypatch.setattr(mybk_scanner_mod, "_ReadOnlyHttpClient", _patched_client)

    ws = scan_mybk_readonly(
        mode="session",
        storage_state={"cookies": [{"name": "TGC", "value": "live_tgc"}], "origins": []},
    )

    # 1. Verify all 4 POST /api/share/ket-qua-hoc-tap/.../v2 calls sent exact UTF-8 JSON MSSV bytes
    assert len(post_log) == 4
    expected_endpoints = [
        ("/api/share/ket-qua-hoc-tap/thong-tin-mo-ta-ctdt/v2", "tuychon=VIEWONLINE"),
        ("/api/share/ket-qua-hoc-tap/danh-sach-mon-hoc-ctdt/v2", ""),
        ("/api/share/ket-qua-hoc-tap/danh-sach-diem-hoc-ky-mon-hoc/v2", "tuychon=BANGDIEM_MONHOC"),
        ("/api/share/ket-qua-hoc-tap/danh-sach-diem-hoc-ky-mon-hoc/v2", "tuychon=BANGDIEM_HOCKY"),
    ]
    for (p, q, raw_b, ct, auth), (exp_p, exp_q) in zip(post_log, expected_endpoints, strict=True):
        assert p == exp_p
        assert q == exp_q
        assert raw_b == b'"2551926"'
        assert "application/json" in ct.lower()
        assert "utf-8" in ct.lower()
        assert auth == f"Bearer {bearer_tok}"

    # 2. Verify study.json fields parsed faithfully (fraction strings, special scores >10, diemdat)
    assert ws.program_name == "Khoa học Máy tính - DH_MT_7480101_2024"
    assert ws.student_class == "MT25VN01"
    assert ws.earned_credits == 50
    assert ws.gpa_10 == pytest.approx(7.30)
    assert ws.gpa_4 is None
    grades_map = {g.code: g for g in ws.grades}
    assert grades_map["CO1005"].letter == "MT"
    assert grades_map["CO1005"].score is None
    assert grades_map["PH1003"].letter == "VT"
    assert grades_map["PH1003"].score is None
    assert grades_map["MT1003"].letter == "A"
    assert grades_map["MT1003"].score == pytest.approx(8.5)
    assert "CO2017" not in grades_map
    assert any(c.code == "CO2017" for c in ws.courses)

    # 3. Verify zero-PII diagnostic note in ScanAudit.notes
    notes_joined = " ".join(ws.scan_audit.notes)
    assert "mssv=ok" in notes_joined
    assert "ctdt_info=ok" in notes_joined
    assert "2551926" not in notes_joined
    assert "Nguyen Van Test" not in notes_joined
    assert "MT25VN01" not in notes_joined
    assert bearer_tok not in notes_joined

    # 4. Verify nested class.code and maSv extraction helper
    sid, scode, scls, smaj = mybk_scanner_mod._extract_student_profile_from_info(
        {"id": 9, "maSv": "2551999", "class": {"code": "mt25vn02"}, "major": {"nameVi": "KHMT"}}
    )
    assert (sid, scode, scls, smaj) == ("9", "2551999", "MT25VN02", "KHMT")


def test_extract_student_name_from_info_variants_and_sanitization():
    fn = mybk_scanner_mod._extract_student_name_from_info

    # lastName + firstName priority & whitespace normalization
    assert fn({"lastName": "Nguyễn   Văn", "firstName": "An"}) == "Nguyễn Văn An"
    assert fn({"lastName": "  Trần\tThị ", "firstName": "  Bình  "}) == "Trần Thị Bình"
    # Fallback fullName / hoVaTen / hoTen / studentName / name + HTML/control sanitization
    assert fn({"fullName": "<b>Trần</b> Thị\n\tBình"}) == "Trần Thị Bình"
    assert fn({"hoVaTen": "Phạm\x00Quốc\x1fDũng"}) == "Phạm Quốc Dũng"
    assert fn({"hoTen": "Lê Minh C"}) == "Lê Minh C"
    assert fn({"studentName": "Võ Thị D"}) == "Võ Thị D"
    assert fn({"name": "Hoàng E"}) == "Hoàng E"
    # Cap at 80 chars
    long_name = "A" * 120
    assert fn({"name": long_name}) == "A" * 80
    # Never fall back to MSSV, numeric string, or username
    assert fn({"code": "2551926"}) == ""
    assert fn({"code": "2551926", "name": "2551926"}) == ""
    assert fn({"maSv": "2551926", "fullName": "2551926"}) == ""
    assert fn({"username": "an.nguyen", "fullName": "an.nguyen"}) == ""
    assert fn({"userName": "AN.NGUYEN", "name": "an.nguyen"}) == ""
    assert fn({"fullName": "2551926"}) == ""
    assert fn({}) == ""


def test_early_student_name_streaming_before_ctdt_and_dkmh_zero_pii_notes(
    monkeypatch: pytest.MonkeyPatch,
):
    from urllib.parse import urlparse

    from hcmut_planner.mybk.http_client import _ReadOnlyHttpClient, _ReadOnlyRedirectHandler
    from hcmut_planner.mybk.scanner import scan_mybk_readonly

    bearer_tok = "eyJhbGciOiJIUzI1NiJ9.e30.early_name_test_sig"
    form_html = (
        "<table><tr onclick='getDanhSachDotDK(this, 710)'><td>Học kỳ 2 (HK262)</td></tr></table>"
    )
    dot_html = (
        "<table><tr onclick=\"getLichDangKyByDotDKId(this, 901, 555, false, '')\">"
        "<td>HK262_D2 Đợt 2</td><td>12/12/2026 08:00 - 15/12/2026 17:00</td></tr></table>"
    )
    search_html = "<table><tr onclick='getThongTinNhomLopMonHoc(this, 1001)'><td>1</td><td>CO2017</td><td>Hệ điều hành</td><td>3</td></tr></table>"
    sec_html = (
        '<table class="gridTable">'
        "<tr><td>A01</td><td>20/40</td><td>3</td><td>x</td><td>x</td><td>x</td><td>x</td><td>Mở</td></tr>"
        "<tr><td colspan='8'><table><tr><td>Thứ 2</td><td>2-4</td><td>H6-201</td><td>CS2</td><td>GV</td><td>1-15</td></tr></table></td></tr>"
        "</table>"
    )

    timeline: list[tuple[str, str]] = []
    progress_events: list[tuple[str, int, str]] = []

    def _on_progress(pr: mybk_http_client.ScanProgress) -> None:
        progress_events.append((pr.stage, pr.percent, pr.student_name))
        if pr.stage == "profile" and pr.student_name:
            timeline.append(("progress_profile_name", pr.student_name))

    def _resp(url: str, status: int, body: bytes | str, content_type: str = "text/html") -> Any:
        raw = body.encode("utf-8") if isinstance(body, str) else body
        hdrs = HTTPMessage()
        hdrs.add_header("Content-Type", content_type)
        r = addinfourl(io.BytesIO(raw), hdrs, url, code=status)
        r.msg = "OK"
        return r

    def _json_resp(url: str, payload: Any) -> Any:
        return _resp(url, 200, json.dumps(payload), content_type="application/json; charset=utf-8")

    orig_cls = _ReadOnlyHttpClient

    def _patched_client(
        storage_state: dict[str, Any] | None = None,
        prog: Any = None,
        timeout: float = 20.0,
    ) -> Any:
        c = orig_cls(storage_state=storage_state, prog=prog, timeout=timeout)

        class _EarlyNameHandler(HTTPSHandler):
            def https_open(self, req: Any) -> Any:
                url = req.full_url
                parts = urlparse(url)
                method = (req.get_method() or "GET").upper()
                if parts.path == "/app/login":
                    return _resp(
                        url,
                        200,
                        f'<html><body><input id="hid_Token" value="{bearer_tok}"/></body></html>',
                    )
                if parts.path == "/api/v1/student/get-student-info":
                    timeline.append(("http_student_info", parts.path))
                    return _json_resp(
                        url,
                        {
                            "code": "200",
                            "data": {
                                "id": 123,
                                "code": "2551926",
                                "lastName": "Nguyễn Văn",
                                "firstName": "An",
                                "classCode": "MT25VN01",
                            },
                        },
                    )
                if method == "POST" and parts.path.startswith("/api/share/ket-qua-hoc-tap/"):
                    timeline.append(("http_ctdt_post", parts.path))
                    return _json_resp(url, {"code": "200", "data": []})
                if parts.path == "/api/v1/semester-year/short":
                    return _json_resp(
                        url, {"code": "200", "data": [{"semesterYear": "20261", "isCurrent": True}]}
                    )
                if parts.path == "/api/v1/student/schedule":
                    return _json_resp(url, {"code": "200", "data": []})
                if parts.path == "/app/he-thong-quan-ly/sinh-vien/tkb":
                    return _resp(url, 200, "<html><body></body></html>")
                if parts.path == "/dkmh/dangKyMonHocForm.action":
                    return _resp(url, 200, form_html)
                if parts.path == "/dkmh/getDanhSachDotDK.action":
                    timeline.append(("http_dkmh_dot", parts.path))
                    return _resp(url, 200, dot_html)
                if parts.path in {
                    "/dkmh/ketQuaDangKyView.action",
                    "/dkmh/getDanhSachMonHocDangKy.action",
                    "/dkmh/getKetQuaDangKy.action",
                }:
                    return _resp(url, 200, "<div>ok</div>")
                if parts.path == "/dkmh/getLichDangKy.action":
                    return _resp(url, 200, "<div>12/12/2026 08:00 đến 15/12/2026 17:00</div>")
                if parts.path == "/dkmh/searchMonHocDangKy.action":
                    return _resp(url, 200, search_html)
                if parts.path == "/dkmh/getThongTinNhomLopMonHoc.action":
                    return _resp(url, 200, sec_html)
                return _resp(url, 404, "not found")

        c._opener = build_opener(
            HTTPCookieProcessor(c.jar),
            _ReadOnlyRedirectHandler(prog=prog),
            _EarlyNameHandler(),
        )
        return c

    monkeypatch.setattr(mybk_scanner_mod, "_ReadOnlyHttpClient", _patched_client)

    ws = scan_mybk_readonly(
        mode="session",
        storage_state={"cookies": [{"name": "TGC", "value": "live_tgc"}], "origins": []},
        progress_cb=_on_progress,
    )

    # 1. Early profile progress callback emitted with student_name BEFORE any CTĐT POST & BEFORE DKMH
    idx_info = next(i for i, (k, _) in enumerate(timeline) if k == "http_student_info")
    idx_prog = next(
        i
        for i, (k, v) in enumerate(timeline)
        if k == "progress_profile_name" and v == "Nguyễn Văn An"
    )
    idx_first_ctdt = next(i for i, (k, _) in enumerate(timeline) if k == "http_ctdt_post")
    idx_dkmh = next(i for i, (k, _) in enumerate(timeline) if k == "http_dkmh_dot")
    assert idx_info < idx_prog < idx_first_ctdt < idx_dkmh

    # 2. student_name persists on subsequent progress callbacks through done
    done_events = [ev for ev in progress_events if ev[0] == "done"]
    assert done_events and done_events[-1][2] == "Nguyễn Văn An"
    assert any(
        st == "profile" and pct == 30 and nm == "Nguyễn Văn An" for st, pct, nm in progress_events
    )

    # 3. Zero PII in ScanAudit.notes
    notes_joined = " ".join(ws.scan_audit.notes)
    assert "Nguyễn Văn An" not in notes_joined
    assert "2551926" not in notes_joined

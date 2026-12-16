"""Read-only access, cookie isolation, and MyBK session refresh."""

from __future__ import annotations

import io
import json
import re
import threading
import time
from http.client import HTTPMessage
from http.cookiejar import CookieJar
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, Request, build_opener, urlopen
from urllib.response import addinfourl

import pytest
from hk262_scenarios import _make_fake_mybk_opener, _sample_hk262_workspace

from hcmut_planner.app import server as app_server
from hcmut_planner.app import session_runner as app_session_runner
from hcmut_planner.app import state as app_state
from hcmut_planner.app.schemas import ScanStartRequest
from hcmut_planner.app.server import create_server
from hcmut_planner.mybk import http_client as mybk_http_client
from hcmut_planner.mybk import scanner as mybk_scanner_mod
from hcmut_planner.mybk import security as mybk_security
from hcmut_planner.mybk.http_client import (
    ScanProgress,
    _cookiejar_from_storage_state,
    _merge_cookiejar_into_storage_state,
    _ReadOnlyHttpClient,
    _ReadOnlyRedirectHandler,
    clear_shared_dkmh_cache,
)
from hcmut_planner.mybk.parsers import (
    parse_dkmh_ketqua_html,
    parse_dkmh_sections_html,
    parse_mybk_ctdt_tables,
    parse_mybk_tkb_tables,
)
from hcmut_planner.mybk.scanner import (
    _quick_refresh_dkmh_via_http,
    ping_mybk_session_readonly,
    scan_mybk_readonly,
)
from hcmut_planner.mybk.security import (
    ALLOWED_DKMH_POST,
    URL_DKMH,
    has_valid_mybk_cookies,
    is_request_allowed_readonly,
)


@pytest.fixture(autouse=True)
def _reset_shared_dkmh_cache():
    clear_shared_dkmh_cache()
    yield
    clear_shared_dkmh_cache()


def test_mybk_readonly_policy_blocks_all_mutations():
    assert is_request_allowed_readonly("POST", "https://sso.hcmut.edu.vn/cas/login")
    assert is_request_allowed_readonly(
        "GET", "https://mybk.hcmut.edu.vn/dkmh/dangKyMonHocForm.action"
    )
    for ep in ALLOWED_DKMH_POST:
        assert is_request_allowed_readonly("POST", f"https://mybk.hcmut.edu.vn{ep}")

    # Every mutation / unknown DKMH / non-HTTPS / write to MyBK SPA must be blocked!
    for method, url in [
        ("POST", "https://mybk.hcmut.edu.vn/dkmh/dangKyMonHoc.action"),
        ("POST", "https://mybk.hcmut.edu.vn/dkmh/xoaKetQuaDangKy.action"),
        ("POST", "https://mybk.hcmut.edu.vn/dkmh/hieuChinhDangKy.action"),
        ("POST", "https://mybk.hcmut.edu.vn/dkmh/doiNhomLop.action"),
        ("GET", "https://mybk.hcmut.edu.vn/dkmh/xoaKetQuaDangKy.action"),
        ("POST", "https://mybk.hcmut.edu.vn/api/dang-ky"),
        ("DELETE", "https://mybk.hcmut.edu.vn/app/sinh-vien/tkb"),
        ("GET", "http://mybk.hcmut.edu.vn/dkmh/dangKyMonHocForm.action"),
    ]:
        assert not is_request_allowed_readonly(method, url), f"Should block {method} {url}"


def test_mybk_html_parsers_extract_real_hcmut_structures():
    sec_html = """
    <table class="gridTable">
      <tr>
        <td class="item_list">A01_A01</td>
        <td class="item_list">23/40</td>
        <td class="item_list">V</td>
        <td class="item_list">A01</td>
        <td class="item_list">GV</td>
        <td class="item_list">A01</td>
        <td class="item_list">GV2</td>
        <td class="item_list">80</td>
        <td class="item_list">Chọn</td>
      </tr>
      <tr>
        <td></td>
        <td colspan="7">
          <table class="table">
            <tr><th>Thứ</th><th>Tiết</th><th>Phòng</th><th>CS</th><th>BT</th><th>Tuần</th></tr>
            <tr><td>Thứ 3</td><td>- - - - - - - 8 9 10 11 12</td><td>C6-508</td><td>CS1</td><td></td><td>------7---1---5</td></tr>
            <tr><td>Thứ 4</td><td>- - - - 5 6</td><td>B1-303</td><td>CS1</td><td></td><td>123--6789</td></tr>
          </table>
        </td>
      </tr>
    </table>
    """
    secs = parse_dkmh_sections_html("CO2039", sec_html)
    assert len(secs) == 1
    assert secs[0].group == "A01_A01"
    assert secs[0].registered == 23 and secs[0].capacity == 40
    assert [(sl.day, sl.start, sl.end, sl.room, sl.campus) for sl in secs[0].slots] == [
        (3, 8, 12, "C6-508", "CS1"),
        (4, 5, 6, "B1-303", "CS1"),
    ]

    kq_html = """
    <div class="panel panel-default">
      <div class="panel-heading"><h4 class="panel-title">SP1033 - K/tế Chính Trị</h4></div>
      <div class="panel-body"><table><tr><th>Nhóm</th><th>DK</th></tr><tr><td>A02</td><td>74/80</td></tr></table></div>
    </div>
    """
    assert parse_dkmh_ketqua_html(kq_html) == {"SP1033": "A02"}

    ctdt = parse_mybk_ctdt_tables(
        "Ngành: Khoa học Máy tính - DH_DHNB_MT_NG_7480101_2024\n"
        "Số tín chỉ tích lũy: 42/113\nĐiểm TBTL hệ 10: 7.12/10\nĐiểm TBTL hệ 4: 2.8/4.0",
        [
            [
                ["1", "MT1005", "Giải tích 2", "6.0", "C", "4"],
                ["2", "LA1003", "Anh văn 1", "12", "--", "2"],
            ]
        ],
    )
    assert ctdt["program_name"] == "Khoa học Máy tính - DH_DHNB_MT_NG_7480101_2024"
    assert ctdt["earned_credits"] == 42
    assert ctdt["gpa_4"] == 2.8
    assert ctdt["gpa_10"] == 7.12
    assert ctdt["grades"]["MT1005"].letter == "C"
    assert ctdt["grades"]["LA1003"].letter == "MT"

    tkb = parse_mybk_tkb_tables(
        "20272 - Học kỳ 2\n20261 - Học kỳ 1 Năm học 2026 - 2027(Hiện hành)\n20252 - Học kỳ 2",
        [[["CO2007", "Kiến trúc Máy tính", "A01_A01"], ["CO2003", "CTDL & GT", "A01_A02"]]],
    )
    assert tkb["active_term"] == "20261"
    assert tkb["active"] == ["CO2007", "CO2003"]
    assert tkb["detected_prefix"] == "A"


def test_has_valid_mybk_cookies_and_cookiejar_merge_edge_cases():
    now = 1_750_000_000.0
    assert has_valid_mybk_cookies(None, now=now) is False
    assert has_valid_mybk_cookies({}, now=now) is False
    assert has_valid_mybk_cookies({"cookies": [], "origins": []}, now=now) is False
    assert has_valid_mybk_cookies({"cookies": "bad"}, now=now) is False
    assert has_valid_mybk_cookies({"cookies": [{"name": "", "value": "x"}]}, now=now) is False
    assert (
        has_valid_mybk_cookies({"cookies": [{"name": "JSESSIONID", "value": " "}]}, now=now)
        is False
    )

    # Session cookies (-1, 0, omitted) and future expiry are valid; past expiry is invalid
    assert (
        has_valid_mybk_cookies(
            {"cookies": [{"name": "JSESSIONID", "value": "v1", "expires": now - 10}]}, now=now
        )
        is False
    )
    assert (
        has_valid_mybk_cookies(
            {"cookies": [{"name": "JSESSIONID", "value": "v1", "expires": now}]}, now=now
        )
        is False
    )
    assert (
        has_valid_mybk_cookies(
            {"cookies": [{"name": "JSESSIONID", "value": "v1", "expires": -1}]}, now=now
        )
        is True
    )
    assert (
        has_valid_mybk_cookies(
            {"cookies": [{"name": "JSESSIONID", "value": "v1", "expires": 0}]}, now=now
        )
        is True
    )
    assert (
        has_valid_mybk_cookies(
            {"cookies": [{"name": "JSESSIONID", "value": "v1", "expires": now + 600}]}, now=now
        )
        is True
    )
    # Boolean expires must not be treated as numeric epoch=1
    assert (
        has_valid_mybk_cookies(
            {"cookies": [{"name": "JSESSIONID", "value": "v1", "expires": True}]}, now=now
        )
        is True
    )

    # Domain checks: omitted/empty accepted for compat; HCMUT domains accepted; foreign domains rejected
    assert (
        has_valid_mybk_cookies(
            {"cookies": [{"name": "JSESSIONID", "value": "secret_cookie_val"}]}, now=now
        )
        is True
    )
    assert (
        has_valid_mybk_cookies(
            {"cookies": [{"name": "JSESSIONID", "value": "v1", "domain": ""}]}, now=now
        )
        is True
    )
    assert (
        has_valid_mybk_cookies(
            {"cookies": [{"name": "JSESSIONID", "value": "v1", "domain": "mybk.hcmut.edu.vn"}]},
            now=now,
        )
        is True
    )
    assert (
        has_valid_mybk_cookies(
            {"cookies": [{"name": "TGC", "value": "t1", "domain": ".hcmut.edu.vn"}]}, now=now
        )
        is True
    )
    assert (
        has_valid_mybk_cookies(
            {"cookies": [{"name": "TGC", "value": "t1", "domain": "sso.hcmut.edu.vn"}]}, now=now
        )
        is True
    )
    assert (
        has_valid_mybk_cookies(
            {"cookies": [{"name": "SID", "value": "v1", "domain": "example.com"}]}, now=now
        )
        is False
    )
    assert (
        has_valid_mybk_cookies(
            {"cookies": [{"name": "SID", "value": "v1", "domain": "evilhcmut.edu.vn"}]}, now=now
        )
        is False
    )

    # CookieJar round-trip filters expired cookies and preserves origins
    base_state = {
        "cookies": [
            {
                "name": "TGC",
                "value": "tgc_live",
                "domain": "sso.hcmut.edu.vn",
                "path": "/cas",
                "expires": now + 3600,
                "httpOnly": True,
                "secure": True,
                "sameSite": "Strict",
            },
            {
                "name": "OLD",
                "value": "expired_val",
                "domain": "mybk.hcmut.edu.vn",
                "path": "/",
                "expires": now - 5,
            },
        ],
        "origins": [{"origin": "https://mybk.hcmut.edu.vn", "localStorage": []}],
    }
    jar = _cookiejar_from_storage_state(base_state, now=now)
    assert [c.name for c in jar] == ["TGC"]
    merged = _merge_cookiejar_into_storage_state(base_state, jar, now=now)
    assert merged["origins"] == base_state["origins"]
    assert [c["name"] for c in merged["cookies"]] == ["TGC"]
    assert merged["cookies"][0]["sameSite"] == "Strict"
    assert merged["cookies"][0]["httpOnly"] is True


def test_readonly_redirect_handler_and_http_client_security_gates():
    prog = ScanProgress()
    handler = _ReadOnlyRedirectHandler(prog=prog)
    base_req = Request(URL_DKMH, method="GET")
    empty_headers = HTTPMessage()
    fp = io.BytesIO(b"")

    # 1. Blocks HTTPS -> HTTP downgrade
    with pytest.raises(ValueError, match="chỉ đọc"):
        handler.redirect_request(
            base_req,
            fp,
            302,
            "Found",
            empty_headers,
            "http://mybk.hcmut.edu.vn/dkmh/dangKyMonHocForm.action",
        )
    assert prog.blocked_requests == 1

    # 2. Blocks mutation / unlisted DKMH endpoint (both GET and POST 307)
    with pytest.raises(ValueError, match="chỉ đọc"):
        handler.redirect_request(
            base_req,
            fp,
            302,
            "Found",
            empty_headers,
            "https://mybk.hcmut.edu.vn/dkmh/dangKyMonHoc.action",
        )
    post_req = Request(
        "https://mybk.hcmut.edu.vn/dkmh/searchMonHocDangKy.action", data=b"msmh=CO20", method="POST"
    )
    with pytest.raises(ValueError, match="chỉ đọc"):
        handler.redirect_request(
            post_req,
            fp,
            307,
            "Temporary Redirect",
            empty_headers,
            "https://mybk.hcmut.edu.vn/dkmh/huyDangKy.action",
        )
    assert prog.blocked_requests == 3

    # 3. Blocks third-party host (even static asset extension)
    with pytest.raises(ValueError, match="chỉ đọc"):
        handler.redirect_request(
            base_req,
            fp,
            302,
            "Found",
            empty_headers,
            "https://evil.example.com/leak.css",
        )
    assert prog.blocked_requests == 4

    # 4. Allows exact CAS 302 round-trip: URL_DKMH -> /cas/login -> URL_DKMH?ticket=ST-1 -> URL_DKMH
    r1 = handler.redirect_request(
        base_req,
        fp,
        302,
        "Found",
        empty_headers,
        "https://sso.hcmut.edu.vn/cas/login?service=https%3A%2F%2Fmybk.hcmut.edu.vn%2Fdkmh%2FdangKyMonHocForm.action",
    )
    assert r1 is not None and r1.get_method() == "GET"

    r2 = handler.redirect_request(
        r1,
        fp,
        302,
        "Found",
        empty_headers,
        f"{URL_DKMH}?ticket=ST-12345",
    )
    assert r2 is not None and r2.full_url.startswith(URL_DKMH)
    assert prog.allowed_requests == 1

    r3 = handler.redirect_request(r2, fp, 302, "Found", empty_headers, URL_DKMH)
    assert r3 is not None and r3.full_url == URL_DKMH
    assert prog.allowed_requests == 2

    # 5. Initial request guard on _ReadOnlyHttpClient blocks unlisted POST & HTTP downgrade
    client_prog = ScanProgress()
    client = _ReadOnlyHttpClient(
        {"cookies": [{"name": "JSESSIONID", "value": "ok"}], "origins": []}, prog=client_prog
    )
    with pytest.raises(ValueError, match="chỉ đọc"):
        client.post_dkmh("dangKyMonHoc.action", {"monHocId": "1"})
    with pytest.raises(ValueError, match="chỉ đọc"):
        client.get("http://mybk.hcmut.edu.vn/dkmh/dangKyMonHocForm.action")
    assert client_prog.blocked_requests == 2


def test_quick_refresh_dkmh_via_http_zero_playwright_and_silent_cas_reauth(
    monkeypatch: pytest.MonkeyPatch,
):
    ws = _sample_hk262_workspace().model_copy(update={"dot_dk_name": "HK262_D2"})

    # Fail loudly if Playwright is ever launched during HTTP quick refresh
    def _forbid_playwright():
        raise AssertionError("Playwright must not be launched for session HTTP quick refresh")

    monkeypatch.setattr(mybk_scanner_mod, "sync_playwright", _forbid_playwright)

    # Case 1: Valid JSESSIONID -> 0 Playwright launches, 1 getDanhSachDotDK call, updates seats
    calls1: list[tuple[str, str]] = []
    state1 = {
        "cookies": [
            {
                "name": "JSESSIONID",
                "value": "jsess_live_1",
                "domain": "mybk.hcmut.edu.vn",
                "path": "/",
                "httpOnly": True,
                "secure": True,
                "expires": -1,
            }
        ],
        "origins": [
            {"origin": "https://mybk.hcmut.edu.vn", "localStorage": [{"name": "k", "value": "v"}]}
        ],
    }

    def _patched_client_1(storage_state, *, prog=None, timeout=15.0, opener=None):
        c = _ReadOnlyHttpClient(storage_state, prog=prog, timeout=timeout)
        c._opener = _make_fake_mybk_opener(
            c.jar,
            prog or ScanProgress(),
            valid_jsess={"jsess_live_1"},
            valid_tgc=set(),
            next_jsess_seq=[],
            calls_log=calls1,
        )
        return c

    monkeypatch.setattr(mybk_scanner_mod, "_ReadOnlyHttpClient", _patched_client_1)
    sess_out1: dict[str, object] = {}
    ws1 = scan_mybk_readonly(
        mode="session",
        only_codes=("CO2017", "CO3029"),
        existing_workspace=ws,
        storage_state=state1,
        session_out=sess_out1,
    )
    dot_calls_1 = [p for _m, p in calls1 if p == "/dkmh/getDanhSachDotDK.action"]
    assert len(dot_calls_1) == 1
    assert ws1.scan_audit.source_mode == "mybk_quick_session"
    assert ws1.scan_audit.allowed_requests >= 7
    assert ws1.scan_audit.blocked_requests == 0
    sec_map1 = {(s.code, s.group): (s.registered, s.capacity) for s in ws1.sections}
    assert sec_map1[("CO2017", "A01")] == (39, 40)
    assert sec_map1[("CO3029", "A01")] == (77, 80)
    # Untouched courses from existing workspace are preserved
    assert any(s.code == "CO3135" for s in ws1.sections)
    assert sess_out1["origins"] == state1["origins"]

    # Case 2: Expired JSESSIONID + valid TGC -> silent CAS 302 mints fresh JSESSIONID
    calls2: list[tuple[str, str]] = []
    state2 = {
        "cookies": [
            {
                "name": "JSESSIONID",
                "value": "jsess_expired",
                "domain": "mybk.hcmut.edu.vn",
                "path": "/",
                "secure": True,
                "expires": -1,
            },
            {
                "name": "TGC",
                "value": "tgc_valid_abc",
                "domain": "sso.hcmut.edu.vn",
                "path": "/cas",
                "httpOnly": True,
                "secure": True,
                "expires": -1,
            },
        ],
        "origins": [{"origin": "https://mybk.hcmut.edu.vn", "localStorage": []}],
    }
    prog2 = ScanProgress()
    c2 = _ReadOnlyHttpClient(state2, prog=prog2)
    c2._opener = _make_fake_mybk_opener(
        c2.jar,
        prog2,
        valid_jsess=set(),
        valid_tgc={"tgc_valid_abc"},
        next_jsess_seq=["jsess_minted_2"],
        calls_log=calls2,
    )
    sess_out2: dict[str, object] = {}
    ws2 = _quick_refresh_dkmh_via_http(
        quick_codes=("CO2017",),
        existing_workspace=ws,
        storage_state=state2,
        session_out=sess_out2,
        prog=prog2,
        client=c2,
    )
    assert ("GET", "/cas/login") in calls2
    assert any(
        c["name"] == "JSESSIONID" and c["value"] == "jsess_minted_2"
        for c in sess_out2["cookies"]  # type: ignore[index]
    )
    assert sess_out2["origins"] == state2["origins"]
    assert ws2.scan_audit.blocked_requests == 0

    # Case 3: Expired JSESSIONID + expired TGC -> raises SESSION_EXPIRED immediately
    calls3: list[tuple[str, str]] = []
    prog3 = ScanProgress()
    c3 = _ReadOnlyHttpClient(state2, prog=prog3)
    c3._opener = _make_fake_mybk_opener(
        c3.jar,
        prog3,
        valid_jsess=set(),
        valid_tgc=set(),
        next_jsess_seq=[],
        calls_log=calls3,
    )
    with pytest.raises(ValueError, match="SESSION_EXPIRED"):
        _quick_refresh_dkmh_via_http(
            quick_codes=("CO2017",),
            existing_workspace=ws,
            storage_state=state2,
            prog=prog3,
            client=c3,
        )

    # Case 4a: Mid-AJAX SSO redirect with valid TGC -> 1 silent GET URL_DKMH re-auth retry succeeds
    clear_shared_dkmh_cache()
    calls4a: list[tuple[str, str]] = []
    prog4a = ScanProgress()
    state4 = {
        "cookies": [
            {
                "name": "JSESSIONID",
                "value": "jsess_initial_4",
                "domain": "mybk.hcmut.edu.vn",
                "path": "/",
                "secure": True,
                "expires": -1,
            },
            {
                "name": "TGC",
                "value": "tgc_valid_4",
                "domain": "sso.hcmut.edu.vn",
                "path": "/cas",
                "secure": True,
                "expires": -1,
            },
        ],
        "origins": [],
    }
    c4a = _ReadOnlyHttpClient(state4, prog=prog4a)
    c4a._opener = _make_fake_mybk_opener(
        c4a.jar,
        prog4a,
        valid_jsess={"jsess_initial_4"},
        valid_tgc={"tgc_valid_4"},
        next_jsess_seq=["jsess_retried_4"],
        fail_search_once=True,
        calls_log=calls4a,
    )
    sess_out4a: dict[str, object] = {}
    _quick_refresh_dkmh_via_http(
        quick_codes=("CO2017",),
        existing_workspace=ws,
        storage_state=state4,
        session_out=sess_out4a,
        prog=prog4a,
        client=c4a,
    )
    assert ("GET", "/cas/login") in calls4a
    assert any(
        c["name"] == "JSESSIONID" and c["value"] == "jsess_retried_4"
        for c in sess_out4a["cookies"]  # type: ignore[index]
    )

    # Case 4b: Mid-AJAX SSO redirect with expired TGC -> raises SESSION_EXPIRED
    clear_shared_dkmh_cache()
    calls4b: list[tuple[str, str]] = []
    prog4b = ScanProgress()
    c4b = _ReadOnlyHttpClient(state4, prog=prog4b)
    c4b._opener = _make_fake_mybk_opener(
        c4b.jar,
        prog4b,
        valid_jsess={"jsess_initial_4"},
        valid_tgc=set(),
        next_jsess_seq=[],
        fail_search_always=True,
        calls_log=calls4b,
    )
    with pytest.raises(ValueError, match="SESSION_EXPIRED"):
        _quick_refresh_dkmh_via_http(
            quick_codes=("CO2017",),
            existing_workspace=ws,
            storage_state=state4,
            prog=prog4b,
            client=c4b,
        )

    # ping_mybk_session_readonly: alive, expired, transient_error
    ping_calls: list[tuple[str, str]] = []
    c_ping = _ReadOnlyHttpClient(state2)
    c_ping._opener = _make_fake_mybk_opener(
        c_ping.jar,
        ScanProgress(),
        valid_jsess=set(),
        valid_tgc={"tgc_valid_abc"},
        next_jsess_seq=["jsess_ping_ok"],
        calls_log=ping_calls,
    )
    p_status, p_merged = ping_mybk_session_readonly(state2, client=c_ping)
    assert p_status == "alive"
    assert p_merged is not None
    assert any(c["value"] == "jsess_ping_ok" for c in p_merged["cookies"])

    class _BoomOpener:
        def open(self, _req, timeout=10.0):
            raise TimeoutError("simulated timeout")

    c_err = _ReadOnlyHttpClient(state1, opener=_BoomOpener())
    err_status, err_state = ping_mybk_session_readonly(state1, client=c_err)
    assert err_status == "transient_error"
    assert err_state is state1


def test_session_ping_logout_cloud_sliding_cookie_and_single_instance_probe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    server, st = create_server(host="127.0.0.1", port=0, root_dir=tmp_path)
    port = server.server_address[1]
    base = f"http://127.0.0.1:{port}"
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:
        with urlopen(f"{base}/") as resp:
            html = resp.read().decode("utf-8")
        m_csrf = re.search(r'name="csrf-token" content="([^"]+)"', html)
        assert m_csrf is not None
        csrf = m_csrf.group(1)

        # Load a workspace first so we can verify logout_mybk preserves it
        ws = _sample_hk262_workspace()
        st.load_workspace(ws, save_cache=False)

        # 1. POST /api/session/ping enforces CSRF (403) and extra="forbid" (400)
        with pytest.raises(HTTPError) as exc_csrf:
            urlopen(Request(f"{base}/api/session/ping", data=b"{}", method="POST"))
        assert exc_csrf.value.code == 403

        with pytest.raises(HTTPError) as exc_extra:
            urlopen(
                Request(
                    f"{base}/api/session/ping",
                    data=b'{"unexpected":1}',
                    headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
                    method="POST",
                )
            )
        assert exc_extra.value.code == 400

        # 2. Seed valid RAM session and test alive / rate-limit / transient / running-skip / expired
        secret_tok = "ultra_secret_jsession_999"
        st.mybk_storage_state = {
            "cookies": [{"name": "JSESSIONID", "value": secret_tok, "domain": "mybk.hcmut.edu.vn"}],
            "origins": [],
        }
        assert secret_tok not in repr(st)

        ping_behavior = {"mode": "alive", "calls": 0}

        def _fake_ping(storage):
            ping_behavior["calls"] += 1
            if ping_behavior["mode"] == "alive":
                return (
                    "alive",
                    {
                        "cookies": [
                            {
                                "name": "JSESSIONID",
                                "value": "ultra_secret_jsession_refreshed",
                                "domain": "mybk.hcmut.edu.vn",
                            }
                        ],
                        "origins": [],
                    },
                )
            if ping_behavior["mode"] == "transient_error":
                return ("transient_error", storage)
            return ("expired", None)

        monkeypatch.setattr(app_session_runner, "ping_mybk_session_readonly", _fake_ping)

        # Empty body is accepted
        req_ping = Request(
            f"{base}/api/session/ping",
            data=b"",
            headers={"X-CSRF-Token": csrf},
            method="POST",
        )
        with urlopen(req_ping) as resp:
            raw_ping = resp.read().decode("utf-8")
        assert secret_tok not in raw_ping
        assert "ultra_secret_jsession_refreshed" not in raw_ping
        p1 = json.loads(raw_ping)
        assert p1["ok"] is True
        assert p1["has_mybk_session"] is True
        assert p1["refreshed"] is True
        assert isinstance(p1["mybk_session_age_seconds"], int)
        assert ping_behavior["calls"] == 1

        # GET /api/state exposes mybk_session_age_seconds with zero secret leakage
        with urlopen(f"{base}/api/state") as resp:
            raw_state = resp.read().decode("utf-8")
        assert "ultra_secret_jsession_refreshed" not in raw_state
        st_json = json.loads(raw_state)
        assert st_json["has_mybk_session"] is True
        assert isinstance(st_json["mybk_session_age_seconds"], int)

        # Rate limit (<60s) skips network ping cleanly
        with urlopen(
            Request(
                f"{base}/api/session/ping",
                data=b"{}",
                headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
                method="POST",
            )
        ) as resp:
            p2 = json.loads(resp.read().decode("utf-8"))
        assert p2["has_mybk_session"] is True
        assert p2["refreshed"] is False
        assert ping_behavior["calls"] == 1

        # Skip cleanly while scan_status == "running"
        st.last_ping_at -= 120.0
        st.scan_status = "running"
        with urlopen(
            Request(
                f"{base}/api/session/ping",
                data=b"{}",
                headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
                method="POST",
            )
        ) as resp:
            p_run = json.loads(resp.read().decode("utf-8"))
        assert p_run["has_mybk_session"] is True
        assert p_run["refreshed"] is False
        assert ping_behavior["calls"] == 1
        st.scan_status = "idle"

        # Transient error preserves cookies
        ping_behavior["mode"] = "transient_error"
        st.last_ping_at -= 120.0
        with urlopen(
            Request(
                f"{base}/api/session/ping",
                data=b"{}",
                headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
                method="POST",
            )
        ) as resp:
            p_tr = json.loads(resp.read().decode("utf-8"))
        assert p_tr["has_mybk_session"] is True
        assert p_tr["refreshed"] is False
        assert st.mybk_storage_state is not None
        assert ping_behavior["calls"] == 2

        # Expired wipes cookies
        ping_behavior["mode"] = "expired"
        st.last_ping_at -= 120.0
        with urlopen(
            Request(
                f"{base}/api/session/ping",
                data=b"{}",
                headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
                method="POST",
            )
        ) as resp:
            p_exp = json.loads(resp.read().decode("utf-8"))
        assert p_exp["has_mybk_session"] is False
        assert p_exp["refreshed"] is False
        assert p_exp["mybk_session_age_seconds"] is None
        assert st.mybk_storage_state is None

        # 3. POST /api/session/logout_mybk clears ONLY MyBK session and preserves workspace
        st.mybk_storage_state = {
            "cookies": [{"name": "JSESSIONID", "value": "to_clear"}],
            "origins": [],
        }
        st.mybk_session_updated_at = time.monotonic()
        with pytest.raises(HTTPError) as exc_logout_bad:
            urlopen(
                Request(
                    f"{base}/api/session/logout_mybk",
                    data=b'{"bad":true}',
                    headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
                    method="POST",
                )
            )
        assert exc_logout_bad.value.code == 400

        with urlopen(
            Request(
                f"{base}/api/session/logout_mybk",
                data=b"{}",
                headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
                method="POST",
            )
        ) as resp:
            logout_res = json.loads(resp.read().decode("utf-8"))
        assert logout_res == {"ok": True, "has_mybk_session": False}
        assert st.mybk_storage_state is None
        assert st.mybk_session_updated_at is None
        assert st.workspace is not None
        assert st.last_result is not None

        # 4. run_web_server() single-instance probe reuses this running local server
        assert app_server._probe_existing_local_server("127.0.0.1", port) is True
        opened_urls: list[str] = []
        monkeypatch.setattr(app_server.webbrowser, "open", lambda u: opened_urls.append(u) or True)

        def _forbid_create_server(**_kwargs):
            raise AssertionError("create_server should not be called when local server is healthy")

        monkeypatch.setattr(app_server, "create_server", _forbid_create_server)
        app_server.run_web_server(host="127.0.0.1", port=port, open_browser=True)
        assert opened_urls == [f"http://127.0.0.1:{port}"]
    finally:
        server.shutdown()
        th.join()
        server.server_close()

    # 5. Cloud sliding Set-Cookie re-emission after >= 300s
    monkeypatch.undo()
    cloud_srv, _cloud_st = create_server(host="0.0.0.0", port=0, root_dir=tmp_path, cloud_mode=True)
    cloud_port = cloud_srv.server_address[1]
    cloud_base = f"http://127.0.0.1:{cloud_port}"
    cloud_th = threading.Thread(target=cloud_srv.serve_forever, daemon=True)
    cloud_th.start()
    try:
        # Local probe must reject cloud-mode server
        assert app_server._probe_existing_local_server("127.0.0.1", cloud_port) is False

        jar = CookieJar()
        opener = build_opener(HTTPCookieProcessor(jar))
        with opener.open(f"{cloud_base}/") as r_init:
            sc_init = r_init.headers.get("Set-Cookie", "")
        assert "hcmut_sid=" in sc_init and "Max-Age=1800" in sc_init

        # Immediate follow-up (<300s) does NOT re-emit Set-Cookie
        with opener.open(f"{cloud_base}/api/state") as r_mid:
            assert r_mid.headers.get("Set-Cookie") is None

        # Age cookie_issued_at past 300s via clock advance -> Set-Cookie re-emits Max-Age=1800
        real_monotonic = time.monotonic
        monkeypatch.setattr(app_server, "monotonic", lambda: real_monotonic() + 305.0)
        monkeypatch.setattr(app_state, "monotonic", lambda: real_monotonic() + 305.0)
        with opener.open(f"{cloud_base}/api/state") as r_slide:
            sc_slide = r_slide.headers.get("Set-Cookie", "")
        assert "hcmut_sid=" in sc_slide
        assert "Max-Age=1800" in sc_slide
        assert "HttpOnly" in sc_slide
    finally:
        cloud_srv.shutdown()
        cloud_th.join()
        cloud_srv.server_close()


def test_redirect_handler_upgrades_mybk_app_http_to_https_while_blocking_dkmh_downgrade():
    """MyBK /app/ GET http:// redirects upgrade cleanly to https://; /dkmh/ & mutations stay blocked."""
    prog = ScanProgress()
    handler = _ReadOnlyRedirectHandler(prog=prog)
    empty_headers = HTTPMessage()
    fp = io.BytesIO(b"")
    base_app_req = Request(mybk_security.URL_APP_CAS_LOGIN, method="GET")

    # 1. http://mybk.hcmut.edu.vn/app/... GET redirects are upgraded to https:// with 0 blocks
    r1 = handler.redirect_request(
        base_app_req,
        fp,
        302,
        "Found",
        empty_headers,
        "http://mybk.hcmut.edu.vn/app/login/cas?ticket=ST-APP-1",
    )
    assert r1 is not None
    assert r1.full_url == "https://mybk.hcmut.edu.vn/app/login/cas?ticket=ST-APP-1"

    r2 = handler.redirect_request(
        r1,
        fp,
        302,
        "Found",
        empty_headers,
        "http://mybk.hcmut.edu.vn/app/",
    )
    assert r2 is not None
    assert r2.full_url == "https://mybk.hcmut.edu.vn/app/"
    assert prog.blocked_requests == 0

    # 2. http://mybk.hcmut.edu.vn/dkmh/... downgrade remains STRICTLY blocked
    with pytest.raises(ValueError, match="chỉ đọc"):
        handler.redirect_request(
            Request(URL_DKMH, method="GET"),
            fp,
            302,
            "Found",
            empty_headers,
            "http://mybk.hcmut.edu.vn/dkmh/dangKyMonHocForm.action",
        )

    # 3. /app/ mutation keyword and non-GET /app/ redirects remain STRICTLY blocked
    with pytest.raises(ValueError, match="chỉ đọc"):
        handler.redirect_request(
            base_app_req,
            fp,
            302,
            "Found",
            empty_headers,
            "http://mybk.hcmut.edu.vn/app/dang-ky",
        )
    with pytest.raises(ValueError, match="chỉ đọc"):
        handler.redirect_request(
            Request(mybk_security.URL_APP_CAS_LOGIN, data=b"a=1", method="POST"),
            fp,
            307,
            "Temporary Redirect",
            empty_headers,
            "http://mybk.hcmut.edu.vn/app/login",
        )
    with pytest.raises(ValueError, match="chỉ đọc"):
        handler.redirect_request(
            base_app_req,
            fp,
            302,
            "Found",
            empty_headers,
            "http://evil.example.com/app/",
        )
    assert prog.blocked_requests == 4


def test_sso_login_password_preservation_username_normalization_and_diagnostics():
    # 1. ScanStartRequest preserves leading/trailing spaces in password while trimming other fields
    req = ScanStartRequest(
        mode="  credentials  ",  # type: ignore[arg-type]
        username="  ten.nguyen@HCMUT.EDU.VN  ",
        password="  Sec ret!  ",
        target_dot_hint="  HK252  ",
        only_codes=["  co2017 ", "CO2017", "  mt1003  "],
    )
    assert req.mode == "credentials"
    assert req.username == "ten.nguyen@HCMUT.EDU.VN"
    assert req.password == "  Sec ret!  "
    assert req.target_dot_hint == "HK252"
    assert req.only_codes == ["CO2017", "MT1003"]

    # 2. _normalize_hcmut_username strips @hcmut.edu.vn (any case) and rejects external emails
    assert (
        mybk_http_client._normalize_hcmut_username("  ten.nguyen123@HCMUT.EDU.VN  ")
        == "ten.nguyen123"
    )
    assert (
        mybk_http_client._normalize_hcmut_username("ten.nguyen123@hcmut.edu.vn") == "ten.nguyen123"
    )
    assert mybk_http_client._normalize_hcmut_username("  ten.nguyen123 ") == "ten.nguyen123"
    with pytest.raises(RuntimeError, match="BKNetID"):
        mybk_http_client._normalize_hcmut_username("student@gmail.com")

    # Explicit :443 port is allowed on allowlisted HTTPS URLs; non-443 ports stay blocked
    assert mybk_security.is_request_allowed_readonly(
        "GET", "https://mybk.hcmut.edu.vn:443/dkmh/dangKyMonHocForm.action"
    )
    assert mybk_http_client._is_http_client_request_allowed(
        "POST", "https://sso.hcmut.edu.vn:443/cas/login"
    )
    assert not mybk_security.is_request_allowed_readonly(
        "GET", "https://mybk.hcmut.edu.vn:8443/dkmh/dangKyMonHocForm.action"
    )

    cas_form_html = (
        '<form id="fm1" action="/cas/login;jsessionid=CAS1?service=https%3A%2F%2Fmybk.hcmut.edu.vn%2Fdkmh%2FdangKyMonHocForm.action" method="post">'
        '<input type="text" name="username" value=""/>'
        '<input type="password" name="password" value=""/>'
        '<input type="checkbox" name="warn" value="true"/>'
        '<input type="hidden" name="lt" value="LT-123"/>'
        '<input type="hidden" name="execution" value="e1s1"/>'
        '<input type="hidden" name="_eventId" value="submit"/>'
        '<input type="submit" name="submit" value="Login"/>'
        '<input type="reset" name="reset" value="Clear"/>'
        "</form>"
    )

    def _make_mock_client(handler_fn):
        class _MockOpener:
            def open(self, req_obj, timeout=15.0):
                return handler_fn(req_obj)

        return mybk_http_client._ReadOnlyHttpClient(None, opener=_MockOpener())

    # 3. Browser-faithful headers (Chrome UA, Origin, Content-Type without charset) & verbatim password
    seen_post: dict[str, object] = {}

    def _happy_handler(req_obj):
        hdrs = HTTPMessage()
        if req_obj.get_method() == "GET":
            return addinfourl(
                io.BytesIO(cas_form_html.encode("utf-8")),
                hdrs,
                "https://sso.hcmut.edu.vn/cas/login?service=https%3A%2F%2Fmybk.hcmut.edu.vn%2Fdkmh%2FdangKyMonHocForm.action",
                code=200,
            )
        seen_post["headers"] = {k.lower(): v for k, v in req_obj.header_items()}
        seen_post["body"] = req_obj.data.decode("utf-8") if req_obj.data else ""
        return addinfourl(
            io.BytesIO(b"<html>DKMH OK</html>"),
            hdrs,
            mybk_security.URL_DKMH,
            code=200,
        )

    st, final_url, body = mybk_http_client._cas_login_via_http(
        _make_mock_client(_happy_handler),
        username="ten.nguyen@HCMUT.edu.vn",
        password="  pw 123  ",
        service_url=mybk_security.URL_DKMH,
    )
    assert st == 200
    assert final_url == mybk_security.URL_DKMH
    assert "DKMH OK" in body
    post_hdrs = seen_post["headers"]
    assert isinstance(post_hdrs, dict)
    assert "Chrome/" in post_hdrs["user-agent"]
    assert "HCMUT-DKMH-Planner" not in post_hdrs["user-agent"]
    assert post_hdrs["origin"] == "https://sso.hcmut.edu.vn"
    assert post_hdrs["content-type"] == "application/x-www-form-urlencoded"
    assert "charset" not in post_hdrs["content-type"].lower()
    post_body = str(seen_post["body"])
    assert "username=ten.nguyen&" in post_body
    assert "password=++pw+123++&" in post_body

    # 4a. HTTP 401 HTTPError parses #msg.errors + appends MSSV hint for numeric username
    def _err_401_handler(req_obj):
        hdrs = HTTPMessage()
        if req_obj.get_method() == "GET":
            return addinfourl(
                io.BytesIO(cas_form_html.encode("utf-8")),
                hdrs,
                "https://sso.hcmut.edu.vn/cas/login",
                code=200,
            )
        err_html = b'<div id="msg" class="errors">The credentials you provided cannot be determined to be authentic.</div>'
        raise HTTPError(
            req_obj.full_url,
            401,
            "Unauthorized",
            hdrs,
            io.BytesIO(err_html),
        )

    with pytest.raises(ValueError) as exc_401:
        mybk_http_client._cas_login_via_http(
            _make_mock_client(_err_401_handler),
            username="2312345",
            password="wrong",
            service_url=mybk_security.URL_DKMH,
        )
    msg_401 = str(exc_401.value)
    assert "HTTP 401" in msg_401
    assert "cannot be determined to be authentic" in msg_401
    assert "MSSV" in msg_401

    # 4b. HTTP 403 clearly reports HTTP 403 & Edge hint
    def _err_403_handler(req_obj):
        hdrs = HTTPMessage()
        if req_obj.get_method() == "GET":
            return addinfourl(
                io.BytesIO(cas_form_html.encode("utf-8")),
                hdrs,
                "https://sso.hcmut.edu.vn/cas/login",
                code=200,
            )
        raise HTTPError(
            req_obj.full_url,
            403,
            "Forbidden",
            hdrs,
            io.BytesIO(b"<html>403 Forbidden</html>"),
        )

    with pytest.raises(ValueError) as exc_403:
        mybk_http_client._cas_login_via_http(
            _make_mock_client(_err_403_handler),
            username="ten.nguyen",
            password="pw",
            service_url=mybk_security.URL_DKMH,
        )
    assert "HTTP 403" in str(exc_403.value)
    assert "Edge" in str(exc_403.value)

    # 4c. Silent 200 WebFlow reset retries once automatically and succeeds on attempt 2
    post_attempts = {"n": 0}

    def _webflow_retry_ok_handler(req_obj):
        hdrs = HTTPMessage()
        if req_obj.get_method() == "GET":
            return addinfourl(
                io.BytesIO(cas_form_html.encode("utf-8")),
                hdrs,
                "https://sso.hcmut.edu.vn/cas/login",
                code=200,
            )
        post_attempts["n"] += 1
        if post_attempts["n"] == 1:
            return addinfourl(
                io.BytesIO(cas_form_html.encode("utf-8")),
                hdrs,
                "https://sso.hcmut.edu.vn/cas/login",
                code=200,
            )
        return addinfourl(
            io.BytesIO(b"<html>DKMH RETRY OK</html>"),
            hdrs,
            mybk_security.URL_DKMH,
            code=200,
        )

    st_r, url_r, body_r = mybk_http_client._cas_login_via_http(
        _make_mock_client(_webflow_retry_ok_handler),
        username="ten.nguyen",
        password="pw",
        service_url=mybk_security.URL_DKMH,
    )
    assert post_attempts["n"] == 2
    assert st_r == 200
    assert url_r == mybk_security.URL_DKMH
    assert "RETRY OK" in body_r

    # 4d. Persistent silent 200 WebFlow reset raises clear diagnostic error after 1 retry
    persist_attempts = {"n": 0}

    def _webflow_always_blank_handler(req_obj):
        hdrs = HTTPMessage()
        if req_obj.get_method() == "POST":
            persist_attempts["n"] += 1
        return addinfourl(
            io.BytesIO(cas_form_html.encode("utf-8")),
            hdrs,
            "https://sso.hcmut.edu.vn/cas/login",
            code=200,
        )

    with pytest.raises(ValueError, match="HTTP 200 không kèm thông báo lỗi"):
        mybk_http_client._cas_login_via_http(
            _make_mock_client(_webflow_always_blank_handler),
            username="ten.nguyen",
            password="pw",
            service_url=mybk_security.URL_DKMH,
        )
    assert persist_attempts["n"] == 2

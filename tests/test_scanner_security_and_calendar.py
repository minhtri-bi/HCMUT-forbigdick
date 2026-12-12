"""Regression tests for MyBK scanner security/concurrency/cache and BKalendar date/RFC5545 fixes.

Covers audit findings:
- H-SEC-1, L-SCAN-1: unified path validation, matrix-param/traversal/case bypasses, URL log sanitization
- H-SEC-7: SWR cache no detached daemon threads after http.close(), no empty overwrite on revalidation
- H-SEC-8: HTTP 200 overload/empty retry, no global negative section caching, action scrubbing
- H-BUG-4: Struts2 re-prime single-flight dedup, pause barrier, SSO check, conditional auth_gen bump
- M-SCAN-1..3: independent CTĐT/TKB caching, Stage-5 fallback with monHocId hit, quick refresh hygiene
- H-BUG-8, M-CAL-1..3, L-CAL-1: BKalendar late-start HK1/HK3, per-row anchoring, 2026 Week 53, RFC 5545
"""

from __future__ import annotations

import io
import json
import threading
import time
from datetime import datetime
from http.client import HTTPMessage
from typing import Any
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPCookieProcessor, HTTPSHandler, Request, build_opener
from urllib.response import addinfourl

import pytest

from hcmut_planner.domain.calendar_math import (
    _weeks_list_to_indexed_tuple,
    parse_week_pipe_string,
    resolve_start_monday_utc,
)
from hcmut_planner.domain.models import (
    TkbCalendarRow,
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
    WorkspaceSlot,
)
from hcmut_planner.mybk import http_client as mybk_http_client
from hcmut_planner.mybk import scanner as mybk_scanner_mod
from hcmut_planner.mybk import security as mybk_security
from hcmut_planner.mybk.http_client import (
    ScanProgress,
    _is_http_client_request_allowed,
    _make_dkmh_http_caller,
    _ReadOnlyHttpClient,
    _ReadOnlyRedirectHandler,
    _SingleFlightTTLCache,
    _upgrade_safe_mybk_app_http_url,
    clear_shared_dkmh_cache,
)
from hcmut_planner.mybk.scanner import (
    _quick_refresh_dkmh_via_http,
    _scan_mybk_via_http,
)
from hcmut_planner.mybk.security import (
    ALLOWED_DKMH_GET,
    ALLOWED_DKMH_POST,
    URL_DKMH,
    is_request_allowed_readonly,
)
from hcmut_planner.mybk.tkb_paste_parser import (
    extract_tkb_rows_from_json,
    parse_bkalendar_paste,
    parse_tkb_rows_from_tables,
)
from hcmut_planner.planner import calendar_ics
from hcmut_planner.planner.calendar_ics import (
    _escape_ical_text,
    build_calendar_export_bundle,
    format_ical_calendar,
    rows_from_selected_plan,
)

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
        "cookies": [{"name": "JSESSIONID", "value": "sid-sec-test", "domain": "mybk.hcmut.edu.vn"}],
        "origins": [],
    }
    client = _ReadOnlyHttpClient(storage_state, prog=prog, timeout=5.0)
    client._opener = build_opener(
        HTTPCookieProcessor(client.jar),
        _ReadOnlyRedirectHandler(prog=prog),
        handler,
    )
    return client


def _make_sec_html(group: str = "L01", action_txt: str = "Đã đăng ký") -> str:
    return (
        "<table class='gridTable'>"
        f"<tr><td>{group}</td><td>12 / 40</td><td></td><td></td><td></td><td></td><td></td><td>{action_txt}</td></tr>"
        "<tr><td colspan='8'><table>"
        "<tr><td>Thứ 2</td><td>2 - 4</td><td>H6-201</td><td>CS2</td><td>GV</td><td>1-15</td></tr>"
        "</table></td></tr>"
        "</table>"
    )


def _base_workspace(registered_d1: dict[str, str] | None = None) -> WorkspaceData:
    return WorkspaceData(
        term="HK262",
        dot_dk_name="HK262_D2",
        courses=(
            WorkspaceCourse(code="CO2017", name="Hệ điều hành", credits=3),
            WorkspaceCourse(code="CO3029", name="Khai phá dữ liệu", credits=3),
        ),
        sections=(
            WorkspaceSection(
                code="CO2017",
                group="L01",
                registered=10,
                capacity=40,
                slots=(WorkspaceSlot(day=2, start=2, end=4, room="H6-201", campus="CS2"),),
            ),
        ),
        registered_d1=registered_d1 if registered_d1 is not None else {"CO2017": "L01"},
    )


# ---------------------------------------------------------------------------
# H-SEC-1 & L-SCAN-1: Unified path validation + blocked URL sanitization
# ---------------------------------------------------------------------------


def test_readonly_allowlist_blocks_matrix_params_traversal_and_uppercase_dkmh() -> None:
    """H-SEC-1: All 3 gates block matrix params, traversal, encoded bypasses, uppercase /DKMH/, and chon/hieuchinh."""
    blocked_cases = [
        ("POST", "https://mybk.hcmut.edu.vn/dkmh/getKetQuaDangKy.action;x=/../dangKy.action"),
        ("POST", "https://mybk.hcmut.edu.vn/dkmh/getKetQuaDangKy.action;x=/dangKy.action"),
        ("POST", "https://mybk.hcmut.edu.vn/dkmh/getKetQuaDangKy.action;jsessionid=ABC;y=1"),
        ("POST", "https://mybk.hcmut.edu.vn/dkmh;jsessionid=ABC/getKetQuaDangKy.action"),
        ("GET", "https://mybk.hcmut.edu.vn/DKMH/huy.action"),
        ("GET", "https://mybk.hcmut.edu.vn/DkMh/dangKyMonHoc.action"),
        ("GET", "https://mybk.hcmut.edu.vn/foo/dkmh/huy.action"),
        ("POST", "https://mybk.hcmut.edu.vn/app/../dkmh/chonNhom.action"),
        ("GET", "https://mybk.hcmut.edu.vn/app/%2e%2e/dkmh/huy.action"),
        ("GET", "https://mybk.hcmut.edu.vn/app/%2E%2E/dkmh/huy.action"),
        ("POST", "https://mybk.hcmut.edu.vn/dkmh/getKetQuaDangKy.action%3bx=1"),
        ("GET", "https://mybk.hcmut.edu.vn/app/foo%2fbar"),
        ("GET", "https://mybk.hcmut.edu.vn/app/foo%5cbar"),
        ("GET", "https://mybk.hcmut.edu.vn/app/foo\\bar"),
        ("GET", "https://mybk.hcmut.edu.vn/dkmh//getKetQuaDangKy.action"),
        ("GET", "https://mybk.hcmut.edu.vn/app/\x00login"),
        ("GET", "https://mybk.hcmut.edu.vn/app/login\r\nX-Inject:1"),
        ("POST", "https://mybk.hcmut.edu.vn/api/chon-nhom"),
        ("POST", "https://mybk.hcmut.edu.vn/api/hieuChinhDangKy"),
        ("POST", "https://mybk.hcmut.edu.vn/app/chon"),
        ("POST", "https://mybk.hcmut.edu.vn/app/hieuchinh"),
    ]
    for method, url in blocked_cases:
        assert not is_request_allowed_readonly(method, url), (
            f"is_request_allowed_readonly allowed {method} {url}"
        )
        assert not _is_http_client_request_allowed(method, url), (
            f"_is_http_client_request_allowed allowed {method} {url}"
        )

    # _upgrade_safe_mybk_app_http_url must also reject traversal, matrix params, chon/hieuchinh, uppercase /DKMH/
    for bad_http_url in [
        "http://mybk.hcmut.edu.vn/app/../dkmh/dangKyMonHocForm.action",
        "http://mybk.hcmut.edu.vn/app/login;x=/../dkmh/huy.action",
        "http://mybk.hcmut.edu.vn/app/%2e%2e/dkmh/home.action",
        "http://mybk.hcmut.edu.vn/app/chon-nhom",
        "http://mybk.hcmut.edu.vn/app/hieuchinh",
        "http://mybk.hcmut.edu.vn/DKMH/home.action",
        "http://mybk.hcmut.edu.vn/app//login",
    ]:
        assert _upgrade_safe_mybk_app_http_url("GET", bad_http_url) is None, (
            f"Should not upgrade unsafe URL {bad_http_url}"
        )

    # Valid trailing ;jsessionid=... on all 8 POST + 2 GET DKMH allowlist endpoints MUST remain allowed
    for ep in ALLOWED_DKMH_GET:
        url = f"https://mybk.hcmut.edu.vn{ep};jsessionid=ABC123.node_1"
        assert is_request_allowed_readonly("GET", url)
        assert _is_http_client_request_allowed("GET", url)
    for ep in ALLOWED_DKMH_POST:
        url = f"https://mybk.hcmut.edu.vn{ep};jsessionid=ABC123.node_1"
        assert is_request_allowed_readonly("POST", url)
        assert _is_http_client_request_allowed("POST", url)

    # Legitimate MyBK API POSTs carrying ?tuychon=... in QUERY string (not path) remain allowed
    assert is_request_allowed_readonly("POST", mybk_security.URL_API_CTDT_INFO)
    assert _is_http_client_request_allowed("POST", mybk_security.URL_API_CTDT_INFO)
    assert is_request_allowed_readonly("POST", mybk_security.URL_API_CTDT_GRADES)
    assert _is_http_client_request_allowed("POST", mybk_security.URL_API_CTDT_GRADES)

    # Valid HTTP /app/ upgrade still works
    assert (
        _upgrade_safe_mybk_app_http_url("GET", "http://mybk.hcmut.edu.vn/app/login/cas?ticket=ST-1")
        == "https://mybk.hcmut.edu.vn/app/login/cas?ticket=ST-1"
    )


def test_blocked_url_value_error_sanitizes_query_and_jsessionid() -> None:
    """L-SCAN-1: Blocked URL exceptions & prog.blocked_urls strip query strings, ticket=, and ;jsessionid=."""
    prog = ScanProgress()
    handler = _ReadOnlyRedirectHandler(prog=prog)
    base_req = Request(URL_DKMH, method="GET")
    bad_target = (
        "https://mybk.hcmut.edu.vn/dkmh/huyDangKy.action;jsessionid=SECRET_JSID_999"
        "?ticket=ST-SECRET-888&token=TOPSECRET"
    )
    with pytest.raises(ValueError) as exc_redir:
        handler.redirect_request(base_req, io.BytesIO(b""), 302, "Found", HTTPMessage(), bad_target)
    msg_redir = str(exc_redir.value)
    assert "mybk.hcmut.edu.vn/dkmh/huyDangKy.action" in msg_redir
    for secret in ("SECRET_JSID_999", "ST-SECRET-888", "TOPSECRET", "?"):
        assert secret not in msg_redir
    assert all("SECRET_JSID_999" not in u for u in prog.blocked_urls)

    client = _ReadOnlyHttpClient(None, prog=prog)
    try:
        with pytest.raises(ValueError) as exc_cli:
            client._check_allowed("POST", bad_target)
        msg_cli = str(exc_cli.value)
        assert "mybk.hcmut.edu.vn/dkmh/huyDangKy.action" in msg_cli
        for secret in ("SECRET_JSID_999", "ST-SECRET-888", "TOPSECRET", "?"):
            assert secret not in msg_cli
        assert all("SECRET_JSID_999" not in u for u in prog.blocked_urls)
    finally:
        client.close()


# ---------------------------------------------------------------------------
# H-SEC-7: SWR cache no detached threads after http.close() & no empty poisoning
# ---------------------------------------------------------------------------


def test_swr_cache_no_detached_threads_after_http_close_and_no_empty_poisoning(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """H-SEC-7: Scan SWR refresh does not outlive http.close() and empty [] never overwrites valid cache."""
    # Part 1: Direct cache unit test — empty [] revalidation never overwrites valid non-empty entry
    cache = _SingleFlightTTLCache(max_entries=16)
    val1, hit1 = cache.get_or_fetch(
        ("course", "555", "CO2017"),
        lambda: ["valid_section"],
        ttl_seconds=0.02,
        stale_ttl_seconds=30.0,
        negative_ttl_seconds=60.0,
        sync_revalidate=True,
    )
    assert val1 == ["valid_section"] and hit1 is False
    time.sleep(0.04)

    # Revalidation returns empty [] -> must NOT overwrite valid cached entry and must return stale!
    val2, hit2 = cache.get_or_fetch(
        ("course", "555", "CO2017"),
        list,
        ttl_seconds=60.0,
        stale_ttl_seconds=300.0,
        negative_ttl_seconds=60.0,
        sync_revalidate=True,
    )
    assert val2 == ["valid_section"]
    assert hit2 is True
    # Entry still preserves non-empty value even after empty revalidation
    val3, hit3 = cache.get_or_fetch(
        ("course", "555", "CO2017"),
        lambda: ["v3_fresh"],
        ttl_seconds=60.0,
        stale_ttl_seconds=300.0,
        sync_revalidate=True,
    )
    assert val3 == ["v3_fresh"] and hit3 is False

    # Part 2: End-to-end _scan_mybk_via_http during SWR stale window — zero HTTP calls after close()!
    clear_shared_dkmh_cache()
    # Expire only the fresh window; use the same cache writer as a real scan.
    stale_sec = WorkspaceSection(
        code="CO2017",
        group="L01",
        registered=15,
        capacity=40,
        action="",
        slots=(WorkspaceSlot(day=2, start=2, end=4, room="H6-201", campus="CS2"),),
    )
    shared = mybk_http_client._SHARED_DKMH_CACHE
    key = ("course", "555", "CO2017")
    seeded_at = time.monotonic() - 5.0
    with monkeypatch.context() as clock:
        clock.setattr(time, "monotonic", lambda: seeded_at)
        assert shared.put(key, [stale_sec], ttl_seconds=1.0, stale_ttl_seconds=200.0)
    assert not shared.get(key)[0]
    mybk_http_client._SHARED_MONHOC_ID_CACHE.put(
        ("monhoc_id", "555", "CO2017"), ("1001", "Hệ điều hành", 3), ttl_seconds=1800.0
    )

    closed_flag = threading.Event()
    used_after_close = threading.Event()

    class _CloseWatchHandler(HTTPSHandler):
        def https_open(self, req: Request) -> Any:
            if closed_flag.is_set():
                used_after_close.set()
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
                return _ok_resp(req.full_url, _DOT_HTML)
            if path in {
                "/dkmh/ketQuaDangKyView.action",
                "/dkmh/getLichDangKy.action",
                "/dkmh/getDanhSachMonHocDangKy.action",
                "/dkmh/getKetQuaDangKy.action",
            }:
                return _ok_resp(req.full_url, "<div>ok</div>")
            if path == "/dkmh/searchMonHocDangKy.action":
                return _ok_resp(
                    req.full_url,
                    "<table><tr onclick='getThongTinNhomLopMonHoc(this, 1001)'><td>1</td><td>CO2017</td><td>HĐH</td><td>3</td></tr></table>",
                )
            if path == "/dkmh/getThongTinNhomLopMonHoc.action":
                time.sleep(0.05)
                # Return empty valid table -> must NOT poison the existing cached non-empty entry!
                return _ok_resp(req.full_url, "<table class='gridTable'></table>")
            return _ok_resp(req.full_url, "<div>ok</div>")

    prog = ScanProgress()
    client = _make_client_with_handler(_CloseWatchHandler(), prog=prog)
    try:
        ws = _scan_mybk_via_http(
            mode="session",
            audit_mode="session",
            prog=prog,
            emit=lambda _s, _p, _m: None,
            client=client,
            extra_codes=("CO2017",),
        )
    finally:
        client.close()
        closed_flag.set()

    time.sleep(0.12)
    assert not used_after_close.is_set(), "Detached SWR thread accessed http client after close()!"
    assert any(s.code == "CO2017" and s.group == "L01" for s in ws.sections)
    # A second empty revalidation must still return the original section.
    cached, hit = shared.get_or_fetch(
        key, list, ttl_seconds=1.0, stale_ttl_seconds=200.0, sync_revalidate=True
    )
    assert hit and cached == [stale_sec]


# ---------------------------------------------------------------------------
# H-SEC-8: HTTP 200 overload retry + no negative section cache + action scrub
# ---------------------------------------------------------------------------


def test_shared_dkmh_cache_rejects_http200_overload_and_scrubs_student_action(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """H-SEC-8: HTTP 200 overload/empty HTML retries instead of caching [], 0-sec not negative-cached, action scrubbed."""
    # Synthetic overload must not throttle later tests in the same process.
    monkeypatch.setattr(
        mybk_http_client,
        "_PUBLIC_READS",
        mybk_http_client._AimdConcurrencyController(initial_limit=4),
    )
    clear_shared_dkmh_cache()

    # 1. _post_with_retry retries HTTP 200 overload & empty HTML, succeeding on retry
    calls = {"n": 0}

    class _OverloadRetryHandler(HTTPSHandler):
        def https_open(self, req: Request) -> Any:
            calls["n"] += 1
            if calls["n"] == 1:
                return _ok_resp(
                    req.full_url,
                    "<html><body><div>H&#7879; th&#7889;ng &#272;KMH &#273;ang qu&#225; t&#7843;i, vui l&#242;ng ch&#7901; 15 gi&#226;y</div></body></html>",
                )
            if calls["n"] == 2:
                return _ok_resp(req.full_url, "   ")
            return _ok_resp(req.full_url, _make_sec_html("L02", "Đã đăng ký"))

    client = _make_client_with_handler(_OverloadRetryHandler())
    try:
        _, post_retry = _make_dkmh_http_caller(
            client,
            {"hk_id": "710", "dot_id": "555"},
            max_transient_retries=2,
            backoff_base=0.0,
            sleep_fn=lambda _s: None,
        )
        html = post_retry("getThongTinNhomLopMonHoc.action", {"monHocId": "1001"})
        assert "L02" in html
        assert calls["n"] == 3
    finally:
        client.close()

    # 2. Persistent HTTP 200 overload raises HTTPError instead of returning []
    class _AlwaysOverloadHandler(HTTPSHandler):
        def https_open(self, req: Request) -> Any:
            return _ok_resp(req.full_url, "<html><body>Hệ thống đang quá tải</body></html>")

    client2 = _make_client_with_handler(_AlwaysOverloadHandler())
    try:
        _, post_retry2 = _make_dkmh_http_caller(
            client2,
            {"hk_id": "710", "dot_id": "555"},
            max_transient_retries=1,
            backoff_base=0.0,
            sleep_fn=lambda _s: None,
        )
        with pytest.raises(HTTPError):
            post_retry2("getThongTinNhomLopMonHoc.action", {"monHocId": "1001"})
    finally:
        client2.close()

    # 3. Shared cache scrubs WorkspaceSection.action == "" and does NOT negative-cache 0-section courses
    clear_shared_dkmh_cache()
    sec_fetch_counts = {"1001": 0, "1002": 0}

    class _ScrubAndNoNegHandler(HTTPSHandler):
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
                return _ok_resp(req.full_url, "<div>ok</div>")
            if path == "/dkmh/searchMonHocDangKy.action":
                return _ok_resp(
                    req.full_url,
                    "<table>"
                    "<tr onclick='getThongTinNhomLopMonHoc(this, 1001)'><td>1</td><td>CO2017</td><td>HĐH</td><td>3</td></tr>"
                    "<tr onclick='getThongTinNhomLopMonHoc(this, 1002)'><td>2</td><td>CO3029</td><td>DM</td><td>3</td></tr>"
                    "</table>",
                )
            if path == "/dkmh/getThongTinNhomLopMonHoc.action":
                if "monHocId=1001" in body:
                    sec_fetch_counts["1001"] += 1
                    return _ok_resp(req.full_url, _make_sec_html("L01", "Đã đăng ký / Hủy"))
                if "monHocId=1002" in body:
                    sec_fetch_counts["1002"] += 1
                    # First user sees 0 sections; second user sees newly opened section!
                    if sec_fetch_counts["1002"] == 1:
                        return _ok_resp(req.full_url, "<table class='gridTable'></table>")
                    return _ok_resp(req.full_url, _make_sec_html("L09", "Chọn"))
            return _ok_resp(req.full_url, "<div>ok</div>")

    ws_in = _base_workspace()
    c_a = _make_client_with_handler(_ScrubAndNoNegHandler())
    c_b = _make_client_with_handler(_ScrubAndNoNegHandler())
    try:
        ws_a = _quick_refresh_dkmh_via_http(
            quick_codes=("CO2017", "CO3029"),
            existing_workspace=ws_in,
            storage_state=None,
            client=c_a,
        )
        ws_b = _quick_refresh_dkmh_via_http(
            quick_codes=("CO2017", "CO3029"),
            existing_workspace=ws_in,
            storage_state=None,
            client=c_b,
        )
    finally:
        c_a.close()
        c_b.close()

    # CO2017 was cached with scrubbed action == "" (never leaks User A's "Đã đăng ký / Hủy")
    assert sec_fetch_counts["1001"] == 1
    co2017_b = [s for s in ws_b.sections if s.code == "CO2017"]
    assert len(co2017_b) == 1
    assert co2017_b[0].action == ""
    assert all(s.action == "" for s in ws_a.sections if s.code == "CO2017")

    # CO3029 had 0 sections on call 1 -> NOT negative-cached -> call 2 fetched live and got L09!
    assert sec_fetch_counts["1002"] == 2
    assert any(s.code == "CO3029" and s.group == "L09" for s in ws_b.sections)


# ---------------------------------------------------------------------------
# H-BUG-4: Struts2 re-prime dedup, barrier, SSO check, conditional auth_gen
# ---------------------------------------------------------------------------


def test_struts_reprime_single_flight_dedup_barrier_and_no_false_gen_increment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """H-BUG-4: 2 concurrent 500s re-prime once; peers pause on barrier; failed/SSO re-prime does not bump gen."""
    # Exercise two concurrent failures independently of any previous cooldown.
    monkeypatch.setattr(
        mybk_http_client,
        "_PUBLIC_READS",
        mybk_http_client._AimdConcurrencyController(initial_limit=2),
    )
    # Part 1: 2 concurrent workers hit HTTP 500 -> exactly 1 re-prime; 3rd peer pauses until re-prime finishes
    reprime_form_calls = 0
    reprime_in_progress = threading.Event()
    reprime_release = threading.Event()
    peer_hit_during_reprime = threading.Event()
    first_500_barrier = threading.Barrier(2)
    lock = threading.Lock()
    search_500_seen: set[str] = set()

    class _Concurrent500Handler(HTTPSHandler):
        def https_open(self, req: Request) -> Any:
            nonlocal reprime_form_calls
            path = urlsplit(req.full_url).path
            body = req.data.decode("utf-8", errors="ignore") if isinstance(req.data, bytes) else ""
            if path == "/dkmh/dangKyMonHocForm.action":
                with lock:
                    reprime_form_calls += 1
                reprime_in_progress.set()
                reprime_release.wait(timeout=3.0)
                return _ok_resp(req.full_url, _FORM_HTML)
            if path in {"/dkmh/ketQuaDangKyView.action", "/dkmh/getDanhSachMonHocDangKy.action"}:
                return _ok_resp(req.full_url, "<div>ok</div>")
            if path == "/dkmh/searchMonHocDangKy.action":
                if "msmh=PEER" in body:
                    if reprime_in_progress.is_set() and not reprime_release.is_set():
                        peer_hit_during_reprime.set()
                    return _ok_resp(req.full_url, "<table><tr><td>peer_ok</td></tr></table>")
                with lock:
                    is_first = body not in search_500_seen
                    if is_first:
                        search_500_seen.add(body)
                if is_first:
                    first_500_barrier.wait(timeout=3.0)
                    raise HTTPError(req.full_url, 500, "Internal Server Error", HTTPMessage(), None)
                return _ok_resp(req.full_url, f"<table><tr><td>ok:{body}</td></tr></table>")
            return _ok_resp(req.full_url, "<div>ok</div>")

    client = _make_client_with_handler(_Concurrent500Handler())
    # Allow concurrent open calls on our test handler (bypass custom-opener single-lock for concurrency test)
    client._default_opener = client._opener
    try:
        _, post_retry = _make_dkmh_http_caller(
            client,
            {"hk_id": "710", "dot_id": "555"},
            max_transient_retries=2,
            backoff_base=0.0,
            sleep_fn=lambda _s: None,
        )
        results: dict[str, str] = {}
        errors: list[BaseException] = []

        def _worker(tag: str) -> None:
            try:
                results[tag] = post_retry("searchMonHocDangKy.action", {"msmh": tag})
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        t1 = threading.Thread(target=_worker, args=("CO20",))
        t2 = threading.Thread(target=_worker, args=("CO30",))
        t1.start()
        t2.start()
        assert reprime_in_progress.wait(timeout=3.0)

        # Launch 3rd peer while re-prime is actively executing; must pause on barrier!
        t3 = threading.Thread(target=_worker, args=("PEER",))
        t3.start()
        time.sleep(0.08)
        assert not peer_hit_during_reprime.is_set(), (
            "Peer called _call_once during active Struts2 re-prime!"
        )

        reprime_release.set()
        t1.join(timeout=5.0)
        t2.join(timeout=5.0)
        t3.join(timeout=5.0)

        assert not errors
        assert reprime_form_calls == 1, (
            f"Expected 1 deduplicated re-prime, got {reprime_form_calls}"
        )
        assert "ok:msmh=CO20" in results["CO20"]
        assert "ok:msmh=CO30" in results["CO30"]
        assert "peer_ok" in results["PEER"]
    finally:
        client.close()

    # Part 2: Failed re-prime under tolerate_errors=True must NOT increment auth_gen (next call can still re-prime)
    form_attempts = {"n": 0}
    search_attempts = {"n": 0}

    class _FailFirstReprimeHandler(HTTPSHandler):
        def https_open(self, req: Request) -> Any:
            path = urlsplit(req.full_url).path
            if path == "/dkmh/dangKyMonHocForm.action":
                form_attempts["n"] += 1
                if form_attempts["n"] == 1:
                    raise HTTPError(req.full_url, 502, "Bad Gateway", HTTPMessage(), None)
                return _ok_resp(req.full_url, _FORM_HTML)
            if path in {"/dkmh/ketQuaDangKyView.action", "/dkmh/getDanhSachMonHocDangKy.action"}:
                return _ok_resp(req.full_url, "<div>ok</div>")
            if path == "/dkmh/searchMonHocDangKy.action":
                search_attempts["n"] += 1
                if search_attempts["n"] <= 2:
                    raise HTTPError(req.full_url, 500, "Internal Server Error", HTTPMessage(), None)
                return _ok_resp(req.full_url, "<table><tr><td>recovered</td></tr></table>")
            return _ok_resp(req.full_url, "<div>ok</div>")

    client2 = _make_client_with_handler(_FailFirstReprimeHandler())
    try:
        _, post_retry2 = _make_dkmh_http_caller(
            client2,
            {"hk_id": "710", "dot_id": "555"},
            max_transient_retries=1,
            backoff_base=0.0,
            sleep_fn=lambda _s: None,
        )
        # First call gets 500 -> re-prime fails (502) -> retry gets 500 -> raises HTTPError.
        # Because auth_gen did NOT falsely increment, a second call with stale gen still re-primes!
        with pytest.raises(HTTPError):
            post_retry2("searchMonHocDangKy.action", {"msmh": "CO20"})
        # Now call again — re-prime runs again and succeeds!
        out2 = post_retry2("searchMonHocDangKy.action", {"msmh": "CO20"})
        assert "recovered" in out2
        assert form_attempts["n"] >= 2
    finally:
        client2.close()

    # Part 3: Re-prime POST returning SSO login page raises SESSION_EXPIRED immediately
    class _SsoDuringReprimeHandler(HTTPSHandler):
        def https_open(self, req: Request) -> Any:
            path = urlsplit(req.full_url).path
            if path == "/dkmh/dangKyMonHocForm.action":
                return _ok_resp(req.full_url, _FORM_HTML)
            if path == "/dkmh/ketQuaDangKyView.action":
                return _ok_resp(
                    "https://sso.hcmut.edu.vn/cas/login",
                    '<form id="fm1" action="/cas/login"><input name="password"/></form>',
                )
            raise HTTPError(req.full_url, 500, "Internal Server Error", HTTPMessage(), None)

    client3 = _make_client_with_handler(_SsoDuringReprimeHandler())
    try:
        _, post_retry3 = _make_dkmh_http_caller(
            client3,
            {"hk_id": "710", "dot_id": "555"},
            max_transient_retries=2,
            backoff_base=0.0,
            sleep_fn=lambda _s: None,
        )
        with pytest.raises(ValueError, match="SESSION_EXPIRED"):
            post_retry3("searchMonHocDangKy.action", {"msmh": "CO20"})
    finally:
        client3.close()


# ---------------------------------------------------------------------------
# M-SCAN-1 & M-SCAN-2: Independent CTĐT/TKB cache + Stage-5 fallback with monHocId hit
# ---------------------------------------------------------------------------


def test_stage23_partial_failure_does_not_pin_empty_ctdt_and_stage5_fallback_triggers_with_monhoc_hit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """M-SCAN-1 & M-SCAN-2: Independent CTĐT/TKB cache + Stage-5 contention fallback with pre-cached monHocId."""
    clear_shared_dkmh_cache()

    # --- M-SCAN-1: Partial Stage 2/3 failure (empty CTĐT, valid TKB) ---
    sample_row = TkbCalendarRow(
        semester="20261",
        code="CO2017",
        name="Hệ điều hành",
        credits=3,
        group="L01",
        weekday=2,
        start_hm=(7, 0),
        end_hm=(9, 50),
        weeks=(36, 37, 38),
    )
    fetch_flags: list[tuple[bool, bool]] = []

    def _fake_fetch_ctdt_tkb(
        _http: Any,
        *,
        need_ctdt: bool,
        need_tkb: bool,
        **_kwargs: Any,
    ) -> tuple[dict[str, Any], dict[str, Any], str]:
        fetch_flags.append((need_ctdt, need_tkb))
        ctdt_empty: dict[str, Any] = {
            "program_name": "",
            "program_code": "",
            "faculty_name": "",
            "cohort_year": None,
            "student_class": "",
            "earned_credits": None,
            "total_credits_required": 0,
            "gpa_4": None,
            "gpa_10": None,
            "courses": {},
            "grades": {},
        }
        tkb_ok: dict[str, Any] = {
            "active_term": "HK261",
            "student_class": "MT24KH01",
            "active": ["CO2017"],
            "active_courses": {"CO2017": ("Hệ điều hành", 3)},
            "detected_prefix": "L",
            "tkb_rows": [sample_row],
        }
        if len(fetch_flags) == 1:
            # First scan: CTĐT fails (empty), TKB succeeds
            return ctdt_empty, tkb_ok, "partial"
        # Second scan: CTĐT recovers!
        ctdt_ok = dict(ctdt_empty)
        ctdt_ok["courses"] = {
            "CO2017": WorkspaceCourse(code="CO2017", name="Hệ điều hành", credits=3)
        }
        return ctdt_ok, tkb_ok, "recovered"

    monkeypatch.setattr(mybk_scanner_mod, "_fetch_ctdt_and_tkb_via_http", _fake_fetch_ctdt_tkb)

    class _MinimalDkmhHandler(HTTPSHandler):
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
                return _ok_resp(
                    req.full_url,
                    "<table><tr onclick='getThongTinNhomLopMonHoc(this, 1001)'><td>1</td><td>CO2017</td><td>HĐH</td><td>3</td></tr></table>",
                )
            if path == "/dkmh/getThongTinNhomLopMonHoc.action":
                return _ok_resp(req.full_url, _make_sec_html("L01", "Chọn"))
            return _ok_resp(req.full_url, "<div>ok</div>")

    out_box1: dict[str, Any] = {}
    c1 = _make_client_with_handler(_MinimalDkmhHandler())
    try:
        _scan_mybk_via_http(
            mode="session",
            audit_mode="session",
            prog=ScanProgress(),
            emit=lambda _s, _p, _m: None,
            client=c1,
            ctdt_tkb_out=out_box1,
        )
    finally:
        c1.close()

    # Empty CTĐT must NOT be pinned into ctdt_tkb_out, while valid TKB is kept independently!
    assert "ctdt_data" not in out_box1
    assert "tkb_data" in out_box1

    # Even if a caller passes (empty_ctdt, valid_tkb, note), scanner MUST re-fetch CTĐT (need_ctdt=True, need_tkb=False)!
    out_box2: dict[str, Any] = {}
    c2 = _make_client_with_handler(_MinimalDkmhHandler())
    try:
        _scan_mybk_via_http(
            mode="session",
            audit_mode="session",
            prog=ScanProgress(),
            emit=lambda _s, _p, _m: None,
            client=c2,
            cached_ctdt_tkb=({"courses": {}, "grades": {}}, out_box1["tkb_data"], "partial"),
            ctdt_tkb_out=out_box2,
        )
    finally:
        c2.close()

    assert fetch_flags == [(True, True), (True, False)]
    assert "ctdt_data" in out_box2 and "tkb_data" in out_box2

    # --- M-SCAN-2: Stage-5 contention fallback triggers even when 1 course hits _SHARED_MONHOC_ID_CACHE ---
    clear_shared_dkmh_cache()
    # Pre-seed 1 course in _SHARED_MONHOC_ID_CACHE so found_ids is NON-empty before prefix searches!
    mybk_http_client._SHARED_MONHOC_ID_CACHE.put(
        ("monhoc_id", "555", "CO2003"), ("2003", "CTDL", 4), ttl_seconds=1800.0
    )
    monkeypatch.setattr(mybk_http_client, "_dkmh_http_worker_count", lambda _http: 2)
    monkeypatch.setattr(
        mybk_scanner_mod,
        "_fetch_ctdt_and_tkb_via_http",
        lambda *_a, **_kw: (
            {
                "program_name": "KHMT",
                "program_code": "",
                "faculty_name": "",
                "cohort_year": 2024,
                "student_class": "MT24KH01",
                "earned_credits": 40,
                "total_credits_required": 128,
                "gpa_4": 3.5,
                "gpa_10": 8.5,
                "courses": {
                    "CO2003": WorkspaceCourse(code="CO2003", name="CTDL", credits=4),
                    "CO2017": WorkspaceCourse(code="CO2017", name="HĐH", credits=3),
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

    search_count = {"n": 0}
    search_lock = threading.Lock()

    class _ContentionWithHitHandler(HTTPSHandler):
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
                return _ok_resp(req.full_url, "<div>ok</div>")
            if path == "/dkmh/searchMonHocDangKy.action":
                with search_lock:
                    search_count["n"] += 1
                    n = search_count["n"]
                # First 2 concurrent prefix queries return empty table (Struts2 contention);
                # sequential fallback returns real rows!
                if n <= 2:
                    return _ok_resp(req.full_url, "<table></table>")
                if "CO20" in body.upper():
                    return _ok_resp(
                        req.full_url,
                        "<table><tr onclick='getThongTinNhomLopMonHoc(this, 2017)'><td>1</td><td>CO2017</td><td>HĐH</td><td>3</td></tr></table>",
                    )
                if "MT20" in body.upper():
                    return _ok_resp(
                        req.full_url,
                        "<table><tr onclick='getThongTinNhomLopMonHoc(this, 2013)'><td>1</td><td>MT2013</td><td>XSTK</td><td>4</td></tr></table>",
                    )
                return _ok_resp(req.full_url, "<table></table>")
            if path == "/dkmh/getThongTinNhomLopMonHoc.action":
                return _ok_resp(req.full_url, _make_sec_html("L01", "Chọn"))
            return _ok_resp(req.full_url, "<div>ok</div>")

    c3 = _make_client_with_handler(_ContentionWithHitHandler())
    try:
        ws3 = _scan_mybk_via_http(
            mode="session",
            audit_mode="session",
            prog=ScanProgress(),
            emit=lambda _s, _p, _m: None,
            client=c3,
        )
    finally:
        c3.close()

    found_sec_codes = {s.code for s in ws3.sections}
    assert {"CO2003", "CO2017", "MT2013"}.issubset(found_sec_codes)
    assert search_count["n"] >= 4


# ---------------------------------------------------------------------------
# M-SCAN-3: Quick refresh 0-section courses, empty registered_d1, 40 prefix cap
# ---------------------------------------------------------------------------


def test_quick_refresh_skips_0_section_courses_clears_empty_d1_and_caps_40_prefixes() -> None:
    """M-SCAN-3: 0-section course not added to courses; empty D1 clears stale D1; up to 40 prefixes queried."""
    clear_shared_dkmh_cache()

    # Part 1: 0-section extra course NOT appended to ws.courses, and legitimate empty {} registered_d1 clears stale D1
    class _QuickM3Handler(HTTPSHandler):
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
            }:
                return _ok_resp(req.full_url, "<div>ok</div>")
            if path == "/dkmh/getKetQuaDangKy.action":
                # Student legitimately dropped all D1 courses -> 200 OK with no registered panels!
                return _ok_resp(req.full_url, "<div class='ketqua'>Chưa đăng ký môn nào</div>")
            if path == "/dkmh/searchMonHocDangKy.action":
                return _ok_resp(
                    req.full_url,
                    "<table>"
                    "<tr onclick='getThongTinNhomLopMonHoc(this, 3001)'><td>1</td><td>IM1003</td><td>KT Vi mô</td><td>3</td></tr>"
                    "<tr onclick='getThongTinNhomLopMonHoc(this, 3002)'><td>2</td><td>IM1005</td><td>KT Vĩ mô</td><td>3</td></tr>"
                    "</table>",
                )
            if path == "/dkmh/getThongTinNhomLopMonHoc.action":
                if "monHocId=3001" in body:
                    return _ok_resp(req.full_url, "<table class='gridTable'></table>")
                if "monHocId=3002" in body:
                    return _ok_resp(req.full_url, _make_sec_html("L03", "Chọn"))
            return _ok_resp(req.full_url, "<div>ok</div>")

    ws_in = _base_workspace(registered_d1={"CO2017": "L01"})
    c1 = _make_client_with_handler(_QuickM3Handler())
    try:
        ws_out = _quick_refresh_dkmh_via_http(
            quick_codes=("IM1003", "IM1005"),
            existing_workspace=ws_in,
            storage_state=None,
            client=c1,
        )
    finally:
        c1.close()

    course_codes_out = {c.code for c in ws_out.courses}
    assert "IM1003" not in course_codes_out, (
        "0-section course must NOT be added to workspace.courses"
    )
    assert "IM1005" in course_codes_out, (
        "Non-empty section course SHOULD be added to workspace.courses"
    )
    assert ws_out.registered_d1 == {}, (
        "Legitimate empty D1 must clear stale existing_workspace.registered_d1"
    )

    # Part 2: Closed dot where getKetQuaDangKy.action returns HTTP 500 retains existing registered_d1
    clear_shared_dkmh_cache()
    closed_dot_html = (
        "<table>"
        "<tr onclick=\"getLichDangKyByDotDKId(this, 901, 555, true, 'Chưa mở')\">"
        "<td>HK262_D2</td></tr></table>"
    )

    class _ClosedKetQua500Handler(HTTPSHandler):
        def https_open(self, req: Request) -> Any:
            path = urlsplit(req.full_url).path
            if path == "/dkmh/dangKyMonHocForm.action":
                return _ok_resp(req.full_url, _FORM_HTML)
            if path == "/dkmh/getDanhSachDotDK.action":
                return _ok_resp(req.full_url, closed_dot_html)
            if path == "/dkmh/getKetQuaDangKy.action":
                raise HTTPError(req.full_url, 500, "Internal Server Error", HTTPMessage(), None)
            if path in {
                "/dkmh/ketQuaDangKyView.action",
                "/dkmh/getLichDangKy.action",
                "/dkmh/getDanhSachMonHocDangKy.action",
            }:
                return _ok_resp(req.full_url, "<div>ok</div>")
            if path == "/dkmh/searchMonHocDangKy.action":
                return _ok_resp(req.full_url, "<table></table>")
            return _ok_resp(req.full_url, "<div>ok</div>")

    c2 = _make_client_with_handler(_ClosedKetQua500Handler())
    try:
        ws_closed = _quick_refresh_dkmh_via_http(
            quick_codes=("CO2017",),
            existing_workspace=ws_in,
            storage_state=None,
            client=c2,
        )
    finally:
        c2.close()
    assert ws_closed.registered_d1 == {"CO2017": "L01"}

    # Part 3: q_prefixes cap raised from 25 to 40 (35 distinct 4-char prefixes all searched; 45 capped at 40)
    clear_shared_dkmh_cache()
    seen_prefixes: list[str] = []

    class _PrefixCapHandler(HTTPSHandler):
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
                return _ok_resp(req.full_url, "<div>ok</div>")
            if path == "/dkmh/searchMonHocDangKy.action":
                seen_prefixes.append(body)
                return _ok_resp(req.full_url, "<table></table>")
            return _ok_resp(req.full_url, "<div>ok</div>")

    # Build 45 courses across 45 distinct 2-letter prefixes (AA1001, AB1001, ..., BS1001) -> 45 unique prefixes
    letters = "ABCDEFGHIJKLMNO"
    many_codes = tuple(f"{a}{b}1001" for a in letters[:3] for b in letters)  # 45 distinct prefixes
    c3 = _make_client_with_handler(_PrefixCapHandler())
    try:
        _quick_refresh_dkmh_via_http(
            quick_codes=many_codes,
            existing_workspace=ws_in,
            storage_state=None,
            client=c3,
        )
    finally:
        c3.close()
    assert len(seen_prefixes) == 40


# ---------------------------------------------------------------------------
# H-BUG-8, M-CAL-1..3, L-CAL-1: BKalendar date anchoring, Week 53, RFC 5545
# ---------------------------------------------------------------------------


def test_calendar_hk1_late_start_course_and_multi_row_week_alignment() -> None:
    """H-BUG-8: Late-start HK1/HK3 courses don't anchor 8 months early; each row & custom_blocks align accurately."""
    # 1. HK261 synthetic relative weeks [1..15] + late-start Week 3 lab [3..15]
    r_theory = TkbCalendarRow(
        semester="HK261",
        code="CO2017",
        name="Hệ điều hành",
        weekday=2,
        start_hm=(7, 0),
        end_hm=(9, 50),
        weeks=tuple(range(1, 16)),
    )
    r_lab = TkbCalendarRow(
        semester="HK261",
        code="CO2018",
        name="TN Hệ điều hành",
        weekday=4,
        start_hm=(13, 0),
        end_hm=(15, 50),
        weeks=tuple(range(3, 16)),
    )
    mon_hk261 = resolve_start_monday_utc(261, [r_theory, r_lab])
    assert mon_hk261.strftime("%Y-%m-%d") == "2026-08-31", (
        f"HK261 with late lab should anchor to Aug 2026, got {mon_hk261.isoformat()}"
    )

    bundle_rel = build_calendar_export_bundle(
        rows=[r_theory, r_lab],
        semester=261,
        include_dkmh_window=False,
    )
    ev_theory = next(e for e in bundle_rel["events"] if e["code"] == "CO2017")
    ev_lab = next(e for e in bundle_rel["events"] if e["code"] == "CO2018")
    # Theory starts Mon 2026-08-31; Lab starts Wed of Week 3 = 2026-09-16!
    assert ev_theory["start_iso"].startswith("2026-08-31T07:00:00")
    assert ev_lab["start_iso"].startswith("2026-09-16T13:00:00")

    # Also verify HK263 (summer term) late-start Week 3 lab stays in June 2027 (not Jan 2027)
    r_hk3_lab = TkbCalendarRow(
        semester="HK263",
        code="MT1005",
        name="TN Giải tích 2",
        weekday=3,
        start_hm=(7, 0),
        end_hm=(9, 50),
        weeks=tuple(range(3, 9)),
    )
    mon_hk263 = resolve_start_monday_utc(263, [r_hk3_lab])
    assert mon_hk263.month == 6 and mon_hk263.year == 2027

    # 2. ISO multi-row alignment: Row A weeks [36..38] + Row B weeks [40..42] + custom_blocks span
    r_iso_early = TkbCalendarRow(
        semester="HK261",
        code="CO2003",
        name="CTDL",
        weekday=2,
        start_hm=(7, 0),
        end_hm=(9, 50),
        weeks=(36, 37, 38),
    )
    r_iso_late = TkbCalendarRow(
        semester="HK261",
        code="CO3001",
        name="CNPM",
        weekday=2,
        start_hm=(13, 0),
        end_hm=(15, 50),
        weeks=(40, 41, 42),
    )
    bundle_iso = build_calendar_export_bundle(
        rows=[r_iso_early, r_iso_late],
        semester=261,
        include_dkmh_window=False,
        custom_blocks=[
            {
                "id": "cb1",
                "title": "Họp CLB",
                "day": 6,
                "start_period": 2,
                "end_period": 4,
            }
        ],
    )
    ev_early = next(e for e in bundle_iso["events"] if e["code"] == "CO2003")
    ev_late = next(e for e in bundle_iso["events"] if e["code"] == "CO3001")
    ev_blk = next(e for e in bundle_iso["events"] if e["is_custom_block"])
    # Week 36 Monday = 2026-08-31; Week 40 Monday = 2026-09-28 (NOT shifted back to Week 36!)
    assert ev_early["start_iso"].startswith("2026-08-31T07:00:00")
    assert ev_late["start_iso"].startswith("2026-09-28T13:00:00")
    # Custom block spans W36..W42 inclusive = 7 weeks starting W36 Friday (2026-09-04)
    assert ev_blk["start_iso"].startswith("2026-09-04T07:00:00")
    assert ev_blk["weeks_count"] == 7
    assert "RRULE:FREQ=WEEKLY;COUNT=7" in ev_blk["recurrence"]


def test_calendar_spaced_ranges_2026_iso_week_53_semester_hint_and_rfc5545_hygiene() -> None:
    """M-CAL-1..3 & L-CAL-1: Spaced ranges, 2026 Week 53 rollover, semester_hint fallback, RFC 5545 hygiene."""
    # M-CAL-1: Spaced ranges
    assert parse_week_pipe_string("1 - 5") == (1, 2, 3, 4, 5)
    assert parse_week_pipe_string("1 - 3, 5 – 7") == (1, 2, 3, None, 5, 6, 7)

    # M-CAL-2: 2026 (HK261) has 53 ISO weeks; 2025 (HK251) has 52 ISO weeks
    wk_2026 = _weeks_list_to_indexed_tuple([48, 49, 50, 51, 52, 1, 2], semester="HK261")
    assert wk_2026 == (48, 49, 50, 51, 52, None, 1, 2)
    wk_2025 = _weeks_list_to_indexed_tuple([48, 49, 50, 51, 52, 1, 2], semester="HK251")
    assert wk_2025 == (48, 49, 50, 51, 52, 1, 2)

    # Verify HK261 rollover dates land accurately on 2026-11-23 (W48), EXDATE 2026-12-28 (W53), W1 2027-01-04
    row_261 = TkbCalendarRow(
        semester="HK261",
        code="CO2017",
        name="HĐH",
        weekday=2,
        start_hm=(7, 0),
        end_hm=(9, 50),
        weeks=wk_2026,
    )
    bundle_261 = build_calendar_export_bundle(
        rows=[row_261], semester=261, include_dkmh_window=False
    )
    ev_261 = bundle_261["events"][0]
    assert ev_261["start_iso"].startswith("2026-11-23T07:00:00")
    assert "EXDATE;TZID=Asia/Ho_Chi_Minh:20261228T070000" in ev_261["recurrence"]
    assert any(
        r.startswith("RRULE:FREQ=WEEKLY;UNTIL=20270111T000000Z") for r in ev_261["recurrence"]
    )

    # M-CAL-3: Unrecognized semester_hint="2026" falls back to auto-detection and does NOT drop rows
    paste_20232 = (
        "20232 - Học kỳ 2 Năm học 2023 - 2024\n"
        "HỌC KỲ\tMÃ MH\tTÊN MÔN HỌC\tTÍN CHỈ\tTC HỌC PHÍ\tNHÓM - TỔ\tTHỨ\tTIẾT\tGIỜ HỌC\tPHÒNG\tCƠ SỞ\tTUẦN HỌC\n"
        "20232\tCH1003\tHóa đại cương\t3\t3\tL14\t6\t10 - 12\t15:00 - 17:50\tH2-301\tBK-CS2\t--|09|10|11|\n"
    )
    sem_p, rows_p = parse_bkalendar_paste(paste_20232, semester_hint="2026")
    assert sem_p == 232
    assert len(rows_p) == 1

    dom_tbl = [
        [
            "HỌC KỲ",
            "MÃ MH",
            "TÊN MÔN HỌC",
            "TÍN CHỈ",
            "TC HỌC PHÍ",
            "NHÓM - TỔ",
            "THỨ",
            "TIẾT",
            "GIỜ HỌC",
            "PHÒNG",
            "CƠ SỞ",
            "TUẦN HỌC",
        ],
        [
            "20252",
            "CO2017",
            "Hệ điều hành",
            "3",
            "3",
            "L01",
            "2",
            "2 - 4",
            "7:00 - 9:50",
            "H6-201",
            "BK-CS2",
            "02|03|04|",
        ],
    ]
    rows_tbl = parse_tkb_rows_from_tables("Thời khóa biểu", [dom_tbl], semester_hint="2026")
    assert len(rows_tbl) == 1 and rows_tbl[0].code == "CO2017"

    rows_json = extract_tkb_rows_from_json(
        [
            {
                "hocKy": "20252",
                "maMonHoc": "CO3029",
                "tenMonHoc": "Khai phá dữ liệu",
                "soTinChi": 3,
                "nhomTo": "L01",
                "thu": "4",
                "tiet": "7-9",
                "tuanHoc": "02|03|04|",
            }
        ],
        active_term_hint="2026",
    )
    assert len(rows_json) == 1 and rows_json[0].code == "CO3029"

    # L-CAL-1: _escape_ical_text strips control chars & Unicode line breaks
    escaped = _escape_ical_text("Hi\x00\x07\x1b\x7f\x85\u2028\u2029There;ok,yes\nLine2")
    assert escaped == r"HiThere\;ok\,yes\nLine2"
    assert all(
        ord(ch) >= 0x20 and ord(ch) != 0x7F and ch not in "\x85\u2028\u2029" for ch in escaped
    )

    # L-CAL-1: format_ical_calendar validates recurrence lines against strict RFC 5545 allowlist
    ics_bytes = format_ical_calendar(
        [
            {
                "summary": "HĐH\x00\u2028Test",
                "location": "H6-201",
                "description": "Line1\nLine2",
                "start_iso": "2026-08-31T07:00:00+07:00",
                "end_iso": "2026-08-31T09:50:00+07:00",
                "recurrence": [
                    "RRULE:FREQ=WEEKLY;COUNT=10",
                    "EXDATE;TZID=Asia/Ho_Chi_Minh:20260907T070000",
                    "RRULE:FREQ=WEEKLY\r\nSUMMARY:INJECTED",
                    "ATTACH:https://evil.example/payload",
                    "BEGIN:VALARM",
                ],
            }
        ],
        calendar_name="BK\x07Plan",
    )
    ics_text = ics_bytes.decode("utf-8")
    assert "RRULE:FREQ=WEEKLY;COUNT=10" in ics_text
    assert "EXDATE;TZID=Asia/Ho_Chi_Minh:20260907T070000" in ics_text
    assert "SUMMARY:INJECTED" not in ics_text
    assert "ATTACH:" not in ics_text
    assert "BEGIN:VALARM" not in ics_text
    assert "\x00" not in ics_text and "\x07" not in ics_text and "\u2028" not in ics_text

    # L-CAL-1: rows_from_selected_plan handles all-None pipe string "--|--|--|"
    plan_all_none = {
        "day_schedule": {
            "2": [
                {
                    "code": "CO2017",
                    "name": "HĐH",
                    "day": 2,
                    "start": 2,
                    "end": 4,
                    "weeks": "--|--|--|",
                    "week_list": [48, 49, 50, 51, 52, 1, 2],
                },
                {
                    "code": "CO3029",
                    "name": "DM",
                    "day": 3,
                    "start": 2,
                    "end": 4,
                    "weeks": "--|--|",
                },
            ]
        }
    }
    plan_rows = rows_from_selected_plan(plan_all_none, term="HK261")
    row_co2017 = next(r for r in plan_rows if r.code == "CO2017")
    row_co3029 = next(r for r in plan_rows if r.code == "CO3029")
    assert row_co2017.weeks == (48, 49, 50, 51, 52, None, 1, 2)
    assert row_co3029.weeks == tuple(range(1, 16))
    assert not any(all(w is None for w in r.weeks) for r in plan_rows)
    # Silence unused imports check if datetime or calendar_ics referenced
    assert isinstance(datetime.now(), datetime) and calendar_ics is not None

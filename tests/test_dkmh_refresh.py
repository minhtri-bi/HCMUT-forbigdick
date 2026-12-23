"""DKMH search, caching, and refresh under partial availability."""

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
from hk262_scenarios import (
    _make_fake_mybk_opener,
    _make_full_pure_http_mybk_opener,
    _sample_hk262_workspace,
)

from hcmut_planner.catalog import store as catalog_store
from hcmut_planner.catalog.store import get_program_by_id
from hcmut_planner.domain.models import Grade, Rule, WorkspaceCourse, WorkspaceData
from hcmut_planner.mybk import enrichment as mybk_enrichment
from hcmut_planner.mybk import http_client as mybk_http_client
from hcmut_planner.mybk import scanner as mybk_scanner_mod
from hcmut_planner.mybk.enrichment import (
    _build_dkmh_workspace_course,
    _expand_sparse_search_prefixes,
)
from hcmut_planner.mybk.http_client import (
    ScanProgress,
    _ReadOnlyHttpClient,
    _ReadOnlyRedirectHandler,
    clear_shared_dkmh_cache,
)
from hcmut_planner.mybk.parsers import (
    extract_dot_dk_code,
    parse_dkmh_dot_list_html,
    parse_dot_dk_key,
    select_latest_dkmh_dot,
)
from hcmut_planner.mybk.scanner import (
    _quick_refresh_dkmh_via_http,
    quick_fetch_extra_courses_via_http,
    scan_mybk_readonly,
)


@pytest.fixture(autouse=True)
def _reset_shared_dkmh_cache():
    clear_shared_dkmh_cache()
    yield
    clear_shared_dkmh_cache()


def test_dkmh_latest_dot_parsing_and_selection():
    # Chronological <semester>_<round> ordering across terms and phases
    ordered = [
        "HK262_D1",
        "HK262_D2",
        "HK262_HC",
        "HK262_BS",
        "HK263_D1",
        "HK271_D1",
        "HK271_D2",
    ]
    keys = [parse_dot_dk_key(x) for x in ordered]
    assert keys == sorted(keys) and len(set(keys)) == len(ordered)

    assert extract_dot_dk_code("Đợt đăng ký 262_D2 (Chính quy)") == ("HK262_D2", "HK262")
    assert extract_dot_dk_code("20262-D2 Đợt 2") == ("HK262_D2", "HK262")
    assert extract_dot_dk_code("HK271_HC Hiệu chỉnh") == ("HK271_HC", "HK271")

    # Multi-row HTML within HK262 (D1 listed first, D2 second) + newer term HK271_D1
    html_262 = """
    <table>
      <tr onclick="getLichDangKyByDotDKId(this, 101, 501, true, 'Đã đóng')">
        <td>HK262_D1</td><td>Đợt 1 HK262</td>
      </tr>
      <tr onclick="getLichDangKyByDotDKId(this, 102, 502, false, '')">
        <td>HK262_D2</td><td>Đợt 2 HK262</td>
      </tr>
    </table>
    """
    html_271 = """
    <table>
      <tr onclick="getLichDangKyByDotDKId(this, 201, 601, true, 'Chưa mở')">
        <td>HK271_D1</td><td>Đợt 1 HK271</td>
      </tr>
    </table>
    """
    dots_262 = parse_dkmh_dot_list_html("710", html_262)
    assert len(dots_262) == 2
    latest_262 = select_latest_dkmh_dot(dots_262)
    assert latest_262 is not None and latest_262["dot_code"] == "HK262_D2"
    assert latest_262["dot_id"] == "502"

    all_dots = dots_262 + parse_dkmh_dot_list_html("720", html_271)
    latest_all = select_latest_dkmh_dot(all_dots)
    assert latest_all is not None
    assert latest_all["dot_code"] == "HK271_D1" and latest_all["term_code"] == "HK271"

    # Explicit user hint overrides auto-latest cleanly
    picked_d1 = select_latest_dkmh_dot(all_dots, target_hint="HK262_D1")
    assert picked_d1 is not None and picked_d1["dot_code"] == "HK262_D1"

    # WorkspaceData accepts available_dots and remains backwards-compatible without it
    ws_old = WorkspaceData.model_validate({"term": "HK262", "dot_dk_name": "HK262_D2"})
    assert ws_old.available_dots == ()
    ws_new = WorkspaceData(
        term="HK271", dot_dk_name="HK271_D1", available_dots=("HK271_D1", "HK262_D2", "HK262_D1")
    )
    assert ws_new.available_dots[0] == "HK271_D1"


def test_quick_refresh_dkmh_home_fallback_and_sequential_search_retry(
    monkeypatch: pytest.MonkeyPatch,
):
    """_quick_refresh_dkmh_via_http falls back to URL_DKMH_HOME for hocKyId and retries search sequentially on empty concurrent result."""
    ws = _sample_hk262_workspace().model_copy(update={"dot_dk_name": "HK262_D2"})
    monkeypatch.setattr(mybk_http_client, "_dkmh_http_worker_count", lambda _http: 2)

    home_html = (
        "<table><tr onclick='getDanhSachDotDK(this, 710)'><td>Học kỳ 2 (HK262)</td></tr></table>"
    )
    dot_html = (
        "<table><tr onclick=\"getLichDangKyByDotDKId(this, 901, 555, false, '')\">"
        "<td>HK262_D2 Đợt 2</td><td>12/12/2026 08:00 - 15/12/2026 17:00</td></tr></table>"
    )
    search_co20 = "<table><tr onclick='getThongTinNhomLopMonHoc(this, 1001)'><td>1</td><td>CO2017</td><td>HĐH</td></tr></table>"
    search_co30 = "<table><tr onclick='getThongTinNhomLopMonHoc(this, 1002)'><td>2</td><td>CO3029</td><td>DM</td></tr></table>"
    sec_co2017 = (
        '<table class="gridTable">'
        "<tr><td>A01</td><td>38/40</td><td>3</td><td>x</td><td>x</td><td>x</td><td>x</td><td>Mở</td></tr>"
        "<tr><td colspan='8'><table><tr><td>Thứ 2</td><td>2-4</td><td>H6-201</td><td>CS2</td><td>GV</td><td>1-15</td></tr></table></td></tr>"
        "</table>"
    )
    sec_co3029 = (
        '<table class="gridTable">'
        "<tr><td>A01</td><td>75/80</td><td>3</td><td>x</td><td>x</td><td>x</td><td>x</td><td>Mở</td></tr>"
        "<tr><td colspan='8'><table><tr><td>Thứ 4</td><td>7-9</td><td>H6-302</td><td>CS2</td><td>GV</td><td>1-15</td></tr></table></td></tr>"
        "</table>"
    )

    state_hits = {"home": 0, "search_calls": 0}
    lock = threading.Lock()

    def _resp(url: str, body: str):
        hdrs = HTTPMessage()
        hdrs["Content-Type"] = "text/html; charset=utf-8"
        r = addinfourl(io.BytesIO(body.encode("utf-8")), hdrs, url, code=200)
        r.msg = "OK"
        return r

    prog = ScanProgress()
    storage_state = {"cookies": [{"name": "JSESSIONID", "value": "live"}], "origins": []}
    client = _ReadOnlyHttpClient(storage_state, prog=prog)

    class _QuickFallbackHandler(HTTPSHandler):
        def https_open(self, req: Request):
            parts = urlsplit(req.full_url)
            body_str = (req.data or b"").decode("utf-8") if isinstance(req.data, bytes) else ""
            if parts.path == "/dkmh/dangKyMonHocForm.action":
                # Deliberately omit hocKyId to force GET /dkmh/home.action fallback
                return _resp(req.full_url, "<div>empty form shell</div>")
            if parts.path == "/dkmh/home.action":
                with lock:
                    state_hits["home"] += 1
                return _resp(req.full_url, home_html)
            if parts.path == "/dkmh/getDanhSachDotDK.action":
                return _resp(req.full_url, dot_html)
            if parts.path in {
                "/dkmh/ketQuaDangKyView.action",
                "/dkmh/getDanhSachMonHocDangKy.action",
                "/dkmh/getKetQuaDangKy.action",
            }:
                return _resp(req.full_url, "<div>ok</div>")
            if parts.path == "/dkmh/getLichDangKy.action":
                return _resp(req.full_url, "<div>12/12/2026 08:00 đến 15/12/2026 17:00</div>")
            if parts.path == "/dkmh/searchMonHocDangKy.action":
                with lock:
                    state_hits["search_calls"] += 1
                    n = state_hits["search_calls"]
                # First 2 concurrent calls return empty HTML (simulating Struts2 contention);
                # sequential retry calls 3 & 4 return real search rows!
                if n <= 2:
                    return _resp(req.full_url, "<table></table>")
                if "msmh=CO20" in body_str:
                    return _resp(req.full_url, search_co20)
                if "msmh=CO30" in body_str:
                    return _resp(req.full_url, search_co30)
                return _resp(req.full_url, "<table></table>")
            if parts.path == "/dkmh/getThongTinNhomLopMonHoc.action":
                if "monHocId=1001" in body_str:
                    return _resp(req.full_url, sec_co2017)
                if "monHocId=1002" in body_str:
                    return _resp(req.full_url, sec_co3029)
            return _resp(req.full_url, "")

    client._opener = build_opener(
        HTTPCookieProcessor(client.jar),
        _ReadOnlyRedirectHandler(prog=prog),
        _QuickFallbackHandler(),
    )
    try:
        ws_out = _quick_refresh_dkmh_via_http(
            quick_codes=("CO2017", "CO3029"),
            existing_workspace=ws,
            storage_state=storage_state,
            prog=prog,
            client=client,
        )
    finally:
        client.close()

    assert state_hits["home"] == 1
    assert state_hits["search_calls"] == 4
    sec_map = {(s.code, s.group): (s.registered, s.capacity) for s in ws_out.sections}
    assert sec_map[("CO2017", "A01")] == (38, 40)
    assert sec_map[("CO3029", "A01")] == (75, 80)


def test_dkmh_search_prefixes_not_truncated_at_22_including_sp10(
    monkeypatch: pytest.MonkeyPatch,
):
    from urllib.parse import parse_qs, urlparse

    from hcmut_planner.mybk.http_client import _ReadOnlyHttpClient, _ReadOnlyRedirectHandler
    from hcmut_planner.mybk.scanner import scan_mybk_readonly

    # 26 distinct 4-char prefixes alphabetically from AA10..SP10 (old [:22] cap would drop SP10!)
    prefixes_26 = [
        "AA10",
        "AB10",
        "AC10",
        "AD10",
        "AE10",
        "AF10",
        "AG10",
        "AH10",
        "AI10",
        "AJ10",
        "AK10",
        "AL10",
        "AM10",
        "AN10",
        "AO10",
        "AP10",
        "AQ10",
        "AR10",
        "AS10",
        "AT10",
        "AU10",
        "AV10",
        "CH10",
        "PH10",
        "SK20",
        "SP10",
    ]
    ctdt_rows = [
        {
            "mamonhoc": f"{pref}03" if pref != "SP10" else "SP1035",
            "tenmonhoc": "Chủ nghĩa xã hội khoa học" if pref == "SP10" else f"Môn {pref}",
            "sotc": 3,
            "diemchu": "",
            "diemso": "",
        }
        for pref in prefixes_26
    ]
    bearer_tok = "eyJhbGciOiJIUzI1NiJ9.e30.prefix_cap_test"
    form_html = (
        "<table><tr onclick='getDanhSachDotDK(this, 710)'><td>Học kỳ 2 (HK262)</td></tr></table>"
    )
    dot_html = (
        "<table><tr onclick=\"getLichDangKyByDotDKId(this, 901, 555, false, '')\">"
        "<td>HK262_D2 Đợt 2</td><td>12/12/2026 08:00 - 15/12/2026 17:00</td></tr></table>"
    )
    sp_search_html = (
        "<table><tr onclick='getThongTinNhomLopMonHoc(this, 2035)'>"
        "<td>1</td><td>SP1035</td><td>Chủ nghĩa xã hội khoa học</td><td>2</td></tr></table>"
    )
    sp_sec_html = (
        '<table class="gridTable">'
        "<tr><td>A01</td><td>25/60</td><td>2</td><td>x</td><td>x</td><td>x</td><td>x</td><td>Mở</td></tr>"
        "<tr><td colspan='8'><table><tr><td>Thứ 4</td><td>7-8</td><td>H6-301</td><td>CS2</td><td>GV</td><td>1-15</td></tr></table></td></tr>"
        "</table>"
    )

    searched_msmh: list[str] = []

    def _resp(url: str, status: int, body: str, ctype: str = "text/html; charset=utf-8") -> Any:
        hdrs = HTTPMessage()
        hdrs.add_header("Content-Type", ctype)
        r = addinfourl(io.BytesIO(body.encode("utf-8")), hdrs, url, code=status)
        r.msg = "OK"
        return r

    orig_cls = _ReadOnlyHttpClient

    def _patched_client(
        storage_state: dict[str, Any] | None = None,
        prog: Any = None,
        timeout: float = 20.0,
    ) -> Any:
        c = orig_cls(storage_state=storage_state, prog=prog, timeout=timeout)

        class _PrefixCapHandler(HTTPSHandler):
            def https_open(self, req: Any) -> Any:
                url = req.full_url
                parts = urlparse(url)
                method = (req.get_method() or "GET").upper()
                body_str = req.data.decode("utf-8", errors="ignore") if req.data else ""
                if parts.path == "/app/login":
                    return _resp(
                        url,
                        200,
                        f'<html><body><input id="hid_Token" value="{bearer_tok}"/></body></html>',
                    )
                if parts.path == "/api/v1/student/get-student-info":
                    return _resp(
                        url,
                        200,
                        json.dumps({"code": "200", "data": {"id": 1, "code": "2551926"}}),
                        "application/json; charset=utf-8",
                    )
                if (
                    method == "POST"
                    and parts.path == "/api/share/ket-qua-hoc-tap/danh-sach-mon-hoc-ctdt/v2"
                ):
                    return _resp(
                        url,
                        200,
                        json.dumps({"code": "200", "data": ctdt_rows}),
                        "application/json; charset=utf-8",
                    )
                if method == "POST" and parts.path.startswith("/api/share/ket-qua-hoc-tap/"):
                    return _resp(
                        url,
                        200,
                        json.dumps({"code": "200", "data": []}),
                        "application/json; charset=utf-8",
                    )
                if parts.path in {"/api/v1/semester-year/short", "/api/v1/student/schedule"}:
                    return _resp(
                        url,
                        200,
                        json.dumps({"code": "200", "data": []}),
                        "application/json; charset=utf-8",
                    )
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
                    return _resp(url, 200, "<div>12/12/2026 08:00 - 15/12/2026 17:00</div>")
                if parts.path == "/dkmh/searchMonHocDangKy.action":
                    msmh = parse_qs(body_str).get("msmh", [""])[0]
                    searched_msmh.append(msmh)
                    if msmh == "SP10":
                        return _resp(url, 200, sp_search_html)
                    return _resp(url, 200, "<table></table>")
                if parts.path == "/dkmh/getThongTinNhomLopMonHoc.action":
                    return _resp(url, 200, sp_sec_html)
                return _resp(url, 404, "not found")

        c._opener = build_opener(
            HTTPCookieProcessor(c.jar),
            _ReadOnlyRedirectHandler(prog=prog),
            _PrefixCapHandler(),
        )
        return c

    monkeypatch.setattr(mybk_scanner_mod, "_ReadOnlyHttpClient", _patched_client)

    ws = scan_mybk_readonly(
        mode="session",
        storage_state={"cookies": [{"name": "TGC", "value": "live_tgc"}], "origins": []},
    )

    assert len(set(searched_msmh)) >= 26
    for pref in ("CH10", "PH10", "SK20", "SP10"):
        assert pref in searched_msmh
    assert any(s.code == "SP1035" for s in ws.sections)


def test_shared_dkmh_cache_negative_swr_and_monhoc_id_skip(monkeypatch: pytest.MonkeyPatch):
    """Verify negative empty caching, SWR async single-flight refresh, and monhoc_id prefix skip."""
    cache = mybk_http_client._SingleFlightTTLCache(max_entries=32)

    # 1. Negative empty caching avoids repeated fetches for unoffered 0-section courses
    empty_calls = 0

    def _fetch_empty() -> list[str]:
        nonlocal empty_calls
        empty_calls += 1
        return []

    v1, hit1 = cache.get_or_fetch(
        ("course", "901", "CO9999"),
        _fetch_empty,
        ttl_seconds=90.0,
        negative_ttl_seconds=60.0,
    )
    v2, hit2 = cache.get_or_fetch(
        ("course", "901", "CO9999"),
        _fetch_empty,
        ttl_seconds=90.0,
        negative_ttl_seconds=60.0,
    )
    assert v1 == [] and hit1 is False
    assert v2 == [] and hit2 is True
    assert empty_calls == 1
    assert cache.stats()["negative_entries"] == 1

    # 2. SWR: stale hit served immediately + single-flight background refresh updates cache
    swr_calls = 0
    bg_started = threading.Event()
    bg_release = threading.Event()

    def _fetch_swr() -> list[str]:
        nonlocal swr_calls
        swr_calls += 1
        if swr_calls == 1:
            return ["v1_section"]
        bg_started.set()
        bg_release.wait(timeout=3.0)
        return ["v2_refreshed_section"]

    first_val, first_hit = cache.get_or_fetch(
        ("course", "901", "CO2017"),
        _fetch_swr,
        ttl_seconds=0.03,
        stale_ttl_seconds=30.0,
    )
    assert first_val == ["v1_section"] and first_hit is False
    time.sleep(0.05)

    # Two concurrent callers during stale window BOTH get stale immediately and trigger ONLY 1 bg refresh
    s1, sh1 = cache.get_or_fetch(
        ("course", "901", "CO2017"),
        _fetch_swr,
        ttl_seconds=60.0,
        stale_ttl_seconds=300.0,
    )
    assert bg_started.wait(timeout=2.0)
    s2, sh2 = cache.get_or_fetch(
        ("course", "901", "CO2017"),
        _fetch_swr,
        ttl_seconds=60.0,
        stale_ttl_seconds=300.0,
    )
    assert s1 == ["v1_section"] and sh1 is True
    assert s2 == ["v1_section"] and sh2 is True
    assert swr_calls == 2  # Single-flight: only 1 background refresh spawned!
    bg_release.set()

    deadline = time.monotonic() + 2.0
    refreshed_val = s1
    while time.monotonic() < deadline:
        refreshed_val, _ = cache.get_or_fetch(
            ("course", "901", "CO2017"),
            _fetch_swr,
            ttl_seconds=60.0,
            stale_ttl_seconds=300.0,
        )
        if refreshed_val == ["v2_refreshed_section"]:
            break
        time.sleep(0.02)
    assert refreshed_val == ["v2_refreshed_section"]
    assert cache.stats()["stale_hits"] >= 2

    # 3. Shared _SHARED_MONHOC_ID_CACHE skips searchMonHocDangKy.action on subsequent scans
    clear_shared_dkmh_cache()
    mybk_http_client._SHARED_MONHOC_ID_CACHE.put(
        ("monhoc_id", "555", "CO2017"), ("1001", "Hệ điều hành", 3), ttl_seconds=1800.0
    )
    form_html = (
        "<table><tr onclick='getDanhSachDotDK(this, 710)'><td>Học kỳ 2 (HK262)</td></tr></table>"
    )
    dot_html = (
        "<table><tr onclick=\"getLichDangKyByDotDKId(this, 901, 555, false, '')\">"
        "<td>HK262_D2 Đợt 2</td><td>12/12/2026 08:00 - 15/12/2026 17:00</td></tr></table>"
    )
    sec_html = (
        '<table class="gridTable">'
        "<tr><td>A01</td><td>18/40</td><td>3</td><td>x</td><td>x</td><td>x</td><td>x</td><td>Mở</td></tr>"
        "<tr><td colspan='8'><table><tr><td>Thứ 2</td><td>2-4</td><td>H6-201</td><td>CS2</td><td>GV</td><td>1-15</td></tr></table></td></tr>"
        "</table>"
    )
    search_calls: list[str] = []
    sec_calls: list[str] = []

    def _resp(url: str, body: str) -> Any:
        hdrs = HTTPMessage()
        hdrs["Content-Type"] = "text/html; charset=utf-8"
        r = addinfourl(io.BytesIO(body.encode("utf-8")), hdrs, url, code=200)
        r.msg = "OK"
        return r

    class _MonHocSkipHandler(HTTPSHandler):
        def https_open(self, req: Request) -> Any:
            parts = urlsplit(req.full_url)
            if parts.path == "/dkmh/dangKyMonHocForm.action":
                return _resp(req.full_url, form_html)
            if parts.path == "/dkmh/getDanhSachDotDK.action":
                return _resp(req.full_url, dot_html)
            if parts.path in {
                "/dkmh/ketQuaDangKyView.action",
                "/dkmh/getLichDangKy.action",
                "/dkmh/getDanhSachMonHocDangKy.action",
                "/dkmh/getKetQuaDangKy.action",
            }:
                return _resp(req.full_url, "<div>ok</div>")
            if parts.path == "/dkmh/searchMonHocDangKy.action":
                search_calls.append(req.data.decode("utf-8") if isinstance(req.data, bytes) else "")
                return _resp(req.full_url, "<table></table>")
            if parts.path == "/dkmh/getThongTinNhomLopMonHoc.action":
                sec_calls.append(req.data.decode("utf-8") if isinstance(req.data, bytes) else "")
                return _resp(req.full_url, sec_html)
            return _resp(req.full_url, "")

    ws_base = WorkspaceData(term="HK262", dot_dk_name="HK262_D2")
    prog = ScanProgress()
    state_ok = {"cookies": [{"name": "JSESSIONID", "value": "sid_ok"}], "origins": []}
    client = _ReadOnlyHttpClient(state_ok, prog=prog)
    client._opener = build_opener(
        HTTPCookieProcessor(client.jar),
        _ReadOnlyRedirectHandler(prog=prog),
        _MonHocSkipHandler(),
    )
    ws_refreshed = _quick_refresh_dkmh_via_http(
        quick_codes=("CO2017",),
        existing_workspace=ws_base,
        storage_state=state_ok,
        prog=prog,
        client=client,
    )
    assert search_calls == []  # Skipped completely via _SHARED_MONHOC_ID_CACHE!
    assert len(sec_calls) == 1 and "monHocId=1001" in sec_calls[0]
    assert any(s.code == "CO2017" and s.registered == 18 for s in ws_refreshed.sections)


def test_adaptive_3char_prefix_set_cover_and_4char_fallback(monkeypatch: pytest.MonkeyPatch):
    """Adaptive 3-char prefix merges >=2 distinct 4-char prefixes sharing code[:3] and falls back to 4-char if >=40 rows miss a code."""
    prefixes, expected = mybk_enrichment._build_adaptive_search_prefixes(
        ["CO2017", "CO2101", "CO2039", "SP1035", "MT1003", "MT1101", "PH1003", "PH1007"]
    )
    assert "CO2" in prefixes
    assert "MT1" in prefixes
    assert "SP10" in prefixes  # Only 1 code with SP1 -> stays 4-char!
    assert (
        "PH10" in prefixes
    )  # PH1003 & PH1007 share identical PH10 -> stays 4-char (same 1 req, zero noise)!
    assert sorted(expected["CO2"]) == ["CO2017", "CO2039", "CO2101"]

    # End-to-end truncated 3-char response (>=40 rows, missing CO2101) -> automatic CO21 4-char fallback!
    clear_shared_dkmh_cache()
    ctdt_rows = [
        {"mamonhoc": code, "tenmonhoc": f"Môn {code}", "sotc": 3, "diemchu": "", "diemso": ""}
        for code in ("CO2017", "CO2101", "SP1035", "AA1001", "AB1001", "AC1001", "AD1001", "AE1001")
    ]
    truncated_co2_rows = "".join(
        f"<tr onclick='getThongTinNhomLopMonHoc(this, {2000 + i})'><td>{i}</td>"
        f"<td>CO20{10 + i:02d}</td><td>Môn giả {i}</td><td>3</td></tr>"
        for i in range(42)
    )
    truncated_co2_html = f"<table>{truncated_co2_rows}</table>"
    fallback_co21_html = (
        "<table><tr onclick='getThongTinNhomLopMonHoc(this, 3101)'>"
        "<td>1</td><td>CO2101</td><td>Môn CO2101</td><td>3</td></tr></table>"
    )
    sec_html = (
        '<table class="gridTable">'
        "<tr><td>A01</td><td>12/40</td><td>3</td><td>x</td><td>x</td><td>x</td><td>x</td><td>Mở</td></tr>"
        "<tr><td colspan='8'><table><tr><td>Thứ 3</td><td>2-4</td><td>H6-102</td><td>CS2</td><td>GV</td><td>1-15</td></tr></table></td></tr>"
        "</table>"
    )
    searched_msmh: list[str] = []

    def _resp(url: str, body: str, ctype: str = "text/html; charset=utf-8") -> Any:
        hdrs = HTTPMessage()
        hdrs["Content-Type"] = ctype
        r = addinfourl(io.BytesIO(body.encode("utf-8")), hdrs, url, code=200)
        r.msg = "OK"
        return r

    orig_cls = _ReadOnlyHttpClient

    def _patched_client(storage_state=None, *, prog=None, timeout=15.0, opener=None):
        c = orig_cls(storage_state=storage_state, prog=prog, timeout=timeout)

        class _TruncHandler(HTTPSHandler):
            def https_open(self, req: Request) -> Any:
                parts = urlsplit(req.full_url)
                body_str = (
                    req.data.decode("utf-8", errors="ignore") if isinstance(req.data, bytes) else ""
                )
                if parts.path == "/app/login":
                    return _resp(req.full_url, '<html><input id="hid_Token" value="tok"/></html>')
                if parts.path == "/api/v1/student/get-student-info":
                    return _resp(
                        req.full_url,
                        json.dumps({"code": "200", "data": {"id": 1, "code": "2550001"}}),
                        "application/json",
                    )
                if parts.path == "/api/share/ket-qua-hoc-tap/danh-sach-mon-hoc-ctdt/v2":
                    return _resp(
                        req.full_url,
                        json.dumps({"code": "200", "data": ctdt_rows}),
                        "application/json",
                    )
                if parts.path.startswith("/api/"):
                    return _resp(
                        req.full_url, json.dumps({"code": "200", "data": []}), "application/json"
                    )
                if parts.path == "/dkmh/dangKyMonHocForm.action":
                    return _resp(
                        req.full_url,
                        "<table><tr onclick='getDanhSachDotDK(this, 710)'><td>HK262</td></tr></table>",
                    )
                if parts.path == "/dkmh/getDanhSachDotDK.action":
                    return _resp(
                        req.full_url,
                        "<table><tr onclick=\"getLichDangKyByDotDKId(this, 901, 555, false, '')\">"
                        "<td>HK262_D2</td></tr></table>",
                    )
                if parts.path in {
                    "/dkmh/ketQuaDangKyView.action",
                    "/dkmh/getLichDangKy.action",
                    "/dkmh/getDanhSachMonHocDangKy.action",
                    "/dkmh/getKetQuaDangKy.action",
                }:
                    return _resp(req.full_url, "<div>ok</div>")
                if parts.path == "/dkmh/searchMonHocDangKy.action":
                    msmh = parse_qs(body_str).get("msmh", [""])[0]
                    searched_msmh.append(msmh)
                    if msmh == "CO2":
                        return _resp(req.full_url, truncated_co2_html)
                    if msmh == "CO21":
                        return _resp(req.full_url, fallback_co21_html)
                    return _resp(req.full_url, "<table></table>")
                if parts.path == "/dkmh/getThongTinNhomLopMonHoc.action":
                    return _resp(req.full_url, sec_html)
                return _resp(req.full_url, "")

        c._opener = build_opener(
            HTTPCookieProcessor(c.jar),
            _ReadOnlyRedirectHandler(prog=prog),
            _TruncHandler(),
        )
        return c

    monkeypatch.setattr(mybk_scanner_mod, "_ReadOnlyHttpClient", _patched_client)
    ws = scan_mybk_readonly(
        mode="session",
        storage_state={"cookies": [{"name": "JSESSIONID", "value": "sid"}], "origins": []},
    )
    assert "CO2" in searched_msmh
    assert "CO21" in searched_msmh  # Triggered automatically by >=40-row truncation fallback!
    assert any(s.code == "CO2101" for s in ws.sections)
    assert any(s.code == "CO2017" for s in ws.sections)


def test_safe_pre_scrape_pruning_rules():
    """Pre-scrape pruning removes unsatisfied TQ/HT, locked 3xxx, and capstone <90 TCTL, never coreq/D1/only_codes."""
    courses = {
        "ZZ1005": WorkspaceCourse(code="ZZ1005", name="Nhập môn Chuyên ngành", credits=3),
        "ZZ2003": WorkspaceCourse(
            code="ZZ2003",
            name="Cấu trúc dữ liệu",
            credits=4,
            rules=(Rule(kind="prerequisite", code="ZZ1005"),),
        ),
        "ZZ2017": WorkspaceCourse(
            code="ZZ2017",
            name="Hệ điều hành",
            credits=3,
            rules=(Rule(kind="prior", code="ZZ2003"),),  # Unsatisfied prior -> MUST prune!
        ),
        "ZZ2039": WorkspaceCourse(
            code="ZZ2039",
            name="Lập trình nâng cao",
            credits=3,
            rules=(Rule(kind="corequisite", code="ZZ2003"),),  # Corequisite -> NEVER prune!
        ),
        "ZZ3005": WorkspaceCourse(
            code="ZZ3005",
            name="Nguyên lý ngôn ngữ lập trình",
            credits=4,  # 3xxx with projected_tctl < 50 -> MUST prune!
        ),
        "ZZ3093": WorkspaceCourse(
            code="ZZ3093",
            name="Mạng máy tính",
            credits=3,  # In registered_d1 -> NEVER prune even if 3xxx locked!
        ),
        "ZZ3099": WorkspaceCourse(
            code="ZZ3099",
            name="Môn đặc biệt",
            credits=3,
            rules=(
                Rule(kind="prerequisite", code="ZZ2003"),
            ),  # In protected only_codes -> NEVER prune!
        ),
        "ZZ2099": WorkspaceCourse(
            code="ZZ2099",
            name="Đồ án tốt nghiệp (ĐATN)",
            credits=4,  # Capstone with projected_tctl < 90 -> MUST prune!
        ),
    }
    ctdt_data = {
        "program_name": "Synthetic Test Program",
        "student_class": "ZZ2501",
        "earned_credits": 20,
        "gpa_4": 3.2,
        "gpa_10": 8.0,
        "courses": courses,
        "grades": {"ZZ1005": Grade(code="ZZ1005", letter="A", score=9.0)},
    }
    tkb_data = {
        "active_term": "HK261",
        "student_class": "ZZ2501",
        "active": ["ZZ1005"],
        "active_courses": {},
        "detected_prefix": "A",
        "tkb_rows": [],
    }
    enriched = mybk_enrichment._prepare_course_enrichment(
        ctdt_data=ctdt_data,
        tkb_data=tkb_data,
        registered_d1={"ZZ3093": "A01"},
        enrichment={},
        protected_codes=("ZZ3099",),
    )
    wanted = enriched["wanted_codes"]
    assert "ZZ2003" in wanted  # Prereq ZZ1005 is earned -> kept
    assert "ZZ2017" not in wanted  # Unsatisfied prior ZZ2003 -> pruned
    assert "ZZ2039" in wanted  # Corequisite -> NEVER pruned!
    assert "ZZ3005" not in wanted  # 3xxx locked (<50 TCTL) -> pruned
    assert "ZZ3093" in wanted  # In registered_d1 -> NEVER pruned!
    assert "ZZ3099" in wanted  # In protected only_codes -> NEVER pruned!
    assert "ZZ2099" not in wanted  # Capstone/ĐATN (<90 TCTL) -> pruned
    assert enriched["pruned_count"] >= 3


def test_aimd_controller_transient_429_503_retry_and_partial_degradation(
    monkeypatch: pytest.MonkeyPatch,
):
    """Verify AIMD backoff/recovery, _post_with_retry on 429/503, and Stage-5 graceful partial degradation."""
    # 1. AIMD controller halves limit on congestion and recovers +1 after consecutive successes
    slept: list[float] = []
    aimd = mybk_http_client._AimdConcurrencyController(
        initial_limit=4,
        min_limit=1,
        max_limit=4,
        recover_after=3,
        base_cooldown=0.0,
        sleep_fn=slept.append,
    )
    assert aimd.current_limit == 4
    assert aimd.on_congestion(cooldown_seconds=0.0) == 2
    assert aimd.congestion_count == 1
    assert aimd.on_congestion(cooldown_seconds=0.0) == 1
    for _ in range(3):
        aimd.on_success()
    assert aimd.current_limit == 2
    for _ in range(3):
        aimd.on_success()
    assert aimd.current_limit == 3

    # 2. _post_with_retry retries transient 429 & 503 with jittered backoff and succeeds
    attempts = 0
    retry_sleeps: list[float] = []
    state_ok = {"cookies": [{"name": "JSESSIONID", "value": "sid"}], "origins": []}
    client = _ReadOnlyHttpClient(state_ok)

    class _TransientHandler(HTTPSHandler):
        def https_open(self, req: Request) -> Any:
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise HTTPError(req.full_url, 429, "Too Many Requests", HTTPMessage(), None)
            if attempts == 2:
                raise HTTPError(req.full_url, 503, "Service Unavailable", HTTPMessage(), None)
            hdrs = HTTPMessage()
            hdrs["Content-Type"] = "text/html; charset=utf-8"
            r = addinfourl(
                io.BytesIO(b"<table>ok_after_retry</table>"), hdrs, req.full_url, code=200
            )
            r.msg = "OK"
            return r

    client._opener = build_opener(HTTPCookieProcessor(client.jar), _TransientHandler())
    aimd2 = mybk_http_client._AimdConcurrencyController(
        initial_limit=4, min_limit=1, max_limit=4, base_cooldown=0.0, sleep_fn=retry_sleeps.append
    )
    _, post_retry = mybk_http_client._make_dkmh_http_caller(
        client,
        {"hk_id": "710", "dot_id": "901"},
        aimd=aimd2,
        max_transient_retries=2,
        backoff_base=0.01,
        sleep_fn=retry_sleeps.append,
    )
    html_ok = post_retry("searchMonHocDangKy.action", {"msmh": "CO20"})
    assert "ok_after_retry" in html_ok
    assert attempts == 3
    assert len(retry_sleeps) == 2
    assert aimd2.congestion_count == 2
    assert aimd2.current_limit == 1

    # 3. Stage 5 graceful partial degradation: 1 slow/503 course recorded in partial_failed_codes, scan succeeds!
    clear_shared_dkmh_cache()
    monkeypatch.setattr(time, "sleep", lambda _s: None)
    sec_html = (
        '<table class="gridTable">'
        "<tr><td>A01</td><td>10/40</td><td>3</td><td>x</td><td>x</td><td>x</td><td>x</td><td>Mở</td></tr>"
        "<tr><td colspan='8'><table><tr><td>Thứ 2</td><td>2-4</td><td>H6-201</td><td>CS2</td><td>GV</td><td>1-15</td></tr></table></td></tr>"
        "</table>"
    )
    search_html = (
        "<table>"
        "<tr onclick='getThongTinNhomLopMonHoc(this, 1001)'><td>1</td><td>CO2017</td><td>Hệ điều hành</td><td>3</td></tr>"
        "<tr onclick='getThongTinNhomLopMonHoc(this, 1002)'><td>2</td><td>CO2039</td><td>Lập trình nâng cao</td><td>3</td></tr>"
        "<tr onclick='getThongTinNhomLopMonHoc(this, 1003)'><td>3</td><td>CO2013</td><td>Hệ CSDL</td><td>4</td></tr>"
        "</table>"
    )

    def _resp(url: str, body: str) -> Any:
        hdrs = HTTPMessage()
        hdrs["Content-Type"] = "text/html; charset=utf-8"
        r = addinfourl(io.BytesIO(body.encode("utf-8")), hdrs, url, code=200)
        r.msg = "OK"
        return r

    class _PartialFailHandler(HTTPSHandler):
        def https_open(self, req: Request) -> Any:
            parts = urlsplit(req.full_url)
            body_str = (
                req.data.decode("utf-8", errors="ignore") if isinstance(req.data, bytes) else ""
            )
            if parts.path == "/dkmh/dangKyMonHocForm.action":
                return _resp(
                    req.full_url,
                    "<table><tr onclick='getDanhSachDotDK(this, 710)'><td>HK262</td></tr></table>",
                )
            if parts.path == "/dkmh/getDanhSachDotDK.action":
                return _resp(
                    req.full_url,
                    "<table><tr onclick=\"getLichDangKyByDotDKId(this, 901, 555, false, '')\"><td>HK262_D2</td></tr></table>",
                )
            if parts.path in {
                "/dkmh/ketQuaDangKyView.action",
                "/dkmh/getLichDangKy.action",
                "/dkmh/getDanhSachMonHocDangKy.action",
                "/dkmh/getKetQuaDangKy.action",
            }:
                return _resp(req.full_url, "<div>ok</div>")
            if parts.path == "/dkmh/searchMonHocDangKy.action":
                return _resp(req.full_url, search_html)
            if parts.path == "/dkmh/getThongTinNhomLopMonHoc.action":
                if "monHocId=1002" in body_str:
                    raise HTTPError(req.full_url, 503, "Slow course", HTTPMessage(), None)
                return _resp(req.full_url, sec_html)
            return _resp(req.full_url, "")

    prog_p = ScanProgress()
    c_partial = _ReadOnlyHttpClient(state_ok, prog=prog_p)
    c_partial._opener = build_opener(
        HTTPCookieProcessor(c_partial.jar),
        _ReadOnlyRedirectHandler(prog=prog_p),
        _PartialFailHandler(),
    )
    ws_part = _quick_refresh_dkmh_via_http(
        quick_codes=("CO2017", "CO2039", "CO2013"),
        existing_workspace=WorkspaceData(term="HK262", dot_dk_name="HK262_D2"),
        storage_state=state_ok,
        prog=prog_p,
        client=c_partial,
    )
    assert prog_p.partial_failed_codes == ["CO2039"]
    codes_refreshed = {s.code for s in ws_part.sections}
    assert {"CO2017", "CO2013"} <= codes_refreshed
    assert "CO2039" not in codes_refreshed
    assert any("CO2039" in note for note in ws_part.scan_audit.notes)


def test_scanner_english_pruning_extra_codes_quick_refresh_and_catalog_category(
    monkeypatch: pytest.MonkeyPatch,
):
    """CTĐT English & B/B+ survive pruning, extra_codes/quick_refresh append LA2001, LA* stays foreign_lang."""
    from hcmut_planner.catalog.matcher import build_program_enrichment
    from hcmut_planner.catalog.parser import classify_canonical_category

    # 1. _prepare_course_enrichment: CTĐT English retained even when MT/DT/A/B+ unless active; B/B+ retained
    courses = {
        "LA1003": WorkspaceCourse(code="LA1003", name="Anh văn 1", credits=2, is_mandatory=True),
        "LA1005": WorkspaceCourse(
            code="LA1005",
            name="Anh văn 2",
            credits=2,
            is_mandatory=True,
            rules=(Rule(kind="prerequisite", code="LA1003"),),
        ),
        "LA1007": WorkspaceCourse(
            code="LA1007",
            name="Anh văn 3",
            credits=2,
            is_mandatory=True,
            rules=(Rule(kind="prerequisite", code="LA1005"),),
        ),
        "LA1009": WorkspaceCourse(
            code="LA1009",
            name="Anh văn 4",
            credits=2,
            is_mandatory=True,
            rules=(Rule(kind="prerequisite", code="LA1007"),),
        ),
        "CO1005": WorkspaceCourse(code="CO1005", name="Nhập môn điện toán", credits=3),
        "CO2017": WorkspaceCourse(code="CO2017", name="Hệ điều hành", credits=3),
        "CO2039": WorkspaceCourse(code="CO2039", name="Lập trình nâng cao", credits=3),
    }
    ctdt_data = {
        "program_name": "Synthetic English Pruning Program",
        "student_class": "ZZ2501",
        "earned_credits": 30,
        "gpa_4": 3.4,
        "gpa_10": 8.2,
        "courses": courses,
        "grades": {
            "LA1003": Grade(code="LA1003", letter="MT"),
            "LA1005": Grade(code="LA1005", letter="DT"),
            "LA1007": Grade(code="LA1007", letter="A", score=8.8),
            "LA1009": Grade(code="LA1009", letter="B+", score=8.0),
            "CO1005": Grade(code="CO1005", letter="A", score=9.0),
            "CO2017": Grade(code="CO2017", letter="B", score=7.5),
            "CO2039": Grade(code="CO2039", letter="B+", score=8.2),
        },
    }
    tkb_data = {
        "active_term": "HK261",
        "student_class": "ZZ2501",
        "active": [],
        "active_courses": {},
        "detected_prefix": "L",
        "tkb_rows": [],
    }
    enr_all = mybk_enrichment._prepare_course_enrichment(
        ctdt_data=ctdt_data,
        tkb_data=tkb_data,
        registered_d1={},
        enrichment={},
    )
    wanted_all = enr_all["wanted_codes"]
    assert {"LA1003", "LA1005", "LA1007", "LA1009"} <= wanted_all
    assert {"CO2017", "CO2039"} <= wanted_all  # B / B+ retained for retake alignment
    assert "CO1005" not in wanted_all  # Non-English A pruned
    for la_code in ("LA1003", "LA1005", "LA1007", "LA1009"):
        assert enr_all["courses_map"][la_code].canonical_category == "foreign_lang"

    # When LA1007 is in active_set, it IS skipped from wanted_codes
    tkb_active_la = {**tkb_data, "active": ["LA1007"]}
    enr_active = mybk_enrichment._prepare_course_enrichment(
        ctdt_data=ctdt_data,
        tkb_data=tkb_active_la,
        registered_d1={},
        enrichment={},
    )
    assert "LA1007" not in enr_active["wanted_codes"]
    assert {"LA1003", "LA1005", "LA1009"} <= enr_active["wanted_codes"]
    assert "LA10" in _expand_sparse_search_prefixes(set(), {}, set())

    # 2. Full HTTP scan with extra_codes + quick_refresh appending non-CTĐT LA2001
    la2001_search_html = (
        "<table>"
        "<tr onclick='getThongTinNhomLopMonHoc(this, 1099)'>"
        "<td>1</td><td>LA2001</td><td>Anh văn nâng cao</td><td>2</td></tr>"
        "</table>"
    )
    la2001_sec_html = (
        '<table class="gridTable">'
        "<tr><td>L01</td><td>12/35</td><td>2</td><td>x</td><td>x</td><td>x</td><td>x</td><td>Mở</td></tr>"
        "<tr><td colspan='8'><table><tr><td>Thứ 5</td><td>2-3</td><td>B4-205</td><td>CS1</td><td>GV</td><td>1-15</td></tr></table></td></tr>"
        "</table>"
    )

    class _ExtraCourseOpener:
        def __init__(self, inner: Any) -> None:
            self._inner = inner

        def open(self, req: Request, timeout: float = 15.0) -> Any:
            parts = urlsplit(req.full_url)
            body_str = (req.data or b"").decode("utf-8") if isinstance(req.data, bytes) else ""
            if parts.path == "/dkmh/searchMonHocDangKy.action" and "LA2" in body_str.upper():
                hdrs = HTTPMessage()
                hdrs["Content-Type"] = "text/html; charset=utf-8"
                r: Any = addinfourl(
                    io.BytesIO(la2001_search_html.encode("utf-8")), hdrs, req.full_url, code=200
                )
                r.msg = "OK"
                return r
            if (
                parts.path == "/dkmh/getThongTinNhomLopMonHoc.action"
                and "monHocId=1099" in body_str
            ):
                hdrs = HTTPMessage()
                hdrs["Content-Type"] = "text/html; charset=utf-8"
                r2: Any = addinfourl(
                    io.BytesIO(la2001_sec_html.encode("utf-8")), hdrs, req.full_url, code=200
                )
                r2.msg = "OK"
                return r2
            return self._inner.open(req, timeout=timeout)

    def _forbid_playwright() -> None:
        raise AssertionError("Playwright must not be launched during HTTP tests")

    monkeypatch.setattr(mybk_scanner_mod, "sync_playwright", _forbid_playwright)
    real_client_cls = _ReadOnlyHttpClient

    def _full_client(
        storage_state: Any, *, prog: Any = None, timeout: float = 15.0, opener: Any = None
    ):
        c = real_client_cls(storage_state, prog=prog, timeout=timeout)
        base_op = _make_full_pure_http_mybk_opener(c.jar, prog or ScanProgress(), calls_log=[])
        c._opener = _ExtraCourseOpener(base_op)
        return c

    monkeypatch.setattr(mybk_scanner_mod, "_ReadOnlyHttpClient", _full_client)
    ws_full = scan_mybk_readonly(
        mode="credentials",
        username="sv2510001",
        password="secret_pw",
        extra_codes=("la2001", "LA2001", "BAD!!"),
    )
    full_courses = {c.code: c for c in ws_full.courses}
    assert "LA2001" in full_courses
    assert full_courses["LA2001"].canonical_category == "foreign_lang"
    assert full_courses["LA2001"].credits == 2
    assert any(s.code == "LA2001" and s.group == "L01" for s in ws_full.sections)

    # Quick refresh via HTTP appends non-CTĐT LA2001 into existing_workspace.courses
    clear_shared_dkmh_cache()
    base_ws = _sample_hk262_workspace().model_copy(update={"dot_dk_name": "HK262_D2"})
    assert all(c.code != "LA2001" for c in base_ws.courses)
    state_q = {
        "cookies": [
            {
                "name": "JSESSIONID",
                "value": "jsess_live_la",
                "domain": "mybk.hcmut.edu.vn",
                "path": "/",
                "httpOnly": True,
                "secure": True,
                "expires": -1,
            }
        ],
        "origins": [],
    }
    prog_q = ScanProgress()
    c_q = real_client_cls(state_q, prog=prog_q)
    c_q._opener = _ExtraCourseOpener(
        _make_fake_mybk_opener(
            c_q.jar,
            prog_q,
            valid_jsess={"jsess_live_la"},
            valid_tgc=set(),
            next_jsess_seq=[],
            calls_log=[],
        )
    )
    ws_quick = _quick_refresh_dkmh_via_http(
        quick_codes=("CO2017", "LA2001"),
        existing_workspace=base_ws,
        storage_state=state_q,
        prog=prog_q,
        client=c_q,
    )
    quick_courses = {c.code: c for c in ws_quick.courses}
    assert "LA2001" in quick_courses
    assert quick_courses["LA2001"].canonical_category == "foreign_lang"
    assert quick_courses["LA2001"].credits == 2
    assert any(s.code == "LA2001" and s.group == "L01" for s in ws_quick.sections)

    # 3. classify_canonical_category & build_program_enrichment preserve LA* as foreign_lang
    assert (
        classify_canonical_category(
            "LA1003", "Anh văn 1", "Điều kiện tốt nghiệp", parent_title="Chuẩn đầu ra"
        )
        == "foreign_lang"
    )
    assert (
        classify_canonical_category("ENG_B1", "Điều kiện tiếng Anh", "Điều kiện")
        == "grad_condition"
    )
    assert classify_canonical_category("SA0002", "Công tác xã hội", "Hoạt động") == "grad_condition"

    prog_real = get_program_by_id("as__co_ky_thuat__2021")
    assert prog_real is not None
    enr_real = build_program_enrichment(prog_real)
    la_real = {k: v for k, v in enr_real["courses"].items() if k.startswith("LA")}
    assert la_real and all(v["category"] == "foreign_lang" for v in la_real.values())

    enr_synth = build_program_enrichment(
        {
            "id": "synth__test__2026",
            "faculty_id": "mt",
            "faculty_name": "KH&KTMT",
            "name": "Test",
            "cohort": "2026",
            "courses": {
                "LA1003": {"cat": "grad_condition", "m": False, "t": 1, "g": ["B.2"], "r": []},
                "LA2025": {"cat": "grad_condition", "m": False, "t": None, "g": ["B.2"], "r": []},
            },
        }
    )
    assert enr_synth["courses"]["LA1003"]["category"] == "foreign_lang"
    assert enr_synth["courses"]["LA1003"]["mandatory"] is True
    assert enr_synth["courses"]["LA2025"]["category"] == "foreign_lang"


def test_scanner_outside_ctdt_tagging_and_quick_fetch_extra_courses(
    monkeypatch: pytest.MonkeyPatch,
):
    """Verify _build_dkmh_workspace_course outside_ctdt tagging and quick_fetch_extra_courses_via_http preservation."""
    shared = catalog_store.load_shared_courses()

    # 1. _build_dkmh_workspace_course with outside_ctdt=True vs False
    c_im_out = _build_dkmh_workspace_course(
        "im1003", "Kinh tế học vi mô", 3, shared, outside_ctdt=True
    )
    assert c_im_out.code == "IM1003"
    assert c_im_out.canonical_category == "free_elective"
    assert c_im_out.is_mandatory is False
    assert c_im_out.mandatory_term is None
    assert c_im_out.outside_ctdt is True

    c_la_out = _build_dkmh_workspace_course(
        "la2001", "Anh văn nâng cao", 2, shared, outside_ctdt=True
    )
    assert c_la_out.code == "LA2001"
    assert c_la_out.canonical_category == "foreign_lang"
    assert c_la_out.is_mandatory is False
    assert c_la_out.mandatory_term is None
    assert c_la_out.outside_ctdt is True

    c_im_in = _build_dkmh_workspace_course(
        "IM1003", "Kinh tế học vi mô", 3, shared, outside_ctdt=False
    )
    assert c_im_in.outside_ctdt is False
    assert c_im_in.canonical_category == str(shared["IM1003"].get("cat") or "")

    # 2. quick_fetch_extra_courses_via_http input & session validation
    base_ws = _sample_hk262_workspace().model_copy(update={"dot_dk_name": "HK262_D2"})
    with pytest.raises(ValueError):
        quick_fetch_extra_courses_via_http(base_ws, ["BAD!", "123"])
    with pytest.raises(ValueError, match="SESSION_EXPIRED"):
        quick_fetch_extra_courses_via_http(base_ws, ["IM1003"])

    # 3. Mocked pure-HTTP quick_fetch_extra_courses_via_http preserves existing courses & non-refreshed sections
    def _forbid_playwright() -> None:
        raise AssertionError("Playwright must not be launched during pure-HTTP extra fetch")

    monkeypatch.setattr(mybk_scanner_mod, "sync_playwright", _forbid_playwright)

    im1003_search_html = (
        "<table>"
        "<tr onclick='getThongTinNhomLopMonHoc(this, 2103)'>"
        "<td>1</td><td>IM1003</td><td>Kinh tế học vi mô</td><td>3</td></tr>"
        "</table>"
    )
    im1003_sec_html = (
        '<table class="gridTable">'
        "<tr><td>L01</td><td>18/60</td><td>3</td><td>x</td><td>x</td><td>x</td><td>x</td><td>Mở</td></tr>"
        "<tr><td colspan='8'><table><tr><td>Thứ 4</td><td>7-9</td><td>C5-204</td><td>CS1</td><td>GV</td><td>1-15</td></tr></table></td></tr>"
        "</table>"
    )
    la2001_search_html = (
        "<table>"
        "<tr onclick='getThongTinNhomLopMonHoc(this, 2199)'>"
        "<td>1</td><td>LA2001</td><td>Anh văn nâng cao</td><td>2</td></tr>"
        "</table>"
    )
    la2001_sec_html = (
        '<table class="gridTable">'
        "<tr><td>L02</td><td>10/35</td><td>2</td><td>x</td><td>x</td><td>x</td><td>x</td><td>Mở</td></tr>"
        "<tr><td colspan='8'><table><tr><td>Thứ 6</td><td>2-3</td><td>B4-205</td><td>CS1</td><td>GV</td><td>1-15</td></tr></table></td></tr>"
        "</table>"
    )

    class _ExtraTctdOpener:
        def __init__(self, inner: Any, calls: list[str]) -> None:
            self._inner = inner
            self._calls = calls

        def open(self, req: Request, timeout: float = 15.0) -> Any:
            parts = urlsplit(req.full_url)
            self._calls.append(parts.path)
            body_str = (req.data or b"").decode("utf-8") if isinstance(req.data, bytes) else ""
            if parts.path == "/dkmh/searchMonHocDangKy.action":
                if "IM1" in body_str.upper():
                    html_resp = im1003_search_html
                elif "LA2" in body_str.upper():
                    html_resp = la2001_search_html
                else:
                    return self._inner.open(req, timeout=timeout)
                hdrs = HTTPMessage()
                hdrs["Content-Type"] = "text/html; charset=utf-8"
                r: Any = addinfourl(io.BytesIO(html_resp.encode("utf-8")), hdrs, req.full_url, 200)
                r.msg = "OK"
                return r
            if parts.path == "/dkmh/getThongTinNhomLopMonHoc.action":
                if "monHocId=2103" in body_str:
                    sec_resp = im1003_sec_html
                elif "monHocId=2199" in body_str:
                    sec_resp = la2001_sec_html
                else:
                    return self._inner.open(req, timeout=timeout)
                hdrs = HTTPMessage()
                hdrs["Content-Type"] = "text/html; charset=utf-8"
                r2: Any = addinfourl(io.BytesIO(sec_resp.encode("utf-8")), hdrs, req.full_url, 200)
                r2.msg = "OK"
                return r2
            return self._inner.open(req, timeout=timeout)

    state_q = {
        "cookies": [
            {
                "name": "JSESSIONID",
                "value": "jsess_tctd_live",
                "domain": "mybk.hcmut.edu.vn",
                "path": "/",
                "httpOnly": True,
                "secure": True,
                "expires": -1,
            }
        ],
        "origins": [],
    }
    calls_log: list[str] = []
    prog_q = ScanProgress()
    client_q = _ReadOnlyHttpClient(state_q, prog=prog_q)
    client_q._opener = _ExtraTctdOpener(
        _make_fake_mybk_opener(
            client_q.jar,
            prog_q,
            valid_jsess={"jsess_tctd_live"},
            valid_tgc=set(),
            next_jsess_seq=[],
            calls_log=[],
        ),
        calls_log,
    )
    sess_out: dict[str, Any] = {}
    orig_courses = list(base_ws.courses)
    orig_sections = list(base_ws.sections)
    assert all(c.code not in {"IM1003", "LA2001"} for c in orig_courses)

    ws_out = quick_fetch_extra_courses_via_http(
        base_ws,
        [" im1003 ", "INVALID!", "la2001", "IM1003"],
        session=state_q,
        session_out=sess_out,
        client=client_q,
    )
    out_courses = {c.code: c for c in ws_out.courses}
    assert "IM1003" in out_courses and "LA2001" in out_courses
    assert out_courses["IM1003"].outside_ctdt is True
    assert out_courses["IM1003"].canonical_category == "free_elective"
    assert out_courses["IM1003"].is_mandatory is False
    assert out_courses["IM1003"].mandatory_term is None
    assert out_courses["LA2001"].outside_ctdt is True
    assert out_courses["LA2001"].canonical_category == "foreign_lang"
    assert out_courses["LA2001"].is_mandatory is False

    # Existing courses and non-refreshed sections are preserved verbatim
    orig_course_codes = {c.code for c in orig_courses}
    assert [c for c in ws_out.courses if c.code in orig_course_codes] == orig_courses
    assert [s for s in ws_out.sections if s.code not in {"IM1003", "LA2001"}] == orig_sections
    assert any(s.code == "IM1003" and s.group == "L01" for s in ws_out.sections)
    assert any(s.code == "LA2001" and s.group == "L02" for s in ws_out.sections)
    assert sess_out.get("cookies")
    # Pure DKMH quick-fetch never hits CTĐT or TKB endpoints
    assert all("/api/" not in p and "ctdt" not in p.lower() for p in calls_log)


def test_vietnamese_compound_dots_ordering_and_auto_upgrade(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    """Vietnamese/compound rounds parse and rank cleanly, and auto-detect upgrades stale HK262_D2."""
    from datetime import datetime

    from hcmut_planner.app import session_runner as sr_mod
    from hcmut_planner.app.workspace_store import WorkspaceStore
    from hcmut_planner.domain.models import ExamEvent
    from hcmut_planner.mybk.dot_selection import parse_dkmh_semester_map
    from hcmut_planner.mybk.seat_radar import SeatFeedHub

    # 1. Vietnamese, compound, and false-positive dot extraction
    assert extract_dot_dk_code("HK262 - Đăng ký đợt 3") == ("HK262_D3", "HK262")
    assert extract_dot_dk_code("HK262 - Dot 3") == ("HK262_D3", "HK262")
    assert extract_dot_dk_code("HK262 - Đợt hiệu chỉnh") == ("HK262_HC", "HK262")
    assert extract_dot_dk_code("HK262 - Đợt bổ sung") == ("HK262_BS", "HK262")
    assert extract_dot_dk_code("HK262 - Đợt 1 hiệu chỉnh") == ("HK262_D1_HC", "HK262")
    assert extract_dot_dk_code("HK262 Đợt 3") == ("HK262_D3", "HK262")
    assert extract_dot_dk_code("HK262_D2_BS") == ("HK262_D2_BS", "HK262")
    assert extract_dot_dk_code("HK262_Đ2") == ("HK262_D2", "HK262")
    assert extract_dot_dk_code("HK262_DC") == ("HK262_DC", "HK262")
    assert extract_dot_dk_code("Học kỳ 3 năm học 2025-2026 - Đợt 1") == ("HK253_D1", "HK253")
    assert extract_dot_dk_code("STT 102 - Phòng 712", "712") == ("HK_712", "HK_712")

    # 2. Chronological ordering across NC, D, D_HC, HC, BS, D_BS
    ordered = [
        "HK262_NC",
        "HK262_D1",
        "HK262_D1_HC",
        "HK262_D2",
        "HK262_D2_HC",
        "HK262_D3",
        "HK262_HC",
        "HK262_BS",
        "HK262_D2_BS",
    ]
    keys = [parse_dot_dk_key(x) for x in ordered]
    assert keys == sorted(keys) and len(set(keys)) == len(ordered)

    # 3. Quoted khong_dk_raw, term_hint, and page-term fallback preserving row 2 "Đợt 2"
    dot_html = """
    <div>Học kỳ 2 Năm học 2026 - 2027</div>
    <table>
      <tr onclick="getLichDangKyByDotDKId(this, 10, 501, 'true', 'Đã đóng')"><td>Đợt 1</td></tr>
      <tr onclick="getLichDangKyByDotDKId(this, 10, 502, 'false', '')"><td>Đợt 2</td></tr>
    </table>
    """
    parsed_dots = parse_dkmh_dot_list_html("720", dot_html)
    assert [(d["dot_code"], d["is_open"]) for d in parsed_dots] == [
        ("HK262_D1", False),
        ("HK262_D2", True),
    ]
    hinted = parse_dkmh_dot_list_html(
        "720",
        "<table><tr onclick=\"getLichDangKyByDotDKId(this, 1, 601, 'false', '')\"><td>Đợt 3</td></tr></table>",
        term_hint="HK262",
    )
    assert hinted[0]["dot_code"] == "HK262_D3" and hinted[0]["is_open"] is True

    # 4. parse_dkmh_semester_map handles Vietnamese long form & <select><option>
    form_html = """
    <table><tr onclick="getDanhSachDotDK(this, '725')"><td>Học kỳ 2 Năm học 2026 - 2027</td></tr></table>
    <select name="hocKyId"><option value="730">Học kỳ 3 Năm học 2026 - 2027</option></select>
    """
    assert parse_dkmh_semester_map(form_html) == {"HK262": "725", "HK263": "730"}

    # 5. _quick_refresh_dkmh_via_http auto-upgrades stale HK262_D2 (open newer + all-closed newer)
    stale_ws = _sample_hk262_workspace().model_copy(
        update={"term": "HK262", "dot_dk_name": "HK262_D2"}
    )
    monkeypatch.setattr(mybk_http_client, "_dkmh_http_worker_count", lambda _http: 1)

    for newer_open in (True, False):
        khong_dk = "false" if newer_open else "true"
        home_map = (
            "<table>"
            "<tr onclick='getDanhSachDotDK(this, 710)'><td>HK262</td></tr>"
            "<tr onclick='getDanhSachDotDK(this, 720)'><td>HK263</td></tr>"
            "</table>"
        )
        dots_710 = (
            "<table>"
            "<tr onclick=\"getLichDangKyByDotDKId(this, 1, 502, 'true', 'Đã đóng')\"><td>HK262_D2</td></tr>"
            "<tr onclick=\"getLichDangKyByDotDKId(this, 1, 503, 'true', 'Đã đóng')\"><td>HK262 - Đợt 3</td></tr>"
            "</table>"
        )
        dots_720 = (
            f"<table><tr onclick=\"getLichDangKyByDotDKId(this, 1, 601, '{khong_dk}', '')\">"
            "<td>Học kỳ 3 năm học 2026-2027 - Đợt 1</td></tr></table>"
        )
        sec_html = (
            '<table class="gridTable">'
            "<tr><td>L01</td><td>10/40</td><td>3</td><td>x</td><td>x</td><td>x</td><td>x</td><td>Mở</td></tr>"
            "<tr><td colspan='8'><table><tr><td>Thứ 2</td><td>2-4</td><td>H6-201</td><td>CS2</td><td>GV</td><td>1-15</td></tr></table></td></tr>"
            "</table>"
        )

        class _UpgradeOpener:
            def __init__(
                self,
                d710: str = dots_710,
                d720: str = dots_720,
                sec: str = sec_html,
                hm: str = home_map,
            ) -> None:
                self._d710 = d710
                self._d720 = d720
                self._sec = sec
                self._hm = hm

            def open(self, req: Any, timeout: float = 20.0) -> Any:
                url = req.full_url if hasattr(req, "full_url") else str(req)
                raw = (req.data or b"").decode("utf-8", "ignore") if hasattr(req, "data") else ""
                if "getDanhSachDotDK" in url:
                    body = self._d720 if "hocKyId=720" in raw else self._d710
                elif "getDanhSachMonHocDangKy" in url:
                    body = "<table><tr onclick='getThongTinNhomLopMonHoc(this, 1001)'><td>1</td><td>CO2017</td><td>HĐH</td></tr></table>"
                elif "getThongTinNhomLopMonHoc" in url:
                    body = self._sec
                else:
                    body = self._hm
                hdrs = HTTPMessage()
                hdrs["Content-Type"] = "text/html; charset=utf-8"
                resp = addinfourl(io.BytesIO(body.encode("utf-8")), hdrs, url, code=200)
                resp.msg = "OK"
                return resp

        prog = ScanProgress()
        sess = {"cookies": [{"name": "JSESSIONID", "value": "live"}], "origins": []}
        cli = _ReadOnlyHttpClient(sess, prog=prog)
        cli._opener = _UpgradeOpener()  # type: ignore[assignment]
        upgraded = _quick_refresh_dkmh_via_http(
            quick_codes=("CO2017",),
            existing_workspace=stale_ws,
            storage_state=sess,
            target_dot_hint="",
            session_out={},
            prog=prog,
            client=cli,
            initial_form_html=home_map,
        )
        assert upgraded.dot_dk_name == "HK263_D1"
        assert upgraded.term == "HK263"

    # 6. SeatFeedHub._latest_numeric_dot advances monotonically
    hub = SeatFeedHub()
    hub.publish_public_sections("601", "HK263", "CO2017", ())
    hub.publish_public_sections("502", "HK262", "CO2017", ())
    assert hub.latest_numeric_dot() == ("601", "HK263")
    hub.publish_public_sections("599", "HK263", "CO2017", ())
    assert hub.latest_numeric_dot() == ("601", "HK263")
    hub.publish_public_sections("605", "HK263", "CO2017", ())
    assert hub.latest_numeric_dot() == ("605", "HK263")

    # 7. SessionRunner.fetch_extra_courses passes ws.term and exam_events_locked normalizes semester
    captured_hints: list[str] = []

    def _fake_extra(ws_in: WorkspaceData, codes: list[str], **kwargs: Any) -> WorkspaceData:
        captured_hints.append(str(kwargs.get("target_dot_hint", "")))
        return ws_in

    monkeypatch.setattr(sr_mod, "quick_fetch_extra_courses_via_http", _fake_extra)
    lock = threading.Lock()
    store = WorkspaceStore(root_dir=tmp_path, lock=lock, workspace=stale_ws)
    runner = sr_mod.MybkSessionRunner(root_dir=tmp_path, lock=lock, workspace_store=store)
    runner.mybk_storage_state = {
        "cookies": [{"name": "JSESSIONID", "value": "live", "domain": "mybk.hcmut.edu.vn"}],
        "origins": [],
    }
    runner.fetch_extra_courses(["CO2017"], state_payload_locked_getter=dict)
    assert captured_hints == ["HK262"]

    from datetime import UTC

    ev = ExamEvent(
        term="HK262",
        kind="final",
        course_code="CO2017",
        name="OS",
        start_at=datetime(2026, 12, 20, 8, 0, tzinfo=UTC),
        end_at=datetime(2026, 12, 20, 9, 30, tzinfo=UTC),
        room="H6-201",
        campus="CS2",
    )
    with runner.lock:
        runner._exams = (ev,)
        runner._exam_revision = "rev1"
        runner._exam_workspace_version = store.version
        for label in ("262", "20262", "HK262"):
            assert runner.exam_events_locked("rev1", label, "final") == (ev,)

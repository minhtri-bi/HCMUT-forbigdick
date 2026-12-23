"""Regression tests for Phase 2.2: Quick Refresh dot/term transitions & hocKyId fallback warnings."""

from __future__ import annotations

import logging
from typing import Any

import pytest

from hcmut_planner.domain.models import (
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
    WorkspaceSlot,
)
from hcmut_planner.mybk.parsers import _extract_hocky_ids
from hcmut_planner.mybk.scanner import _quick_refresh_dkmh_via_http
from hcmut_planner.mybk.seat_radar import EphemeralObserverPoller, SeatFeedHub


def _base_workspace(term: str = "HK262", dot_name: str = "HK262_D1") -> WorkspaceData:
    return WorkspaceData(
        term=term,
        dot_dk_name=dot_name,
        dot_start="2026-08-01 08:00",
        dot_end="2026-08-05 17:00",
        dot_is_open=False,
        courses=(
            WorkspaceCourse(code="CO2039", name="Lập trình Nâng cao", credits=3),
            WorkspaceCourse(code="EE2003", name="Mạch điện", credits=3),
        ),
        registered_d1={"CO2039": "L01"},
        sections=(
            WorkspaceSection(
                code="CO2039",
                group="L01",
                registered=50,
                capacity=50,
                slots=(WorkspaceSlot(day=2, start=2, end=4, room="H6-101", campus="CS2"),),
            ),
            WorkspaceSection(
                code="EE2003",
                group="L01",
                registered=40,
                capacity=50,
                slots=(WorkspaceSlot(day=3, start=2, end=4, room="B1-101", campus="CS1"),),
            ),
        ),
    )


def _section_html(group: str, reg: int, cap: int) -> str:
    return (
        "<table class='gridTable'><tbody>"
        f"<tr><td>{group}</td><td>{reg}/{cap}</td><td>V</td><td></td><td></td><td></td><td></td><td>Đăng ký</td></tr>"
        "<tr><td colspan='8'><table><tr><td>Thứ 4</td><td>2-4</td><td>H6-201</td><td>CS2</td><td>12345</td></tr></table></td></tr>"
        "</tbody></table>"
    )


class _StubQuickHttp:
    is_custom_opener = True

    def __init__(
        self,
        *,
        form_html: str,
        home_html: str,
        dots_by_hk: dict[str, str],
        ketqua_html: str = "<p>Chưa đăng ký môn học nào</p>",
    ) -> None:
        self._form_html = form_html
        self._home_html = home_html
        self._dots_by_hk = dots_by_hk
        self._ketqua_html = ketqua_html
        self.probed_hks: list[str] = []

    def get(self, url: str, timeout: float | None = None) -> tuple[int, str, str]:
        if url.endswith("/dkmh/home.action"):
            return 200, url, self._home_html
        return 200, url, self._form_html

    def post_dkmh(
        self, action: str, data: dict[str, str], timeout: float | None = None
    ) -> tuple[int, str, str]:
        if action == "getDanhSachDotDK.action":
            hk = str(data.get("hocKyId") or "")
            self.probed_hks.append(hk)
            return 200, action, self._dots_by_hk.get(hk, "<table></table>")
        if action == "getLichDangKy.action":
            return 200, action, "<div></div>"
        if action == "getDanhSachMonHocDangKy.action":
            return 200, action, "<div>OK</div>"
        if action == "getKetQuaDangKy.action":
            return 200, action, self._ketqua_html
        if action == "searchMonHocDangKy.action":
            code = str(data.get("msmh") or "").upper()
            if code and "CO2039".startswith(code):
                return (
                    200,
                    action,
                    '<tr onclick="getThongTinNhomLopMonHoc(this, 9001)"><td>CO2039</td><td>LTNC</td><td>3</td></tr>',
                )
            return 200, action, "<table></table>"
        if action == "getThongTinNhomLopMonHoc.action":
            return 200, action, _section_html("L02", 18, 50)
        return 404, action, ""

    def export_storage_state(self) -> dict[str, Any]:
        return {"cookies": [], "origins": []}

    def close(self) -> None:
        return None


def test_quick_refresh_advances_to_open_dot_instead_of_locking_old_closed_dot() -> None:
    """Phase 2.2: Empty target_dot_hint switches from closed HK262_D1 to open HK262_D2; explicit hint stays pinned."""
    form_html = (
        "<html><table>"
        "<tr onclick='getDanhSachDotDK(this, 710)'><td>Học kỳ 2 Năm học 2026-2027 (HK262)</td></tr>"
        "</table></html>"
    )
    dots_710 = (
        "<table>"
        "<tr onclick=\"getLichDangKyByDotDKId(this, 101, 501, true, 'Đã kết thúc')\">"
        "<td>HK262_D1</td><td>01/08/2026 08:00 - 05/08/2026 17:00</td><td>Đã đóng</td></tr>"
        "<tr onclick=\"getLichDangKyByDotDKId(this, 102, 502, false, '')\">"
        "<td>HK262_D2</td><td>10/08/2026 08:00 - 15/08/2026 17:00</td><td>Đang mở</td></tr>"
        "</table>"
    )
    ws = _base_workspace(term="HK262", dot_name="HK262_D1")

    # 1. No explicit target_dot_hint -> advances to open HK262_D2!
    http_auto = _StubQuickHttp(form_html=form_html, home_html="", dots_by_hk={"710": dots_710})
    ws_auto = _quick_refresh_dkmh_via_http(
        quick_codes=("CO2039",),
        existing_workspace=ws,
        storage_state=None,
        target_dot_hint="",
        client=http_auto,  # type: ignore[arg-type]
        initial_form_html=form_html,
    )
    assert ws_auto.dot_dk_name == "HK262_D2"
    assert ws_auto.dot_is_open is True
    assert ws_auto.term == "HK262"
    assert not any("Full Scan" in note for note in ws_auto.scan_audit.notes)

    # 2. Explicit target_dot_hint="HK262_D1" -> stays pinned to requested dot
    http_pin = _StubQuickHttp(form_html=form_html, home_html="", dots_by_hk={"710": dots_710})
    ws_pin = _quick_refresh_dkmh_via_http(
        quick_codes=("CO2039",),
        existing_workspace=ws,
        storage_state=None,
        target_dot_hint="HK262_D1",
        client=http_pin,  # type: ignore[arg-type]
        initial_form_html=form_html,
    )
    assert ws_pin.dot_dk_name == "HK262_D1"


def test_quick_refresh_cross_term_switches_to_new_open_term_and_emits_full_scan_warning() -> None:
    """Phase 2.2: When old term dots are closed and new term has open dot, Quick Refresh switches & warns Full Scan."""
    form_html = (
        "<html><table>"
        "<tr onclick='getDanhSachDotDK(this, 720)'><td>Học kỳ 3 Năm học 2026-2027 (HK263)</td></tr>"
        "<tr onclick='getDanhSachDotDK(this, 710)'><td>Học kỳ 2 Năm học 2026-2027 (HK262)</td></tr>"
        "</table></html>"
    )
    dots_710 = (
        "<table>"
        "<tr onclick=\"getLichDangKyByDotDKId(this, 101, 501, true, 'Đã kết thúc')\">"
        "<td>HK262_D1</td><td>01/08/2026 08:00 - 05/08/2026 17:00</td><td>Đã đóng</td></tr>"
        "</table>"
    )
    dots_720 = (
        "<table>"
        "<tr onclick=\"getLichDangKyByDotDKId(this, 201, 601, false, '')\">"
        "<td>HK263_D1</td><td>01/06/2027 08:00 - 05/06/2027 17:00</td><td>Đang mở</td></tr>"
        "</table>"
    )
    ws = _base_workspace(term="HK262", dot_name="HK262_D1")
    http_cross = _StubQuickHttp(
        form_html=form_html,
        home_html="",
        dots_by_hk={"710": dots_710, "720": dots_720},
    )
    ws_new = _quick_refresh_dkmh_via_http(
        quick_codes=("CO2039",),
        existing_workspace=ws,
        storage_state=None,
        target_dot_hint="",
        client=http_cross,  # type: ignore[arg-type]
        initial_form_html=form_html,
    )
    assert ws_new.term == "HK263"
    assert ws_new.dot_dk_name == "HK263_D1"
    assert ws_new.dot_is_open is True
    # Old HK262 unrefreshed course EE2003 MUST NOT leak into HK263 sections
    assert {s.code for s in ws_new.sections} == {"CO2039"}
    # Old HK262 registered_d1 MUST NOT leak into HK263
    assert ws_new.registered_d1 == {}
    # Explicit student-facing warning reminding to run Full Scan
    assert any(
        "Quét đầy đủ (Full Scan)" in note and "HK263" in note and "HK262" in note
        for note in ws_new.scan_audit.notes
    )


def test_quick_refresh_off_season_all_closed_falls_back_to_existing_workspace_dot() -> None:
    """When all dots are closed and no hint is given, pick newest closed dot; explicit hint stays pinned."""
    form_html = "<html><tr onclick='getDanhSachDotDK(this, 710)'><td>HK262</td></tr></html>"
    dots_710 = (
        "<table>"
        "<tr onclick=\"getLichDangKyByDotDKId(this, 101, 501, true, 'Đã đóng')\">"
        "<td>HK262_D1</td><td>01/08/2026 08:00 - 05/08/2026 17:00</td><td>Đã đóng</td></tr>"
        "<tr onclick=\"getLichDangKyByDotDKId(this, 102, 502, true, 'Đã đóng')\">"
        "<td>HK262_D2</td><td>10/08/2026 08:00 - 15/08/2026 17:00</td><td>Đã đóng</td></tr>"
        "</table>"
    )
    ws = _base_workspace(term="HK262", dot_name="HK262_D1")
    http_closed = _StubQuickHttp(form_html=form_html, home_html="", dots_by_hk={"710": dots_710})
    ws_out = _quick_refresh_dkmh_via_http(
        quick_codes=("CO2039",),
        existing_workspace=ws,
        storage_state=None,
        target_dot_hint="",
        client=http_closed,  # type: ignore[arg-type]
        initial_form_html=form_html,
    )
    assert ws_out.dot_dk_name == "HK262_D2"
    assert ws_out.dot_is_open is False

    http_pin = _StubQuickHttp(form_html=form_html, home_html="", dots_by_hk={"710": dots_710})
    ws_pin = _quick_refresh_dkmh_via_http(
        quick_codes=("CO2039",),
        existing_workspace=ws,
        storage_state=None,
        target_dot_hint="HK262_D1",
        client=http_pin,  # type: ignore[arg-type]
        initial_form_html=form_html,
    )
    assert ws_pin.dot_dk_name == "HK262_D1"
    assert ws_pin.dot_is_open is False


def test_hocky_710_fallback_emits_zero_pii_warning_logs(caplog: pytest.LogCaptureFixture) -> None:
    """Phase 2.2: Empty _extract_real_hocky_ids fallback to '710' logs WARNING with 0 PII across parsers/scanner/observer."""
    with caplog.at_level(logging.WARNING, logger="hcmut_planner.mybk"):
        # 1. parsers._extract_hocky_ids
        assert _extract_hocky_ids("<html><body>No semesters here</body></html>") == ["710"]

        # 2. scanner._quick_refresh_dkmh_via_http
        dots_710 = (
            "<table><tr onclick=\"getLichDangKyByDotDKId(this, 101, 501, false, '')\">"
            "<td>HK262_D1</td><td>Đang mở</td></tr></table>"
        )
        http_empty = _StubQuickHttp(
            form_html="<html><body>No HK</body></html>",
            home_html="<html><body>Still no HK</body></html>",
            dots_by_hk={"710": dots_710},
        )
        ws = _base_workspace(term="HK262", dot_name="HK262_D1")
        _quick_refresh_dkmh_via_http(
            quick_codes=("CO2039",),
            existing_workspace=ws,
            storage_state=None,
            target_dot_hint="",
            client=http_empty,  # type: ignore[arg-type]
            initial_form_html="<html><body>No HK</body></html>",
        )

        # 3. seat_radar.EphemeralObserverPoller
        hub = SeatFeedHub()
        hub.register_session("s_warn", ["CO2039"])

        def _fetch_no_hk(url: str, form: dict[str, str], _cookie: str):
            if url.endswith("/dkmh/home.action"):
                return 200, "", "<html><body>No HK IDs</body></html>", 0.05
            if url.endswith("getDanhSachDotDK.action"):
                assert form.get("hocKyId") == "710"
                return 200, "", dots_710, 0.05
            if url.endswith("searchMonHocDangKy.action"):
                return (
                    200,
                    "",
                    '<tr onclick="getThongTinNhomLopMonHoc(this, 9001)"><td>CO2039</td><td>LTNC</td><td>3</td></tr>',
                    0.05,
                )
            if url.endswith("getThongTinNhomLopMonHoc.action"):
                return 200, "", _section_html("L01", 10, 50), 0.05
            return 500, "", "", 0.05

        poller = EphemeralObserverPoller(
            hub,
            min_spacing_seconds=0.05,
            sleep_fn=lambda _s: None,
            fetch_fn=_fetch_no_hk,
        )
        poller.inject_session(
            [{"name": "JSESSIONID", "value": "SECRET_NO_LEAK", "domain": "mybk.hcmut.edu.vn"}],
            start_thread=False,
        )
        assert poller.poll_once() == 1

    warn_msgs = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert sum("710" in m for m in warn_msgs) >= 3
    for m in warn_msgs:
        assert "SECRET_NO_LEAK" not in m

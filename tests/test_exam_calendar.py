from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest
import test_account_isolation
import test_workspace_concurrency
from playwright.sync_api import Browser, Route, expect
from pydantic import ValidationError

from hcmut_planner.app import session_runner
from hcmut_planner.app.errors import PublicDemoForbiddenError, StaleWorkspaceError
from hcmut_planner.app.schemas import CalendarExportRequest, ExamScanRequest
from hcmut_planner.app.state import AppState, _build_calendar_bundle_for_state
from hcmut_planner.domain.models import InteractiveFilter
from hcmut_planner.mybk.http_client import _ReadOnlyHttpClient
from hcmut_planner.mybk.parsers import parse_mybk_exam_schedule_html, parse_mybk_exam_schedule_json
from hcmut_planner.mybk.security import (
    URL_API_EXAMS,
    URL_EXAM_SCHEDULE,
    is_request_allowed_readonly,
)
from hcmut_planner.planner.calendar_ics import build_exam_calendar_bundle

local_app = test_workspace_concurrency.local_app

MIDTERM = {
    "MAMONHOC": "EE2001",
    "TENMONHOC": "Mạch điện",
    "NHOM": "CC01",
    "LOAITHI": "GK",
    "NGAYTHI": "2026-10-20",
    "GIOBD": "07g00",
    "TONGSOPHUT": 75,
    "MAPHONG": "H6-301",
    "MACOSO": "CS2",
}
FINAL = {
    **MIDTERM,
    "LOAITHI": "CK",
    "NGAYTHI": "2026-12-15",
    "GIOBD": "13g30",
    "TONGSOPHUT": 90,
    "MAPHONG": "H3-202",
}

EXAM_HTML = """
<html>
  <body>
    <h2>Giữa kỳ</h2>
    <table>
      <thead><tr>
        <th>Mã môn</th><th>Tên môn</th><th>Ngày thi</th><th>Giờ thi</th>
        <th>Phòng</th><th>Cơ sở</th>
      </tr></thead>
      <tbody>
        <tr><td>CO2017</td><td>Cấu trúc dữ liệu</td><td>15/12/2026</td>
          <td>07:00 - 09:00</td><td>H6-302</td><td>CS2</td></tr>
        <tr><td>CO2017</td><td>Cấu trúc dữ liệu</td><td>15/12/2026</td>
          <td>07:00 - 09:00</td><td>H6-302</td><td>CS2</td></tr>
      </tbody>
    </table>
    <h2>Cuối kỳ</h2>
    <table>
      <thead><tr>
        <th>Mã học phần</th><th>Tên học phần</th><th>Loại thi</th>
        <th>Ngày</th><th>Thời gian</th><th>Phòng thi</th>
      </tr></thead>
      <tbody>
        <tr><td>CO2039</td><td>Hệ điều hành</td><td>CK</td>
          <td>20/12/2026</td><td>13:30–15:30</td><td>H6-401</td></tr>
        <tr><td>EN200B</td><td>English</td><td>Không rõ</td>
          <td>21/12/2026</td><td>07:00</td><td>H1-101</td></tr>
      </tbody>
    </table>
  </body>
</html>
"""


def test_exam_parser_separates_midterm_final_and_deduplicates() -> None:
    events, warnings = parse_mybk_exam_schedule_html(EXAM_HTML, term_hint="HK262")

    assert [(event.kind, event.course_code) for event in events] == [
        ("midterm", "CO2017"),
        ("final", "CO2039"),
    ]
    assert events[0].start_at.isoformat() == "2026-12-15T07:00:00+07:00"
    assert events[0].end_at.isoformat() == "2026-12-15T09:00:00+07:00"
    assert events[0].room == "H6-302"
    assert events[0].campus == "CS2"
    assert events[0].term == "HK262"
    assert any("EN200B" in warning for warning in warnings)


def test_exam_page_is_allowed_but_mutations_are_not() -> None:
    assert is_request_allowed_readonly("GET", URL_EXAM_SCHEDULE) is True
    assert is_request_allowed_readonly("POST", URL_EXAM_SCHEDULE) is False
    assert (
        is_request_allowed_readonly(
            "GET", "https://mybk.hcmut.edu.vn/app/he-thong-quan-ly/sinh-vien/lich-thi/../x"
        )
        is False
    )
    assert is_request_allowed_readonly("GET", URL_API_EXAMS)
    assert not is_request_allowed_readonly("POST", URL_API_EXAMS)
    with pytest.raises(ValidationError):
        ExamScanRequest.model_validate({"semester": "HK261", "masv": "another-student"})


def test_exam_semesters_and_same_course_in_different_periods() -> None:
    other = dict(MIDTERM, MAMONHOC="ME2001", NHOM="VP01", HOCKY=2, NAMHOC=2026)
    rows = [FINAL, other, MIDTERM, dict(MIDTERM, HOCKY=20261)]
    events, warnings = parse_mybk_exam_schedule_json({"data": rows}, term_hint="HK261")
    assert not warnings
    assert [(e.term, e.kind, e.course_code) for e in events] == [
        ("HK261", "midterm", "EE2001"),
        ("HK262", "midterm", "ME2001"),
        ("HK261", "final", "EE2001"),
    ]
    assert events[0].end_at.isoformat() == "2026-10-20T08:15:00+07:00"
    with pytest.raises(ValueError, match="một loại thi"):
        build_exam_calendar_bundle(events, reminder_minutes=0)


def test_exam_table_heading_overrides_default_and_minutes_are_not_an_update_time() -> None:
    html = """
      <h3>Học kỳ 1 Năm học 2026-2027</h3>
      <table><tr><th>Môn học</th><th>Nhóm</th><th>Ngày thi</th><th>Loại thi</th>
      <th>Giờ bắt đầu</th><th>Tổng số phút</th><th>Cập nhật cuối cùng</th></tr>
      <tr><td>CH1001 - Hóa đại cương</td><td>L01</td><td>2026-11-10</td><td>GK</td>
      <td>08g00</td><td>45</td><td>2026-10-20 18:25</td></tr></table>"""
    events, warnings = parse_mybk_exam_schedule_html(html, term_hint="HK262")
    assert not warnings
    assert events[0].term == "HK261"
    assert events[0].name == "Hóa đại cương"
    assert events[0].end_at.isoformat() == "2026-11-10T08:45:00+07:00"


@pytest.mark.parametrize(
    "invalid",
    [
        {"LOAITHI": "GK/CK"},
        {"NGAYTHI": "2026-02-30"},
        {"GIOBD": "25g00"},
        {"GIOKT": "06:30"},
        {"TONGSOPHUT": None},
        {"TONGSOPHUT": 0},
        {"HOCKY": "HK264"},
    ],
)
def test_invalid_exam_never_invents_times_or_kind(invalid: dict[str, Any]) -> None:
    events, warnings = parse_mybk_exam_schedule_json([{**MIDTERM, **invalid}], term_hint="HK261")
    assert not events and "EE2001" in warnings[0]


def test_exam_preview_invalidated_on_rescan_or_logout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = AppState(
        root_dir=tmp_path,
        workspace=test_account_isolation._workspace("alice"),
        mybk_storage_state=test_workspace_concurrency._session(),
    )
    calls = []

    def request(self: Any, method: str, url: str, **kwargs: Any) -> tuple[int, str, str]:
        calls.append((method, url))
        return 200, url, EXAM_HTML

    monkeypatch.setattr(_ReadOnlyHttpClient, "request", request)
    first = state.session_runner.scan_exams("")
    assert first["terms"] == {"HK262": {"midterm": 1, "final": 1}}
    assert calls == [("GET", URL_EXAM_SCHEDULE)]
    req = CalendarExportRequest(
        source="exam_schedule",
        semester="HK262",
        exam_kind="midterm",
        exam_revision=first["revision"],
        reminder_minutes=0,
    )
    bundle = _build_calendar_bundle_for_state(state, req)
    assert [ev["code"] for ev in bundle["events"]] == ["CO2017"]
    assert bundle["events"][0]["gapi_event"]["reminders"]["overrides"] == []
    with pytest.raises(ValueError, match="Không có ca thi"):
        _build_calendar_bundle_for_state(state, req.model_copy(update={"semester": "HK261"}))
    second = state.session_runner.scan_exams("")
    with pytest.raises(StaleWorkspaceError):
        _build_calendar_bundle_for_state(state, req)
    state.logout_mybk()
    with pytest.raises(StaleWorkspaceError):
        _build_calendar_bundle_for_state(
            state, req.model_copy(update={"exam_revision": second["revision"]})
        )
    with pytest.raises(ValueError, match="SESSION_EXPIRED"):
        state.session_runner.scan_exams("")
    with pytest.raises(PublicDemoForbiddenError):
        AppState(root_dir=tmp_path, public_demo=True).session_runner.scan_exams("")
    assert len(calls) == 2


def test_playwright_exam_scan_preview_ics_and_google(
    local_app: tuple[Browser, AppState, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    browser, _, url = local_app
    reads = []
    calendars = []
    writes = []

    def scan(**kwargs: Any) -> Any:
        kwargs["session_out"].update(test_workspace_concurrency._session())
        kwargs["ctdt_tkb_out"]["exam_student_code"] = "test-student"
        return test_account_isolation._workspace("alice").model_copy(
            update={"active_term": "20261"}
        )

    def request(self: Any, method: str, endpoint: str, **kwargs: Any) -> tuple[int, str, str]:
        reads.append((method, endpoint))
        if endpoint == URL_EXAM_SCHEDULE:
            return 200, endpoint, '<input id="hid_Token" value="synthetic">'
        rows = [MIDTERM, FINAL] if endpoint.endswith("hocky=1") else []
        return 200, endpoint, json.dumps({"code": 200, "data": {"data": rows}})

    def route_external(route: Route) -> None:
        req = route.request
        target = urlsplit(req.url)
        if req.url.startswith(f"{url}/"):
            route.continue_()
        elif target.hostname == "accounts.google.com" and target.path == "/gsi/client":
            route.fulfill(
                content_type="application/javascript",
                body="""
            window.google = {accounts: {oauth2: {initTokenClient: ({callback}) => ({
              requestAccessToken: () => callback({access_token: 'synthetic'})
            })}}};""",
            )
        elif target.hostname == "www.googleapis.com":
            if req.method == "GET" and (
                target.path.endswith("/calendarList") or target.path.endswith("/events")
            ):
                route.fulfill(json={"items": []})
            elif req.method == "POST" and target.path.endswith("/calendars"):
                post_data = req.post_data_json or {}
                calendars.append(post_data["summary"])
                route.fulfill(json={"id": f"exam-{len(calendars)}"})
            elif req.method == "POST" and target.path.endswith("/events"):
                post_data = req.post_data_json or {}
                writes.append((target.path, post_data))
                route.fulfill(json={"id": f"event-{len(writes)}"})
            else:
                route.fulfill(status=400)
        else:
            route.abort()

    monkeypatch.setenv("HCMUT_GOOGLE_CLIENT_ID", "synthetic")
    monkeypatch.setattr(session_runner, "scan_mybk_readonly", scan)
    monkeypatch.setattr(_ReadOnlyHttpClient, "request", request)
    page = browser.new_page(viewport={"width": 1366, "height": 768}, timezone_id="UTC")
    page.set_default_timeout(8000)
    page.route("**/*", route_external)
    page.clock.set_fixed_time("2026-12-13T18:00:00Z")  # Dec 14 in Vietnam, Dec 13 in UTC.
    page.goto(url)
    page.locator("#btnLandingConnect").click()
    page.locator("#inpLandingUser").fill("alice")
    page.locator("#inpLandingPass").fill("synthetic")
    page.locator("#btnLandingSubmit").click()
    page.locator("#btnTabBkalendar").click()
    page.locator("#tabCalExam").click()
    preview = page.locator("#calPreviewList")
    expect(preview).to_contain_text("[GK]")
    expect(preview).to_contain_text("08:15")
    expect(preview).to_contain_text("H6-301")
    expect(preview).not_to_contain_text("[CK]")
    expect(page.locator("#inpExamTerm")).to_have_value("HK261")
    # The final is tomorrow in Vietnam even though the preview only lists midterms.
    expect(page.locator(".campus-wish")).to_be_visible()
    assert reads == [
        ("GET", URL_EXAM_SCHEDULE),
        ("GET", f"{URL_API_EXAMS}?masv=test-student&namhoc=2026&hocky=1"),
    ]
    assert not writes and not calendars
    for index, (kind, code) in enumerate([("midterm", "GK"), ("final", "CK")], start=1):
        if kind == "final":
            page.locator('[data-exam-kind="final"]').click()
            expect(preview).to_contain_text("H3-202")
            expect(preview).not_to_contain_text("[GK]")
        with page.expect_download() as download:
            page.locator("#btnDownloadCalIcs").click()
        ics = download.value.path().read_text(encoding="utf-8")
        assert ics.count("BEGIN:VEVENT") == 1 and "RRULE" not in ics
        assert f"SUMMARY:[{code}]" in ics
        page.locator("#btnPushGcalApi").click()
        expect(page.locator("#calGapiStatus")).to_contain_text(
            f'Đã tạo lịch "Lịch thi {code} HK261'
        )
        path, body = writes[index - 1]
        assert path.endswith(f"/calendars/exam-{index}/events")
        assert body["summary"].startswith(f"[{code}]")
        assert body["extendedProperties"]["private"]["bkplanKey"] == f"exam_schedule::HK261::{kind}"
        assert body["start"]["timeZone"] == "Asia/Ho_Chi_Minh"
        assert body["reminders"]["overrides"] == [{"method": "popup", "minutes": 60}]
    assert len(writes) == len(calendars) == 2
    assert writes[1][1]["end"]["dateTime"] == "2026-12-15T15:00:00+07:00"
    page.set_viewport_size({"width": 390, "height": 844})
    expect(page.locator("#calExamKinds")).to_be_visible()
    assert page.locator("#calPaneExam").evaluate("el => el.scrollWidth <= el.clientWidth + 1")
    page.locator("#inpExamTerm").fill("HK262")
    expect(page.locator("#btnDownloadCalIcs")).to_be_disabled()
    page.locator("#btnScanExam").click()
    expect(page.locator("#calExamStatus")).to_contain_text("Không có ca thi")
    expect(page.locator(".campus-wish")).to_be_hidden()
    expect(page.locator("#btnPushGcalApi")).to_be_disabled()
    expect(preview).not_to_contain_text("EE2001")
    assert reads[-1][1].endswith("namhoc=2026&hocky=2")
    page.close()


def test_playwright_bkalendar_stale_preview_recovery(
    local_app: tuple[Browser, AppState, str],
) -> None:
    """Stale BKalendar previews disable exports and recover through the planner."""
    browser, state, url = local_app
    state.load_workspace(test_account_isolation._workspace("alice"), save_cache=False)
    state.run_solve(
        InteractiveFilter(
            min_credits=0,
            max_credits=22,
            enforce_tctl_gate=False,
        )
    )
    preview_fail_next = True
    preview_calls: list[dict[str, Any]] = []
    gcal_writes: list[str] = []

    def preview_route(route: Route) -> None:
        nonlocal preview_fail_next
        preview_calls.append(route.request.post_data_json or {})
        if preview_fail_next:
            preview_fail_next = False
            route.fulfill(
                status=409,
                content_type="application/json",
                body=json.dumps({"error": "Lịch đã thay đổi. Hãy tải lại phương án mới nhất."}),
            )
        else:
            route.continue_()

    def capture_request(request: Any) -> None:
        if request.method == "POST" and "googleapis.com/calendar" in request.url:
            gcal_writes.append(request.url)

    page = browser.new_page(viewport={"width": 390, "height": 844})
    page.set_default_timeout(10000)
    page.on("request", capture_request)
    page.route("**/api/calendar/preview", preview_route)
    page.goto(url)
    page.wait_for_selector("#viewCalendar:not([hidden])")

    def open_bkalendar() -> None:
        if page.evaluate("window.innerWidth") <= 768:
            page.locator("#btnMobileMore").click()
            page.locator('#mobileMore [data-mobile-tab="bkalendar"]').click()
        else:
            page.locator("#btnTabBkalendar").click()

    open_bkalendar()
    page.wait_for_selector("#viewBkalendar:not([hidden])")
    expect(page.locator("#calPreviewError")).to_be_visible()
    expect(page.locator("#calPreviewError")).to_contain_text(
        "Lịch đã thay đổi. Hãy xem lại phương án trước khi xuất."
    )
    expect(page.locator("#btnDownloadCalIcs")).to_be_disabled()
    expect(page.locator("#btnPushGcalApi")).to_be_disabled()
    expect(page.locator("#btnCalPreviewRecover")).to_be_visible()
    assert not gcal_writes

    page.locator("#btnCalPreviewRecover").click()
    page.wait_for_selector("#viewCalendar:not([hidden])")
    open_bkalendar()
    page.wait_for_function(
        "() => document.querySelector('#calPreviewSummary')?.textContent.includes('buổi')"
    )
    expect(page.locator("#calPreviewError")).to_be_hidden()
    expect(page.locator("#btnDownloadCalIcs")).to_be_enabled()
    expect(page.locator("#btnPushGcalApi")).to_be_enabled()
    assert preview_calls and preview_calls[-1]["source"] == "plan"
    assert not gcal_writes

    page.set_viewport_size({"width": 1366, "height": 768})
    preview_fail_next = True
    page.locator("#btnModePlanner").click()
    open_bkalendar()
    expect(page.locator("#calPreviewError")).to_be_visible()
    expect(page.locator("#btnDownloadCalIcs")).to_be_disabled()
    expect(page.locator("#btnPushGcalApi")).to_be_disabled()
    expect(page.locator("#btnCalPreviewRecover")).to_be_visible()
    page.locator("#btnCalPreviewRecover").click()
    page.wait_for_selector("#viewCalendar:not([hidden])")
    assert not gcal_writes
    page.close()

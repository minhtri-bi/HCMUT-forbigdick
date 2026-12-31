"""Timetable weeks, registration reminders, and calendar exports."""

from __future__ import annotations

import json
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest
from hk262_scenarios import _sample_hk262_workspace

from hcmut_planner.app import errors as app_errors
from hcmut_planner.app import state as app_state
from hcmut_planner.app.schemas import ScanStartRequest
from hcmut_planner.app.server import create_server
from hcmut_planner.domain.calendar_math import (
    advance_term,
    date_of_index,
    parse_semester_number,
    parse_week_pipe_string,
    period_to_hm,
    resolve_current_term,
    resolve_start_monday_utc,
)
from hcmut_planner.domain.models import InteractiveFilter, TkbCalendarRow
from hcmut_planner.mybk.http_client import clear_shared_dkmh_cache
from hcmut_planner.mybk.parsers import parse_dkmh_schedule_window, parse_mybk_tkb_tables
from hcmut_planner.mybk.tkb_paste_parser import extract_tkb_rows_from_json, parse_bkalendar_paste
from hcmut_planner.planner.calendar_ics import (
    build_calendar_export_bundle,
    build_dkmh_window_event,
    format_ical_calendar,
    safe_ics_filename,
)
from hcmut_planner.planner.solver import solve_interactive


@pytest.fixture(autouse=True)
def _reset_shared_dkmh_cache():
    clear_shared_dkmh_cache()
    yield
    clear_shared_dkmh_cache()


def test_timetable_slots_expose_parsed_start_week():
    ws_base = _sample_hk262_workspace()
    # Attach real MyBK week masks to CO2017 (LT week 1, Lab week 11)
    updated_secs = []
    for sec in ws_base.sections:
        if sec.code == "CO2017" and sec.group == "A01_A01":
            sl0, sl1 = sec.slots[0], sec.slots[1]
            updated_secs.append(
                sec.model_copy(
                    update={
                        "slots": (
                            sl0.model_copy(
                                update={"weeks_raw": "----------1-3-5-7-------------", "weeks": ()}
                            ),
                            sl1.model_copy(
                                update={"weeks_raw": "123--6789-12345678------------", "weeks": ()}
                            ),
                        )
                    }
                )
            )
        else:
            updated_secs.append(sec)
    ws = ws_base.model_copy(update={"sections": tuple(updated_secs)})
    res = solve_interactive(
        ws,
        InteractiveFilter(min_credits=14, max_credits=18, allowed_prefixes=("A",), max_workload=3),
    )
    all_items = [
        it
        for day_list in res["clusters"][0]["day_schedule"].values()
        for it in day_list
        if it["code"] == "CO2017"
    ]
    start_weeks = sorted(it["start_week"] for it in all_items)
    assert start_weeks == [1, 11]
    lab_item = next(it for it in all_items if it["start_week"] == 11)
    assert lab_item["week_list"] == [11, 13, 15, 17]


def test_dkmh_schedule_window_parsing_and_quick_seat_api(tmp_path):
    # 1. Standard MyBK getLichDangKy.action HTML with dd/mm/yyyy HH:MM
    lich_html = """
    <table>
      <tr><td>Đợt 2 HK262</td><td>12/12/2026 08:00:00</td><td>15/12/2026 17:00</td></tr>
    </table>
    """
    assert parse_dkmh_schedule_window(lich_html) == ("12/12/2026 08:00", "15/12/2026 17:00")

    # 2. Swapped HH:MM dd/mm/yyyy and date-only fallback
    assert parse_dkmh_schedule_window("Từ 08:30 12/12/2026 đến 17:00 15/12/2026") == (
        "12/12/2026 08:30",
        "15/12/2026 17:00",
    )
    assert parse_dkmh_schedule_window("12/12/2026 - 15/12/2026") == ("12/12/2026", "15/12/2026")

    # 3. ScanStartRequest normalizes & deduplicates only_codes cleanly
    req_q = ScanStartRequest(
        mode="credentials",
        username="sv.test",
        password="pw",
        only_codes=[" co2017 ", "sp1035", "CO2017"],
    )
    assert req_q.only_codes == ["CO2017", "SP1035"]

    # 4. /api/state exposes dot_start, dot_end, dot_is_open, dot_status_note
    ws = _sample_hk262_workspace().model_copy(
        update={
            "dot_start": "12/12/2026 08:00",
            "dot_end": "15/12/2026 17:00",
            "dot_is_open": False,
            "dot_status_note": "Chưa đến thời gian đăng ký",
        }
    )
    ws_path = tmp_path / "ws.json"
    ws_path.write_text(ws.model_dump_json(), encoding="utf-8")
    server, _st = create_server(
        host="127.0.0.1", port=0, root_dir=tmp_path, preload_workspace=ws_path
    )
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:
        with urlopen(f"http://127.0.0.1:{server.server_address[1]}/api/state") as resp:
            st_data = json.loads(resp.read().decode("utf-8"))
        meta = st_data["workspace_meta"]
        assert meta["dot_start"] == "12/12/2026 08:00"
        assert meta["dot_end"] == "15/12/2026 17:00"
        assert meta["dot_is_open"] is False
        assert meta["dot_status_note"] == "Chưa đến thời gian đăng ký"
    finally:
        server.shutdown()
        th.join()
        server.server_close()


def test_semester_parser_rejects_internal_ids_and_rooms_and_accepts_long_labels() -> None:
    assert parse_semester_number("HK_713", default=0) == 0
    assert parse_semester_number("Phòng 203", default=0) == 0
    assert parse_semester_number("20262") == 262
    assert parse_semester_number("Học kỳ 3 Năm học 2025-2026") == 253


def test_term_rollover_sequence_and_injected_current_date() -> None:
    assert advance_term("HK253") == "HK261"
    assert advance_term("HK261") == "HK262"
    assert advance_term("HK262") == "HK263"
    assert advance_term("HK263") == "HK271"
    assert advance_term("HK261", -1) == "HK253"
    assert (
        resolve_current_term(datetime(2026, 12, 31, 12, tzinfo=timezone(timedelta(hours=7))))
        == "HK261"
    )


def test_bkalendar_iso_week_resolver_paste_parser_and_dkmh_window_ics():
    # 1. period_to_hm & parse_semester_number
    assert period_to_hm(2, 4) == ((7, 0), (9, 50))
    assert period_to_hm(10, 12) == ((15, 0), (17, 50))
    assert parse_semester_number("HK262") == 262
    assert parse_semester_number("20262") == 262
    assert parse_semester_number("262") == 262
    assert parse_semester_number("Học kỳ 2 Năm học 2025 - 2026") == 252

    # 2. HK1 year rollover (49 -> 03, semester 201)
    row_hk1 = TkbCalendarRow(
        semester="20201",
        code="MT1003",
        name="Giải tích 1",
        credits=4,
        group="L25",
        weekday=3,
        start_hm=(7, 0),
        end_hm=(9, 50),
        room="H1-304",
        campus="BK-DAn",
        weeks=parse_week_pipe_string("--|--|--|42|43|44|--|--|--|--|49|50|--|52|53|01|02|03|"),
    )
    mon_hk1 = resolve_start_monday_utc(201, [row_hk1])
    assert mon_hk1.strftime("%Y-%m-%d") == "2020-09-21"
    # Index 15 is ISO week 1 of 2021 (Tue 2021-01-05 07:00 GMT+7 = 00:00 UTC)
    dt_w1 = date_of_index(15, (7, 0), mon_hk1, 3)
    assert dt_w1.strftime("%Y-%m-%dT%H:%M:%SZ") == "2021-01-05T00:00:00Z"

    # 3. HK2 late (--|09|...|16|--|18|19|) -> holiday week 17 EXDATE; early HK2 (weekOfIndex0 >= 26)
    row_hk2_late = TkbCalendarRow(
        semester="20232",
        code="CH1003",
        name="Hóa đại cương",
        credits=3,
        group="L14",
        weekday=6,
        start_hm=(15, 0),
        end_hm=(17, 50),
        room="H2-301",
        campus="BK-CS2",
        weeks=parse_week_pipe_string("--|09|10|11|12|13|14|15|16|--|18|19|"),
    )
    mon_hk2_late = resolve_start_monday_utc(232, [row_hk2_late])
    assert mon_hk2_late.strftime("%Y-%m-%d") == "2024-02-19"
    bundle_late = build_calendar_export_bundle(
        rows=[row_hk2_late],
        semester=232,
        include_dkmh_window=False,
    )
    assert bundle_late["excluded_holiday_weeks"] == 1
    ev_late = bundle_late["events"][0]
    assert any(
        r.startswith("RRULE:FREQ=WEEKLY;UNTIL=20240510T080000Z") for r in ev_late["recurrence"]
    )
    assert "EXDATE;TZID=Asia/Ho_Chi_Minh:20240426T150000" in ev_late["recurrence"]

    row_hk2_early = TkbCalendarRow(
        semester="20232",
        code="CO2003",
        name="CTDL & GT",
        weekday=2,
        start_hm=(7, 0),
        end_hm=(9, 50),
        weeks=(51, 52),
    )
    assert resolve_start_monday_utc(232, [row_hk2_early]).strftime("%Y-%m-%d") == "2023-12-18"

    # HK3 & synthetic 1..15 fallback
    row_hk3 = TkbCalendarRow(
        semester="20253",
        code="MT1005",
        name="Giải tích 2",
        weekday=4,
        start_hm=(7, 0),
        end_hm=(9, 50),
        weeks=(25, 26, 27),
    )
    assert resolve_start_monday_utc(253, [row_hk3]).strftime("%Y-%m-%d") == "2026-06-15"

    row_synth_hk1 = TkbCalendarRow(
        semester="HK261",
        code="CO2017",
        name="Hệ điều hành",
        weekday=2,
        start_hm=(7, 0),
        end_hm=(9, 50),
        weeks=tuple(range(1, 16)),
    )
    assert resolve_start_monday_utc(261, [row_synth_hk1]).strftime("%Y-%m-%d") == "2026-08-31"

    # Single-week event produces NO RRULE and NO EXDATE
    row_single = TkbCalendarRow(
        semester="20232",
        code="CO2017",
        name="Thực hành 1 buổi",
        weekday=3,
        start_hm=(13, 0),
        end_hm=(15, 50),
        weeks=(None, None, 10, None),
    )
    bundle_single = build_calendar_export_bundle(
        rows=[row_single], semester=232, include_dkmh_window=False
    )
    assert bundle_single["events"][0]["recurrence"] == []
    assert bundle_single["excluded_holiday_weeks"] == 0

    # 4. parse_bkalendar_paste (Student 2024+ 12-col with CN -> 8, '--' skip row, holiday EXDATE)
    paste_2024 = (
        "20232 - Học kỳ 2 Năm học 2023 - 2024(Hiện hành)\n"
        "HỌC KỲ\tMÃ MH\tTÊN MÔN HỌC\tTÍN CHỈ\tTC HỌC PHÍ\tNHÓM - TỔ\tTHỨ\tTIẾT\tGIỜ HỌC\tPHÒNG\tCƠ SỞ\tTUẦN HỌC\n"
        "20232\tSA0001\tSinh hoạt Sinh viên\t0\t0\tL45\t--\t--\t--\tCS-DiAn\tBK-DAn\t02|03|--|05|\n"
        "20232\tCH1003\tHóa đại cương\t3\t3\tL14\t6\t10 - 12\t15:00 - 17:50\tH2-301\tBK-CS2\t--|09|10|11|--|13|\n"
        "20232\tPE1033\tBóng đá\t0\t0\tL10\tCN\t2 - 4\t7:00 - 9:50\tSAN1\tBK-DAn\t--|09|10|\n"
        "Trình bày từ dòng 1 đến 3 / 3 dòng"
    )
    sem_p, rows_p = parse_bkalendar_paste(paste_2024)
    assert sem_p == 232
    assert len(rows_p) == 2
    assert rows_p[0].code == "CH1003" and rows_p[0].weekday == 6
    assert rows_p[0].weeks == (None, 9, 10, 11, None, 13)
    assert rows_p[1].code == "PE1033" and rows_p[1].weekday == 8

    # parse_mybk_tkb_tables populates tkb_rows + extract_tkb_rows_from_json supplements JSON rows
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
            "02|03|04|--|06|",
        ],
    ]
    parsed_dom = parse_mybk_tkb_tables("20252 - Học kỳ 2 Năm học 2025 - 2026(Hiện hành)", [dom_tbl])
    assert len(parsed_dom["tkb_rows"]) == 1
    assert parsed_dom["tkb_rows"][0].code == "CO2017"
    assert parsed_dom["tkb_rows"][0].weeks == (2, 3, 4, None, 6)

    json_rows = extract_tkb_rows_from_json(
        [
            {
                "hocKy": "20252",
                "maMonHoc": "CO3029",
                "tenMonHoc": "Khai phá dữ liệu",
                "soTinChi": 3,
                "nhomTo": "A01",
                "thu": "4",
                "tiet": "7-9",
                "phong": "H6-302",
                "coSo": "CS2",
                "tuanHoc": "02|03|--|05|",
            }
        ],
        "20252",
    )
    assert len(json_rows) == 1
    assert json_rows[0].code == "CO3029" and json_rows[0].start_hm == (12, 0)

    # 5. build_dkmh_window_event -> 3 VALARM triggers, Google Calendar URL, RFC 5545 \r\n .ics
    dkmh_ev = build_dkmh_window_event(
        "HK262_D2",
        "08/12/2026 10:00",
        "10/12/2026 15:00",
        plan={"steps": [{"code": "CO3029", "group": "A01", "action_label": "Đăng ký mới"}]},
        term="HK262",
    )
    assert dkmh_ev is not None
    assert dkmh_ev["summary"] == "Mở ĐKMH HK262_D2 — BK Plan"
    assert dkmh_ev["alarm_minutes"] == [1440, 60, 15]
    assert dkmh_ev["google_url"].startswith(
        "https://calendar.google.com/calendar/render?action=TEMPLATE"
    )
    assert "20261208T030000Z%2F20261208T040000Z" in dkmh_ev["google_url"]
    assert dkmh_ev["end_label"] == "10/12/2026 15:00"
    assert "10/12/2026 15:00" in dkmh_ev["description"]
    assert "CO3029" in dkmh_ev["description"]
    ics_bytes = format_ical_calendar([dkmh_ev], calendar_name="Nhắc ĐKMH HK262")
    ics_text = ics_bytes.decode("utf-8")
    assert "\r\n" in ics_text
    assert "BEGIN:VTIMEZONE\r\nTZID:Asia/Ho_Chi_Minh" in ics_text
    assert "DTSTART;TZID=Asia/Ho_Chi_Minh:20261208T100000" in ics_text
    assert "DTEND;TZID=Asia/Ho_Chi_Minh:20261208T110000" in ics_text
    assert "TRIGGER:-P1D" in ics_text
    assert "TRIGGER:-PT1H" in ics_text
    assert "TRIGGER:-PT15M" in ics_text
    assert safe_ics_filename("Nhắc ĐKMH HK262") == "BKPlan_Nhac_DKMH_HK262.ics"
    assert safe_ics_filename("đợt đăng ký") == "BKPlan_dot_dang_ky.ics"

    # Same-day short window (<= 6h) preserves exact end clock time
    dkmh_short = build_dkmh_window_event(
        "HK262_D2",
        "08/12/2026 10:00",
        "08/12/2026 12:00",
        term="HK262",
    )
    assert dkmh_short is not None
    assert dkmh_short["end_iso"] == "2026-12-08T12:00:00+07:00"
    ics_short = format_ical_calendar([dkmh_short], calendar_name="Nhắc ĐKMH").decode("utf-8")
    assert "DTEND;TZID=Asia/Ho_Chi_Minh:20261208T120000" in ics_short


def test_webapp_calendar_preview_export_ics_and_state_contract(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("HCMUT_GOOGLE_CLIENT_ID", "test-client-123.apps.googleusercontent.com")
    tkb_row = TkbCalendarRow(
        semester="20252",
        code="CO2017",
        name="Hệ điều hành",
        credits=3,
        group="L01",
        weekday=2,
        start_hm=(7, 0),
        end_hm=(9, 50),
        periods="2-4",
        room="H6-201",
        campus="BK-CS2",
        weeks=(None, 9, 10, 11, None, 13),
    )
    ws = _sample_hk262_workspace().model_copy(
        update={
            "active_term": "20252",
            "dot_dk_name": "HK262_D2",
            "dot_start": "08/12/2026 10:00",
            "dot_end": "10/12/2026 15:00",
            "current_tkb_rows": (tkb_row,),
        }
    )
    ws_file = tmp_path / "ws_cal.json"
    ws_file.write_text(ws.model_dump_json(), encoding="utf-8")

    srv, _st = create_server(host="127.0.0.1", port=0, root_dir=tmp_path, preload_workspace=ws_file)
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        with urlopen(f"{base}/") as r:
            m_csrf = re.search(r'name="csrf-token" content="([^"]+)"', r.read().decode("utf-8"))
        assert m_csrf is not None
        csrf = m_csrf.group(1)

        # 1. GET /api/state exposes calendar & Google Client ID fields
        with urlopen(f"{base}/api/state") as r_st:
            st_data = json.loads(r_st.read().decode("utf-8"))
        assert st_data["has_current_tkb"] is True
        selection_id = st_data["result"]["clusters"][0]["selection_id"]
        assert st_data["current_tkb_count"] == 1
        assert st_data["active_term"] == "20252"
        assert st_data["google_client_id"] == "test-client-123.apps.googleusercontent.com"
        assert st_data["dkmh_google_url"].startswith(
            "https://calendar.google.com/calendar/render?action=TEMPLATE"
        )

        # When HCMUT_GOOGLE_CLIENT_ID is unset, /api/state falls back to DEFAULT_GOOGLE_OAUTH_CLIENT_ID
        monkeypatch.delenv("HCMUT_GOOGLE_CLIENT_ID", raising=False)
        with urlopen(f"{base}/api/state") as r_st_def:
            st_default = json.loads(r_st_def.read().decode("utf-8"))
        assert st_default["google_client_id"] == app_errors.DEFAULT_GOOGLE_OAUTH_CLIENT_ID

        # 2. CSRF (403) and extra="forbid" (400) enforced on calendar endpoints
        with pytest.raises(HTTPError) as exc_csrf:
            urlopen(Request(f"{base}/api/calendar/preview", data=b"{}", method="POST"))
        assert exc_csrf.value.code == 403

        with pytest.raises(HTTPError) as exc_extra:
            urlopen(
                Request(
                    f"{base}/api/calendar/preview",
                    data=b'{"source":"current_tkb","bogus_field":1}',
                    headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
                    method="POST",
                )
            )
        assert exc_extra.value.code == 400

        # 3. Preview all 4 sources: current_tkb, plan, paste, dkmh_window
        paste_sample = (
            "20232 - Học kỳ 2 Năm học 2023 - 2024\n"
            "HỌC KỲ\tMÃ MH\tTÊN MÔN HỌC\tTÍN CHỈ\tTC HỌC PHÍ\tNHÓM - TỔ\tTHỨ\tTIẾT\tGIỜ HỌC\tPHÒNG\tCƠ SỞ\tTUẦN HỌC\n"
            "20232\tCH1003\tHóa đại cương\t3\t3\tL14\t6\t10 - 12\t15:00 - 17:50\tH2-301\tBK-CS2\t--|09|10|--|12|\n"
        )
        for payload in (
            {"source": "current_tkb", "include_dkmh_window": True, "color_mode": "rainbow"},
            {"source": "plan", "rank": 1, "include_dkmh_window": False, "color_mode": "mono"},
            {"source": "paste", "raw_paste": paste_sample, "include_dkmh_window": False},
            {
                "source": "dkmh_window",
                "custom_dkmh_start": "08/12/2026 10:00",
                "custom_dkmh_end": "10/12/2026 15:00",
            },
        ):
            if payload["source"] in ("plan", "dkmh_window"):
                payload["selection_id"] = selection_id
            with urlopen(
                Request(
                    f"{base}/api/calendar/preview",
                    data=json.dumps(payload).encode("utf-8"),
                    headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
                    method="POST",
                )
            ) as resp:
                prev = json.loads(resp.read().decode("utf-8"))
            assert prev["ok"] is True
            assert prev["event_count"] == len(prev["events"]) >= 1
            assert prev["start_monday"]
            ev0 = prev["events"][0]
            assert set(ev0.keys()) == {
                "summary",
                "location",
                "description",
                "start_iso",
                "end_iso",
                "recurrence",
                "colorId",
                "is_dkmh_reminder",
                "is_custom_block",
                "custom_block_id",
                "custom_kind",
                "google_url",
                "gapi_event",
                "code",
                "name",
                "group",
                "room",
                "campus",
                "weekday",
                "start_period",
                "end_period",
                "periods",
                "weeks_count",
            }
            if not ev0["is_dkmh_reminder"]:
                assert ev0["weekday"] in range(2, 9)
                assert isinstance(ev0["start_period"], int)
                assert isinstance(ev0["end_period"], int)
                assert 1 <= ev0["start_period"] <= ev0["end_period"] <= 16
                assert ev0["code"]
                assert ev0["weeks_count"] >= 1

        # 4. POST /api/export/calendar.ics returns RFC 5545 text/calendar with VTIMEZONE, RRULE, EXDATE, VALARM
        with urlopen(
            Request(
                f"{base}/api/export/calendar.ics",
                data=json.dumps(
                    {
                        "source": "current_tkb",
                        "include_dkmh_window": True,
                        "reminder_minutes": 15,
                        "calendar_name": "TKB HK252",
                    }
                ).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
                method="POST",
            )
        ) as resp_ics:
            ctype = resp_ics.headers.get("Content-Type", "")
            disp = resp_ics.headers.get("Content-Disposition", "")
            ics_raw = resp_ics.read().decode("utf-8")
        assert ctype.startswith("text/calendar")
        assert 'filename="BKPlan_' in disp and disp.endswith('.ics"')
        assert "\r\n" in ics_raw
        assert "BEGIN:VTIMEZONE" in ics_raw
        assert "RRULE:FREQ=WEEKLY;UNTIL=" in ics_raw
        assert "EXDATE;TZID=Asia/Ho_Chi_Minh:" in ics_raw
        assert "BEGIN:VALARM" in ics_raw
        assert "TRIGGER:-P1D" in ics_raw
        assert "TRIGGER:-PT1H" in ics_raw
        assert "TRIGGER:-PT15M" in ics_raw

        # 5. source="plan" defaults to plan_scope="current_week" (1-week preview, 0 RRULE),
        #    while plan_scope="full_semester" restores RRULE and current_tkb stays full semester.
        with urlopen(
            Request(
                f"{base}/api/calendar/preview",
                data=json.dumps(
                    {
                        "source": "plan",
                        "rank": 1,
                        "selection_id": selection_id,
                        "include_dkmh_window": False,
                    }
                ).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
                method="POST",
            )
        ) as resp_plan_wk:
            prev_plan_wk = json.loads(resp_plan_wk.read().decode("utf-8"))
        assert prev_plan_wk["single_week_current"] is True
        assert prev_plan_wk["week_range_label"]
        assert prev_plan_wk["excluded_holiday_weeks"] == 0
        wk_start = time.strptime(prev_plan_wk["start_monday"], "%Y-%m-%d")
        assert wk_start.tm_wday == 0  # Monday
        for ev in prev_plan_wk["events"]:
            assert ev["recurrence"] == []
            assert ev["weeks_count"] == 1
            assert "Xem thử 1 tuần" in ev["description"]
            ev_date = ev["start_iso"][:10]
            assert prev_plan_wk["start_monday"] <= ev_date

        with urlopen(
            Request(
                f"{base}/api/export/calendar.ics",
                data=json.dumps(
                    {
                        "source": "plan",
                        "rank": 1,
                        "selection_id": selection_id,
                        "include_dkmh_window": False,
                    }
                ).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
                method="POST",
            )
        ) as resp_plan_ics:
            plan_wk_ics = resp_plan_ics.read().decode("utf-8")
        assert "RRULE:" not in plan_wk_ics

        with urlopen(
            Request(
                f"{base}/api/calendar/preview",
                data=json.dumps(
                    {
                        "source": "plan",
                        "rank": 1,
                        "selection_id": selection_id,
                        "include_dkmh_window": False,
                        "plan_scope": "full_semester",
                    }
                ).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
                method="POST",
            )
        ) as resp_plan_full:
            prev_plan_full = json.loads(resp_plan_full.read().decode("utf-8"))
        assert prev_plan_full["single_week_current"] is False
        assert prev_plan_full["week_range_label"] == ""
        assert any(
            any(r.startswith("RRULE:") for r in ev["recurrence"]) for ev in prev_plan_full["events"]
        )

        with urlopen(
            Request(
                f"{base}/api/calendar/preview",
                data=json.dumps(
                    {
                        "source": "current_tkb",
                        "include_dkmh_window": False,
                        "plan_scope": "current_week",
                    }
                ).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
                method="POST",
            )
        ) as resp_tkb_prev:
            prev_tkb = json.loads(resp_tkb_prev.read().decode("utf-8"))
        assert prev_tkb["single_week_current"] is False
        assert prev_tkb["week_range_label"] == ""
    finally:
        srv.shutdown()
        th.join()
        srv.server_close()


def test_dkmh_reminder_sync_selected_rank_preview_and_ics(tmp_path: Path):
    """DKMH reminder preview and .ics export sync with the selected plan rank (rank #2 vs #1)."""
    ws = _sample_hk262_workspace().model_copy(
        update={
            "dot_dk_name": "HK262_D2",
            "dot_start": "12/12/2026 08:00",
            "dot_end": "15/12/2026 17:00",
        }
    )
    server, state = create_server(host="127.0.0.1", port=0, root_dir=tmp_path)
    state.load_workspace(ws, save_cache=False)
    plan_1 = {
        "rank": 1,
        "total_credits": 12,
        "day_schedule": {
            "2": [
                {
                    "code": "CO2017",
                    "name": "Hệ điều hành",
                    "credits": 3,
                    "group": "A01",
                    "day": 2,
                    "start": 2,
                    "end": 4,
                    "room": "H6-201",
                    "campus": "CS2",
                    "weeks": "1|2|3",
                }
            ]
        },
        "steps": [{"action": "ĐĂNG KÝ MỚI", "code": "CO2017", "group": "A01", "note": "Ưu tiên 1"}],
    }
    plan_2 = {
        "rank": 2,
        "total_credits": 15,
        "day_schedule": {
            "4": [
                {
                    "code": "CO3029",
                    "name": "Khai phá dữ liệu",
                    "credits": 3,
                    "group": "A02",
                    "day": 4,
                    "start": 7,
                    "end": 9,
                    "room": "H6-302",
                    "campus": "CS2",
                    "weeks": "1|2|3",
                }
            ]
        },
        "steps": [
            {
                "action": "ĐĂNG KÝ MỚI",
                "code": "CO3029",
                "group": "A02",
                "note": "Phương án dự phòng",
            }
        ],
    }
    with state.lock:
        state.last_result = {"clusters": [plan_1, plan_2]}

    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:

        def _post(path: str, payload: dict[str, object]) -> bytes:
            assert state.last_result is not None
            payload["selection_id"] = next(
                p["selection_id"]
                for p in state.last_result["clusters"]
                if p["rank"] == payload["rank"]
            )
            req = Request(
                f"http://127.0.0.1:{port}{path}",
                data=json.dumps(payload).encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    "X-CSRF-Token": state.csrf_token,
                },
                method="POST",
            )
            with urlopen(req, timeout=5) as resp:
                return resp.read()

        # 1. source="dkmh_window" with rank=2 vs rank=1
        prev_r2 = json.loads(
            _post("/api/calendar/preview", {"source": "dkmh_window", "rank": 2}).decode("utf-8")
        )
        assert prev_r2["ok"] is True
        assert prev_r2["selected_rank"] == 2
        desc_r2 = prev_r2["dkmh_reminder"]["gapi_event"]["description"]
        assert "Phương án đang chọn: Phương án #2 (15 TC)" in desc_r2
        assert "1. ĐĂNG KÝ MỚI: CO3029 (A02)" in desc_r2
        assert "CO2017 (A01)" not in desc_r2
        ev_r2 = next(ev for ev in prev_r2["events"] if ev["is_dkmh_reminder"])
        assert "Phương án đang chọn: Phương án #2 (15 TC)" in ev_r2["description"]

        prev_r1 = json.loads(
            _post("/api/calendar/preview", {"source": "dkmh_window", "rank": 1}).decode("utf-8")
        )
        assert prev_r1["selected_rank"] == 1
        desc_r1 = prev_r1["dkmh_reminder"]["gapi_event"]["description"]
        assert "Phương án đang chọn: Phương án #1 (12 TC)" in desc_r1
        assert "1. ĐĂNG KÝ MỚI: CO2017 (A01)" in desc_r1
        assert "CO3029 (A02)" not in desc_r1

        # 2. source="plan" with rank=2 and include_dkmh_window=True
        prev_plan_r2 = json.loads(
            _post(
                "/api/calendar/preview",
                {"source": "plan", "rank": 2, "include_dkmh_window": True},
            ).decode("utf-8")
        )
        assert prev_plan_r2["selected_rank"] == 2
        desc_plan_r2 = prev_plan_r2["dkmh_reminder"]["gapi_event"]["description"]
        assert "Phương án đang chọn: Phương án #2 (15 TC)" in desc_plan_r2
        assert "1. ĐĂNG KÝ MỚI: CO3029 (A02)" in desc_plan_r2

        # 3. .ics export for both source="dkmh_window" and source="plan" with rank=2
        ics_dkmh = _post("/api/export/calendar.ics", {"source": "dkmh_window", "rank": 2}).decode(
            "utf-8"
        )
        unfolded_dkmh = ics_dkmh.replace("\r\n ", "")
        assert "Phương án #2 (15 TC)" in unfolded_dkmh
        assert "1. ĐĂNG KÝ MỚI: CO3029 (A02)" in unfolded_dkmh
        assert "CO2017 (A01)" not in unfolded_dkmh

        ics_plan = _post(
            "/api/export/calendar.ics",
            {"source": "plan", "rank": 2, "include_dkmh_window": True},
        ).decode("utf-8")
        unfolded_plan = ics_plan.replace("\r\n ", "")
        assert "Phương án #2 (15 TC)" in unfolded_plan
        assert "1. ĐĂNG KÝ MỚI: CO3029 (A02)" in unfolded_plan
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_custom_blocks_in_calendar_preview_and_ics_export(tmp_path: Path):
    server, st = create_server(host="127.0.0.1", port=0, root_dir=tmp_path)
    st.load_workspace(app_state._load_demo_workspace(), save_cache=False)
    base = f"http://127.0.0.1:{server.server_address[1]}"
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:
        # Run solve first so rank=1 plan exists
        solve_req = Request(
            f"{base}/api/solve",
            data=json.dumps(
                {
                    "allowed_prefixes": [],
                    "min_credits": 6,
                    "max_credits": 22,
                    "max_workload": 5,
                    "enforce_tctl_gate": False,
                    "exclude_unmet_kn_specialty": False,
                }
            ).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-CSRF-Token": st.csrf_token},
            method="POST",
        )
        with urlopen(solve_req) as resp:
            assert resp.status == 200
            solved_demo = json.loads(resp.read().decode("utf-8"))
        assert solved_demo["result"]["clusters"]

        cal_payload = {
            "source": "plan",
            "rank": 1,
            "selection_id": solved_demo["result"]["clusters"][0]["selection_id"],
            "plan_scope": "full_semester",
            "include_dkmh_window": False,
            "reminder_minutes": 15,
            "custom_blocks": [
                {
                    "id": "cb_clb_1",
                    "title": "Sinh hoạt CLB AI",
                    "code": "clb",
                    "day": 6,
                    "start_period": 4,
                    "end_period": 5,
                    "room": "H6-201",
                    "note": "Mang laptop",
                    "color": "violet",
                    "kind": "custom",
                },
                {
                    "id": "cb_busy_2",
                    "title": "Đi làm thêm",
                    "day": 3,
                    "start_period": 7,
                    "end_period": 8,
                    "color": "slate",
                    "kind": "busy",
                },
            ],
        }

        # 1. Invalid custom block period range -> HTTP 400
        bad_cal = Request(
            f"{base}/api/calendar/preview",
            data=json.dumps(
                {
                    "source": "plan",
                    "rank": 1,
                    "custom_blocks": [
                        {"title": "Bad", "day": 2, "start_period": 6, "end_period": 4}
                    ],
                }
            ).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-CSRF-Token": st.csrf_token},
            method="POST",
        )
        with pytest.raises(HTTPError) as exc_bad:
            urlopen(bad_cal)
        assert exc_bad.value.code == 400

        # 2. POST /api/calendar/preview includes both custom blocks with accurate times & gapi_event
        prev_req = Request(
            f"{base}/api/calendar/preview",
            data=json.dumps(cal_payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-CSRF-Token": st.csrf_token},
            method="POST",
        )
        with urlopen(prev_req) as resp:
            assert resp.status == 200
            preview = json.loads(resp.read().decode("utf-8"))

        custom_evs = [ev for ev in preview["events"] if ev.get("is_custom_block")]
        assert len(custom_evs) == 2
        ev_clb = next(ev for ev in custom_evs if ev["custom_block_id"] == "cb_clb_1")
        ev_busy = next(ev for ev in custom_evs if ev["custom_block_id"] == "cb_busy_2")

        assert ev_clb["summary"] == "[CLB] Sinh hoạt CLB AI"
        assert ev_clb["location"] == "H6-201"
        assert ev_clb["colorId"] == "3"
        assert ev_clb["custom_kind"] == "custom"
        assert ev_clb["weekday"] == 6
        assert ev_clb["start_period"] == 4 and ev_clb["end_period"] == 5
        assert "T09:00:00+07:00" in ev_clb["start_iso"]
        assert "T10:50:00+07:00" in ev_clb["end_iso"]
        assert ev_clb["gapi_event"]["summary"] == "[CLB] Sinh hoạt CLB AI"
        assert ev_clb["gapi_event"]["colorId"] == "3"
        assert any(r.startswith("RRULE:FREQ=WEEKLY;") for r in ev_clb["recurrence"])

        assert ev_busy["summary"] == "Đi làm thêm"
        assert ev_busy["colorId"] == "8"
        assert ev_busy["custom_kind"] == "busy"
        assert "T12:00:00+07:00" in ev_busy["start_iso"]
        assert "T13:50:00+07:00" in ev_busy["end_iso"]

        # 3. POST /api/export/calendar.ics embeds valid VEVENT entries for custom blocks
        ics_req = Request(
            f"{base}/api/export/calendar.ics",
            data=json.dumps(cal_payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-CSRF-Token": st.csrf_token},
            method="POST",
        )
        with urlopen(ics_req) as resp:
            assert resp.status == 200
            assert "text/calendar" in resp.headers.get("Content-Type", "").lower()
            ics_text = resp.read().decode("utf-8")

        assert "BEGIN:VEVENT" in ics_text
        assert "SUMMARY:[CLB] Sinh hoạt CLB AI" in ics_text
        assert "LOCATION:H6-201" in ics_text
        assert "SUMMARY:Đi làm thêm" in ics_text
        assert "T090000" in ics_text and "T105000" in ics_text
    finally:
        server.shutdown()
        th.join()
        server.server_close()


def test_slice2_week_mask_semester_hk1_january_and_exam_parsing() -> None:
    """Cover 2-digit dash masks, semester regex bounds, HK1 Jan-only weeks, TKB label, and exam floats."""
    from hcmut_planner.domain.schedule import parse_week_mask
    from hcmut_planner.mybk.parsers import _exam_rows
    from hcmut_planner.mybk.tkb_paste_parser import parse_tkb_rows_from_tables

    assert parse_week_mask("--02--04--") == (2, 4)
    assert parse_week_mask("--03--05--") == (3, 5)
    assert parse_week_mask("----38----") == (38,)

    assert parse_semester_number("HK262_D2", default=0) == 262
    assert parse_semester_number("STT 102", default=0) == 0
    assert parse_semester_number("HK_710", default=0) == 0

    assert parse_week_pipe_string("45-03", semester=251) == (
        45,
        46,
        47,
        48,
        49,
        50,
        51,
        52,
        1,
        2,
        3,
    )
    assert parse_week_pipe_string("45-03", semester=261) == (
        45,
        46,
        47,
        48,
        49,
        50,
        51,
        52,
        53,
        1,
        2,
        3,
    )
    assert parse_week_pipe_string("--35-38-41--") == (35, None, None, 38, None, None, 41)

    # HK1 bundle with ISO weeks (35..50) + January-only row (2, 3, 4) keeps Jan row in Jan 2027.
    sep_row = TkbCalendarRow(
        code="CO2017",
        name="OS",
        weekday=2,
        start_hm=(7, 0),
        end_hm=(8, 50),
        weeks=tuple(range(35, 51)),
    )
    jan_row = TkbCalendarRow(
        code="CO2017",
        name="OS Lab",
        weekday=4,
        start_hm=(13, 0),
        end_hm=(15, 50),
        weeks=(2, 3, 4),
    )
    bundle = build_calendar_export_bundle(
        rows=(sep_row, jan_row),
        semester=261,
        include_dkmh_window=False,
    )
    jan_ev = next(ev for ev in bundle["events"] if "OS Lab" in ev["summary"])
    assert jan_ev["start_iso"].startswith("2027-01-")

    # parse_tkb_rows_from_tables accepts "(Hiện hành)" without a dash after the 5-digit term code.
    parsed_tkb = parse_tkb_rows_from_tables(
        "Học kỳ 20262 (Hiện hành)",
        [
            [
                ["Mã MH", "Tên MH", "Nhóm", "Thứ", "Tiết", "Phòng", "CS", "Tuần học"],
                ["CO2017", "HĐH", "L01", "2", "2-4", "H6-201", "CS2", "02|03|04"],
            ]
        ],
    )
    assert parsed_tkb and parsed_tkb[0].code == "CO2017"

    # _exam_rows supports namhoc="2025-2026" and whole-number float duration 90.0.
    exam_events, exam_warnings = _exam_rows(
        [
            {
                "maMonHoc": "CO2017",
                "tenMonHoc": "HĐH",
                "loaiThi": "CK",
                "hocKy": 2,
                "namHoc": "2025-2026",
                "ngayThi": "20/06/2026",
                "gioBD": "08:00",
                "tongSoPhut": 90.0,
                "maPhong": "H6-201",
                "maCoSo": "CS2",
            }
        ],
        "",
    )
    assert not exam_warnings and len(exam_events) == 1
    assert exam_events[0].term == "HK252"
    assert (exam_events[0].end_at - exam_events[0].start_at).seconds == 5400


def test_parse_semester_number_supports_compound_and_vi_dot_codes() -> None:
    from hcmut_planner.domain.calendar_math import parse_semester_number

    assert parse_semester_number("HK262_D2_BS") == 262
    assert parse_semester_number("HK262_Đ2") == 262
    assert parse_semester_number("HK262_HC") == 262
    assert parse_semester_number("HK_713", default=0) == 0


def test_dynamic_defaults_preserve_explicit_hk262_across_owners() -> None:
    from hcmut_planner.catalog.demo import build_demo_workspace_for_program
    from hcmut_planner.catalog.store import load_hcmut_catalog
    from hcmut_planner.domain.calendar_math import advance_term, resolve_current_term
    from hcmut_planner.domain.models import WorkspaceData
    from hcmut_planner.planner.eligibility import build_workspace_from_d2_capture
    from hcmut_planner.rules.registration_profile import infer_student_registration_profile
    from hcmut_planner.rules.standing import evaluate_standing

    expected_term = resolve_current_term()
    expected_prev = advance_term(expected_term, -1)

    assert WorkspaceData().term == expected_term
    assert WorkspaceData(term="HK262").term == "HK262"

    standing = evaluate_standing(earned_credits=30, active_credits=0)
    prof_default = infer_student_registration_profile(
        program=None,
        courses_by_code={},
        assessments={},
        standing=standing,
        curriculum_health={},
        earned_codes=set(),
        active_codes=set(),
        failed_codes=set(),
        improvable={},
        registered_d1={},
        section_groups=(),
    )
    prof_explicit = infer_student_registration_profile(
        program=None,
        courses_by_code={},
        assessments={},
        standing=standing,
        curriculum_health={},
        earned_codes=set(),
        active_codes=set(),
        failed_codes=set(),
        improvable={},
        registered_d1={},
        section_groups=(),
        term="HK262",
    )
    assert prof_default["progress_summary"]["planning_term"] == expected_term
    assert prof_explicit["progress_summary"]["planning_term"] == "HK262"

    ws_d2 = build_workspace_from_d2_capture(
        {},
        catalog_enrichment={},
        grades=[],
        active=[],
        registered_d1={},
        earned_credits=30,
    )
    assert ws_d2.term == expected_term
    assert ws_d2.active_term == expected_prev
    assert ws_d2.dot_dk_name == f"{expected_term}_D2"
    assert f"{expected_term}_D2" in " ".join(ws_d2.scan_audit.notes)

    catalog = load_hcmut_catalog()
    programs = catalog.get("programs", {})
    seen_faculties: set[str] = set()
    chosen: list[str] = []
    for pid, prog in sorted(programs.items()):
        fac = str(prog.get("faculty") or "")
        if fac and pid and fac not in seen_faculties:
            seen_faculties.add(fac)
            chosen.append(pid)
        if len(chosen) == 2:
            break
    assert len(chosen) == 2
    for pid in chosen:
        demo_ws = build_demo_workspace_for_program(pid, catalog=catalog)
        assert demo_ws.term == expected_term
        assert demo_ws.active_term == expected_prev
        assert expected_term in demo_ws.dot_dk_name


def test_now_vn_iso_and_parse_vn_datetime_ssot_offsets_and_aliases() -> None:
    from datetime import UTC, datetime, timedelta, timezone

    from hcmut_planner.app import radar_manager
    from hcmut_planner.domain.calendar_math import now_vn_iso, parse_vn_datetime
    from hcmut_planner.mybk import seat_radar
    from hcmut_planner.planner import upgrade_radar

    assert radar_manager._now_vn_iso is now_vn_iso
    assert seat_radar._now_vn_iso is now_vn_iso
    assert upgrade_radar._now_vn_iso is now_vn_iso

    naive = datetime(2026, 12, 8, 9, 30, 15)
    utc_dt = datetime(2026, 12, 8, 2, 30, 15, tzinfo=UTC)
    tokyo_dt = datetime(2026, 12, 8, 11, 30, 15, tzinfo=timezone(timedelta(hours=9)))
    assert now_vn_iso(naive) == "2026-12-08T09:30:15+07:00"
    assert now_vn_iso(utc_dt) == "2026-12-08T09:30:15+07:00"
    assert now_vn_iso(tokyo_dt) == "2026-12-08T09:30:15+07:00"

    p_off = parse_vn_datetime("2026-12-08T10:00:00+09:00")
    assert p_off is not None and p_off.hour == 8 and p_off.utcoffset() == timedelta(hours=7)
    p_z = parse_vn_datetime("2026-12-08T01:00:00Z")
    assert p_z is not None and p_z.hour == 8 and p_z.utcoffset() == timedelta(hours=7)
    p_naive = parse_vn_datetime("2026-12-08 10:15:00")
    assert p_naive is not None and (p_naive.hour, p_naive.minute) == (10, 15)
    p_date = parse_vn_datetime("2026-12-08", default_hour=8, default_minute=30)
    assert p_date is not None and (p_date.hour, p_date.minute) == (8, 30)
    p_vn = parse_vn_datetime("09:30 08/12/2026")
    assert p_vn is not None and (p_vn.day, p_vn.month, p_vn.hour, p_vn.minute) == (8, 12, 9, 30)
    p_fb = parse_vn_datetime("not-a-date", fallback="08/12/2026 09:45")
    assert p_fb is not None and (p_fb.day, p_fb.month, p_fb.hour, p_fb.minute) == (8, 12, 9, 45)
    assert parse_vn_datetime("bad", fallback="also-bad") is None

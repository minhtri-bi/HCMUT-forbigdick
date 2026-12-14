"""MyBK summer scans: read-only observations, not invented classes or pricing."""

from __future__ import annotations

import pytest

from hcmut_planner.domain.models import WorkspaceData, WorkspaceSection
from hcmut_planner.mybk import dkmh_scraper, http_client, scanner
from hcmut_planner.mybk.http_client import ScanProgress
from hcmut_planner.mybk.parsers import (
    _parse_dkmh_offering,
    parse_mybk_ctdt_api_json,
    parse_mybk_schedule_api_json,
)
from hcmut_planner.mybk.tkb_paste_parser import parse_bkalendar_paste, parse_tkb_rows_from_tables


def grid(*rows):
    return (
        "<table class='gridTable'><tr>"
        + "".join(
            f"<th>{h}</th>"
            for h in (
                "Nhóm",
                "Sĩ số",
                "TC học phí",
                "Loại hình lớp",
                "Học kỳ tính phí",
                "Chương trình học phí",
                "Ghi chú",
                "Thao tác",
            )
        )
        + "</tr>"
        + "".join(rows)
        + "</table>"
    )


def group(name, *days, note=""):
    cols = [name, "8/30", "4", "Thí nghiệm", "HK263", "CQ", note, "Thông tin riêng"]
    row = "<tr>" + "".join(f"<td>{x}</td>" for x in cols) + "</tr>"
    if days:
        row += (
            "<tr><td colspan='8'><table>"
            + "".join(
                f"<tr><td>{d}</td><td>2-4</td><td>H6-101</td><td>CS2</td><td>LT</td><td>1-3</td></tr>"
                for d in days
            )
            + "</table></td></tr>"
        )
    return row


@pytest.fixture
def isolated_caches(monkeypatch):
    for name in ("_SHARED_DKMH_CACHE", "_SHARED_MONHOC_ID_CACHE"):
        monkeypatch.setattr(dkmh_scraper, name, http_client._SingleFlightTTLCache())
    monkeypatch.setattr(scanner, "load_shared_courses", dict)


class Portal(http_client._ReadOnlyHttpClient):
    """Reject every request not on this fixture's read-only route list."""

    @property
    def is_custom_opener(self) -> bool:
        return True

    def __init__(self, term="HK263", round_no=1):
        self.timeout = 15.0
        self.term = term
        self.round_no = round_no
        self.kq = (
            "<div class='panel'><div class='panel-title'>ZZ1007 - Đã đăng ký nhu cầu</div></div>"
        )
        self.rows = {
            "EE1001": grid(group("N1--"), group("N12-")),
            "CE1001": grid(group("L01", "Thứ 4"), group("N2--")),
            "ME1001": grid(group("K02", "Thứ 3", "TBA")),
            "EE2001": grid(),
            "ZZ2001": "<table><tr><td>Interrupted</td></tr></table>",
        }
        self.form = f"<tr onclick='getDanhSachDotDK(this, 710)'><td>{term}</td></tr>"

    def get(self, url, **kwargs):
        assert url.endswith(("dangKyMonHocForm.action", "home.action"))
        return 200, url, self.form

    def post_dkmh(self, action, data, **kwargs):
        if action == "getDanhSachDotDK.action":
            html = f"""<table><tr onclick="getLichDangKyByDotDKId(this, 809, {800 + self.round_no}, false, '')"><td>{self.term}_D{self.round_no}</td></tr></table>"""
        elif action == "getKetQuaDangKy.action":
            html = self.kq
        elif action == "searchMonHocDangKy.action":
            html = (
                "<table>"
                + "".join(
                    f"<tr onclick='getThongTinNhomLopMonHoc(this, {i})'><td>{c}</td><td>Môn {c}</td><td>--</td></tr>"
                    for i, c in enumerate(self.rows, 1)
                    if c.startswith(data["msmh"])
                )
                + "</table>"
            )
        elif action == "getThongTinNhomLopMonHoc.action":
            html = list(self.rows.values())[int(data["monHocId"]) - 1]
        else:
            assert action in {
                "ketQuaDangKyView.action",
                "getLichDangKy.action",
                "getDanhSachMonHocDangKy.action",
            }
            html = "<div>OK</div>"
        return 200, action, html


def quick(portal, ws, codes):
    return scanner._quick_refresh_dkmh_via_http(
        quick_codes=tuple(codes),
        existing_workspace=ws,
        storage_state=None,
        client=portal,
        initial_form_html=portal.form,
    )


@pytest.mark.parametrize("mode", ["full", "quick"])
def test_mixed_offerings_and_groupless_registration(mode, isolated_caches, tmp_path):
    portal = Portal()
    if mode == "quick":
        ws = quick(portal, WorkspaceData(), portal.rows)
    else:
        ctdt = parse_mybk_ctdt_api_json(
            {}, {"billingProgram": "CQ"}, [{"maMonHoc": "MT1003", "soTinChi": 4}], []
        )
        tkb = {
            "active_term": "HK262",
            "active": ["MT1003"],
            "active_courses": {},
            "student_class": "",
            "detected_prefix": "",
            "tkb_rows": [],
        }
        ws = scanner._scan_mybk_via_http(
            mode="session",
            audit_mode="session",
            root_dir=tmp_path,
            extra_codes=tuple(portal.rows),
            prog=ScanProgress(),
            emit=lambda *_: None,
            cached_ctdt_tkb=(ctdt, tkb, ""),
            client=portal,
        )
        assert ws.billing_program == "CQ"
    assert ws.term == "HK263" and ws.dot_dk_name == "HK263_D1"
    assert ws.offering_states == {
        "EE1001": "demand",
        "CE1001": "scheduled",
        "ME1001": "tba",
        "EE2001": "empty",
        "ZZ2001": "failed",
        "ZZ1007": "demand",
    }
    assert ws.demand_groups == {"EE1001": ("N1--", "N12-"), "CE1001": ("N2--",), "ZZ1007": ()}
    assert ws.registered_d1 == {"ZZ1007": ""}
    assert "ZZ2001" in ws.scan_audit.failed_codes
    by_code = {s.code: s for s in ws.sections}
    assert set(by_code) == {"CE1001", "ME1001"}
    assert by_code["ME1001"].has_tba and by_code["ME1001"].slots[0].day == 3
    sec = by_code["CE1001"]
    assert (
        sec.group,
        sec.slots[0].day,
        sec.offering_type,
        sec.billable_credits,
        sec.billing_program,
        sec.billing_term,
    ) == ("L01", 4, "Thí nghiệm", 4, "CQ", "HK263")
    assert sec.action == "" and not ws.current_tkb_rows
    unknown = next(c for c in ws.courses if c.code == "ZZ1007")
    assert unknown.credits_estimated and unknown.billable_credits is None


def test_cache_does_not_share_registrations_or_export_demand_as_empty(isolated_caches):
    portal = Portal()
    observed = []

    def scan(ws):
        return scanner._quick_refresh_dkmh_via_http(
            quick_codes=("EE1001", "EE2001"),
            existing_workspace=ws,
            storage_state=None,
            client=portal,
            initial_form_html=portal.form,
            on_public_seats=lambda _, __, code, sections: observed.append((code, sections)),
        )

    first = scan(WorkspaceData())
    assert first.demand_groups["ZZ1007"] == ()
    assert observed == [("EE2001", ())]
    portal.kq = "<p>Chưa đăng ký môn học nào</p>"
    second = scan(WorkspaceData())
    assert second.demand_groups == {"EE1001": ("N1--", "N12-")}
    assert not second.registered_d1


@pytest.mark.parametrize(
    "old_term,old_dot,keep",
    [("HK263", "HK263_D1", True), ("HK263", "HK263_D2", False), ("HK262", "HK262_D3", False)],
)
def test_failed_quick_refresh_preserves_only_matching_round(
    old_term, old_dot, keep, isolated_caches
):
    previous = WorkspaceData(
        term=old_term,
        dot_dk_name=old_dot,
        sections=(WorkspaceSection(code="ZZ2001", group="A01", has_tba=True),),
        offering_states={"ZZ2001": "tba", "EE1001": "scheduled"},
        demand_groups={"ZZ2001": ("N21-",)},
        registered_d1={"EE1001": "L01"},
    )
    ws = quick(Portal(), previous, ("ZZ2001", "EE2001", "CE1001"))
    assert ws.offering_states["ZZ2001"] == ("tba" if keep else "failed")
    assert ws.scan_audit.failed_codes == ("ZZ2001",)
    assert any(s.code == "ZZ2001" for s in ws.sections) == keep
    assert ("ZZ2001" in ws.demand_groups) == keep
    assert previous.sections[0].group == "A01" and previous.registered_d1 == {"EE1001": "L01"}


def test_d3_regular_is_not_hk3(isolated_caches):
    portal = Portal("HK262", 3)
    ws = quick(portal, WorkspaceData(), ("CE1001",))
    assert ws.term == "HK262" and ws.sections[0].group == "L01"
    assert not ws.offering_states and not ws.demand_groups and not ws.registered_d1


@pytest.mark.parametrize("label", ["N1--", "N2--", "N12-", "N21-"])
def test_official_demand_codes_have_no_timetable(label):
    result = _parse_dkmh_offering("CE1001", grid(group(label)), summer=True)
    assert result.state == "demand" and result.demand_groups == (label,) and not result.sections


def test_tba_and_registration_round_are_not_demand():
    assert _parse_dkmh_offering("CE1001", grid(group("D1")), summer=True).state == "tba"
    assert (
        _parse_dkmh_offering("CE1001", grid(group("D1", "Thứ 2")), summer=True).state == "scheduled"
    )
    assert _parse_dkmh_offering("CE1001", grid(), summer=True, demand_round=True).state == "empty"
    assert _parse_dkmh_offering(
        "CE1001", grid(group("L01", note="Đăng ký nhu cầu")), summer=True
    ).demand_groups == ("L01",)
    with pytest.raises(ValueError):
        _parse_dkmh_offering("CE1001", "<p>Không thể kết nối</p>", summer=True, demand_round=True)


def test_tkb_fee_column_not_academic_credit_and_json_term_filter():
    header = "HỌC KỲ\tMÃ MH\tTÊN MÔN HỌC\tTÍN CHỈ\tTC HỌC PHÍ\tNHÓM\tTHỨ\tTIẾT\tGIỜ HỌC\tPHÒNG\tCƠ SỞ\tTUẦN HỌC"
    line = "20263\tME1001\tThực hành\t0\t2\tA01\t3\t2-4\t07:00 - 09:50\tH6-201\tCS2\t1|2|3"
    paste = parse_bkalendar_paste(header + "\n" + line)[1]
    table: list[list[str]] = [[*row.split("\t")] for row in (header, line)]
    dom = parse_tkb_rows_from_tables("", [table])
    item = {
        "subject": {"code": "ME1001", "numOfCredits": 0, "numOfTuitionCredits": 2},
        "classGroup": "A01",
        "dayOfWeek": 3,
        "startLesson": 2,
        "numOfLesson": 3,
        "weekSeriesDisplay": "1|2|3",
        "semesterYear": "20263",
    }
    api = parse_mybk_schedule_api_json(
        [item, {**item, "semesterYear": "20262", "classGroup": "L88"}], active_term="HK263"
    )
    for rows in (paste, dom, api["tkb_rows"]):
        assert [(r.credits, r.billable_credits, r.group) for r in rows] == [(0, 2, "A01")]
    missing = parse_bkalendar_paste(header + "\n" + line.replace("\t0\t2\t", "\t3\t--\t"))[1][0]
    assert missing.credits == 3 and missing.billable_credits is None

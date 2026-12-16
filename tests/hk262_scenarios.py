"""Shared synthetic workspaces and HTTP handlers for focused test modules."""

from __future__ import annotations

import io
import json
from http.client import HTTPMessage
from http.cookiejar import CookieJar
from urllib.parse import urlsplit
from urllib.request import HTTPCookieProcessor, HTTPSHandler, Request, build_opener
from urllib.response import addinfourl

from hcmut_planner.domain.models import (
    Grade,
    Rule,
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
    WorkspaceSlot,
)
from hcmut_planner.mybk.http_client import ScanProgress, _ReadOnlyRedirectHandler
from hcmut_planner.mybk.security import URL_DKMH


def _sample_hk262_workspace() -> WorkspaceData:
    courses = (
        WorkspaceCourse(code="CO2003", name="Cấu trúc Dữ liệu và Giải thuật", credits=4),
        WorkspaceCourse(code="CO2007", name="Kiến trúc Máy tính", credits=4),
        WorkspaceCourse(code="MT2013", name="Xác suất và Thống kê", credits=4),
        WorkspaceCourse(code="CO2011", name="Mô hình hóa Toán học", credits=3),
        WorkspaceCourse(code="CO2001", name="Kỹ năng Chuyên nghiệp cho Kỹ sư", credits=3),
        WorkspaceCourse(code="CO2017", name="Hệ điều hành", credits=3),
        WorkspaceCourse(code="CO2039", name="Lập trình Nâng cao", credits=3),
        WorkspaceCourse(
            code="SP1033", name="Kinh tế Chính trị Mác - Lênin", credits=2, groups=("B.1",)
        ),
        WorkspaceCourse(code="LA2025", name="Tiếng Nhật - Kiến thức ngôn ngữ 4", credits=0),
        WorkspaceCourse(
            code="CO3029", name="Khai phá Dữ liệu", credits=3, groups=("F.1", "F.3", "F.5")
        ),
        WorkspaceCourse(
            code="CO3135",
            name="Lập trình cho Trí tuệ nhân tạo và Khoa học dữ liệu",
            credits=3,
            groups=("F.2", "F.3", "F.5"),
            rules=(
                Rule(kind="prerequisite", code="CO1027"),
                Rule(kind="prerequisite", code="CO2003"),
            ),
        ),
        WorkspaceCourse(
            code="CO3133",
            name="Học sâu và Ứng dụng",
            credits=3,
            groups=("F.3", "F.5"),
            rules=(Rule(kind="recommended", code="CO3061"),),
        ),
        WorkspaceCourse(
            code="CO3101", name="Đồ án Tổng hợp - hướng CNPM", credits=1, groups=("E.1",)
        ),
        WorkspaceCourse(code="MT1005", name="Giải tích 2", credits=4, groups=("A",)),
        WorkspaceCourse(
            code="IM1023", name="Quản lý Sản xuất cho Kỹ sư", credits=3, groups=("B.2.3",)
        ),
        WorkspaceCourse(code="IM1013", name="Kinh tế học Đại cương", credits=3, groups=("B.2.3",)),
    )
    sections = (
        WorkspaceSection(
            code="CO2017",
            group="A01_A01",
            registered=24,
            capacity=40,
            slots=(
                WorkspaceSlot(day=2, start=8, end=12, room="C6-508", campus="CS1"),
                WorkspaceSlot(day=6, start=11, end=12, room="B1-301", campus="CS1"),
            ),
        ),
        WorkspaceSection(
            code="CO2039",
            group="A01_A02",
            registered=25,
            capacity=40,
            slots=(
                WorkspaceSlot(day=4, start=5, end=6, room="B1-303", campus="CS1"),
                WorkspaceSlot(day=5, start=8, end=12, room="C6-508", campus="CS1"),
            ),
        ),
        WorkspaceSection(
            code="CO2039",
            group="A01_A01",
            registered=23,
            capacity=40,
            slots=(
                WorkspaceSlot(day=3, start=8, end=12, room="C6-508", campus="CS1"),
                WorkspaceSlot(day=4, start=5, end=6, room="B1-303", campus="CS1"),
            ),
        ),
        WorkspaceSection(
            code="SP1033",
            group="A02",
            registered=74,
            capacity=80,
            slots=(WorkspaceSlot(day=6, start=8, end=9, room="C6-401", campus="CS1"),),
        ),
        WorkspaceSection(
            code="LA2025",
            group="A02",
            registered=16,
            capacity=25,
            slots=(
                WorkspaceSlot(day=3, start=2, end=4, room="B10-205", campus="CS1"),
                WorkspaceSlot(day=4, start=2, end=4, room="B10-205", campus="CS1"),
            ),
        ),
        WorkspaceSection(
            code="LA2025",
            group="A01",
            registered=24,
            capacity=47,
            slots=(
                WorkspaceSlot(day=3, start=8, end=10, room="B9-203", campus="CS1"),
                WorkspaceSlot(day=4, start=8, end=10, room="B9-203", campus="CS1"),
            ),
        ),
        WorkspaceSection(
            code="CO3029",
            group="A01",
            registered=9,
            capacity=80,
            slots=(WorkspaceSlot(day=5, start=8, end=9, room="C6-401", campus="CS1"),),
        ),
        WorkspaceSection(
            code="CO3135",
            group="A01",
            registered=23,
            capacity=80,
            slots=(WorkspaceSlot(day=3, start=4, end=5, room="B6-306", campus="CS1"),),
        ),
        WorkspaceSection(
            code="CO3133",
            group="A01",
            registered=35,
            capacity=70,
            slots=(WorkspaceSlot(day=6, start=7, end=8, room="B4-305", campus="CS1"),),
        ),
        WorkspaceSection(
            code="CO3101",
            group="A01",
            registered=4,
            capacity=500,
            slots=(WorkspaceSlot(day=2, start=2, end=2, room="B4-101", campus="CS1"),),
        ),
        WorkspaceSection(
            code="MT1005",
            group="A01",
            registered=64,
            capacity=80,
            slots=(WorkspaceSlot(day=2, start=2, end=4, room="C4-501", campus="CS1"),),
        ),
        WorkspaceSection(
            code="MT1005",
            group="A02",
            registered=67,
            capacity=80,
            slots=(WorkspaceSlot(day=4, start=7, end=9, room="B6-301", campus="CS1"),),
        ),
        WorkspaceSection(
            code="IM1023",
            group="A02",
            registered=17,
            capacity=80,
            slots=(WorkspaceSlot(day=4, start=10, end=11, room="B4-501", campus="CS1"),),
        ),
        WorkspaceSection(
            code="IM1013",
            group="A01",
            registered=4,
            capacity=80,
            slots=(WorkspaceSlot(day=3, start=11, end=12, room="C5-503", campus="CS1"),),
        ),
    )
    return WorkspaceData(
        term="HK262",
        dot_dk_name="HK262_D2",
        active_term="HK261",
        program_name="Khoa học Máy tính - DH_DHNB_MT_NG_7480101_2024",
        detected_prefix="A",
        earned_credits=42,
        gpa_4=2.8,
        gpa_10=7.12,
        courses=courses,
        grades=(
            Grade(code="CO1027", letter="B+", score=8.0, attempted=True),
            Grade(code="MT1005", letter="C", score=6.0, attempted=True),
        ),
        active=("CO2003", "CO2007", "MT2013", "CO2011", "CO2001"),
        registered_d1={
            "CO2017": "A01_A01",
            "CO2039": "A01_A02",
            "SP1033": "A02",
            "LA2025": "A02",
        },
        sections=sections,
    )


def _make_fake_mybk_opener(
    jar: CookieJar,
    prog: ScanProgress,
    *,
    valid_jsess: set[str],
    valid_tgc: set[str],
    next_jsess_seq: list[str],
    fail_search_once: bool = False,
    fail_search_always: bool = False,
    calls_log: list[tuple[str, str]],
):
    """Build a real urllib OpenerDirector backed by an in-memory MyBK + CAS HTTPS stub."""
    search_hits = {"n": 0}
    form_html = (
        "<table>"
        "<tr onclick='getDanhSachDotDK(this, 710)'><td>Học kỳ 2 (HK262)</td></tr>"
        "<tr onclick='getDanhSachDotDK(this, 700)'><td>Học kỳ 1 (HK261)</td></tr>"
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
        "<tr onclick='getThongTinNhomLopMonHoc(this, 1001)'><td>1</td><td>CO2017</td><td>HĐH</td></tr>"
        "<tr onclick='getThongTinNhomLopMonHoc(this, 1002)'><td>2</td><td>CO3029</td><td>DM</td></tr>"
        "</table>"
    )
    sec_co2017 = (
        '<table class="gridTable">'
        "<tr><td>A01</td><td>39/40</td><td>3</td><td>x</td><td>x</td><td>x</td><td>x</td><td>Mở</td></tr>"
        "<tr><td colspan='8'><table><tr><td>Thứ 2</td><td>2-4</td><td>H6-201</td><td>CS2</td><td>GV</td><td>1-15</td></tr></table></td></tr>"
        "</table>"
    )
    sec_co3029 = (
        '<table class="gridTable">'
        "<tr><td>A01</td><td>77/80</td><td>3</td><td>x</td><td>x</td><td>x</td><td>x</td><td>Mở</td></tr>"
        "<tr><td colspan='8'><table><tr><td>Thứ 4</td><td>7-9</td><td>H6-302</td><td>CS2</td><td>GV</td><td>1-15</td></tr></table></td></tr>"
        "</table>"
    )
    cas_login_html = (
        '<form id="fm1" action="/cas/login" method="post">'
        '<input name="username"/><input name="password" type="password"/></form>'
    )

    def _resp(url: str, status: int, body: str, extra_headers: list[tuple[str, str]] | None = None):
        hdrs = HTTPMessage()
        hdrs["Content-Type"] = "text/html; charset=utf-8"
        for k, v in extra_headers or []:
            hdrs.add_header(k, v)
        r = addinfourl(io.BytesIO(body.encode("utf-8")), hdrs, url, code=status)
        r.msg = "OK" if status == 200 else ("Found" if status == 302 else "Error")
        return r

    def _parse_cookies(req: Request) -> dict[str, str]:
        raw = req.get_header("Cookie") or ""
        out: dict[str, str] = {}
        for part in raw.split(";"):
            if "=" in part:
                k, v = part.split("=", 1)
                out[k.strip()] = v.strip()
        return out

    class _FakeHttpsHandler(HTTPSHandler):
        def https_open(self, req: Request):
            url = req.full_url
            method = req.get_method().upper()
            parts = urlsplit(url)
            calls_log.append((method, parts.path))
            ck = _parse_cookies(req)

            if parts.netloc == "sso.hcmut.edu.vn" and parts.path == "/cas/login":
                if ck.get("TGC") in valid_tgc:
                    return _resp(
                        url,
                        302,
                        "",
                        [("Location", f"{URL_DKMH}?ticket=ST-MOCK-99")],
                    )
                return _resp(url, 200, cas_login_html)

            if (
                parts.netloc == "mybk.hcmut.edu.vn"
                and parts.path == "/dkmh/dangKyMonHocForm.action"
            ):
                if "ticket=ST-MOCK-99" in parts.query:
                    minted = next_jsess_seq.pop(0)
                    valid_jsess.add(minted)
                    return _resp(
                        url,
                        302,
                        "",
                        [
                            (
                                "Set-Cookie",
                                f"JSESSIONID={minted}; Path=/; HttpOnly; Secure",
                            ),
                            ("Location", URL_DKMH),
                        ],
                    )
                if ck.get("JSESSIONID") not in valid_jsess:
                    return _resp(
                        url,
                        302,
                        "",
                        [
                            (
                                "Location",
                                "https://sso.hcmut.edu.vn/cas/login?service=https%3A%2F%2Fmybk.hcmut.edu.vn%2Fdkmh%2FdangKyMonHocForm.action",
                            )
                        ],
                    )
                return _resp(url, 200, form_html)

            # All POST /dkmh/*.action require valid JSESSIONID
            if ck.get("JSESSIONID") not in valid_jsess:
                return _resp(
                    url,
                    302,
                    "",
                    [("Location", "https://sso.hcmut.edu.vn/cas/login?service=dkmh")],
                )

            body_str = (req.data or b"").decode("utf-8") if isinstance(req.data, bytes) else ""
            if parts.path == "/dkmh/getDanhSachDotDK.action":
                return _resp(url, 200, dot_html)
            if parts.path == "/dkmh/ketQuaDangKyView.action":
                return _resp(url, 200, "<div>ok</div>")
            if parts.path == "/dkmh/getLichDangKy.action":
                return _resp(url, 200, lich_html)
            if parts.path == "/dkmh/getDanhSachMonHocDangKy.action":
                return _resp(url, 200, "<div>ok</div>")
            if parts.path == "/dkmh/getKetQuaDangKy.action":
                return _resp(url, 200, ketqua_html)
            if parts.path == "/dkmh/searchMonHocDangKy.action":
                search_hits["n"] += 1
                if fail_search_always or (fail_search_once and search_hits["n"] == 1):
                    valid_jsess.clear()
                    return _resp(
                        url,
                        302,
                        "",
                        [("Location", "https://sso.hcmut.edu.vn/cas/login?service=dkmh")],
                    )
                return _resp(url, 200, search_html)
            if parts.path == "/dkmh/getThongTinNhomLopMonHoc.action":
                if "monHocId=1001" in body_str:
                    return _resp(url, 200, sec_co2017)
                if "monHocId=1002" in body_str:
                    return _resp(url, 200, sec_co3029)
            return _resp(url, 404, "not found")

    return build_opener(
        HTTPCookieProcessor(jar), _ReadOnlyRedirectHandler(prog=prog), _FakeHttpsHandler()
    )


def _make_full_pure_http_mybk_opener(
    jar: CookieJar,
    prog: ScanProgress,
    *,
    expected_user: str = "sv2510001",
    expected_pass: str = "secret_pw",
    include_hid_token: bool = True,
    ctdt_api_pending: bool = False,
    calls_log: list[tuple[str, str]],
):
    """Offline mocked HTTPS opener simulating CAS SSO + /app/ + /api/ + HTML fallback + /dkmh/."""
    valid_tgc: set[str] = {"TGC-LIVE-1"}
    valid_jsess: set[str] = {"JSESS-LIVE-1"}
    valid_app_sess: set[str] = {"APP-LIVE-1"}
    token_val = "jwt-mock-token-999"

    cas_form_html = (
        '<form id="fm1" action="/cas/login" method="post">'
        '<input type="hidden" name="lt" value="LT-123"/>'
        '<input type="hidden" name="execution" value="e1s1"/>'
        '<input type="hidden" name="_eventId" value="submit"/>'
        '<input name="username"/><input name="password" type="password"/></form>'
    )
    cas_err_html = '<div id="msg" class="errors">Sai mật khẩu.</div>' + cas_form_html
    app_html_with_token = (
        f'<html><body><input type="hidden" id="hid_Token" value="{token_val}"/></body></html>'
    )
    app_html_no_token = "<html><body><div>MyBK Portal</div></body></html>"
    ctdt_html_fallback = (
        "<html><body>"
        "<p>Ngành: Khoa học Máy tính - DH_MT_7480101_2024</p>"
        "<p>Lớp sinh viên: MT24KH01</p>"
        "<p>Số tín chỉ tích lũy: 52</p>"
        "<p>Điểm TBTL hệ 4: 3.35</p>"
        "<p>Điểm TBTL hệ 10: 8.10</p>"
        "<table>"
        "<tr><th>Mã MH</th><th>Tên môn học</th><th>Điểm số</th><th>Điểm chữ</th><th>Số TC</th></tr>"
        "<tr><td>CO1005</td><td>Nhập môn điện toán</td><td>8.5</td><td>A</td><td>3</td></tr>"
        "<tr><td>CO2017</td><td>Hệ điều hành</td><td>6.0</td><td>C</td><td>3</td></tr>"
        "<tr><td>CO3029</td><td>Khai phá dữ liệu</td><td>--</td><td>--</td><td>3</td></tr>"
        "</table></body></html>"
    )
    tkb_html_fallback = (
        "<html><body>"
        "<p>20261 - Học kỳ 1 năm 2026-2027 (Hiện hành)</p>"
        "<p>Lớp sinh viên: MT24KH01</p>"
        "<table>"
        "<tr><th>Học kỳ</th><th>Mã MH</th><th>Tên môn học</th><th>Số TC</th><th>TC HP</th>"
        "<th>Nhóm-Tổ</th><th>Thứ</th><th>Tiết</th><th>Giờ học</th><th>Phòng</th><th>CS</th><th>Tuần học</th></tr>"
        "<tr><td>20261</td><td>CO2013</td><td>Hệ cơ sở dữ liệu</td><td>4</td><td>4</td>"
        "<td>A01</td><td>Thứ 3</td><td>2-4</td><td>07:00 - 09:50</td><td>H6-202</td><td>CS2</td>"
        "<td>1|2|3|4|5|6|7|8|9|10|11|12|13|14|15</td></tr>"
        "</table></body></html>"
    )
    form_html = (
        "<table><tr onclick='getDanhSachDotDK(this, 710)'><td>Học kỳ 2 (HK262)</td></tr></table>"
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
        "<tr onclick='getThongTinNhomLopMonHoc(this, 1002)'><td>2</td><td>CO3029</td><td>Khai phá dữ liệu</td><td>3</td></tr>"
        "</table>"
    )
    sec_co2017 = (
        '<table class="gridTable">'
        "<tr><td>A01</td><td>32/40</td><td>3</td><td>x</td><td>x</td><td>x</td><td>x</td><td>Mở</td></tr>"
        "<tr><td colspan='8'><table><tr><td>Thứ 2</td><td>2-4</td><td>H6-201</td><td>CS2</td><td>GV</td><td>1-15</td></tr></table></td></tr>"
        "</table>"
    )
    sec_co3029 = (
        '<table class="gridTable">'
        "<tr><td>A01</td><td>50/80</td><td>3</td><td>x</td><td>x</td><td>x</td><td>x</td><td>Mở</td></tr>"
        "<tr><td colspan='8'><table><tr><td>Thứ 4</td><td>7-9</td><td>H6-302</td><td>CS2</td><td>GV</td><td>1-15</td></tr></table></td></tr>"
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

    def _parse_cookies(req: Request) -> dict[str, str]:
        raw = req.get_header("Cookie") or ""
        out: dict[str, str] = {}
        for part in raw.split(";"):
            if "=" in part:
                k, v = part.split("=", 1)
                out[k.strip()] = v.strip()
        return out

    class _FakeFullHttpsHandler(HTTPSHandler):
        def https_open(self, req: Request):
            url = req.full_url
            method = req.get_method().upper()
            parts = urlsplit(url)
            calls_log.append((method, parts.path))
            ck = _parse_cookies(req)
            body_str = (req.data or b"").decode("utf-8") if isinstance(req.data, bytes) else ""

            if parts.netloc == "sso.hcmut.edu.vn" and parts.path == "/cas/login":
                if method == "POST":
                    if (
                        f"username={expected_user}" in body_str
                        and f"password={expected_pass}" in body_str
                        and "lt=LT-123" in body_str
                    ):
                        return _resp(
                            url,
                            302,
                            "",
                            extra_headers=[
                                ("Set-Cookie", "TGC=TGC-LIVE-1; Path=/cas; HttpOnly; Secure"),
                                ("Location", f"{URL_DKMH}?ticket=ST-CAS-1"),
                            ],
                        )
                    return _resp(url, 200, cas_err_html)
                if ck.get("TGC") in valid_tgc:
                    return _resp(
                        url,
                        302,
                        "",
                        extra_headers=[("Location", f"{URL_DKMH}?ticket=ST-CAS-1")],
                    )
                return _resp(url, 200, cas_form_html)

            if parts.netloc == "mybk.hcmut.edu.vn" and parts.path == "/app/login":
                if ck.get("TGC") not in valid_tgc and ck.get("JSESSIONID") not in valid_jsess:
                    return _resp(
                        url,
                        302,
                        "",
                        extra_headers=[("Location", "https://sso.hcmut.edu.vn/cas/login")],
                    )
                return _resp(
                    url,
                    200,
                    app_html_with_token if include_hid_token else app_html_no_token,
                    extra_headers=[("Set-Cookie", "MYBK_APP=APP-LIVE-1; Path=/; HttpOnly; Secure")],
                )

            if parts.path == "/app/sinh-vien/ket-qua-hoc-tap/chuong-trinh-dao-tao":
                return _resp(url, 200, ctdt_html_fallback)

            if parts.path == "/app/he-thong-quan-ly/sinh-vien/tkb":
                return _resp(url, 200, tkb_html_fallback)

            if parts.path.startswith("/api/"):
                auth_hdr = req.get_header("Authorization") or ""
                if auth_hdr != f"Bearer {token_val}" or ck.get("MYBK_APP") not in valid_app_sess:
                    return _resp(url, 401, '{"code": "401"}', ctype="application/json")
                if parts.path == "/api/v1/student/get-student-info":
                    return _json_resp(
                        url,
                        {
                            "code": "200",
                            "data": {"id": 9901, "code": "2510001", "classCode": "MT25KH01"},
                        },
                    )
                if parts.path == "/api/share/ket-qua-hoc-tap/thong-tin-mo-ta-ctdt/v2":
                    return _json_resp(
                        url,
                        {
                            "code": "200",
                            "data": {
                                "tenctdt": "Khoa học Máy tính - DH_MT_7480101_2024",
                                "sotctl": "60/128",
                                "tbtlhe4": 3.45,
                                "tbtlhe10": 8.2,
                            },
                        },
                    )
                if parts.path == "/api/share/ket-qua-hoc-tap/danh-sach-mon-hoc-ctdt/v2":
                    if ctdt_api_pending:
                        return _json_resp(url, {"code": "200", "data": [{"msg": "pending"}]})
                    return _json_resp(
                        url,
                        {
                            "code": "200",
                            "data": [
                                {
                                    "mamonhoc": "CO1005",
                                    "tenmonhoc": "Nhập môn điện toán",
                                    "sotc": 3,
                                    "diemchu": "A",
                                    "diemso": 8.6,
                                    "tenkhoikienthuc": "Cơ sở ngành",
                                    "khoikienthucbatbuoc": True,
                                },
                                {
                                    "mamonhoc": "CO2017",
                                    "tenmonhoc": "Hệ điều hành",
                                    "sotc": 3,
                                    "diemchu": "C",
                                    "diemso": 6.0,
                                    "tenkhoikienthuc": "Cơ sở ngành",
                                    "khoikienthucbatbuoc": True,
                                },
                                {
                                    "mamonhoc": "CO3029",
                                    "tenmonhoc": "Khai phá dữ liệu",
                                    "sotc": 3,
                                    "diemchu": "",
                                    "diemso": None,
                                    "tenkhoikienthuc": "Chuyên ngành",
                                    "khoikienthucbatbuoc": False,
                                },
                            ],
                        },
                    )
                if parts.path == "/api/share/ket-qua-hoc-tap/danh-sach-diem-hoc-ky-mon-hoc/v2":
                    return _json_resp(
                        url,
                        {
                            "code": "200",
                            "data": [
                                {
                                    "maMonHoc": "MT1003",
                                    "tenMonHoc": "Giải tích 1",
                                    "soTinChi": 4,
                                    "diemChu": "B+",
                                    "diemSo": 8.1,
                                    "diemDat": True,
                                    "maHocKy": "20241",
                                }
                            ],
                        },
                    )
                if parts.path == "/api/v1/semester-year/short":
                    return _json_resp(
                        url,
                        {
                            "code": "200",
                            "data": [
                                {"semesterYear": "20252", "isCurrent": False},
                                {"semesterYear": "20261", "isCurrent": True},
                            ],
                        },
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
                                        "nameVi": "Hệ cơ sở dữ liệu",
                                        "numOfCredits": 4,
                                    },
                                    "classGroup": "A01",
                                    "dayOfWeek": 3,
                                    "startTime": "07:00",
                                    "endTime": "09:50",
                                    "startLesson": 2,
                                    "numOfLesson": 3,
                                    "room": {
                                        "code": "H6-202",
                                        "building": {"campus": {"code": "CS2"}},
                                    },
                                    "weekSeriesDisplay": "1|2|3|4|5|6|7|8|9|10|11|12|13|14|15",
                                }
                            ],
                        },
                    )

            if parts.path == "/dkmh/dangKyMonHocForm.action":
                if "ticket=ST-CAS-1" in parts.query:
                    return _resp(
                        url,
                        302,
                        "",
                        extra_headers=[
                            ("Set-Cookie", "JSESSIONID=JSESS-LIVE-1; Path=/; HttpOnly; Secure"),
                            ("Location", URL_DKMH),
                        ],
                    )
                if ck.get("JSESSIONID") not in valid_jsess:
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

            if ck.get("JSESSIONID") not in valid_jsess:
                return _resp(
                    url,
                    302,
                    "",
                    extra_headers=[("Location", "https://sso.hcmut.edu.vn/cas/login")],
                )
            if parts.path == "/dkmh/getDanhSachDotDK.action":
                return _resp(url, 200, dot_html)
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
                if "monHocId=1001" in body_str:
                    return _resp(url, 200, sec_co2017)
                if "monHocId=1002" in body_str:
                    return _resp(url, 200, sec_co3029)
            return _resp(url, 404, "not found")

    return build_opener(
        HTTPCookieProcessor(jar),
        _ReadOnlyRedirectHandler(prog=prog),
        _FakeFullHttpsHandler(),
    )

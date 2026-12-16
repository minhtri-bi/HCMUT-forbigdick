"""Public notice translation, snapshot policy and unattended server refresh."""

import json
import threading
from datetime import UTC, datetime
from http.client import HTTPConnection

from hcmut_planner.app import campus_news
from hcmut_planner.app.campus_source import HcmutNotices
from hcmut_planner.app.server import create_server

NOW = int(datetime(2026, 12, 15, 17, 5, tzinfo=UTC).timestamp() * 1000)


def _article(key=1, **overrides):
    return {
        "ma": key,
        "noiBo": 0,
        "kichHoat": 1,
        "ngayDangBai": NOW - key * 1000,
        "ngayGoBai": None,
        "tieuDe": json.dumps({"vi": f"Học bổng kỹ thuật {key}"}),
        "tomTat": json.dumps({"vi": "Thông tin cho sinh viên CQ và CTTA."}),
        **overrides,
    }


def _page(unit, *articles):
    return {
        "categoryName": json.dumps({"vi": "Thông báo - " + unit}),
        "page": {"list": list(articles)},
    }


def test_public_dates_deduplication_leads_and_stale_cutoff(monkeypatch):
    source = HcmutNotices()
    source.categories = (465, 181)
    first = _article(7, ngayDangBai=NOW, duongDan="hoc-bong_7", tomTat=None)
    older = _article(2, duongDan="//other.invalid/")
    pages: dict[str, dict | None] = {
        "465": _page("Phòng Đào tạo", older, first, _article(3, noiBo=1), _article(4, kichHoat=0)),
        "181": _page(
            "Phòng Công tác Sinh viên",
            older,
            _article(5, ngayDangBai=NOW + 10000),
            _article(6, ngayGoBai=NOW),
            _article(8, ngayDangBai=None),
            _article(9, noiBo=None),
            _article(10, tieuDe="broken"),
        ),
    }
    details = []

    def read(path):
        if path.startswith("item?"):
            details.append(path)
            html = "<p>Cơ khí &amp; Hóa học</p><script>bad()</script><p>Đợt 2</p>"
            return {"item": {**first, "noiDung": json.dumps({"vi": html})}}
        page = pages[path.split("=")[-1]]
        if page is None:
            raise TimeoutError
        return page

    monkeypatch.setattr(source, "_read", read)
    stop = threading.Event()
    feed = campus_news.NewsSnapshot().refresh(source, NOW, stop)
    a, b = feed.payload(NOW)["items"]
    assert a["published_at"] == NOW and a["unit"] == "Phòng Đào tạo"
    assert a["url"] == "https://hcmut.edu.vn/tintuc/hoc-bong_7"
    assert a["summary"] == "Cơ khí & Hóa học Đợt 2"
    assert b["url"] == "https://hcmut.edu.vn/news/item/2"
    assert b["summary"] == "Thông tin cho sinh viên CQ và CTTA."
    feed = feed.refresh(source, NOW, stop)
    assert details == ["item?ma=7"]

    pages["465"] = None
    pages["181"] = _page("Phòng Công tác Sinh viên", _article(11, ngayGoBai=NOW + 5))
    feed = feed.refresh(source, NOW, stop)
    assert feed.partial
    assert [n["id"] for n in feed.payload(NOW)["items"]] == [7, 2, 11]
    assert [n["id"] for n in feed.payload(NOW + 5)["items"]] == [7, 2]
    tomorrow = NOW + 86_400_000
    pages["181"] = {}
    feed = feed.refresh(source, tomorrow, stop)
    assert feed.payload(tomorrow) == {"items": [], "partial": True, "checked_at": NOW}
    pages.update({"465": _page("Đào tạo"), "181": _page("Sinh viên")})
    feed = feed.refresh(source, tomorrow, stop)
    assert feed.payload(tomorrow) == {"items": [], "partial": False, "checked_at": tomorrow}


def test_seven_vietnam_dates_roll_over_even_during_an_outage(monkeypatch):
    source = HcmutNotices()
    source.categories = (465,)
    stop = threading.Event()
    # 00:00 on Dec 10 in Vietnam, six calendar days before NOW.
    start = int(datetime(2026, 12, 9, 17, tzinfo=UTC).timestamp() * 1000)
    midnight = start + 7 * 86_400_000
    page = _page(
        "Đào tạo",
        _article(1, ngayDangBai=start - 1, tomTat=None),
        _article(2, ngayDangBai=start),
        _article(3, ngayDangBai=start + 86_400_000 - 1),
        _article(4, ngayDangBai=start + 86_400_000),
    )

    def read(path):
        assert not path.startswith("item?"), "Old notices must not trigger detail requests"
        return page

    monkeypatch.setattr(source, "_read", read)
    feed = campus_news.NewsSnapshot().refresh(source, NOW, stop)
    assert [n["id"] for n in feed.payload(midnight - 1)["items"]] == [4, 3, 2]
    assert [n["id"] for n in feed.payload(midnight)["items"]] == [4]
    page = {}
    fallback = feed.refresh(source, midnight, stop)
    assert fallback.partial and [n["id"] for n in fallback.payload(midnight)["items"]] == [4]
    assert fallback.payload(midnight + 86_400_000)["items"] == []


def test_busy_feed_replaces_notices_and_leads_instead_of_appending(monkeypatch):
    source = HcmutNotices()
    source.categories = (465, 181)
    stop = threading.Event()
    details = []

    def read(path):
        if path.startswith("item?"):
            key = int(path.split("=")[-1])
            details.append(key)
            return {"item": _article(key, noiDung=json.dumps({"vi": f"Chi tiết {key}"}))}
        ids = range(1, 11) if path.endswith("=465") else (1, 11, 12)
        return _page("Đào tạo", *(_article(base + i, tomTat=None) for i in ids))

    monkeypatch.setattr(source, "_read", read)
    feed = campus_news.NewsSnapshot()
    for base in (0, 0, 20, 40):
        feed = feed.refresh(source, NOW, stop)
        expected = list(range(base + 1, base + 11))
        assert [n["id"] for n in feed.payload(NOW)["items"]] == expected
        assert set(feed.leads) == set(expected)
        assert {n.id for page in feed.pages.values() for n in page.notices} == set(expected)
    assert details == [base + i for base in (0, 20, 40) for i in range(1, 11)]


def test_fresh_notice_wins_and_cancelled_sweep_keeps_previous_snapshot(monkeypatch):
    source = HcmutNotices()
    source.categories = (465, 181)
    stop = threading.Event()
    pages = {465: _page("Đào tạo"), 181: _page("Sinh viên", _article(1))}

    def read(path):
        return pages[int(path.split("=")[-1])]

    monkeypatch.setattr(source, "_read", read)
    first = campus_news.NewsSnapshot().refresh(source, NOW, stop)
    pages[465] = _page("Đào tạo", _article(1, tieuDe=json.dumps({"vi": "Đã đính chính"})))
    pages[181] = {}
    second = first.refresh(source, NOW + 1, stop)
    assert first.payload(NOW)["items"][0]["title"] == "Học bổng kỹ thuật 1"
    assert [n["title"] for n in second.payload(NOW + 1)["items"]] == ["Đã đính chính"]

    def interrupted_read(path):
        stop.set()
        return _page("Đào tạo", _article(2))

    monkeypatch.setattr(source, "_read", interrupted_read)
    interrupted = second.refresh(source, NOW + 2, stop)
    assert interrupted.payload(NOW + 2) == second.payload(NOW + 1)


def test_unattended_refresh_before_first_visitor(tmp_path, monkeypatch):
    """Two cycles must finish before any HTTP request; a busy source cannot block readers."""
    monkeypatch.setattr(campus_news, "time", lambda: NOW / 1000)
    monkeypatch.setattr(HcmutNotices, "categories", (465,))
    monkeypatch.setattr(campus_news, "_REFRESH_SECONDS", 1)
    count = 0
    third = threading.Event()
    release = threading.Event()

    def read(_conn, _path):
        nonlocal count
        count += 1
        if count == 3:
            third.set()
            release.wait(5)
        return _page("Phòng Đào tạo", _article(count))

    monkeypatch.setattr(HcmutNotices, "_read", read)
    server, _ = create_server(port=0, root_dir=tmp_path, cloud_mode=True, start_news=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    conn = HTTPConnection("127.0.0.1", server.server_port, timeout=2)
    try:
        assert third.wait(5)
        conn.request("GET", "/api/campus-news")
        response = conn.getresponse()
        assert response.status == 200 and response.getheader("Set-Cookie") is None
        assert response.getheader("Cache-Control") == "no-cache"
        assert [row["id"] for row in json.load(response)["items"]] == [2]
        conn.request("GET", "/health")
        assert json.load(conn.getresponse())["active_sessions"] == 0
    finally:
        release.set()
        conn.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

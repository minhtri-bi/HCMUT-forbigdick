"""Exercise the campus reader against local, deterministic notice responses."""

import re
from datetime import UTC, datetime

import test_workspace_concurrency
from playwright.sync_api import CDPSession, expect

local_app = test_workspace_concurrency.local_app
# Cross the Vietnam date boundary to catch local-time formatting regressions.
NOW = int(datetime(2026, 12, 15, 17, 5, tzinfo=UTC).timestamp() * 1000)


def _swipe(session: CDPSession, start: int, step: int) -> None:
    for i in range(10):
        session.send(
            "Input.dispatchTouchEvent",
            {
                "type": "touchMove" if i else "touchStart",
                "touchPoints": [{"x": 180, "y": start + i * step}],
            },
        )
    session.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})


def test_playwright_campus_news_live_insertion_and_mobile_swipe(local_app):
    browser, _, url = local_app
    context = browser.new_context(viewport={"width": 1366, "height": 768}, has_touch=True)
    context.route(
        re.compile(r"^https?://"),
        lambda route: (
            route.continue_() if route.request.url.startswith(url + "/") else route.abort()
        ),
    )
    page = context.new_page()
    page.set_default_timeout(5000)
    page.clock.install()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    rows = [
        {
            "id": key,
            "title": title,
            "unit": "Phòng Đào tạo",
            "published_at": NOW - key * 1000,
            "summary": "Thông báo dành cho sinh viên Khoa Cơ khí và Khoa Kỹ thuật Hóa học.",
            "url": f"https://hcmut.edu.vn/news/item/{key}",
        }
        for key, title in [(1, "Đợt đăng ký mới"), (2, "Học bổng <img src=x>")]
    ]
    payload = {"checked_at": NOW, "items": rows, "partial": False}
    requests = []

    def serve_news(route):
        requests.append(route.request)
        route.fulfill(json=payload)

    page.route("**/api/campus-news", serve_news)
    try:
        page.goto(url)
        page.locator("#topbarMoreMenu > summary").click()
        trigger = page.get_by_role("button", name="BK Hôm nay", exact=True)
        assert not requests
        trigger.click()
        feed = page.locator("#campusFeed")
        expect(feed.locator("time").first).to_have_attribute("datetime", "2026-12-16")
        expect(feed.locator("article").first).to_be_in_viewport(ratio=0.9)
        expect(feed.locator("img")).to_have_count(0)
        page.keyboard.press("ArrowDown")
        second = feed.get_by_role("heading", name="Học bổng <img src=x>")
        expect(second).to_be_in_viewport()
        source = page.get_by_role("link", name="Đọc bài gốc")
        expect(source).to_have_attribute("href", rows[1]["url"])
        rows.insert(
            0,
            {
                **rows[0],
                "id": 3,
                "title": "Thông báo mới",
                "published_at": NOW,
                "url": "https://hcmut.edu.vn/news/item/3",
            },
        )
        payload["checked_at"] += 900000
        page.clock.fast_forward(61000)
        newest = page.get_by_role("button", name="Có tin mới")
        expect(newest).to_be_visible()
        expect(second).to_be_in_viewport()
        expect(page.locator("#campusCount")).to_have_text("3 / 3")
        newest.click()
        expect(feed.get_by_role("heading", name="Thông báo mới")).to_be_in_viewport()
        expect(source).to_have_attribute("href", rows[0]["url"])
        titles = page.get_by_role("navigation", name="Danh sách thông báo")
        last = titles.get_by_role("button", name=re.compile("Học bổng"))
        last.click()
        expect(source).to_have_attribute("href", rows[-1]["url"])
        expect(last).to_have_attribute("aria-current", "true")
        expect(second).to_be_in_viewport()
        page.keyboard.press("ArrowUp")
        expect(source).to_have_attribute("href", rows[1]["url"])
        expect(titles.get_by_role("button", name=re.compile("Đợt đăng ký"))).to_be_focused()
        page.keyboard.press("Escape")
        expect(page.locator("#topbarMoreMenu")).not_to_have_attribute("open", "")
        expect(page.locator("#topbarMoreMenu > summary")).to_be_visible()

        page.set_viewport_size({"width": 390, "height": 844})
        page.locator("#topbarMoreMenu > summary").click()
        trigger.tap()
        expect(page.locator("#campusCount")).to_have_text("1 / 3")
        expect(titles).to_be_hidden()
        session = context.new_cdp_session(page)
        for start, step, label in [(650, -40, "2 / 3"), (270, 40, "1 / 3")]:
            _swipe(session, start, step)
            expect(page.locator("#campusCount")).to_have_text(label)
        expect(page.locator("#campusModal")).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")

        # The date window can shrink between two server sweeps, without a new checked_at.
        payload["items"] = rows[:1]
        page.clock.fast_forward(61_000)
        expect(page.locator("#campusCount")).to_have_text("1 / 1")
        expect(feed.locator("article")).to_have_count(1)
        expect(source).to_have_attribute("href", rows[0]["url"])
        payload["items"] = []
        page.clock.fast_forward(61_000)
        expect(page.locator("#campusMessage")).to_have_text("Chưa có thông báo công khai.")
        expect(source).to_be_hidden()

        page.get_by_role("button", name="Đóng BK Hôm nay").tap()
        expect(page.locator("#campusModal")).to_be_hidden()
        requests.clear()
        page.clock.fast_forward(61_000)
        assert not requests
        payload.update(items=[], partial=True, checked_at=0)
        page.locator("#topbarMoreMenu > summary").tap()
        trigger.tap()
        expect(page.locator("#campusMessage")).to_have_text("Chưa tải được tin từ trường.")
        expect(source).to_be_hidden()
        payload.update(items=rows[:1], partial=False, checked_at=NOW)
        page.clock.fast_forward(61000)
        expect(page.locator("#campusCount")).to_have_text("1 / 1")
        expect(page.get_by_role("button", name="Tin tiếp theo")).to_be_disabled()
        assert not errors
    finally:
        context.close()

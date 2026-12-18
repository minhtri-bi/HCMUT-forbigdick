"""Summer workspace journeys against the local server and synthetic registrations."""

import base64
import json
import re
import zlib

import pytest
import test_workspace_concurrency
from playwright.sync_api import expect
from test_hk3 import A, B, C, summer_workspace

local_app = test_workspace_concurrency.local_app


@pytest.fixture
def summer_page(local_app):
    browser, state, url = local_app
    context = browser.new_context(viewport={"width": 1366, "height": 768}, service_workers="block")
    errors = []

    def local_only(route):
        if route.request.url.startswith(url + "/"):
            route.continue_()
        else:
            route.abort()

    context.route(re.compile(r"^https?://"), local_only)
    page = context.new_page()
    page.set_default_timeout(5000)
    page.on("pageerror", lambda error: errors.append(str(error)))
    try:
        yield page, state, url
    finally:
        context.close()
        assert not errors


def test_playwright_summer_fees_variants_budget_and_private_share(summer_page):
    page, state, url = summer_page
    ws = summer_workspace()
    ws.scan_audit.failed_codes = (B,)
    state.load_workspace(ws)
    page.goto(url)
    expect(page.locator("#summerTermChip")).to_contain_text("8 TC")
    expect(page.locator("#summerNotice")).to_contain_text(f"đang dùng dữ liệu cũ: {B}")
    page.locator("#clusterList .plan-card").filter(has_text="6 TC").click()
    fee = page.locator("#stageTuitionHint")
    expect(fee).to_contain_text("7.800.000")
    expect(page.locator("#summerProgress")).to_contain_text(f"Mở 1 môn: {C}")
    page.locator("#btnVariantLabel").click()
    page.locator("#variantList .variant-item").filter(has_text="8.910.000").click()
    expect(fee).to_contain_text("8.910.000")
    fee.click()
    dialog = page.locator("#tuitionDialog")
    expect(dialog.locator(f'[data-fee-code="{A}"]')).to_contain_text("5.010.000")
    expect(dialog.locator(f'[data-fee-code="{A}"]')).to_contain_text("1.670.000 đ/TC")
    expect(dialog.locator(f'[data-fee-code="{B}"]')).to_contain_text("3.900.000")
    expect(dialog.locator("#tuitionSource")).to_have_attribute(
        "href", re.compile(r"^https://hcmut\.edu\.vn/")
    )
    page.keyboard.press("Escape")
    page.locator("#stageToolsMenu > summary").click()
    page.locator("#btnComparePlans").click()
    expect(page.locator("#cmpMetricsBody .summer-fee")).to_contain_text("8.910.000")
    page.locator("#btnCloseCompareModal").click()
    page.locator("#btnOpenSettings").click()
    expect(page.locator("#inpMinTc")).to_have_value("0")
    expect(page.locator("#inpMaxTc")).to_have_value("8")
    budget = page.locator("#inpBudgetVnd")
    budget.fill("-1")
    expect(budget).to_have_attribute("aria-invalid", "true")
    with page.expect_response(lambda r: r.url.endswith("/api/solve")):
        budget.fill("8000123")
    page.locator("#btnDoneSettings").click()
    page.locator("#clusterList .plan-card").filter(has_text="6 TC").click()
    expect(fee).to_contain_text("7.800.000")
    expect(page.locator("#summerBudgetBalance")).to_contain_text("200.123")
    page.locator("#stageToolsMenu > summary").click()
    page.locator("#btnShareSchedule").click()
    share = page.locator("#shareCodeOutput")
    expect(share).to_have_value(re.compile("^BK1Z?-"))
    prefix, encoded = share.input_value().split("-", 1)
    raw = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4))
    if prefix == "BK1Z":
        raw = zlib.decompress(raw, -15)
    assert set(json.loads(raw)) == {"v", "d", "l", "c"}
    assert b"8000123" not in raw and b"7800000" not in raw
    page.locator("#btnCloseShareModal").click()
    page.locator("#btnOpenSettings").click()
    with page.expect_response(lambda r: r.url.endswith("/api/solve")):
        budget.fill("3899999")
    page.locator("#btnDoneSettings").click()
    expect(page.locator("#summerNotice")).to_contain_text("ngân sách")
    expect(fee).to_be_hidden()
    page.locator("[data-edit-budget]").click()
    expect(budget).to_be_focused()
    page.locator("#btnResetFilters").click()
    expect(budget).to_have_value("")
    expect(page.locator("#inpMaxTc")).to_have_value("8")
    page.locator("#btnDoneSettings").click()
    expect(fee).to_be_visible()


def test_playwright_mobile_demand_no_calendar_then_real_schedule(summer_page):
    page, state, url = summer_page
    page.set_viewport_size({"width": 390, "height": 844})
    state.load_workspace(summer_workspace(demand=True))
    page.goto(url)
    expect(page.locator("#summerNotice")).to_contain_text("khảo sát nhu cầu")
    expect(page.locator("#mobileFilterSummary")).to_have_text("Tất cả · 0–8 TC")
    expect(page.locator("#btnShareScheduleMobile")).to_be_disabled()
    expect(page.locator("#tabCalPlan")).to_be_disabled()
    expect(page.locator("#timetableGrid td")).to_have_count(0)
    page.locator('[data-mobile-tab="plans"]').click()
    page.locator("[data-demand-index]").filter(has_text="6 TC").click()
    expect(page.locator("#demandPlanDetail")).to_contain_text(A)
    expect(page.locator("#stageTuitionHint")).to_contain_text("7.800.000–8.910.000")
    page.locator("#stageTuitionHint").click()
    expect(page.locator("#tuitionDialog")).to_contain_text("N12-")
    page.get_by_role("button", name="Đóng", exact=True).filter(visible=True).first.click()
    expect(page.locator("#tuitionDialog")).to_be_hidden()
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    state.load_workspace(summer_workspace().model_copy(update={"dot_dk_name": "HK263_D2"}))
    page.reload()
    expect(page.locator("#btnShareScheduleMobile")).to_be_enabled()
    expect(page.locator("#demandPlanDetail")).to_be_hidden()
    expect(page.locator("#summerProgress")).to_contain_text("Tuần cao nhất")

    main = summer_workspace().model_copy(
        update={
            "term": "HK271",
            "dot_dk_name": "HK271_D1",
            "active_term": "HK263",
            "offering_states": {},
        }
    )
    state.load_workspace(main)
    page.reload()
    expect(page.locator("#mobileFilterSummary")).to_have_text("Tất cả · 14–18 TC")
    expect(page.locator("#summerTermChip")).to_be_hidden()
    expect(page.locator("#stageTuitionHint")).to_be_hidden()
    page.locator("#btnOpenSettings").click()
    expect(page.locator("#inpBudgetVnd")).to_be_hidden()
    expect(page.locator("#inpMaxTc")).to_have_attribute("max", "30")
    page.locator("#inpMaxTc").fill("19")
    page.locator("#btnResetFilters").click()
    expect(page.locator("#inpMaxTc")).to_have_value("18")

"""Attended, ephemeral capture. No replay of unverified application requests."""

import re
from collections import deque
from collections.abc import Callable
from urllib.parse import parse_qsl, urljoin, urlsplit

from playwright.sync_api import BrowserContext, Error, Route, sync_playwright

from .tables import Source, parse_tables

PORTAL = "https://mybk.hcmut.edu.vn"
SSO = "https://sso.hcmut.edu.vn"
PAGES: dict[Source, str] = {
    "grades": "/app/sinh-vien/ket-qua-hoc-tap/chuong-trinh-dao-tao",
    "active": "/app/he-thong-quan-ly/sinh-vien/tkb",
    "sections": "/dkmh/dangKyMonHocForm.action",
}
_ASSET = re.compile(r"/[a-zA-Z0-9_./-]+\.(?:css|js|woff2?|ttf|png|svg|ico|gif|jpg)")


def permitted(method: str, url: str, source: Source, main_document: bool) -> bool:
    """Exact positive policy. Even GET can mutate DKMH. Unknown API calls are denied."""
    try:
        parts = urlsplit(url)
        params = parse_qsl(parts.query, keep_blank_values=True, strict_parsing=True)
    except ValueError:
        return False
    if (
        parts.scheme != "https"
        or not parts.path.isascii()
        or any(ch in parts.path for ch in "%\\;")
    ):
        return False
    if any(seg in {".", ".."} for seg in parts.path.split("/")) or parts.fragment:
        return False
    target = PORTAL + PAGES[source]
    if parts.netloc == "sso.hcmut.edu.vn":
        if parts.path == "/cas/login" and main_document and method in {"GET", "POST"}:
            return params == [("service", target)] or not params
        return (
            method == "GET"
            and not params
            and not main_document
            and parts.path.startswith("/cas/")
            and bool(_ASSET.fullmatch(parts.path))
        )
    if parts.netloc != "mybk.hcmut.edu.vn" or method != "GET":
        return False
    if parts.path == PAGES[source] and main_document:
        return not params or (
            len(params) == 1
            and params[0][0] == "ticket"
            and bool(re.fullmatch(r"ST-[a-zA-Z0-9._-]+", params[0][1]))
        )
    return (
        not main_document
        and not params
        and not parts.path.startswith("/dkmh/")
        and (parts.path.startswith("/assets/") or "/" not in parts.path[1:])
        and bool(_ASSET.fullmatch(parts.path))
    )


def guard(
    context: BrowserContext,
    source: Source,
    redirect: Callable[[str], None],
    blocked: Callable[[str], None],
) -> None:
    def intercept(route: Route) -> None:
        req = route.request
        main = req.is_navigation_request() and req.frame.parent_frame is None
        if not permitted(req.method, req.url, source, main):
            if main:
                blocked("Navigation is outside the reviewed read-only policy.")
            route.abort()
            return
        # route.continue_() can follow a redirect without calling the handler again.
        # Disable redirects at the transport. Re-enter the guard on each allowed top-level hop.
        try:
            response = route.fetch(max_redirects=0)
        except Error:
            if main:
                blocked("The upstream navigation failed; no snapshot saved.")
            route.abort()
            return
        try:
            if 300 <= response.status < 400:
                dest = urljoin(req.url, response.headers.get("location", ""))
                if (
                    main
                    and response.status in {301, 302, 303, 307, 308}
                    and (req.method == "GET" or response.status in {301, 302, 303})
                    and response.headers.get("location")
                    and permitted("GET", dest, source, True)
                ):
                    redirect(dest)
                    route.fulfill(status=200, content_type="text/plain", body="")
                else:
                    reason = (
                        "Blocked an insecure HTTP redirect; no snapshot saved."
                        if dest.lower().startswith("http:")
                        else "Blocked an unreviewed redirect; no snapshot saved."
                    )
                    if main:
                        blocked(reason)
                    route.fulfill(status=403, content_type="text/plain", body=reason)
            else:
                # Never pass a Refresh header, preload hint or an attachment to the browser.
                headers = {
                    k: v
                    for k, v in response.headers.items()
                    if k.lower() not in {"refresh", "link", "content-disposition", "set-cookie"}
                }
                route.fulfill(response=response, headers=headers)
        finally:
            response.dispose()

    context.route("**/*", intercept)
    context.route_web_socket("**/*", lambda socket: socket.close())


_TABLES = (
    """els => els.map(t => Array.from(t.rows, r => Array.from(r.cells, c => c.innerText.trim())))"""
)


def capture(source: Source, timeout_seconds: int = 150) -> list:
    """User signs in directly. Persist only parsed whitelist fields after validation."""
    import time

    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge", headless=False)
        failures: deque[str] = deque(maxlen=1)
        try:
            context = browser.new_context(service_workers="block", accept_downloads=False)
            pending: deque[str] = deque()
            guard(context, source, pending.append, failures.append)
            page = context.new_page()
            page.goto(PORTAL + PAGES[source], wait_until="commit", timeout=20000)
            until = time.monotonic() + timeout_seconds
            while time.monotonic() < until and not page.is_closed():
                if failures:
                    raise ValueError(failures[0])
                if pending:
                    page.goto(pending.popleft(), wait_until="commit", timeout=20000)
                parts = urlsplit(page.url)
                if parts.netloc == "mybk.hcmut.edu.vn" and parts.path == PAGES[source]:
                    tables = page.locator("table:visible").evaluate_all(_TABLES)
                    if tables:
                        try:
                            records = parse_tables(tables, source)
                        except ValueError as exc:
                            if not str(exc).startswith("no identifiable"):
                                raise
                        else:
                            if records:
                                return records
                page.wait_for_timeout(350)
        except Error:
            if failures:
                raise ValueError(failures[0]) from None
            raise ValueError(
                "Browser navigation failed or was closed; no snapshot saved."
            ) from None
        finally:
            browser.close()
    raise ValueError(
        "No supported visible table before timeout. Unknown requests stayed blocked. Use a reviewed local export."
    )

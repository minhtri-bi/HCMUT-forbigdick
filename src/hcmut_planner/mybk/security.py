"""Read-only URL allowlists, path sanitization, and cookie hygiene for MyBK."""

from __future__ import annotations

import logging
import re
import time
from typing import Any
from urllib.parse import parse_qsl, urlsplit

logger = logging.getLogger(__name__)

SSO_HOST = "sso.hcmut.edu.vn"
MYBK_HOST = "mybk.hcmut.edu.vn"

URL_APP_CAS_LOGIN = "https://mybk.hcmut.edu.vn/app/login?type=cas"
URL_APP_CAS_DIRECT = (
    "https://sso.hcmut.edu.vn/cas/login"
    "?service=https%3A%2F%2Fmybk.hcmut.edu.vn%2Fapp%2Flogin%2Fcas&renew=true"
)
URL_APP_HOME = f"https://{MYBK_HOST}/app/"
URL_CTDT = "https://mybk.hcmut.edu.vn/app/sinh-vien/ket-qua-hoc-tap/chuong-trinh-dao-tao"
URL_TKB = "https://mybk.hcmut.edu.vn/app/he-thong-quan-ly/sinh-vien/tkb"
URL_EXAM_SCHEDULE = "https://mybk.hcmut.edu.vn/app/he-thong-quan-ly/sinh-vien/lich-thi"
URL_DKMH = "https://mybk.hcmut.edu.vn/dkmh/dangKyMonHocForm.action"
URL_DKMH_HOME = "https://mybk.hcmut.edu.vn/dkmh/home.action"

URL_API_STUDENT_INFO = f"https://{MYBK_HOST}/api/v1/student/get-student-info"
URL_API_SEMESTERS = f"https://{MYBK_HOST}/api/v1/semester-year/short"
URL_API_SCHEDULE = f"https://{MYBK_HOST}/api/v1/student/schedule"
URL_API_EXAMS = f"https://{MYBK_HOST}/api/thoi-khoa-bieu/lich-thi-sinh-vien/v1"
_EXAM_PATHS = frozenset(urlsplit(url).path for url in (URL_EXAM_SCHEDULE, URL_API_EXAMS))
URL_API_CTDT_INFO = (
    f"https://{MYBK_HOST}/api/share/ket-qua-hoc-tap/thong-tin-mo-ta-ctdt/v2?tuychon=VIEWONLINE"
)
URL_API_CTDT_COURSES = f"https://{MYBK_HOST}/api/share/ket-qua-hoc-tap/danh-sach-mon-hoc-ctdt/v2"
URL_API_CTDT_GRADES = (
    f"https://{MYBK_HOST}/api/share/ket-qua-hoc-tap/danh-sach-diem-hoc-ky-mon-hoc/v2"
    "?tuychon=BANGDIEM_MONHOC"
)
URL_API_CTDT_GRADES_TERMS = (
    f"https://{MYBK_HOST}/api/share/ket-qua-hoc-tap/danh-sach-diem-hoc-ky-mon-hoc/v2"
    "?tuychon=BANGDIEM_HOCKY"
)

_SPA_MUTATION_KEYWORDS = (
    "dangky",
    "dang-ky",
    "register",
    "huy",
    "xoa",
    "delete",
    "remove",
    "save",
    "submit",
    "update",
    "create",
    "edit",
    "drop",
    "swap",
    "doi-nhom",
    "doinhom",
    "chon",
    "hieuchinh",
)
_SAFE_FONT_HOSTS = frozenset({"fonts.googleapis.com", "fonts.gstatic.com"})

ALLOWED_DKMH_GET: frozenset[str] = frozenset(
    {
        "/dkmh/dangKyMonHocForm.action",
        "/dkmh/home.action",
    }
)
ALLOWED_DKMH_POST: frozenset[str] = frozenset(
    {
        "/dkmh/ketQuaDangKyView.action",
        "/dkmh/getDanhSachDotDK.action",
        "/dkmh/getLichDangKy.action",
        "/dkmh/getDanhSachMonHocDangKy.action",
        "/dkmh/getKetQuaDangKy.action",
        "/dkmh/searchMonHocDangKy.action",
        "/dkmh/getThongTinNhomLopMonHoc.action",
        "/dkmh/getAAOUrl.action",
    }
)
# Dedicated non-PII allowlists for the Ephemeral Observer (ZERO PII, ZERO mutations).
OBSERVER_ALLOWED_DKMH_POST: frozenset[str] = frozenset(
    {
        "/dkmh/getDanhSachDotDK.action",
        "/dkmh/searchMonHocDangKy.action",
        "/dkmh/getThongTinNhomLopMonHoc.action",
    }
)
OBSERVER_ALLOWED_DKMH_GET: frozenset[str] = frozenset(
    {
        "/dkmh/home.action",
    }
)
ALLOWED_MYBK_APP_GET: frozenset[str] = frozenset(
    {
        "/app",
        "/app/",
        "/app/login",
        "/app/login/cas",
        "/app/sinh-vien/ket-qua-hoc-tap/chuong-trinh-dao-tao",
        "/app/he-thong-quan-ly/sinh-vien/tkb",
        urlsplit(URL_EXAM_SCHEDULE).path,
    }
)
ALLOWED_MYBK_API_GET: frozenset[str] = frozenset(
    {
        "/api/v1/student/get-student-info",
        "/api/v1/semester-year/short",
        "/api/v1/student/schedule",
        urlsplit(URL_API_EXAMS).path,
    }
)
ALLOWED_MYBK_API_POST: frozenset[str] = frozenset(
    {
        "/api/share/ket-qua-hoc-tap/thong-tin-mo-ta-ctdt/v2",
        "/api/share/ket-qua-hoc-tap/danh-sach-mon-hoc-ctdt/v2",
        "/api/share/ket-qua-hoc-tap/danh-sach-diem-hoc-ky-mon-hoc/v2",
    }
)
_STATIC_EXT = (
    ".js",
    ".css",
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".ico",
    ".svg",
    ".woff",
    ".woff2",
    ".ttf",
    ".map",
)
_COURSE_CODE_RE = re.compile(r"\b([A-Z]{2}\d{3}[0-9A-Z])\b")
_CTDT_OR_GRADE_CODE_RE = re.compile(
    r"\b([A-Z]{2}\d{3}[0-9A-Z]|ENG_G[CTE](?:_\d+)?|ENG_B[12]|JPN_(?:GC|N[23])|FRA_(?:GC|B1)|CNTT[A-Z0-9_]*|MOS(?:_[A-Z0-9]+)?)\b"
)
_CTDT_ENGLISH_CODES: frozenset[str] = frozenset({"LA1003", "LA1005", "LA1007", "LA1009"})
_PASSED_GRADE_LETTERS: frozenset[str] = frozenset(
    {"A+", "A", "B+", "B", "C+", "C", "D+", "D", "MT", "DT"}
)


_TRAILING_JSESSIONID_RE = re.compile(r";jsessionid=[A-Za-z0-9._-]+$", re.IGNORECASE)
_FORBIDDEN_ENCODED_PATH_RE = re.compile(
    r"%(?:2e|2f|5c|3b|0[0-9a-f]|1[0-9a-f]|7f)",
    re.IGNORECASE,
)


def _normalize_and_validate_path(raw_path: str) -> str | None:
    """Validate and normalize a URL path for strict read-only policy enforcement.

    Rejects path traversal (``..``), backslashes, duplicate slashes, ASCII control characters,
    encoded traversal/separator escapes (``%2e``, ``%2f``, ``%5c``, ``%3b``, control bytes),
    and any matrix parameter other than a single trailing ``;jsessionid=...`` at path end.
    """
    if not isinstance(raw_path, str):
        return None
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw_path):
        return None
    if "\\" in raw_path or "//" in raw_path or ".." in raw_path:
        return None
    if _FORBIDDEN_ENCODED_PATH_RE.search(raw_path):
        return None
    clean_path = _TRAILING_JSESSIONID_RE.sub("", raw_path)
    if ";" in clean_path:
        return None
    if any(seg in {".", ".."} for seg in clean_path.split("/")):
        return None
    return clean_path


def _sanitize_path_for_log(url: str) -> str:
    """Format a URL's path with matrix parameters (e.g. ``;jsessionid=``) and control chars stripped."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return "<invalid-url>"
    safe_path = (parts.path or "/").split(";", 1)[0]
    safe_path = "".join(ch for ch in safe_path if ord(ch) >= 0x20 and ord(ch) != 0x7F)
    return safe_path or "/"


def _sanitize_url_for_log(url: str) -> str:
    """Format a URL as ``host + path`` with query string, fragment, and matrix params stripped."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return "<invalid-url>"
    host = (parts.hostname or "").lower()
    safe_path = (parts.path or "/").split(";", 1)[0]
    safe_path = "".join(ch for ch in safe_path if ord(ch) >= 0x20 and ord(ch) != 0x7F)
    if host:
        return f"{host}{safe_path}"
    return safe_path or "<unknown>"


def _is_hcmut_url_host(host: str) -> bool:
    """Return True strictly for valid URL hostnames on ``hcmut.edu.vn`` (no leading/trailing dot)."""
    clean = host.strip().lower()
    if not clean or clean.startswith(".") or clean.endswith(".") or ".." in clean:
        return False
    return clean == "hcmut.edu.vn" or clean.endswith(".hcmut.edu.vn")


def _is_safe_cas_service_url(raw_service: str) -> bool:
    """Validate a CAS ``service=`` / ``url=`` parameter against open-redirect & CRLF attacks."""
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw_service):
        return False
    if raw_service != raw_service.strip():
        return False
    if "\\" in raw_service or raw_service.startswith("//"):
        return False
    try:
        svc = urlsplit(raw_service)
    except ValueError:
        return False
    if svc.scheme or svc.netloc:
        if svc.scheme != "https":
            return False
        if svc.username is not None or svc.password is not None:
            return False
        try:
            svc_port = svc.port
        except ValueError:
            return False
        if svc_port not in (None, 443):
            return False
        if not _is_hcmut_url_host(svc.hostname or ""):
            return False
    return True


def is_request_allowed_readonly(method: str, url: str) -> bool:
    """Exact positive read-only policy for MyBK SSO, SPA (CTĐT/TKB), and DKMH."""
    if not isinstance(url, str) or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in url):
        return False
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    if parts.scheme != "https":
        return False
    try:
        port = parts.port
    except ValueError:
        return False
    if port not in (None, 443):
        return False
    host = (parts.hostname or "").lower()
    m = method.upper()
    clean_path = _normalize_and_validate_path(parts.path)
    if clean_path is None:
        return False
    low_path = clean_path.lower()

    # 1. HCMUT CAS SSO login & /cas/* (block external open-redirect service=/url= targets)
    if host == SSO_HOST:
        if parts.query:
            for qk, qv in parse_qsl(parts.query, keep_blank_values=True):
                if qk.lower() in {"service", "url"} and qv and not _is_safe_cas_service_url(qv):
                    return False
        if clean_path == "/cas/login" and m in {"GET", "POST"}:
            return True
        return m == "GET" and clean_path.startswith("/cas/")

    # 2. MyBK Portal (SPA + DKMH)
    if host != MYBK_HOST:
        # Allow safe Google Fonts CDN GETs and static assets hosted on official *.hcmut.edu.vn
        # subdomains only; NEVER allow arbitrary external third-party hosts by extension alone.
        return m == "GET" and (
            host in _SAFE_FONT_HOSTS
            or (_is_hcmut_cookie_domain(host) and low_path.endswith(_STATIC_EXT))
        )

    # 2a. Strict positive allowlist for /dkmh/ (NEVER relaxed, case-insensitive match)
    if "/dkmh/" in low_path or low_path.startswith("/dkmh"):
        if m == "GET":
            return clean_path in ALLOWED_DKMH_GET or low_path.endswith(_STATIC_EXT)
        if m == "POST":
            return clean_path in ALLOWED_DKMH_POST
        return False

    if clean_path in _EXAM_PATHS:
        return m == "GET"

    # 2b. MyBK Student Portal SPA (/app/, /api/): GET/HEAD/OPTIONS always allowed;
    # POST allowed ONLY on read-only /app/ or /api/ endpoints with zero mutation verbs.
    if m in {"GET", "HEAD", "OPTIONS"}:
        return True
    if m == "POST" and clean_path.startswith(("/app/", "/api/")):
        return not any(kw in low_path for kw in _SPA_MUTATION_KEYWORDS)
    return False


_SESSION_EXPIRED_MSG = "SESSION_EXPIRED: Phiên MyBK đã hết hạn, vui lòng đăng nhập lại."


def _is_hcmut_cookie_domain(domain: str) -> bool:
    clean = domain.strip().lstrip(".").lower()
    return clean == "hcmut.edu.vn" or clean.endswith(".hcmut.edu.vn")


def has_valid_mybk_cookies(storage_state: Any, now: float | None = None) -> bool:
    """Return True if RAM storage_state contains at least one unexpired MyBK/HCMUT cookie."""
    if not isinstance(storage_state, dict):
        return False
    cookies = storage_state.get("cookies")
    if not isinstance(cookies, list) or not cookies:
        return False
    now_ts = time.time() if now is None else float(now)
    for item in cookies:
        if not isinstance(item, dict):
            continue
        name = item.get("name")
        value = item.get("value")
        if not isinstance(name, str) or not name.strip():
            continue
        if not isinstance(value, str) or not value.strip():
            continue
        expires = item.get("expires")
        if (
            isinstance(expires, (int, float))
            and not isinstance(expires, bool)
            and expires > 0
            and expires <= now_ts
        ):
            continue
        domain = item.get("domain")
        if isinstance(domain, str) and domain.strip() and not _is_hcmut_cookie_domain(domain):
            continue
        return True
    return False


def sanitize_playwright_storage_state(
    storage_state: dict[str, Any] | None,
    now: float | None = None,
) -> dict[str, Any]:
    """Normalize a RAM storage_state dict so Playwright ``new_context`` accepts every cookie safely."""
    if not isinstance(storage_state, dict):
        return {"cookies": [], "origins": []}
    now_ts = time.time() if now is None else float(now)
    raw_origins = storage_state.get("origins")
    origins: list[Any] = list(raw_origins) if isinstance(raw_origins, list) else []
    raw_cookies = storage_state.get("cookies")
    if not isinstance(raw_cookies, list):
        return {"cookies": [], "origins": origins}

    clean_cookies: list[dict[str, Any]] = []
    valid_same_site = {"Strict", "Lax", "None"}
    for item in raw_cookies:
        if not isinstance(item, dict):
            continue
        name = item.get("name")
        value = item.get("value")
        if not isinstance(name, str) or not name.strip():
            continue
        if not isinstance(value, str) or not value.strip():
            continue
        raw_dom = str(item.get("domain") or "").strip()
        if raw_dom and not _is_hcmut_cookie_domain(raw_dom):
            continue
        dom = raw_dom or MYBK_HOST
        path = str(item.get("path") or "").strip() or "/"
        raw_exp = item.get("expires")
        if isinstance(raw_exp, (int, float)) and not isinstance(raw_exp, bool) and raw_exp > 0:
            if raw_exp <= now_ts:
                continue
            expires: float | int = float(raw_exp)
        else:
            expires = -1
        raw_same_site = item.get("sameSite")
        same_site = (
            raw_same_site
            if isinstance(raw_same_site, str) and raw_same_site in valid_same_site
            else "Lax"
        )
        clean_cookies.append(
            {
                "name": name.strip(),
                "value": value,
                "domain": dom,
                "path": path,
                "expires": expires,
                "httpOnly": bool(item.get("httpOnly", False)),
                "secure": bool(item.get("secure", False)),
                "sameSite": same_site,
            }
        )
    return {"cookies": clean_cookies, "origins": origins}


def _is_http_client_request_allowed(method: str, url: str) -> bool:
    """Strict read-only gate for the stdlib HTTP client (exact positive allowlist)."""
    if not is_request_allowed_readonly(method, url):
        return False
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    if parts.scheme != "https":
        return False
    if parts.port not in (None, 443):
        return False
    host = (parts.hostname or "").lower()
    m = method.upper()
    clean_path = _normalize_and_validate_path(parts.path)
    if clean_path is None:
        return False
    low_path = clean_path.lower()
    if host == SSO_HOST:
        if clean_path == "/cas/login" and m in {"GET", "POST"}:
            return True
        return m == "GET" and clean_path.startswith("/cas/")
    if host != MYBK_HOST:
        return False
    if "/dkmh/" in low_path or low_path.startswith("/dkmh"):
        if m == "GET":
            return clean_path in ALLOWED_DKMH_GET
        if m == "POST":
            return clean_path in ALLOWED_DKMH_POST
        return False
    if clean_path == "/app" or clean_path.startswith("/app/"):
        if m != "GET":
            return False
        return not any(kw in low_path for kw in _SPA_MUTATION_KEYWORDS)
    if clean_path == "/my/homeSSO.action":
        return m == "GET"
    if clean_path.startswith("/api/"):
        if m == "GET":
            return clean_path in ALLOWED_MYBK_API_GET
        if m == "POST":
            return clean_path in ALLOWED_MYBK_API_POST
        return False
    return False


def is_allowed_observer_request(method: str, url: str) -> bool:
    """Ultra-strict non-PII positive allowlist for the Ephemeral Seat Observer.

    Permits ONLY:
    - HTTPS ``POST`` to the 3 non-PII public section lookup endpoints on ``mybk.hcmut.edu.vn``
      in ``OBSERVER_ALLOWED_DKMH_POST``;
    - HTTPS ``GET`` to ``/dkmh/home.action`` (``OBSERVER_ALLOWED_DKMH_GET``) strictly to prime
      Struts2 and discover dynamic ``hocKyId`` values.
    Hard-blocks ALL personal/PII endpoints (``/api/*``, ``/app/*``, ``getKetQuaDangKy``,
    ``ketQuaDangKyView``, ``getLichDangKy``, ``dangKyMonHocForm``, ``/cas/*``) and ALL mutations.
    """
    if not isinstance(url, str) or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in url):
        return False
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    if parts.scheme != "https":
        return False
    if parts.port not in (None, 443):
        return False
    if parts.username is not None or parts.password is not None:
        return False
    if (parts.hostname or "").lower() != MYBK_HOST:
        return False
    m = method.upper()
    clean_path = _normalize_and_validate_path(parts.path)
    if clean_path is None:
        return False
    if m == "POST":
        # Exact 3-action positive allowlist is strictly tighter than any blocklist and avoids
        # false-blocking the official read-only lookup `/dkmh/searchMonHocDangKy.action`.
        return clean_path in OBSERVER_ALLOWED_DKMH_POST
    if m == "GET":
        return clean_path in OBSERVER_ALLOWED_DKMH_GET
    return False

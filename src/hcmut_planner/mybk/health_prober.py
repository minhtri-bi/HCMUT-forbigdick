"""Unauthenticated, strictly read-only MyBK DKMH + SSO HTTP prober and health state machine.

Handles Layer 4 portal probing (zero cookies, zero credentials, non-redirecting HTTPS GET),
body/redirect classification, 5-state health evaluation, 2-tier UTC+7 polling cadence
(baseline vs peak + CHALLENGE exponential backoff), and health transition/streak tracking.
"""

from __future__ import annotations

import html
import logging
import math
import random
import re
import ssl
import time
import unicodedata
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Literal
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener

from ..domain.text import facade_override

logger = logging.getLogger(__name__)

VN_TZ = timezone(timedelta(hours=7))

DKMH_PROBE_URL = "https://mybk.hcmut.edu.vn/dkmh/home.action"
DEFAULT_SSO_PROBE_URL = (
    "https://sso.hcmut.edu.vn/cas/login?"
    "service=https%3A%2F%2Fmybk.hcmut.edu.vn%2Fdkmh%2Fhome.action"
)
USER_AGENT = "BKPlan-MyBK-HealthMonitor/1.0 (+read-only)"

ALLOWED_PROBE_HOSTS = frozenset({"mybk.hcmut.edu.vn", "sso.hcmut.edu.vn"})
MAX_BODY_BYTES = 32_768
DEFAULT_TIMEOUT_SECONDS = 10.0
DEFAULT_SLOW_THRESHOLD_MS = 5000
MIN_POLL_INTERVAL_SECONDS = 10.0
CHECK_NOW_COOLDOWN_SECONDS = 12.0

DEFAULT_PEAK_START = "2026-12-08T09:00:00+07:00"
DEFAULT_PEAK_END = "2026-12-15T15:00:00+07:00"
DEFAULT_TARGET_OPEN = "2026-12-08T10:00:00+07:00"

MonitorStatus = Literal["INIT", "UP", "SLOW", "DKMH_OK_SSO_DOWN", "DOWN", "CHALLENGE"]
MonitorMode = Literal["peak", "baseline", "backoff", "disabled"]

_UNHEALTHY_REDIRECT_RE = re.compile(
    r"busy|overload|quatai|qua[-_]?tai|wait|closed|dong|error|maint",
    re.IGNORECASE,
)
_EXPECTED_DKMH_REDIRECT_FILE_RE = re.compile(
    r"^(?:|home|index|login|ssologin|sso|dangkymonhocform|dkmh)(?:\.[a-z0-9]+)?\Z",
    re.IGNORECASE | re.ASCII,
)

CHALLENGE_PATTERNS: tuple[str, ...] = (
    "verify you are human",
    "cf-turnstile",
    "challenge-platform",
    "just a moment",
    "hcaptcha",
    "g-recaptcha",
    "too many requests",
    "rate limit",
)

OVERLOAD_PATTERNS: tuple[str, ...] = (
    "he thong dkmh dang dong",
    "dkmh dang dong",
    "he thong dang dong",
    "he thong dkmh dang qua tai",
    "he thong dang qua tai",
    "he thong dang bao tri",
    "dang bao tri he thong",
    "he thong tam dong",
    "tam ngung phuc vu",
    "qua nhieu nguoi truy cap",
    "system is overloaded",
    "temporarily unavailable",
)

_OVERLOAD_WAIT_RE = re.compile(
    r"vui\s+long\s+cho\s+\d+\s*giay(?:\s+roi\s+thu\s+lai)?",
    re.ASCII,
)

SERVER_ERROR_PATTERNS: tuple[str, ...] = (
    "502 bad gateway",
    "503 service",
    "504 gateway",
    "http status 500",
    "internal server error",
    "service unavailable",
    "under maintenance",
    "apache tomcat",
)

_USABLE_STATUSES = frozenset({"UP", "SLOW", "DKMH_OK_SSO_DOWN"})


def _resolve_monitor_override[T](name: str, default: T) -> T:
    """Resolve runtime monkeypatch from either ``mybk.monitor`` or legacy ``mybk_monitor``."""
    val = facade_override("hcmut_planner.mybk.monitor", name, default)
    if val is not default:
        return val
    return facade_override("hcmut_planner.mybk_monitor", name, default)


class _NoRedirectHandler(HTTPRedirectHandler):
    """Stop urllib from following 3xx redirects so the probe can inspect Location safely."""

    def redirect_request(
        self,
        req: Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> Request | None:
        return None


@dataclass(frozen=True)
class ProbeResult:
    reachable: bool
    status_code: int
    latency_ms: int
    location: str = ""
    body_class: str = "CLEAN"
    error: str = ""


@dataclass(frozen=True)
class HealthEvaluation:
    status: MonitorStatus
    summary: str
    advice: str
    latency_ms: int | None
    dkmh: dict[str, Any]
    sso: dict[str, Any]


@dataclass(frozen=True)
class HealthTransitionOutcome:
    """Result of applying one ``HealthEvaluation`` to ``HealthStateMachine``."""

    prev_status: MonitorStatus
    new_status: MonitorStatus
    prev_down_streak: int
    up_streak: int
    next_delay: float
    next_mode: MonitorMode


def _fold_vn_ascii(text: str) -> str:
    """Unescape HTML entities, fold Vietnamese diacritics/casing, and collapse whitespace."""
    unescaped = html.unescape(text)
    folded = unescaped.replace("đ", "d").replace("Đ", "D")
    decomposed = unicodedata.normalize("NFKD", folded)
    ascii_lower = "".join(ch for ch in decomposed if not unicodedata.combining(ch)).lower()
    return " ".join(ascii_lower.split())


def classify_body(snippet: str) -> str:
    """Classify response snippet into CLEAN, CHALLENGE, OVERLOAD, or SERVER_ERROR."""
    if not snippet:
        return "CLEAN"
    folded = _fold_vn_ascii(snippet)
    for pattern in CHALLENGE_PATTERNS:
        if pattern in folded:
            return "CHALLENGE"
    for pattern in OVERLOAD_PATTERNS:
        if pattern in folded:
            return "OVERLOAD"
    if _OVERLOAD_WAIT_RE.search(folded):
        return "OVERLOAD"
    for pattern in SERVER_ERROR_PATTERNS:
        if pattern in folded:
            return "SERVER_ERROR"
    return "CLEAN"


def parse_vn_datetime(raw: str, fallback: str) -> datetime:
    """Parse an ISO-8601 datetime string in UTC+7 (Asia/Ho_Chi_Minh), falling back safely."""
    for candidate in (raw.strip(), fallback.strip()):
        if not candidate:
            continue
        try:
            dt = datetime.fromisoformat(candidate)
        except ValueError:
            continue
        if dt.tzinfo is None:
            return dt.replace(tzinfo=VN_TZ)
        return dt.astimezone(VN_TZ)
    return datetime.fromisoformat(DEFAULT_PEAK_START).astimezone(VN_TZ)


def _is_allowed_probe_url(url: str) -> bool:
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    host = (parts.hostname or "").lower()
    return parts.scheme == "https" and host in ALLOWED_PROBE_HOSTS and parts.port in (None, 443)


def probe_single(url: str, timeout_sec: float = DEFAULT_TIMEOUT_SECONDS) -> ProbeResult:
    """Issue one unauthenticated, zero-cookie, non-redirecting HTTPS GET probe."""
    if not _is_allowed_probe_url(url):
        return ProbeResult(
            reachable=False,
            status_code=0,
            latency_ms=0,
            body_class="ERROR",
            error="Blocked probe URL outside HCMUT MyBK/SSO allowlist",
        )
    opener = _resolve_monitor_override("build_opener", build_opener)(
        _NoRedirectHandler(),
        HTTPSHandler(context=ssl.create_default_context()),
    )
    req = Request(
        url,
        method="GET",
        headers={
            "User-Agent": USER_AGENT,
            "Cache-Control": "no-cache",
            "Pragma": "no-cache",
        },
    )
    started = time.perf_counter()
    try:
        with opener.open(req, timeout=timeout_sec) as resp:
            status = int(getattr(resp, "status", 200) or 200)
            location = str(resp.headers.get("Location", "") or "")
            snippet = ""
            if status in (200, 403, 429) or status >= 500:
                snippet = resp.read(MAX_BODY_BYTES).decode("utf-8", errors="replace")
            elapsed_ms = max(1, int((time.perf_counter() - started) * 1000))
            return ProbeResult(
                reachable=True,
                status_code=status,
                latency_ms=elapsed_ms,
                location=location,
                body_class=classify_body(snippet),
            )
    except HTTPError as exc:
        status = int(exc.code)
        location = str(exc.headers.get("Location", "") or "") if exc.headers else ""
        snippet = ""
        try:
            if status in (200, 403, 429) or status >= 500:
                snippet = exc.read(MAX_BODY_BYTES).decode("utf-8", errors="replace")
        finally:
            exc.close()
        elapsed_ms = max(1, int((time.perf_counter() - started) * 1000))
        return ProbeResult(
            reachable=True,
            status_code=status,
            latency_ms=elapsed_ms,
            location=location,
            body_class=classify_body(snippet),
        )
    except TimeoutError:
        elapsed_ms = max(1, int((time.perf_counter() - started) * 1000))
        return ProbeResult(
            reachable=False,
            status_code=0,
            latency_ms=elapsed_ms,
            body_class="ERROR",
            error=f"Timeout after {int(timeout_sec)}s",
        )
    except URLError as exc:
        elapsed_ms = max(1, int((time.perf_counter() - started) * 1000))
        reason = exc.reason
        logger.debug("MyBK probe URLError (%s): %s", type(reason).__name__, reason)
        if isinstance(reason, TimeoutError):
            msg = f"Timeout after {int(timeout_sec)}s"
        elif isinstance(reason, ssl.SSLError):
            msg = "Lỗi chứng chỉ TLS/SSL"
        elif isinstance(reason, ConnectionRefusedError):
            msg = "Máy chủ từ chối kết nối"
        elif isinstance(reason, ConnectionResetError):
            msg = "Kết nối bị ngắt đột ngột"
        else:
            msg = "Lỗi kết nối mạng"
        return ProbeResult(
            reachable=False,
            status_code=0,
            latency_ms=elapsed_ms,
            body_class="ERROR",
            error=msg,
        )
    except OSError as exc:
        elapsed_ms = max(1, int((time.perf_counter() - started) * 1000))
        logger.debug("MyBK probe OSError (%s): %s", type(exc).__name__, exc)
        msg = (
            f"Timeout after {int(timeout_sec)}s"
            if isinstance(exc, TimeoutError)
            else "Lỗi kết nối mạng"
        )
        return ProbeResult(
            reachable=False,
            status_code=0,
            latency_ms=elapsed_ms,
            body_class="ERROR",
            error=msg,
        )


def _portal_dict(
    *,
    ok: bool | None,
    http_status: int | None,
    latency_ms: int | None,
    detail: str,
) -> dict[str, Any]:
    return {
        "ok": ok,
        "http_status": http_status,
        "latency_ms": latency_ms,
        "detail": detail,
    }


def _classify_dkmh_redirect(location: str) -> tuple[Literal["sso", "dkmh", "unhealthy"], str]:
    """Validate a 3xx ``Location`` header from ``/dkmh/home.action`` strictly against expected paths."""
    raw = str(location or "").strip()
    if not raw:
        return "unhealthy", ""
    try:
        resolved = urljoin(DKMH_PROBE_URL, raw)
        parts = urlsplit(resolved)
    except ValueError:
        return "unhealthy", ""
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or parts.port not in (None, 443):
        return "unhealthy", ""
    if _UNHEALTHY_REDIRECT_RE.search(parts.path or "") or _UNHEALTHY_REDIRECT_RE.search(
        parts.query or ""
    ):
        return "unhealthy", ""
    path_clean = (parts.path or "").split(";", 1)[0]
    path_lower = path_clean.lower()
    if host == "sso.hcmut.edu.vn":
        if path_lower.startswith(("/cas/", "/login")) or path_lower == "/":
            return "sso", resolved
        return "unhealthy", ""
    if host == "mybk.hcmut.edu.vn":
        if path_lower.startswith("/dkmh/"):
            rest = path_clean[len("/dkmh/") :]
            if "/" not in rest and _EXPECTED_DKMH_REDIRECT_FILE_RE.fullmatch(rest):
                return "dkmh", resolved
        return "unhealthy", ""
    return "unhealthy", ""


def evaluate_health(
    dkmh: ProbeResult,
    sso: ProbeResult | None,
    *,
    slow_threshold_ms: int = DEFAULT_SLOW_THRESHOLD_MS,
) -> HealthEvaluation:
    """Evaluate two-stage DKMH + SSO probe results into the 5-state health matrix."""
    if not dkmh.reachable:
        dkmh_info = _portal_dict(
            ok=False,
            http_status=None,
            latency_ms=None,
            detail=dkmh.error or "Không kết nối được",
        )
        sso_info = _portal_dict(
            ok=None, http_status=None, latency_ms=None, detail="Chưa đo (ĐKMH lỗi)"
        )
        return HealthEvaluation(
            status="DOWN",
            summary=f"Cổng ĐKMH không phản hồi ({dkmh.error or 'timeout'})",
            advice="MyBK ĐKMH đang quá tải hoặc bảo trì. Bật báo chuông và đợi web hồi phục.",
            latency_ms=None,
            dkmh=dkmh_info,
            sso=sso_info,
        )

    if dkmh.status_code in (403, 429) or dkmh.body_class == "CHALLENGE":
        dkmh_info = _portal_dict(
            ok=False,
            http_status=dkmh.status_code,
            latency_ms=dkmh.latency_ms,
            detail=f"HTTP {dkmh.status_code} ({dkmh.body_class})",
        )
        sso_info = _portal_dict(ok=None, http_status=None, latency_ms=None, detail="Tạm giãn nhịp")
        return HealthEvaluation(
            status="CHALLENGE",
            summary=f"MyBK đang giới hạn truy cập (HTTP {dkmh.status_code}) — tự giãn nhịp kiểm tra",
            advice="Hệ thống đang kích hoạt chống quá tải/rate-limit. Giữ nguyên tab trình duyệt và không F5 liên tục.",
            latency_ms=dkmh.latency_ms,
            dkmh=dkmh_info,
            sso=sso_info,
        )

    if dkmh.body_class == "OVERLOAD":
        dkmh_info = _portal_dict(
            ok=False,
            http_status=dkmh.status_code,
            latency_ms=dkmh.latency_ms,
            detail=f"HTTP {dkmh.status_code} (ĐKMH đang đông)",
        )
        sso_info = _portal_dict(
            ok=None, http_status=None, latency_ms=None, detail="Chưa đo (ĐKMH đang đông)"
        )
        return HealthEvaluation(
            status="DOWN",
            summary=f"Cổng ĐKMH đang đông / quá tải (HTTP {dkmh.status_code})",
            advice="MyBK đang giới hạn truy cập ('Hệ thống ĐKMH đang đông, vui lòng chờ thử lại'). Bật chuông hoặc báo Discord để nhận thông báo khi cổng mở lại.",
            latency_ms=dkmh.latency_ms,
            dkmh=dkmh_info,
            sso=sso_info,
        )

    if dkmh.status_code >= 500 or dkmh.body_class == "SERVER_ERROR":
        dkmh_info = _portal_dict(
            ok=False,
            http_status=dkmh.status_code,
            latency_ms=dkmh.latency_ms,
            detail=f"HTTP {dkmh.status_code} ({dkmh.body_class})",
        )
        sso_info = _portal_dict(
            ok=None, http_status=None, latency_ms=None, detail="Chưa đo (ĐKMH lỗi)"
        )
        return HealthEvaluation(
            status="DOWN",
            summary=f"Cổng ĐKMH gặp lỗi máy chủ (HTTP {dkmh.status_code})",
            advice="MyBK ĐKMH đang trả lỗi 5xx/bảo trì. Đợi nhịp kiểm tra tiếp theo hoặc bật chuông báo hồi phục.",
            latency_ms=dkmh.latency_ms,
            dkmh=dkmh_info,
            sso=sso_info,
        )

    if dkmh.status_code in (301, 302, 303, 307, 308):
        redir_kind, _redir_url = _classify_dkmh_redirect(dkmh.location)
        if redir_kind == "unhealthy":
            dkmh_info = _portal_dict(
                ok=False,
                http_status=dkmh.status_code,
                latency_ms=dkmh.latency_ms,
                detail="Chuyển hướng trang bận/bảo trì hoặc đích bất thường",
            )
            sso_info = _portal_dict(ok=None, http_status=None, latency_ms=None, detail="Chưa đo")
            return HealthEvaluation(
                status="DOWN",
                summary="Cổng ĐKMH đang chuyển hướng sang trang bận/bảo trì",
                advice="MyBK đang quá tải, bảo trì hoặc tạm đóng cổng. Bật chuông báo để nhận thông báo khi mở lại.",
                latency_ms=dkmh.latency_ms,
                dkmh=dkmh_info,
                sso=sso_info,
            )
        dkmh_detail = (
            f"HTTP {dkmh.status_code} → SSO" if redir_kind == "sso" else f"HTTP {dkmh.status_code}"
        )
    elif dkmh.status_code == 200:
        dkmh_detail = "HTTP 200 OK"
    else:
        dkmh_info = _portal_dict(
            ok=False,
            http_status=dkmh.status_code,
            latency_ms=dkmh.latency_ms,
            detail=f"HTTP {dkmh.status_code}",
        )
        sso_info = _portal_dict(ok=None, http_status=None, latency_ms=None, detail="Chưa đo")
        return HealthEvaluation(
            status="DOWN",
            summary=f"Cổng ĐKMH trả mã bất thường (HTTP {dkmh.status_code})",
            advice="Cổng ĐKMH chưa sẵn sàng. Chờ nhịp kiểm tra tiếp theo.",
            latency_ms=dkmh.latency_ms,
            dkmh=dkmh_info,
            sso=sso_info,
        )

    dkmh_info = _portal_dict(
        ok=True,
        http_status=dkmh.status_code,
        latency_ms=dkmh.latency_ms,
        detail=dkmh_detail,
    )

    if sso is not None:
        if not sso.reachable:
            sso_info = _portal_dict(
                ok=False,
                http_status=None,
                latency_ms=None,
                detail=sso.error or "Không kết nối được",
            )
            return HealthEvaluation(
                status="DKMH_OK_SSO_DOWN",
                summary=f"ĐKMH phản hồi ({dkmh.latency_ms}ms) · SSO CAS không phản hồi",
                advice="Cổng ĐKMH vẫn sống! Nếu bạn đã đăng nhập MyBK từ trước, hãy F5 tab ĐKMH đang mở để đăng ký ngay.",
                latency_ms=dkmh.latency_ms,
                dkmh=dkmh_info,
                sso=sso_info,
            )
        if sso.status_code in (403, 429) or sso.body_class == "CHALLENGE":
            sso_info = _portal_dict(
                ok=False,
                http_status=sso.status_code,
                latency_ms=sso.latency_ms,
                detail=f"HTTP {sso.status_code} ({sso.body_class})",
            )
            return HealthEvaluation(
                status="CHALLENGE",
                summary=f"SSO CAS đang giới hạn truy cập (HTTP {sso.status_code}) — tự giãn nhịp",
                advice="SSO đang bật giới hạn tần suất. Tránh đăng nhập lại dồn dập; nếu đã vào ĐKMH thì giữ nguyên tab.",
                latency_ms=max(dkmh.latency_ms, sso.latency_ms),
                dkmh=dkmh_info,
                sso=sso_info,
            )
        if (
            sso.status_code >= 500
            or sso.body_class in {"SERVER_ERROR", "OVERLOAD"}
            or sso.status_code != 200
        ):
            sso_info = _portal_dict(
                ok=False,
                http_status=sso.status_code,
                latency_ms=sso.latency_ms,
                detail=f"HTTP {sso.status_code}",
            )
            return HealthEvaluation(
                status="DKMH_OK_SSO_DOWN",
                summary=f"ĐKMH ổn định ({dkmh.latency_ms}ms) · SSO CAS lỗi HTTP {sso.status_code}",
                advice="Cổng ĐKMH vẫn hoạt động! Nếu bạn đã đăng nhập trước giờ mở đợt, chỉ cần tải lại tab ĐKMH hiện có.",
                latency_ms=dkmh.latency_ms,
                dkmh=dkmh_info,
                sso=sso_info,
            )

        sso_info = _portal_dict(
            ok=True,
            http_status=sso.status_code,
            latency_ms=sso.latency_ms,
            detail="HTTP 200 OK",
        )
        max_ms = max(dkmh.latency_ms, sso.latency_ms)
        if max_ms > slow_threshold_ms:
            return HealthEvaluation(
                status="SLOW",
                summary=f"MyBK đang chậm (ĐKMH {dkmh.latency_ms}ms · SSO {sso.latency_ms}ms)",
                advice="Hệ thống đang chịu tải cao nhưng vẫn vào được. Nên đăng nhập sẵn và thao tác từng bước, tránh bấm trùng.",
                latency_ms=max_ms,
                dkmh=dkmh_info,
                sso=sso_info,
            )
        return HealthEvaluation(
            status="UP",
            summary=f"MyBK ổn định (ĐKMH {dkmh.latency_ms}ms · SSO {sso.latency_ms}ms)",
            advice="Cả cổng ĐKMH và SSO CAS đều phản hồi tốt — sẵn sàng đăng nhập & quét dữ liệu.",
            latency_ms=max_ms,
            dkmh=dkmh_info,
            sso=sso_info,
        )

    sso_info = _portal_dict(ok=None, http_status=None, latency_ms=None, detail="Không cần kiểm tra")
    if dkmh.latency_ms > slow_threshold_ms:
        return HealthEvaluation(
            status="SLOW",
            summary=f"Cổng ĐKMH phản hồi chậm ({dkmh.latency_ms}ms)",
            advice="ĐKMH đang tải chậm nhưng vẫn phản hồi. Giữ tab ổn định và kiên nhẫn chờ tải.",
            latency_ms=dkmh.latency_ms,
            dkmh=dkmh_info,
            sso=sso_info,
        )
    return HealthEvaluation(
        status="UP",
        summary=f"Cổng ĐKMH ổn định ({dkmh.latency_ms}ms)",
        advice="Cổng ĐKMH phản hồi tốt — sẵn sàng thao tác.",
        latency_ms=dkmh.latency_ms,
        dkmh=dkmh_info,
        sso=sso_info,
    )


def run_two_stage_probe(
    *,
    probe_fn: Callable[[str, float], ProbeResult] = probe_single,
    timeout_sec: float = DEFAULT_TIMEOUT_SECONDS,
    slow_threshold_ms: int = DEFAULT_SLOW_THRESHOLD_MS,
) -> HealthEvaluation:
    """Probe DKMH first; if DKMH is healthy/redirecting cleanly, also probe SSO CAS."""
    dkmh = probe_fn(DKMH_PROBE_URL, timeout_sec)
    if (
        not dkmh.reachable
        or dkmh.status_code in (403, 429)
        or dkmh.status_code >= 500
        or dkmh.body_class in {"CHALLENGE", "SERVER_ERROR", "OVERLOAD"}
    ):
        return evaluate_health(dkmh, None, slow_threshold_ms=slow_threshold_ms)

    if dkmh.status_code in (301, 302, 303, 307, 308):
        redir_kind, resolved_loc = _classify_dkmh_redirect(dkmh.location)
        if redir_kind == "unhealthy":
            return evaluate_health(dkmh, None, slow_threshold_ms=slow_threshold_ms)
    elif dkmh.status_code != 200:
        return evaluate_health(dkmh, None, slow_threshold_ms=slow_threshold_ms)
    else:
        redir_kind, resolved_loc = "dkmh", ""

    sso_url = DEFAULT_SSO_PROBE_URL
    if redir_kind == "sso" and resolved_loc and _is_allowed_probe_url(resolved_loc):
        sso_url = resolved_loc

    sso = probe_fn(sso_url, timeout_sec)
    return evaluate_health(dkmh, sso, slow_threshold_ms=slow_threshold_ms)


def compute_next_interval_seconds(
    now: datetime,
    status: str,
    challenge_streak: int,
    *,
    peak_start: datetime,
    peak_end: datetime,
    rng: Callable[[float, float], float] = random.uniform,
) -> tuple[float, Literal["peak", "baseline", "backoff"]]:
    """Compute next poll sleep duration & mode using 2-tier UTC+7 schedule + CHALLENGE backoff."""
    now_vn = now.replace(tzinfo=VN_TZ) if now.tzinfo is None else now.astimezone(VN_TZ)
    p_start = peak_start.astimezone(VN_TZ)
    p_end = peak_end.astimezone(VN_TZ)

    if status == "CHALLENGE":
        exp = min(10, max(0, int(challenge_streak) - 1))
        base = min(240.0, 30.0 * (2**exp))
        jitter = float(rng(0.0, min(15.0, base * 0.15)))
        delay = max(MIN_POLL_INTERVAL_SECONDS, min(240.0, base + jitter))
        return delay, "backoff"

    if p_start <= now_vn <= p_end:
        delay = max(MIN_POLL_INTERVAL_SECONDS, float(rng(15.0, 25.0)))
        return delay, "peak"

    delay = max(MIN_POLL_INTERVAL_SECONDS, float(rng(120.0, 180.0)))
    if now_vn < p_start:
        until_peak = (p_start - now_vn).total_seconds()
        if 0.0 < until_peak < delay:
            delay = max(1.0, until_peak)
    return delay, "baseline"


class HealthStateMachine:
    """In-memory state machine tracking MyBK health status, streaks, history, and backoff."""

    def __init__(
        self,
        *,
        enabled: bool,
        peak_start: datetime,
        peak_end: datetime,
        target_open: datetime,
        cooldown_seconds: float,
        initial_mode: MonitorMode,
    ) -> None:
        self.enabled = enabled
        self.peak_start = peak_start
        self.peak_end = peak_end
        self.target_open = target_open
        self.cooldown_seconds = cooldown_seconds

        self.running = False
        self.probe_in_flight = False
        self.last_probe_mono = 0.0
        self.next_check_mono: float | None = None
        self.challenge_backoff_until_mono: float | None = None
        self.challenge_streak = 0
        self.up_streak = 0
        self.down_streak = 0

        self.status: MonitorStatus = "INIT"
        self.mode: MonitorMode = initial_mode
        self.checked_at: str | None = None
        self.latency_ms: int | None = None
        self.dkmh: dict[str, Any] = _portal_dict(
            ok=None, http_status=None, latency_ms=None, detail="Chưa đo"
        )
        self.sso: dict[str, Any] = _portal_dict(
            ok=None, http_status=None, latency_ms=None, detail="Chưa đo"
        )
        self.summary = (
            "Đang khởi động bộ theo dõi MyBK..."
            if self.enabled
            else "Bộ theo dõi MyBK đang tắt theo cấu hình."
        )
        self.advice = "Hệ thống sẽ tự kiểm tra cổng ĐKMH & SSO chỉ đọc, không dùng tài khoản."
        self.history: deque[dict[str, Any]] = deque(maxlen=24)
        self.transitions: deque[dict[str, Any]] = deque(maxlen=12)

    def apply_evaluation(
        self,
        ev: HealthEvaluation,
        *,
        now_vn: datetime,
        now_iso: str,
        now_mono: float,
        rng_fn: Callable[[float, float], float],
    ) -> HealthTransitionOutcome:
        """Apply one completed probe evaluation (caller MUST hold monitor lock)."""
        prev_status = self.status
        prev_down_streak = self.down_streak
        if ev.status == "CHALLENGE":
            self.challenge_streak += 1
        else:
            self.challenge_streak = 0

        if ev.status == "UP":
            self.up_streak += 1
            self.down_streak = 0
        elif ev.status in {"DOWN", "CHALLENGE"}:
            self.down_streak += 1
            self.up_streak = 0
        else:
            self.up_streak = 0
            self.down_streak = 0

        next_delay, computed_mode = compute_next_interval_seconds(
            now_vn,
            ev.status,
            self.challenge_streak,
            peak_start=self.peak_start,
            peak_end=self.peak_end,
            rng=rng_fn,
        )
        next_mode: MonitorMode = computed_mode if self.enabled else "disabled"

        self.status = ev.status
        self.mode = next_mode
        self.checked_at = now_iso
        self.latency_ms = ev.latency_ms
        self.dkmh = dict(ev.dkmh)
        self.sso = dict(ev.sso)
        self.summary = ev.summary
        self.advice = ev.advice
        self.last_probe_mono = now_mono
        self.next_check_mono = now_mono + next_delay if self.running else None
        self.challenge_backoff_until_mono = (
            now_mono + next_delay if ev.status == "CHALLENGE" else None
        )
        self.probe_in_flight = False

        self.history.append(
            {
                "at": now_iso,
                "status": ev.status,
                "latency_ms": ev.latency_ms,
                "dkmh_ms": ev.dkmh.get("latency_ms"),
                "sso_ms": ev.sso.get("latency_ms"),
            }
        )
        if prev_status != ev.status:
            self.transitions.append(
                {
                    "at": now_iso,
                    "from_status": prev_status,
                    "to_status": ev.status,
                    "summary": ev.summary,
                }
            )

        return HealthTransitionOutcome(
            prev_status=prev_status,
            new_status=ev.status,
            prev_down_streak=prev_down_streak,
            up_streak=self.up_streak,
            next_delay=next_delay,
            next_mode=next_mode,
        )

    def active_challenge_backoff(self, now_mono: float) -> float:
        """Return remaining CHALLENGE backoff seconds (0.0 when inactive)."""
        if self.status != "CHALLENGE":
            return 0.0
        target_mono = (
            self.next_check_mono
            if self.next_check_mono is not None
            else self.challenge_backoff_until_mono
        )
        if target_mono is None:
            return 0.0
        return max(0.0, target_mono - now_mono)

    def build_snapshot(
        self,
        *,
        now_mono: float,
        discord_configured: bool,
    ) -> dict[str, Any]:
        """Build a JSON-serializable, zero-secret health snapshot (caller holds lock)."""
        cooldown_rem = 0
        if self.last_probe_mono > 0.0:
            rem = self.cooldown_seconds - (now_mono - self.last_probe_mono)
            if rem > 0.0:
                cooldown_rem = math.ceil(rem)
        backoff_rem = self.active_challenge_backoff(now_mono)
        if backoff_rem > 0.0:
            cooldown_rem = max(cooldown_rem, math.ceil(backoff_rem))
        next_in: int | None = None
        if self.next_check_mono is not None and self.running:
            next_in = max(0, math.ceil(self.next_check_mono - now_mono))
        return {
            "enabled": self.enabled,
            "running": self.running,
            "status": self.status,
            "mode": self.mode,
            "checked_at": self.checked_at,
            "next_check_in_s": next_in,
            "peak_start": self.peak_start.isoformat(timespec="seconds"),
            "peak_end": self.peak_end.isoformat(timespec="seconds"),
            "target_open": self.target_open.isoformat(timespec="seconds"),
            "latency_ms": self.latency_ms,
            "dkmh": dict(self.dkmh),
            "sso": dict(self.sso),
            "summary": self.summary,
            "advice": self.advice,
            "probe_in_flight": self.probe_in_flight,
            "cooldown_remaining_s": cooldown_rem,
            "discord_configured": discord_configured,
            "history": list(self.history),
            "transitions": list(self.transitions),
        }

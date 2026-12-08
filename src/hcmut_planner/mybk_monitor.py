"""Process-wide, unauthenticated, strictly read-only MyBK DKMH + SSO health monitor.

Designed for both local mode and multi-user Railway deployment:
- Runs at most ONE gentle background probe loop per process (never per user), with strict
  single-in-flight mutex protection.
- Uses Python standard library only (zero third-party deps, zero Playwright/Chromium, zero
  cookies or student credentials).
- Never bypasses CAPTCHAs or rate limits: on HTTP 403/429 or challenge signatures it enters
  CHALLENGE state and applies exponential backoff up to 240s.
- Supports a 2-tier UTC+7 (Asia/Ho_Chi_Minh) schedule: gentle baseline polling (120-180s,
  waking right at peak_start) and peak registration-window polling (15-25s, floor >=10s).
- Optional Discord webhook notifications support both an optional env-configured operator webhook
  and RAM-only, per-session student recovery webhooks (strictly Discord HTTPS allowlist, auto-TTL,
  zero disk persistence, never exposed in monitor snapshots) and fire strictly on state transitions
  to prevent spam.
"""

from __future__ import annotations

import json
import logging
import math
import os
import random
import re
import ssl
import threading
import time
import unicodedata
from collections import deque
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Literal
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener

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

MAX_DISCORD_WEBHOOK_URL_LEN = 300
MAX_USER_WEBHOOK_SUBSCRIBERS = 200
USER_WEBHOOK_TTL_SECONDS = 12 * 3600
USER_WEBHOOK_TEST_COOLDOWN_SECONDS = 10.0
USER_WEBHOOK_ALERT_COOLDOWN_SECONDS = 300.0
USER_WEBHOOK_REARM_DOWN_STREAK = 2
USER_WEBHOOK_LIVE_EDIT_WINDOW_SECONDS = 900.0
USER_WEBHOOK_STABLE_UP_STREAK = 3

INVALID_DISCORD_WEBHOOK_MSG = (
    "Chỉ hỗ trợ link Discord Webhook hợp lệ (https://discord.com/api/webhooks/...)."
)
USER_WEBHOOK_CAP_MSG = (
    "Hệ thống tạm đạt giới hạn số lượng nhận báo Discord cùng lúc. Vui lòng thử lại sau."
)

DEFAULT_PEAK_START = "2026-12-08T09:00:00+07:00"
DEFAULT_PEAK_END = "2026-12-15T15:00:00+07:00"
DEFAULT_TARGET_OPEN = "2026-12-08T10:00:00+07:00"

MonitorStatus = Literal["INIT", "UP", "SLOW", "DKMH_OK_SSO_DOWN", "DOWN", "CHALLENGE"]
MonitorMode = Literal["peak", "baseline", "backoff", "disabled"]
NotifyOnMode = Literal["green", "usable"]
DiscordSender = Callable[
    [str, dict[str, Any]],
    bool | tuple[bool, int | None] | tuple[bool, int | None, str | None],
]
DiscordEditor = Callable[[str, str, dict[str, Any]], bool | tuple[bool, int | None]]

_DISCORD_MESSAGE_ID_RE = re.compile(r"^[0-9]{10,25}\Z", re.ASCII)
_DISCORD_THREAD_ID_RE = re.compile(r"^[0-9]{10,25}\Z", re.ASCII)

_ALLOWED_DISCORD_WEBHOOK_HOSTS = frozenset(
    {
        "discord.com",
        "ptb.discord.com",
        "canary.discord.com",
        "discordapp.com",
        "ptb.discordapp.com",
        "canary.discordapp.com",
    }
)
DISCORD_WEBHOOK_RE = re.compile(
    r"^https://(?:ptb\.|canary\.)?discord(?:app)?\.com/api/webhooks/([0-9]+)/([A-Za-z0-9_\-]+)(?:\?[A-Za-z0-9_=&\-]+)?\Z",
    re.ASCII,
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


def _fold_vn_ascii(text: str) -> str:
    """Fold Vietnamese diacritics and casing to plain lowercase ASCII for reliable matching."""
    folded = text.replace("đ", "d").replace("Đ", "D")
    decomposed = unicodedata.normalize("NFKD", folded)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).lower()


def classify_body(snippet: str) -> str:
    """Classify response snippet into CLEAN, CHALLENGE, OVERLOAD, or SERVER_ERROR."""
    if not snippet:
        return "CLEAN"
    lower = snippet.lower()
    for pattern in CHALLENGE_PATTERNS:
        if pattern in lower:
            return "CHALLENGE"
    folded = _fold_vn_ascii(snippet)
    for pattern in OVERLOAD_PATTERNS:
        if pattern in folded:
            return "OVERLOAD"
    if _OVERLOAD_WAIT_RE.search(folded):
        return "OVERLOAD"
    for pattern in SERVER_ERROR_PATTERNS:
        if pattern in lower:
            return "SERVER_ERROR"
    return "CLEAN"


def validate_discord_webhook(url: str) -> bool:
    """Return True iff ``url`` strictly matches Discord's HTTPS webhook URL pattern."""
    if not isinstance(url, str):
        return False
    cleaned = url.strip()
    if not cleaned or len(cleaned) > MAX_DISCORD_WEBHOOK_URL_LEN or not cleaned.isascii():
        return False
    if not DISCORD_WEBHOOK_RE.fullmatch(cleaned):
        return False
    try:
        parts = urlsplit(cleaned)
    except ValueError:
        return False
    host = (parts.hostname or "").lower()
    return (
        parts.scheme == "https"
        and host in _ALLOWED_DISCORD_WEBHOOK_HOSTS
        and parts.port in (None, 443)
        and parts.username is None
        and parts.password is None
        and not parts.fragment
    )


def mask_discord_webhook(url: str) -> str:
    """Return a safe masked label (``discord/...<last4_of_id>``) with zero token characters."""
    if not isinstance(url, str):
        return ""
    cleaned = url.strip()
    if not validate_discord_webhook(cleaned):
        return ""
    match = DISCORD_WEBHOOK_RE.fullmatch(cleaned)
    if match is None:
        return ""
    webhook_id = match.group(1)
    tail = webhook_id[-4:] if len(webhook_id) >= 4 else webhook_id
    return f"discord/...{tail}"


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
    opener = build_opener(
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
        msg = (
            f"Timeout after {int(timeout_sec)}s"
            if isinstance(reason, TimeoutError)
            else str(reason)
        )
        return ProbeResult(
            reachable=False,
            status_code=0,
            latency_ms=elapsed_ms,
            body_class="ERROR",
            error=msg,
        )
    except OSError as exc:
        elapsed_ms = max(1, int((time.perf_counter() - started) * 1000))
        return ProbeResult(
            reachable=False,
            status_code=0,
            latency_ms=elapsed_ms,
            body_class="ERROR",
            error=str(exc),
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
        if re.search(r"error|maint", dkmh.location, re.IGNORECASE):
            dkmh_info = _portal_dict(
                ok=False,
                http_status=dkmh.status_code,
                latency_ms=dkmh.latency_ms,
                detail="Chuyển hướng trang lỗi/bảo trì",
            )
            sso_info = _portal_dict(ok=None, http_status=None, latency_ms=None, detail="Chưa đo")
            return HealthEvaluation(
                status="DOWN",
                summary="Cổng ĐKMH đang chuyển hướng sang trang bảo trì/lỗi",
                advice="MyBK đang bảo trì hoặc tạm đóng cổng. Bật chuông báo để nhận thông báo khi mở lại.",
                latency_ms=dkmh.latency_ms,
                dkmh=dkmh_info,
                sso=sso_info,
            )
        dkmh_detail = (
            f"HTTP {dkmh.status_code} → SSO"
            if "sso.hcmut.edu.vn" in dkmh.location.lower()
            else f"HTTP {dkmh.status_code}"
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

    if dkmh.status_code in (301, 302, 303, 307, 308) and re.search(
        r"error|maint", dkmh.location, re.IGNORECASE
    ):
        return evaluate_health(dkmh, None, slow_threshold_ms=slow_threshold_ms)

    if dkmh.status_code not in (200, 301, 302, 303, 307, 308):
        return evaluate_health(dkmh, None, slow_threshold_ms=slow_threshold_ms)

    sso_url = DEFAULT_SSO_PROBE_URL
    if dkmh.location and _is_allowed_probe_url(dkmh.location):
        loc_host = (urlsplit(dkmh.location).hostname or "").lower()
        if loc_host == "sso.hcmut.edu.vn":
            sso_url = dkmh.location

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
        base = min(240.0, 30.0 * (2 ** max(0, int(challenge_streak) - 1)))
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


def _build_discord_embed(
    *,
    prev_status: str,
    new_status: str,
    summary: str,
    advice: str,
    timestamp_iso: str,
    mention: str,
    include_mention: bool,
) -> dict[str, Any]:
    titles = {
        "UP": "MyBK ĐKMH đã ỔN ĐỊNH!",
        "SLOW": "MyBK ĐKMH vào được (Chậm)",
        "DKMH_OK_SSO_DOWN": "ĐKMH phản hồi · SSO CAS lỗi",
        "DOWN": "MyBK ĐKMH đang QUÁ TẢI / DOWN",
        "CHALLENGE": "MyBK Monitor: Rate Limit / Challenge",
    }
    colors = {
        "UP": 3066993,
        "SLOW": 15844367,
        "DKMH_OK_SSO_DOWN": 15844367,
        "DOWN": 15158332,
        "CHALLENGE": 10181046,
    }
    embed: dict[str, Any] = {
        "title": titles.get(new_status, f"MyBK DKMH Status: {new_status}"),
        "description": f"{summary}\n{advice}",
        "url": DKMH_PROBE_URL,
        "color": colors.get(new_status, 3447003),
        "fields": [
            {"name": "Trạng thái", "value": f"{prev_status} → {new_status}", "inline": True},
            {"name": "Giờ VN", "value": timestamp_iso, "inline": True},
        ],
        "timestamp": timestamp_iso,
    }
    payload: dict[str, Any] = {
        "username": "BK Plan · MyBK Monitor",
        "embeds": [embed],
    }
    clean_mention = mention.strip()
    if include_mention and clean_mention:
        payload["content"] = clean_mention
        payload["allowed_mentions"] = {"parse": ["everyone", "users", "roles"]}
    return payload


@dataclass
class _UserWebhookSub:
    url: str
    masked: str
    notify_on: NotifyOnMode
    created_mono: float
    expires_mono: float
    expires_at: str
    last_test_mono: float | None = None
    last_sent_at: str | None = None
    send_count: int = 0
    armed: bool = True
    down_streak_since_alert: int = 0
    last_alert_mono: float | None = None
    last_message_id: str | None = None
    episode_started_at: str | None = None
    episode_started_mono: float | None = None
    last_edited_state: str | None = None


def _unconfigured_webhook_dict() -> dict[str, Any]:
    return {
        "configured": False,
        "masked": "",
        "notify_on": "green",
        "expires_at": None,
        "last_sent_at": None,
        "send_count": 0,
    }


def _sub_to_public_dict(sub: _UserWebhookSub) -> dict[str, Any]:
    return {
        "configured": True,
        "masked": sub.masked,
        "notify_on": sub.notify_on,
        "expires_at": sub.expires_at,
        "last_sent_at": sub.last_sent_at,
        "send_count": sub.send_count,
    }


def _should_notify_user_webhook(
    notify_on: NotifyOnMode,
    prev_status: str,
    new_status: str,
) -> bool:
    if prev_status == new_status:
        return False
    if new_status == "UP":
        return True
    if notify_on == "usable":
        return new_status in _USABLE_STATUSES and prev_status in {"INIT", "DOWN", "CHALLENGE"}
    return False


def _format_vn_hhmm(timestamp_iso: str | None) -> str:
    if not timestamp_iso:
        return "--:--"
    try:
        dt = datetime.fromisoformat(timestamp_iso).astimezone(VN_TZ)
        return dt.strftime("%H:%M")
    except ValueError:
        return timestamp_iso[11:16] if len(timestamp_iso) >= 16 else "--:--"


def _format_duration_short(seconds: float) -> str:
    secs = max(1, round(seconds))
    if secs < 60:
        return f"~{secs}s"
    mins, rem = divmod(secs, 60)
    if rem == 0 or mins >= 10:
        return f"~{mins}p"
    return f"~{mins}p{rem:02d}s"


def _build_user_recovery_discord_embed(
    *,
    prev_status: str,
    new_status: str,
    summary: str,
    advice: str,
    timestamp_iso: str,
    down_streak: int = 0,
    cooldown_seconds: float = USER_WEBHOOK_ALERT_COOLDOWN_SECONDS,
) -> dict[str, Any]:
    titles = {
        "UP": "🟢 MyBK ĐKMH vừa mở Xanh!",
        "SLOW": "🟡 MyBK ĐKMH đã vào được (Hơi chậm)",
        "DKMH_OK_SSO_DOWN": "🟡 Cổng ĐKMH đã mở (SSO đang lỗi)",
    }
    colors = {
        "UP": 3066993,
        "SLOW": 15844367,
        "DKMH_OK_SSO_DOWN": 15844367,
    }
    desc_lines = [summary]
    if new_status == "UP" and down_streak >= 1:
        desc_lines.append(
            f"Vừa hồi phục sau {down_streak} nhịp lỗi — vào ĐKMH ngay! "
            "Tin này sẽ tự cập nhật im lặng theo độ ổn định."
        )
    else:
        desc_lines.append(advice)
    embed: dict[str, Any] = {
        "title": titles.get(new_status, f"MyBK ĐKMH: {new_status}"),
        "description": "\n".join(desc_lines),
        "url": DKMH_PROBE_URL,
        "color": colors.get(new_status, 3447003),
        "fields": [
            {"name": "Trạng thái", "value": f"{prev_status} → {new_status}", "inline": True},
            {"name": "Giờ VN", "value": timestamp_iso, "inline": True},
        ],
        "timestamp": timestamp_iso,
    }
    if cooldown_seconds > 0:
        cd_min = max(1, round(cooldown_seconds / 60.0))
        embed["footer"] = {
            "text": f"Chống spam {cd_min}p · Tự cập nhật im lặng trên tin này khi trạng thái đổi"
        }
    return {
        "username": "BK Plan · MyBK Monitor",
        "embeds": [embed],
    }


def _build_user_live_edit_discord_embed(
    *,
    new_status: str,
    up_streak: int,
    summary: str,
    advice: str,
    timestamp_iso: str,
    episode_started_at: str | None,
    episode_elapsed_s: float | None,
    cooldown_seconds: float = USER_WEBHOOK_ALERT_COOLDOWN_SECONDS,
) -> dict[str, Any]:
    """Build a PATCH-safe Discord payload (embeds only, zero ping) for in-place status updates."""
    opened_hm = _format_vn_hhmm(episode_started_at)
    if new_status == "UP":
        if up_streak >= USER_WEBHOOK_STABLE_UP_STREAK:
            title = f"🟢 MyBK ĐKMH đang XANH ỔN ĐỊNH ({up_streak} nhịp liên tiếp ✓)"
            desc = (
                f"{summary}\n"
                f"Cổng đã giữ xanh ổn định từ {opened_hm} — sẵn sàng đăng nhập & đăng ký môn."
            )
        elif up_streak >= 2:
            title = f"🟢 MyBK ĐKMH đang giữ Xanh ({up_streak} nhịp liên tiếp)"
            desc = f"{summary}\n{advice}"
        else:
            title = "🟢 MyBK ĐKMH bật Xanh lại (đang chập chờn)"
            desc = (
                f"{summary}\n"
                "Cổng vừa mở xanh trở lại trong cửa sổ chống spam — đang cập nhật im lặng tại tin này."
            )
        color = 3066993
    elif new_status == "SLOW":
        title = f"🟡 Đợt mở lúc {opened_hm} đang chậm lại"
        desc = f"{summary}\n{advice}"
        color = 15844367
    elif new_status == "DKMH_OK_SSO_DOWN":
        title = f"🟡 ĐKMH còn mở · SSO CAS lỗi (từ {opened_hm})"
        desc = f"{summary}\n{advice}"
        color = 15844367
    elif new_status == "CHALLENGE":
        title = f"🟣 Đợt mở lúc {opened_hm} tạm bị giới hạn truy cập"
        desc = f"{summary}\nBK Plan tự giãn nhịp đo và đang canh đợt xanh tiếp theo."
        color = 10181046
    else:
        dur_suffix = (
            f" ({_format_duration_short(episode_elapsed_s)})"
            if episode_elapsed_s is not None
            else ""
        )
        title = f"🔴 Đợt mở lúc {opened_hm} vừa đóng lại{dur_suffix}"
        desc = (
            f"{summary}\n"
            "Hệ thống vừa quá tải/chập chờn trở lại — BK Plan đang canh đợt xanh tiếp theo."
        )
        color = 15158332

    embed: dict[str, Any] = {
        "title": title,
        "description": desc,
        "url": DKMH_PROBE_URL,
        "color": color,
        "fields": [
            {"name": "Hiện tại", "value": new_status, "inline": True},
            {"name": "Cập nhật", "value": timestamp_iso, "inline": True},
        ],
        "timestamp": timestamp_iso,
    }
    if cooldown_seconds > 0:
        cd_min = max(1, round(cooldown_seconds / 60.0))
        embed["footer"] = {
            "text": f"Cập nhật trực tiếp (không ping lại) · Đợt mở lúc {opened_hm} · Chống spam {cd_min}p"
        }
    return {"embeds": [embed]}


def _build_user_test_discord_embed(
    *,
    cur_status: str,
    cur_summary: str,
    notify_on: NotifyOnMode,
    timestamp_iso: str,
) -> dict[str, Any]:
    status_labels = {
        "UP": "🟢 Xanh · Ổn định",
        "SLOW": "🟡 Chậm (vào được)",
        "DKMH_OK_SSO_DOWN": "🟡 ĐKMH mở · SSO lỗi",
        "DOWN": "🔴 Quá tải / Bảo trì",
        "CHALLENGE": "🟣 Giới hạn truy cập",
        "INIT": "⚪ Đang khởi động",
    }
    target_desc = (
        "chuyển sang trạng thái **Xanh (Ổn định)**"
        if notify_on == "green"
        else "**vào được hoặc chuyển Xanh (Ổn định)**"
    )
    embed: dict[str, Any] = {
        "title": "🔔 Đã kết nối BK Plan · MyBK Monitor",
        "description": (
            f"Kết nối thành công! BK Plan sẽ ping ngay ở nhịp đầu tiên khi cổng MyBK ĐKMH {target_desc}, "
            "sau đó tự cập nhật im lặng trên cùng tin đó và chống spam trong 5 phút.\n"
            "Đăng ký chỉ lưu tạm trong RAM và tự động hết hạn sau 12 giờ."
        ),
        "url": DKMH_PROBE_URL,
        "color": 3066993 if cur_status == "UP" else 5793266,
        "fields": [
            {
                "name": "Trạng thái hiện tại",
                "value": status_labels.get(cur_status, cur_status),
                "inline": True,
            },
            {"name": "Giờ VN", "value": timestamp_iso, "inline": True},
            {
                "name": "Chi tiết",
                "value": cur_summary or "Đang theo dõi cổng MyBK",
                "inline": False,
            },
        ],
        "timestamp": timestamp_iso,
    }
    return {
        "username": "BK Plan · MyBK Monitor",
        "embeds": [embed],
    }


def _build_discord_post_url(webhook_url: str, *, wait: bool = False) -> str:
    cleaned = webhook_url.strip() if isinstance(webhook_url, str) else ""
    if not validate_discord_webhook(cleaned):
        return ""
    if not wait:
        return cleaned
    parts = urlsplit(cleaned)
    host = (parts.hostname or "").lower()
    query_items = [
        (k, v) for k, v in parse_qsl(parts.query, keep_blank_values=False) if k != "wait"
    ]
    query_items.append(("wait", "true"))
    return f"https://{host}{parts.path}?{urlencode(query_items)}"


def _build_discord_edit_url(webhook_url: str, message_id: str) -> str:
    cleaned = webhook_url.strip() if isinstance(webhook_url, str) else ""
    msg_id = message_id.strip() if isinstance(message_id, str) else ""
    if not validate_discord_webhook(cleaned) or not _DISCORD_MESSAGE_ID_RE.fullmatch(msg_id):
        return ""
    match = DISCORD_WEBHOOK_RE.fullmatch(cleaned)
    if match is None:
        return ""
    parts = urlsplit(cleaned)
    host = (parts.hostname or "").lower()
    wid, token = match.group(1), match.group(2)
    base = f"https://{host}/api/webhooks/{wid}/{token}/messages/{msg_id}"
    thread_items = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=False)
        if k == "thread_id" and _DISCORD_THREAD_ID_RE.fullmatch(v)
    ]
    if thread_items:
        return f"{base}?{urlencode(thread_items)}"
    return base


def _extract_discord_message_id(raw_bytes: bytes) -> str | None:
    if not raw_bytes:
        return None
    try:
        data = json.loads(raw_bytes.decode("utf-8", errors="replace"))
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    msg_id = str(data.get("id") or "").strip()
    return msg_id if _DISCORD_MESSAGE_ID_RE.fullmatch(msg_id) else None


def _invoke_discord_sender(
    sender: DiscordSender, url: str, payload: dict[str, Any]
) -> tuple[bool, int | None, str | None]:
    try:
        res = sender(url, payload)
    except Exception as exc:  # noqa: BLE001 - isolate injected callback without leaking webhook URL
        logger.debug("Custom discord_sender failed (%s)", type(exc).__name__)
        return False, None, None
    if isinstance(res, tuple):
        if len(res) == 3:
            ok_val, code_val, raw_msg_id = res
            msg_id = (
                raw_msg_id.strip()
                if isinstance(raw_msg_id, str)
                and _DISCORD_MESSAGE_ID_RE.fullmatch(raw_msg_id.strip())
                else None
            )
            return bool(ok_val), (int(code_val) if code_val is not None else None), msg_id
        if len(res) == 2:
            ok_val, code_val = res
            return bool(ok_val), (int(code_val) if code_val is not None else None), None
    return bool(res), None, None


def _invoke_discord_editor(
    editor: DiscordEditor, url: str, message_id: str, payload: dict[str, Any]
) -> tuple[bool, int | None]:
    try:
        res = editor(url, message_id, payload)
    except Exception as exc:  # noqa: BLE001 - isolate injected callback without leaking webhook URL
        logger.debug("Custom discord_editor failed (%s)", type(exc).__name__)
        return False, None
    if isinstance(res, tuple) and len(res) == 2:
        ok_val, code_val = res
        return bool(ok_val), (int(code_val) if code_val is not None else None)
    return bool(res), None


def _post_discord_webhook_ex(
    webhook_url: str,
    payload: dict[str, Any],
    *,
    wait: bool = False,
    timeout_sec: float = 8.0,
) -> tuple[bool, int | None, str | None]:
    target_url = _build_discord_post_url(webhook_url, wait=wait)
    if not target_url:
        return False, None, None
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    opener = build_opener(
        _NoRedirectHandler(),
        HTTPSHandler(context=ssl.create_default_context()),
    )
    req = Request(
        target_url,
        data=body,
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "User-Agent": USER_AGENT,
        },
        method="POST",
    )
    try:
        with opener.open(req, timeout=timeout_sec) as resp:
            status = int(getattr(resp, "status", 200) or 200)
            ok = 200 <= status < 300
            read_fn = getattr(resp, "read", None)
            msg_id = (
                _extract_discord_message_id(read_fn(8192))
                if (ok and wait and callable(read_fn))
                else None
            )
            return ok, status, msg_id
    except HTTPError as exc:
        status = int(exc.code)
        with suppress(OSError):
            exc.close()
        logger.debug("Discord monitor webhook returned HTTP %s", status)
        return False, status, None
    except (URLError, TimeoutError, OSError):
        logger.debug("Discord monitor webhook delivery failed")
        return False, None, None


def _post_discord_webhook_status(
    webhook_url: str, payload: dict[str, Any], timeout_sec: float = 8.0
) -> tuple[bool, int | None]:
    ok, status, _msg_id = _post_discord_webhook_ex(
        webhook_url, payload, wait=False, timeout_sec=timeout_sec
    )
    return ok, status


def _patch_discord_webhook_message(
    webhook_url: str,
    message_id: str,
    payload: dict[str, Any],
    timeout_sec: float = 8.0,
) -> tuple[bool, int | None]:
    target_url = _build_discord_edit_url(webhook_url, message_id)
    if not target_url:
        return False, None
    patch_body_dict: dict[str, Any] = {}
    if "embeds" in payload:
        patch_body_dict["embeds"] = payload["embeds"]
    if "content" in payload:
        patch_body_dict["content"] = payload["content"]
    body = json.dumps(patch_body_dict, ensure_ascii=False).encode("utf-8")
    opener = build_opener(
        _NoRedirectHandler(),
        HTTPSHandler(context=ssl.create_default_context()),
    )
    req = Request(
        target_url,
        data=body,
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "User-Agent": USER_AGENT,
        },
        method="PATCH",
    )
    try:
        with opener.open(req, timeout=timeout_sec) as resp:
            status = int(getattr(resp, "status", 200) or 200)
            return 200 <= status < 300, status
    except HTTPError as exc:
        status = int(exc.code)
        with suppress(OSError):
            exc.close()
        logger.debug("Discord monitor webhook edit returned HTTP %s", status)
        return False, status
    except (URLError, TimeoutError, OSError):
        logger.debug("Discord monitor webhook edit failed")
        return False, None


def _post_discord_webhook(
    webhook_url: str, payload: dict[str, Any], timeout_sec: float = 8.0
) -> bool:
    ok, _status = _post_discord_webhook_status(webhook_url, payload, timeout_sec=timeout_sec)
    return ok


class MybkHealthMonitor:
    """Thread-safe singleton server-side MyBK health monitor with SSE notification condition."""

    def __init__(
        self,
        *,
        enabled: bool | None = None,
        peak_start: str | None = None,
        peak_end: str | None = None,
        target_open: str | None = None,
        timeout_sec: float = DEFAULT_TIMEOUT_SECONDS,
        slow_threshold_ms: int = DEFAULT_SLOW_THRESHOLD_MS,
        cooldown_seconds: float = CHECK_NOW_COOLDOWN_SECONDS,
        discord_webhook_url: str | None = None,
        discord_mention: str | None = None,
        probe_fn: Callable[[str, float], ProbeResult] = probe_single,
        now_fn: Callable[[], datetime] | None = None,
        monotonic_fn: Callable[[], float] = time.monotonic,
        rng_fn: Callable[[float, float], float] = random.uniform,
        discord_sender: DiscordSender | None = None,
        discord_editor: DiscordEditor | None = None,
        max_user_webhooks: int = MAX_USER_WEBHOOK_SUBSCRIBERS,
        user_webhook_ttl_seconds: float = USER_WEBHOOK_TTL_SECONDS,
        user_webhook_test_cooldown_seconds: float = USER_WEBHOOK_TEST_COOLDOWN_SECONDS,
        user_webhook_alert_cooldown_seconds: float = USER_WEBHOOK_ALERT_COOLDOWN_SECONDS,
        user_webhook_rearm_down_streak: int = USER_WEBHOOK_REARM_DOWN_STREAK,
        user_webhook_live_edit_window_seconds: float = USER_WEBHOOK_LIVE_EDIT_WINDOW_SECONDS,
    ) -> None:
        env_enabled = os.environ.get("HCMUT_MONITOR_ENABLED", "1").strip().lower()
        self.enabled: bool = (
            bool(enabled) if enabled is not None else env_enabled not in {"0", "false", "off", "no"}
        )
        raw_ps = (
            peak_start if peak_start is not None else os.environ.get("HCMUT_MONITOR_PEAK_START", "")
        )
        raw_pe = peak_end if peak_end is not None else os.environ.get("HCMUT_MONITOR_PEAK_END", "")
        raw_to = (
            target_open
            if target_open is not None
            else os.environ.get("HCMUT_MONITOR_TARGET_OPEN", "")
        )
        self.peak_start = parse_vn_datetime(raw_ps, DEFAULT_PEAK_START)
        self.peak_end = parse_vn_datetime(raw_pe, DEFAULT_PEAK_END)
        self.target_open = parse_vn_datetime(raw_to, DEFAULT_TARGET_OPEN)
        self.timeout_sec = max(1.0, float(timeout_sec))
        self.slow_threshold_ms = max(200, int(slow_threshold_ms))
        self.cooldown_seconds = max(1.0, float(cooldown_seconds))
        self._max_user_webhooks = max(1, int(max_user_webhooks))
        self._user_webhook_ttl_seconds = max(1.0, float(user_webhook_ttl_seconds))
        self._user_webhook_test_cooldown_seconds = max(
            0.0, float(user_webhook_test_cooldown_seconds)
        )
        self._user_webhook_alert_cooldown_seconds = max(
            0.0, float(user_webhook_alert_cooldown_seconds)
        )
        self._user_webhook_rearm_down_streak = max(0, int(user_webhook_rearm_down_streak))
        self._user_webhook_live_edit_window_seconds = max(
            0.0, float(user_webhook_live_edit_window_seconds)
        )

        raw_hook = (
            discord_webhook_url
            if discord_webhook_url is not None
            else os.environ.get("HCMUT_MONITOR_DISCORD_WEBHOOK", "")
        ).strip()
        if raw_hook and validate_discord_webhook(raw_hook):
            self._discord_webhook_url = raw_hook
        else:
            if raw_hook:
                logger.warning("Ignoring invalid HCMUT_MONITOR_DISCORD_WEBHOOK format")
            self._discord_webhook_url = ""
        self._discord_mention = (
            discord_mention
            if discord_mention is not None
            else os.environ.get("HCMUT_MONITOR_DISCORD_MENTION", "")
        ).strip()

        self._probe_fn = probe_fn
        self._now_fn = now_fn or (lambda: datetime.now(VN_TZ))
        self._monotonic_fn = monotonic_fn
        self._rng_fn = rng_fn
        self._discord_sender = discord_sender
        self._discord_editor = discord_editor

        self.lock = threading.Lock()
        self.cond = threading.Condition(self.lock)
        self.event_seq = 0
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

        self._running = False
        self._probe_in_flight = False
        self._last_probe_mono = 0.0
        self._next_check_mono: float | None = None
        self._challenge_streak = 0
        self._up_streak = 0
        self._down_streak = 0

        self._status: MonitorStatus = "INIT"
        self._mode: MonitorMode = self._initial_mode()
        self._checked_at: str | None = None
        self._latency_ms: int | None = None
        self._dkmh: dict[str, Any] = _portal_dict(
            ok=None, http_status=None, latency_ms=None, detail="Chưa đo"
        )
        self._sso: dict[str, Any] = _portal_dict(
            ok=None, http_status=None, latency_ms=None, detail="Chưa đo"
        )
        self._summary = (
            "Đang khởi động bộ theo dõi MyBK..."
            if self.enabled
            else "Bộ theo dõi MyBK đang tắt theo cấu hình."
        )
        self._advice = "Hệ thống sẽ tự kiểm tra cổng ĐKMH & SSO chỉ đọc, không dùng tài khoản."
        self._history: deque[dict[str, Any]] = deque(maxlen=24)
        self._transitions: deque[dict[str, Any]] = deque(maxlen=12)
        self._user_webhooks: dict[str, _UserWebhookSub] = {}

    def _initial_mode(self) -> MonitorMode:
        if not self.enabled:
            return "disabled"
        now_vn = self._now_fn().astimezone(VN_TZ)
        return "peak" if self.peak_start <= now_vn <= self.peak_end else "baseline"

    def is_running(self) -> bool:
        with self.lock:
            return self._running

    def is_stopped(self) -> bool:
        return self._stop_event.is_set()

    def start(self) -> None:
        """Start the single background probe thread (idempotent)."""
        if not self.enabled:
            return
        with self.lock:
            if self._running and self._thread is not None and self._thread.is_alive():
                return
            self._stop_event.clear()
            self._running = True
            self._thread = threading.Thread(
                target=self._run_loop, name="mybk-health-monitor", daemon=True
            )
            self._thread.start()

    def stop(self, *, timeout: float = 2.0) -> None:
        """Stop the background monitor thread cleanly and wake all SSE clients."""
        self._stop_event.set()
        with self.lock:
            self._running = False
            self._next_check_mono = None
            self.event_seq += 1
            self.cond.notify_all()
            th = self._thread
        if th is not None and th.is_alive() and th is not threading.current_thread():
            th.join(timeout=timeout)

    def _notify_discord_if_needed(
        self,
        *,
        prev_status: str,
        new_status: str,
        summary: str,
        advice: str,
        timestamp_iso: str,
    ) -> None:
        if not self._discord_webhook_url or prev_status == new_status:
            return
        include_mention = new_status in _USABLE_STATUSES and prev_status in {
            "INIT",
            "DOWN",
            "CHALLENGE",
        }
        payload = _build_discord_embed(
            prev_status=prev_status,
            new_status=new_status,
            summary=summary,
            advice=advice,
            timestamp_iso=timestamp_iso,
            mention=self._discord_mention,
            include_mention=include_mention,
        )
        sender = self._discord_sender
        if sender is not None:
            try:
                sender(self._discord_webhook_url, payload)
            except Exception:
                logger.debug("Custom discord_sender failed", exc_info=True)
            return

        def _bg_send() -> None:
            _post_discord_webhook(self._discord_webhook_url, payload)

        threading.Thread(target=_bg_send, name="mybk-monitor-discord", daemon=True).start()

    def _prune_expired_user_webhooks_locked(self, now_mono: float) -> None:
        expired_keys = [
            key for key, sub in self._user_webhooks.items() if now_mono >= sub.expires_mono
        ]
        for key in expired_keys:
            self._user_webhooks.pop(key, None)

    def get_user_webhook(self, subscriber_key: str) -> dict[str, Any]:
        """Return safe, masked per-session webhook subscription state (zero secret leakage)."""
        key = str(subscriber_key or "").strip()
        if not key:
            return _unconfigured_webhook_dict()
        now_mono = self._monotonic_fn()
        with self.lock:
            self._prune_expired_user_webhooks_locked(now_mono)
            sub = self._user_webhooks.get(key)
            if sub is None:
                return _unconfigured_webhook_dict()
            return _sub_to_public_dict(sub)

    def set_user_webhook(
        self,
        subscriber_key: str,
        webhook_url: str,
        *,
        notify_on: NotifyOnMode = "green",
    ) -> dict[str, Any]:
        """Validate and store a RAM-only, TTL-bounded Discord webhook subscription."""
        key = str(subscriber_key or "").strip()
        if not key:
            raise ValueError("Thiếu mã phiên làm việc.")
        if notify_on not in ("green", "usable"):
            raise ValueError("Chế độ thông báo không hợp lệ.")
        cleaned = webhook_url.strip() if isinstance(webhook_url, str) else ""
        if (
            not cleaned
            or len(cleaned) > MAX_DISCORD_WEBHOOK_URL_LEN
            or not validate_discord_webhook(cleaned)
        ):
            raise ValueError(INVALID_DISCORD_WEBHOOK_MSG)

        masked = mask_discord_webhook(cleaned)
        now_mono = self._monotonic_fn()
        now_dt = self._now_fn()
        now_vn = now_dt.replace(tzinfo=VN_TZ) if now_dt.tzinfo is None else now_dt.astimezone(VN_TZ)
        expires_mono = now_mono + self._user_webhook_ttl_seconds
        expires_at = (now_vn + timedelta(seconds=self._user_webhook_ttl_seconds)).isoformat(
            timespec="seconds"
        )

        with self.lock:
            self._prune_expired_user_webhooks_locked(now_mono)
            existing = self._user_webhooks.get(key)
            if existing is None and len(self._user_webhooks) >= self._max_user_webhooks:
                raise OverflowError(USER_WEBHOOK_CAP_MSG)
            if existing is not None and existing.url == cleaned:
                sub = _UserWebhookSub(
                    url=cleaned,
                    masked=masked,
                    notify_on=notify_on,
                    created_mono=now_mono,
                    expires_mono=expires_mono,
                    expires_at=expires_at,
                    last_test_mono=existing.last_test_mono,
                    last_sent_at=existing.last_sent_at,
                    send_count=existing.send_count,
                    armed=existing.armed,
                    down_streak_since_alert=existing.down_streak_since_alert,
                    last_alert_mono=existing.last_alert_mono,
                    last_message_id=existing.last_message_id,
                    episode_started_at=existing.episode_started_at,
                    episode_started_mono=existing.episode_started_mono,
                    last_edited_state=existing.last_edited_state,
                )
            else:
                sub = _UserWebhookSub(
                    url=cleaned,
                    masked=masked,
                    notify_on=notify_on,
                    created_mono=now_mono,
                    expires_mono=expires_mono,
                    expires_at=expires_at,
                )
            self._user_webhooks[key] = sub
            return _sub_to_public_dict(sub)

    def remove_user_webhook(self, subscriber_key: str) -> dict[str, Any]:
        """Remove a session's Discord webhook subscription from RAM."""
        key = str(subscriber_key or "").strip()
        now_mono = self._monotonic_fn()
        with self.lock:
            self._prune_expired_user_webhooks_locked(now_mono)
            if key:
                self._user_webhooks.pop(key, None)
        return _unconfigured_webhook_dict()

    def send_user_webhook_test(self, subscriber_key: str) -> tuple[bool, int, str, dict[str, Any]]:
        """Send a cooldown-protected Vietnamese test ping to the session's Discord webhook."""
        key = str(subscriber_key or "").strip()
        if not key:
            return (
                False,
                0,
                "Chưa cấu hình Discord Webhook cho phiên này.",
                _unconfigured_webhook_dict(),
            )
        now_mono = self._monotonic_fn()
        with self.lock:
            self._prune_expired_user_webhooks_locked(now_mono)
            sub = self._user_webhooks.get(key)
            if sub is None:
                return (
                    False,
                    0,
                    "Chưa cấu hình Discord Webhook cho phiên này.",
                    _unconfigured_webhook_dict(),
                )
            if sub.last_test_mono is not None:
                elapsed = now_mono - sub.last_test_mono
                if elapsed < self._user_webhook_test_cooldown_seconds:
                    retry_after = max(
                        1, math.ceil(self._user_webhook_test_cooldown_seconds - elapsed)
                    )
                    return (
                        False,
                        retry_after,
                        f"Vui lòng chờ {retry_after} giây trước khi gửi thử lại.",
                        _sub_to_public_dict(sub),
                    )
            sub.last_test_mono = now_mono
            target_url = sub.url
            notify_on = sub.notify_on
            cur_status = self._status
            cur_summary = self._summary

        now_dt = self._now_fn()
        now_vn = now_dt.replace(tzinfo=VN_TZ) if now_dt.tzinfo is None else now_dt.astimezone(VN_TZ)
        now_iso = now_vn.isoformat(timespec="seconds")
        payload = _build_user_test_discord_embed(
            cur_status=cur_status,
            cur_summary=cur_summary,
            notify_on=notify_on,
            timestamp_iso=now_iso,
        )

        sender = self._discord_sender
        if sender is not None:
            sent, _status_code, _msg_id = _invoke_discord_sender(sender, target_url, payload)
        else:
            sent = _post_discord_webhook(target_url, payload)

        with self.lock:
            latest = self._user_webhooks.get(key)
            state_dict = (
                _sub_to_public_dict(latest) if latest is not None else _unconfigured_webhook_dict()
            )
        if sent:
            return True, 0, "Đã gửi tin thử tới Discord thành công!", state_dict
        return (
            False,
            0,
            "Không gửi được tin thử tới Discord — hãy kiểm tra lại link webhook.",
            state_dict,
        )

    def _notify_user_webhooks_if_needed(
        self,
        *,
        prev_status: str,
        new_status: str,
        summary: str,
        advice: str,
        timestamp_iso: str,
        now_mono: float,
        prev_down_streak: int,
        up_streak: int,
    ) -> None:
        post_targets: list[tuple[str, str, dict[str, Any]]] = []
        patch_targets: list[tuple[str, str, str, str, dict[str, Any]]] = []
        alert_cooldown = self._user_webhook_alert_cooldown_seconds
        rearm_streak = self._user_webhook_rearm_down_streak
        edit_window = self._user_webhook_live_edit_window_seconds

        with self.lock:
            self._prune_expired_user_webhooks_locked(now_mono)
            for key, sub in self._user_webhooks.items():
                if not sub.armed:
                    if rearm_streak <= 0:
                        sub.armed = True
                    elif new_status in {"DOWN", "CHALLENGE"}:
                        sub.down_streak_since_alert += 1
                        if sub.down_streak_since_alert >= rearm_streak:
                            sub.armed = True
                    elif new_status == "UP":
                        # Isolated 1-sample red blip never accumulates into a fake outage.
                        sub.down_streak_since_alert = 0
                elif (
                    rearm_streak > 0
                    and sub.last_alert_mono is not None
                    and new_status == "UP"
                    and up_streak >= USER_WEBHOOK_STABLE_UP_STREAK
                ):
                    # Recovered and stabilized during cooldown; require a fresh real outage to re-arm.
                    sub.armed = False
                    sub.down_streak_since_alert = 0

                recovery_edge = _should_notify_user_webhook(sub.notify_on, prev_status, new_status)
                cooldown_ok = (
                    sub.last_alert_mono is None
                    or (now_mono - sub.last_alert_mono) >= alert_cooldown
                )
                if recovery_edge and sub.armed and cooldown_ok:
                    payload = _build_user_recovery_discord_embed(
                        prev_status=prev_status,
                        new_status=new_status,
                        summary=summary,
                        advice=advice,
                        timestamp_iso=timestamp_iso,
                        down_streak=max(prev_down_streak, sub.down_streak_since_alert),
                        cooldown_seconds=alert_cooldown,
                    )
                    post_targets.append((key, sub.url, payload))
                    continue

                if (
                    sub.last_message_id
                    and sub.episode_started_mono is not None
                    and edit_window > 0.0
                    and (now_mono - sub.episode_started_mono) <= edit_window
                ):
                    if new_status == "UP":
                        if up_streak >= USER_WEBHOOK_STABLE_UP_STREAK:
                            edit_state_key = "UP:STABLE"
                        elif up_streak >= 2:
                            edit_state_key = f"UP:{up_streak}"
                        else:
                            edit_state_key = "UP:FLAP"
                    else:
                        edit_state_key = new_status
                    if edit_state_key != sub.last_edited_state:
                        elapsed_s = max(1.0, now_mono - sub.episode_started_mono)
                        edit_payload = _build_user_live_edit_discord_embed(
                            new_status=new_status,
                            up_streak=up_streak,
                            summary=summary,
                            advice=advice,
                            timestamp_iso=timestamp_iso,
                            episode_started_at=sub.episode_started_at,
                            episode_elapsed_s=elapsed_s,
                            cooldown_seconds=alert_cooldown,
                        )
                        patch_targets.append(
                            (key, sub.url, sub.last_message_id, edit_state_key, edit_payload)
                        )

        if not post_targets and not patch_targets:
            return

        sender = self._discord_sender
        editor = self._discord_editor
        use_sync = sender is not None or editor is not None

        def _deliver_post(key: str, url: str, payload: dict[str, Any]) -> None:
            if sender is not None:
                ok, status_code, msg_id = _invoke_discord_sender(sender, url, payload)
            else:
                ok, status_code, msg_id = _post_discord_webhook_ex(url, payload, wait=True)
            with self.lock:
                cur = self._user_webhooks.get(key)
                if cur is None or cur.url != url:
                    return
                if ok:
                    cur.last_sent_at = timestamp_iso
                    cur.send_count += 1
                    cur.armed = rearm_streak <= 0
                    cur.down_streak_since_alert = 0
                    cur.last_alert_mono = now_mono
                    cur.last_message_id = msg_id
                    cur.episode_started_at = timestamp_iso
                    cur.episode_started_mono = now_mono
                    cur.last_edited_state = f"{new_status}:1"
                elif status_code in (401, 404):
                    self._user_webhooks.pop(key, None)

        def _deliver_patch(
            key: str, url: str, message_id: str, edit_state_key: str, payload: dict[str, Any]
        ) -> None:
            if editor is not None:
                ok, status_code = _invoke_discord_editor(editor, url, message_id, payload)
            elif sender is not None:
                # Test injected discord_sender without discord_editor: never hit live Discord.
                return
            else:
                ok, status_code = _patch_discord_webhook_message(url, message_id, payload)
            with self.lock:
                cur = self._user_webhooks.get(key)
                if cur is None or cur.url != url or cur.last_message_id != message_id:
                    return
                if ok:
                    cur.last_edited_state = edit_state_key
                elif status_code in (401, 403, 404):
                    # Old message was deleted or cannot be edited; keep webhook subscription intact.
                    cur.last_message_id = None

        if use_sync:
            for key, url, payload in post_targets:
                _deliver_post(key, url, payload)
            for key, url, message_id, edit_state_key, edit_payload in patch_targets:
                _deliver_patch(key, url, message_id, edit_state_key, edit_payload)
            return

        def _bg_deliver_all() -> None:
            total = len(post_targets) + len(patch_targets)
            if total == 1:
                if post_targets:
                    _deliver_post(*post_targets[0])
                else:
                    _deliver_patch(*patch_targets[0])
                return
            max_workers = min(8, total)
            with ThreadPoolExecutor(
                max_workers=max_workers, thread_name_prefix="mybk-user-wh"
            ) as pool:
                futures = [pool.submit(_deliver_post, *item) for item in post_targets] + [
                    pool.submit(_deliver_patch, *item) for item in patch_targets
                ]
                for fut in futures:
                    try:
                        fut.result()
                    except Exception as exc:  # noqa: BLE001 - isolate worker failure without URL leak
                        logger.debug("User webhook delivery worker error (%s)", type(exc).__name__)

        threading.Thread(
            target=_bg_deliver_all, name="mybk-monitor-user-webhooks", daemon=True
        ).start()

    def _run_probe_reserved(self) -> float:
        """Execute one two-stage probe (caller MUST have set ``_probe_in_flight = True``)."""
        try:
            ev = run_two_stage_probe(
                probe_fn=self._probe_fn,
                timeout_sec=self.timeout_sec,
                slow_threshold_ms=self.slow_threshold_ms,
            )
        except Exception as exc:  # pragma: no cover - defensive guard
            logger.debug("Unexpected MyBK health probe error", exc_info=True)
            ev = HealthEvaluation(
                status="DOWN",
                summary=f"Lỗi đo MyBK: {exc}",
                advice="Hệ thống sẽ tự thử lại ở nhịp tiếp theo.",
                latency_ms=None,
                dkmh=_portal_dict(ok=False, http_status=None, latency_ms=None, detail=str(exc)),
                sso=_portal_dict(ok=None, http_status=None, latency_ms=None, detail="Chưa đo"),
            )

        now_dt = self._now_fn()
        now_vn = now_dt.replace(tzinfo=VN_TZ) if now_dt.tzinfo is None else now_dt.astimezone(VN_TZ)
        now_iso = now_vn.isoformat(timespec="seconds")
        now_mono = self._monotonic_fn()

        with self.lock:
            prev_status = self._status
            prev_down_streak = self._down_streak
            if ev.status == "CHALLENGE":
                self._challenge_streak += 1
            else:
                self._challenge_streak = 0

            if ev.status == "UP":
                self._up_streak += 1
                self._down_streak = 0
            elif ev.status in {"DOWN", "CHALLENGE"}:
                self._down_streak += 1
                self._up_streak = 0
            else:
                self._up_streak = 0
                self._down_streak = 0
            cur_up_streak = self._up_streak

            next_delay, next_mode = compute_next_interval_seconds(
                now_vn,
                ev.status,
                self._challenge_streak,
                peak_start=self.peak_start,
                peak_end=self.peak_end,
                rng=self._rng_fn,
            )

            self._status = ev.status
            self._mode = next_mode if self.enabled else "disabled"
            self._checked_at = now_iso
            self._latency_ms = ev.latency_ms
            self._dkmh = dict(ev.dkmh)
            self._sso = dict(ev.sso)
            self._summary = ev.summary
            self._advice = ev.advice
            self._last_probe_mono = now_mono
            self._next_check_mono = now_mono + next_delay if self._running else None
            self._probe_in_flight = False

            self._history.append(
                {
                    "at": now_iso,
                    "status": ev.status,
                    "latency_ms": ev.latency_ms,
                    "dkmh_ms": ev.dkmh.get("latency_ms"),
                    "sso_ms": ev.sso.get("latency_ms"),
                }
            )
            if prev_status != ev.status:
                self._transitions.append(
                    {
                        "at": now_iso,
                        "from_status": prev_status,
                        "to_status": ev.status,
                        "summary": ev.summary,
                    }
                )
            self.event_seq += 1
            self.cond.notify_all()

        self._notify_discord_if_needed(
            prev_status=prev_status,
            new_status=ev.status,
            summary=ev.summary,
            advice=ev.advice,
            timestamp_iso=now_iso,
        )
        self._notify_user_webhooks_if_needed(
            prev_status=prev_status,
            new_status=ev.status,
            summary=ev.summary,
            advice=ev.advice,
            timestamp_iso=now_iso,
            now_mono=now_mono,
            prev_down_streak=prev_down_streak,
            up_streak=cur_up_streak,
        )
        return next_delay

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            reserved = False
            with self.lock:
                if not self._probe_in_flight:
                    self._probe_in_flight = True
                    reserved = True
                    self.event_seq += 1
                    self.cond.notify_all()
            if reserved:
                delay = self._run_probe_reserved()
            else:
                delay = 2.0
            if self._stop_event.wait(timeout=delay):
                break
        with self.lock:
            self._running = False
            self._next_check_mono = None
            self.event_seq += 1
            self.cond.notify_all()

    def trigger_check_now(self) -> tuple[bool, int, dict[str, Any]]:
        """Run one immediate check if cooldown elapsed and no probe is already in flight."""
        now_mono = self._monotonic_fn()
        with self.lock:
            if not self.enabled:
                return False, 0, self._snapshot_locked(now_mono)
            if self._probe_in_flight:
                return (
                    False,
                    max(1, math.ceil(self.cooldown_seconds)),
                    self._snapshot_locked(now_mono),
                )
            if self._last_probe_mono > 0.0:
                elapsed = now_mono - self._last_probe_mono
                if elapsed < self.cooldown_seconds:
                    retry_after = max(1, math.ceil(self.cooldown_seconds - elapsed))
                    return False, retry_after, self._snapshot_locked(now_mono)
            self._probe_in_flight = True
            self.event_seq += 1
            self.cond.notify_all()

        self._run_probe_reserved()
        return True, 0, self.get_snapshot()

    def _snapshot_locked(self, now_mono: float | None = None) -> dict[str, Any]:
        cur_mono = self._monotonic_fn() if now_mono is None else now_mono
        cooldown_rem = 0
        if self._last_probe_mono > 0.0:
            rem = self.cooldown_seconds - (cur_mono - self._last_probe_mono)
            if rem > 0.0:
                cooldown_rem = math.ceil(rem)
        next_in: int | None = None
        if self._next_check_mono is not None and self._running:
            next_in = max(0, math.ceil(self._next_check_mono - cur_mono))
        return {
            "enabled": self.enabled,
            "running": self._running,
            "status": self._status,
            "mode": self._mode,
            "checked_at": self._checked_at,
            "next_check_in_s": next_in,
            "peak_start": self.peak_start.isoformat(timespec="seconds"),
            "peak_end": self.peak_end.isoformat(timespec="seconds"),
            "target_open": self.target_open.isoformat(timespec="seconds"),
            "latency_ms": self._latency_ms,
            "dkmh": dict(self._dkmh),
            "sso": dict(self._sso),
            "summary": self._summary,
            "advice": self._advice,
            "probe_in_flight": self._probe_in_flight,
            "cooldown_remaining_s": cooldown_rem,
            "discord_configured": bool(self._discord_webhook_url),
            "history": list(self._history),
            "transitions": list(self._transitions),
        }

    def get_snapshot(self) -> dict[str, Any]:
        """Return a thread-safe, zero-secret JSON-serializable health snapshot."""
        with self.lock:
            return self._snapshot_locked()

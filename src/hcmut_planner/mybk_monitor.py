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
- Optional Discord webhook notifications are env-only (never exposed or editable via web UI)
  and fire strictly on state transitions to prevent spam.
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
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Literal
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener, urlopen

logger = logging.getLogger(__name__)

VN_TZ = timezone(timedelta(hours=7))

DKMH_PROBE_URL = "https://mybk.hcmut.edu.vn/dkmh/dangKyMonHocForm.action"
DEFAULT_SSO_PROBE_URL = (
    "https://sso.hcmut.edu.vn/cas/login?"
    "service=https%3A%2F%2Fmybk.hcmut.edu.vn%2Fdkmh%2FdangKyMonHocForm.action"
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

DISCORD_WEBHOOK_RE = re.compile(
    r"^https://(?:ptb\.|canary\.)?discord(?:app)?\.com/api/webhooks/(\d+)/([A-Za-z0-9_\-]+)(?:\?.*)?$"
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


def classify_body(snippet: str) -> str:
    """Classify response snippet into CLEAN, CHALLENGE, or SERVER_ERROR."""
    if not snippet:
        return "CLEAN"
    lower = snippet.lower()
    for pattern in CHALLENGE_PATTERNS:
        if pattern in lower:
            return "CHALLENGE"
    for pattern in SERVER_ERROR_PATTERNS:
        if pattern in lower:
            return "SERVER_ERROR"
    return "CLEAN"


def validate_discord_webhook(url: str) -> bool:
    """Return True iff ``url`` strictly matches Discord's HTTPS webhook URL pattern."""
    return bool(DISCORD_WEBHOOK_RE.match(url.strip()))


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
        if sso.status_code >= 500 or sso.body_class == "SERVER_ERROR" or sso.status_code != 200:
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
        or dkmh.body_class in {"CHALLENGE", "SERVER_ERROR"}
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


def _post_discord_webhook(
    webhook_url: str, payload: dict[str, Any], timeout_sec: float = 8.0
) -> bool:
    if not validate_discord_webhook(webhook_url):
        return False
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = Request(
        webhook_url,
        data=body,
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "User-Agent": USER_AGENT,
        },
        method="POST",
    )
    try:
        with urlopen(req, timeout=timeout_sec) as resp:
            return 200 <= int(getattr(resp, "status", 200) or 200) < 300
    except (HTTPError, URLError, TimeoutError, OSError):
        logger.debug("Discord monitor webhook delivery failed", exc_info=True)
        return False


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
        discord_sender: Callable[[str, dict[str, Any]], bool] | None = None,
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
            if ev.status == "CHALLENGE":
                self._challenge_streak += 1
            else:
                self._challenge_streak = 0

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

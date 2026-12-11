"""HTTP request handler, protocol guards, domain route dispatch, and server lifecycle (Layer 5)."""

from __future__ import annotations

import hmac
import json
import logging
import math
import os
import secrets
import signal
import threading
import webbrowser
from collections import deque
from collections.abc import Callable
from contextlib import suppress
from http import HTTPStatus
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from time import monotonic
from typing import Any
from urllib.error import URLError
from urllib.request import Request, urlopen

from pydantic import ValidationError

from ..catalog.store import load_local_overlay
from ..domain.models import WorkspaceData
from ..domain.text import facade_override
from ..mybk.monitor import MybkHealthMonitor
from ..mybk.seat_radar import EphemeralObserverPoller, SeatFeedHub
from .errors import (
    _MIME,
    ALLOWED_METHODS,
    CATALOG_FETCH_COOLDOWN_SECONDS,
    INTERNAL_ERROR_MESSAGE,
    MAINTENANCE_MESSAGE,
    MAX_CONCURRENT_SSE,
    MAX_JSON_BODY_BYTES,
    REQUEST_SOCKET_TIMEOUT_SECONDS,
    PayloadTooLargeError,
    PublicDemoForbiddenError,
    _accepts_html,
    _clamp_retry_after,
    _get_error_spec,
    _is_maintenance_mode,
    _maintenance_retry_after,
    _safe_urlsplit,
    _validate_header_pair,
    render_error_page,
)
from .queues import (
    FifoScanQueue,
    FifoSolveGate,
    QueueFullError,
    SseConnectionLimiter,
    _env_float,
    _env_int,
)
from .routes_context import ServerContext
from .routes_monitor import (
    handle_peek_get as _handle_monitor_peek_get,
)
from .routes_monitor import (
    handle_post as _handle_monitor_post,
)
from .routes_monitor import (
    handle_pre_session_get as _handle_monitor_pre_session_get,
)
from .routes_planner import handle_post as _handle_planner_post
from .routes_public import (
    handle_admin_post as _handle_public_admin_post,
)
from .routes_public import (
    handle_health_get as _handle_public_health_get,
)
from .routes_public import (
    handle_pre_session_get as _handle_public_pre_session_get,
)
from .routes_radar import (
    handle_peek_get as _handle_radar_peek_get,
)
from .routes_radar import (
    handle_post as _handle_radar_post,
)
from .routes_workspace import (
    handle_bootstrap_get as _handle_workspace_bootstrap_get,
)
from .routes_workspace import (
    handle_peek_get as _handle_workspace_peek_get,
)
from .routes_workspace import (
    handle_post as _handle_workspace_post,
)
from .schemas import _format_validation_error
from .state import AppState, SessionManager, _load_demo_workspace

logger = logging.getLogger(__name__)


def make_handler(
    state: AppState,
    sessions: SessionManager | None = None,
    monitor: MybkHealthMonitor | None = None,
    seat_hub: SeatFeedHub | None = None,
    seat_observer: EphemeralObserverPoller | None = None,
) -> type[BaseHTTPRequestHandler]:
    eff_monitor = monitor if monitor is not None else MybkHealthMonitor()
    eff_seat_hub = seat_hub if seat_hub is not None else (state.seat_feed_hub or SeatFeedHub())
    eff_seat_observer = (
        seat_observer
        if seat_observer is not None
        else (
            state.seat_observer
            or EphemeralObserverPoller(
                eff_seat_hub,
                health_monitor=eff_monitor,
                operator_webhook_url=os.environ.get("BKPLAN_OBSERVER_WEBHOOK", ""),
            )
        )
    )
    state.health_monitor = eff_monitor
    state.seat_feed_hub = eff_seat_hub
    state.seat_observer = eff_seat_observer

    sse_per_session_limit = _env_int("HCMUT_MAX_SSE_PER_SESSION", 3, min_value=1)
    default_sse_global = (
        max(MAX_CONCURRENT_SSE, sessions.max_sessions * sse_per_session_limit)
        if sessions is not None
        else max(MAX_CONCURRENT_SSE, 240)
    )
    ctx = ServerContext(
        state=state,
        sessions=sessions,
        monitor=eff_monitor,
        seat_hub=eff_seat_hub,
        seat_observer=eff_seat_observer,
        sse_limiter=SseConnectionLimiter(
            global_limit=_env_int("HCMUT_MAX_CONCURRENT_SSE", default_sse_global, min_value=1),
            per_owner_limit=sse_per_session_limit,
        ),
        sse_per_session_limit=sse_per_session_limit,
        trust_proxy_headers=os.environ.get("HCMUT_TRUST_PROXY_HEADERS", "").strip().lower()
        in {"1", "true", "yes", "on"},
        catalog_fetch_cooldown=_env_float(
            "HCMUT_CATALOG_FETCH_COOLDOWN_SECONDS", CATALOG_FETCH_COOLDOWN_SECONDS, min_value=1.0
        ),
    )

    if sessions is not None:
        sessions.health_monitor = eff_monitor
        sessions.seat_feed_hub = eff_seat_hub
        sessions.seat_observer = eff_seat_observer
        sessions.set_evict_callback(ctx.on_session_evict)

    class Handler(BaseHTTPRequestHandler):
        def setup(self) -> None:
            if hasattr(self, "connection") and self.connection is not None:
                with suppress(OSError):
                    self.connection.settimeout(REQUEST_SOCKET_TIMEOUT_SECONDS)
            super().setup()

        def version_string(self) -> str:
            return "BKPlan"

        def parse_request(self) -> bool:
            self._response_started = False
            return super().parse_request()

        def send_response(self, code: int, message: str | None = None) -> None:
            self._response_started = True
            super().send_response(code, message)

        def log_message(self, format: str, *args: Any) -> None:
            # Silence default request logging so sensitive URLs or errors never spam console.
            return

        def _client_ip(self) -> str:
            if ctx.trust_proxy_headers:
                xff = self.headers.get("X-Forwarded-For", "")
                if xff:
                    parts = [p.strip() for p in xff.split(",") if p.strip()]
                    if parts:
                        return parts[-1][:64]
            addr = getattr(self, "client_address", None)
            if isinstance(addr, tuple) and addr:
                return str(addr[0])[:64]
            return ""

        def _sse_owner_key_and_limit(self, sid: str | None) -> tuple[str, int | None]:
            if sid:
                return f"sid:{sid}", None
            return f"anon:{self._client_ip() or 'unknown'}", max(ctx.sse_per_session_limit, 6)

        def _wants_html(self, path: str) -> bool:
            headers = getattr(self, "headers", None)
            accept = headers.get("Accept", "") if headers is not None else ""
            return _accepts_html(accept, path)

        def _extract_sid_cookie(self) -> str | None:
            raw_cookie = self.headers.get("Cookie", "")
            if not raw_cookie:
                return None
            jar = SimpleCookie()
            try:
                jar.load(raw_cookie)
            except (ValueError, CookieError):
                return None
            morsel = jar.get(SessionManager.COOKIE_NAME)
            return morsel.value if morsel is not None else None

        def _build_session_cookie_header(self, sid: str) -> str:
            assert ctx.sessions is not None
            is_https = self.headers.get("X-Forwarded-Proto", "").lower() == "https"
            max_age = max(60, int(ctx.sessions.ttl_seconds))
            cookie_val = (
                f"{SessionManager.COOKIE_NAME}={sid}; HttpOnly; SameSite=Lax; Path=/; "
                f"Max-Age={max_age}"
            )
            if is_https:
                cookie_val += "; Secure"
            return cookie_val

        def _slide_cookie_headers(self, sid: str, cur_state: AppState) -> dict[str, str]:
            headers: dict[str, str] = {}
            now = facade_override("hcmut_planner.webapp", "monotonic", monotonic)()
            should_emit = False
            with cur_state.lock:
                if (now - cur_state.cookie_issued_at) >= 300.0:
                    cur_state.cookie_issued_at = now
                    should_emit = True
            if should_emit:
                headers["Set-Cookie"] = self._build_session_cookie_header(sid)
            return headers

        def _peek_session(self) -> tuple[str | None, AppState | None, dict[str, str]]:
            """Read-only session lookup: never allocates or capacity-evicts cloud sessions."""
            if ctx.sessions is None:
                return None, ctx.state, {}
            sid_in = self._extract_sid_cookie()
            found = ctx.sessions.get_existing(sid_in)
            if found is None:
                return None, None, {}
            sid, cur_state = found
            return sid, cur_state, self._slide_cookie_headers(sid, cur_state)

        def _resolve_session(self) -> tuple[str | None, AppState, dict[str, str]]:
            if ctx.sessions is None:
                return None, ctx.state, {}
            sid_in = self._extract_sid_cookie()
            sid, cur_state, is_new = ctx.sessions.get_or_create(sid_in)
            if is_new:
                with cur_state.lock:
                    cur_state.cookie_issued_at = facade_override(
                        "hcmut_planner.webapp", "monotonic", monotonic
                    )()
                return sid, cur_state, {"Set-Cookie": self._build_session_cookie_header(sid)}
            return sid, cur_state, self._slide_cookie_headers(sid, cur_state)

        def _send_bytes(
            self,
            status: int,
            body: bytes,
            content_type: str,
            extra_headers: dict[str, str] | None = None,
        ) -> None:
            _validate_header_pair("Content-Type", content_type)
            validated_extra: list[tuple[str, str]] = []
            if extra_headers:
                for k, v in extra_headers.items():
                    validated_extra.append(_validate_header_pair(k, v))
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            has_cache_ctl = any(k.lower() == "cache-control" for k, _ in validated_extra)
            if not has_cache_ctl:
                self.send_header("Cache-Control", "no-store")
            for k, v in validated_extra:
                self.send_header(k, v)
            self.end_headers()
            if getattr(self, "command", "GET") != "HEAD":
                self.wfile.write(body)

        def _send_json(
            self,
            status: int,
            payload: Any,
            extra_headers: dict[str, str] | None = None,
        ) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self._send_bytes(status, raw, "application/json; charset=utf-8", extra_headers)

        def _send_error(
            self,
            status: int,
            message: str | None = None,
            *,
            error_code: str | None = None,
            extra_headers: dict[str, str] | None = None,
            retry_after: int | None = None,
            allow_methods: str = "",
            request_path: str | None = None,
            html_detail: str = "",
        ) -> None:
            code_int = int(status)
            spec = _get_error_spec(code_int)
            raw_path = (
                request_path if request_path is not None else (getattr(self, "path", "/") or "/")
            )
            parsed_err = _safe_urlsplit(raw_path)
            clean_path = (parsed_err.path if parsed_err is not None else "") or "/"
            headers = dict(extra_headers or {})
            retry_secs = _clamp_retry_after(retry_after)
            if retry_secs is not None:
                headers["Retry-After"] = str(retry_secs)
            if allow_methods:
                headers["Allow"] = allow_methods

            if self._wants_html(clean_path):
                headers.setdefault("X-Frame-Options", "DENY")
                headers.setdefault("Referrer-Policy", "no-referrer")
                body = render_error_page(
                    code_int,
                    detail=html_detail,
                    request_path=raw_path,
                    retry_after=retry_secs,
                    allow_methods=allow_methods,
                )
                self._send_bytes(code_int, body, _MIME[".html"], headers)
                return

            payload: dict[str, Any] = {"error": message or spec.default_message}
            if error_code:
                payload["code"] = error_code
            if retry_secs is not None:
                payload["retry_after"] = retry_secs
            self._send_json(code_int, payload, headers)

        def _send_internal_error(self, extra_headers: dict[str, str] | None = None) -> None:
            if getattr(self, "_response_started", False):
                self.close_connection = True
                return
            try:
                self._send_error(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    INTERNAL_ERROR_MESSAGE,
                    error_code="INTERNAL_ERROR",
                    extra_headers=extra_headers,
                )
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                return

        def send_error(
            self,
            code: int,
            message: str | None = None,
            explain: str | None = None,
        ) -> None:
            del message, explain
            code_int = int(code)
            allow_methods = ""
            if code_int == HTTPStatus.NOT_IMPLEMENTED:
                code_int = int(HTTPStatus.METHOD_NOT_ALLOWED)
                allow_methods = ALLOWED_METHODS
            error_code = _get_error_spec(code_int).code
            if getattr(self, "request_version", "HTTP/0.9") == "HTTP/0.9":
                self.request_version = self.protocol_version
            raw_path = getattr(self, "path", "/") or "/"
            self.close_connection = True
            try:
                self._send_error(
                    code_int,
                    error_code=error_code,
                    extra_headers={"Connection": "close"},
                    allow_methods=allow_methods,
                    request_path=raw_path,
                )
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                return

        def _read_chunked_body(self) -> bytes:
            buf = bytearray()
            max_line = 4096
            while True:
                size_line = self.rfile.readline(max_line + 1)
                if not size_line or len(size_line) > max_line or not size_line.endswith(b"\r\n"):
                    self.close_connection = True
                    raise ValueError("Header chunked encoding không hợp lệ.")
                size_token = size_line[:-2].split(b";", 1)[0].strip(b" \t")
                if not size_token or not all(b in b"0123456789abcdefABCDEF" for b in size_token):
                    self.close_connection = True
                    raise ValueError("Kích thước chunk không hợp lệ.")
                stripped_hex = size_token.lstrip(b"0") or b"0"
                if len(stripped_hex) > 16:
                    self.close_connection = True
                    raise PayloadTooLargeError("Dữ liệu gửi lên vượt quá giới hạn 2 MB.")
                chunk_size = int(stripped_hex, 16)
                if chunk_size == 0:
                    for _ in range(64):
                        trailer = self.rfile.readline(max_line + 1)
                        if not trailer or len(trailer) > max_line or not trailer.endswith(b"\r\n"):
                            self.close_connection = True
                            raise ValueError("Trailer chunked encoding không hợp lệ.")
                        if trailer == b"\r\n":
                            break
                    else:
                        self.close_connection = True
                        raise ValueError("Quá nhiều dòng trailer trong chunked encoding.")
                    break
                if len(buf) + chunk_size > MAX_JSON_BODY_BYTES:
                    self.close_connection = True
                    raise PayloadTooLargeError("Dữ liệu gửi lên vượt quá giới hạn 2 MB.")
                chunk = self.rfile.read(chunk_size)
                if len(chunk) != chunk_size:
                    self.close_connection = True
                    raise ValueError("Dữ liệu chunked bị cắt ngang.")
                buf.extend(chunk)
                crlf = self.rfile.read(2)
                if crlf != b"\r\n":
                    self.close_connection = True
                    raise ValueError("Định dạng kết thúc chunk không hợp lệ.")
            return bytes(buf) if buf else b"{}"

        def _read_json(self) -> dict[str, Any]:
            raw_te = self.headers.get_all("Transfer-Encoding") or []
            raw_cl = self.headers.get_all("Content-Length") or []
            if raw_te:
                if raw_cl:
                    self.close_connection = True
                    raise ValueError(
                        "Không chấp nhận đồng thời Transfer-Encoding và Content-Length."
                    )
                te_vals = [v.strip().lower() for v in raw_te]
                if any(not v for v in te_vals):
                    self.close_connection = True
                    raise ValueError("Header Transfer-Encoding không hợp lệ.")
                codings = [tok.strip() for h in te_vals for tok in h.split(",")]
                if codings != ["chunked"]:
                    self.close_connection = True
                    raise ValueError("Header Transfer-Encoding không được hỗ trợ.")
                body = self._read_chunked_body()
            else:
                cl_vals = [v.strip() for v in raw_cl]
                if any(not v or not v.isascii() or not v.isdigit() for v in cl_vals):
                    self.close_connection = True
                    raise ValueError("Header Content-Length không hợp lệ.")
                cl_norm = {v.lstrip("0") or "0" for v in cl_vals}
                if len(cl_norm) > 1:
                    self.close_connection = True
                    raise ValueError("Header Content-Length không hợp lệ.")
                norm_len = next(iter(cl_norm), "0")
                if len(norm_len) > 16:
                    self.close_connection = True
                    raise PayloadTooLargeError("Dữ liệu gửi lên vượt quá giới hạn 2 MB.")
                length = int(norm_len)
                if length > MAX_JSON_BODY_BYTES:
                    self.close_connection = True
                    raise PayloadTooLargeError("Dữ liệu gửi lên vượt quá giới hạn 2 MB.")
                if length > 0:
                    body = self.rfile.read(length)
                    if len(body) != length:
                        self.close_connection = True
                        raise ValueError("Dữ liệu gửi lên bị cắt ngang.")
                else:
                    body = b"{}"
            try:
                decoded = body.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise ValueError("Dữ liệu gửi lên không đúng bảng mã UTF-8.") from exc
            try:
                data = json.loads(decoded)
            except json.JSONDecodeError as exc:
                raise ValueError("Dữ liệu JSON không hợp lệ.") from exc
            if not isinstance(data, dict):
                raise TypeError("Dữ liệu JSON phải là object.")
            return data

        def _drain_small_body_or_close(self) -> None:
            if self.headers.get_all("Transfer-Encoding"):
                self.close_connection = True
                return
            raw_cl = self.headers.get_all("Content-Length") or []
            if not raw_cl:
                return
            cl_vals = [v.strip() for v in raw_cl]
            if any(not v or not v.isascii() or not v.isdigit() for v in cl_vals):
                self.close_connection = True
                return
            cl_norm = {v.lstrip("0") or "0" for v in cl_vals}
            if len(cl_norm) > 1:
                self.close_connection = True
                return
            norm_len = next(iter(cl_norm))
            if len(norm_len) > 16:
                self.close_connection = True
                return
            raw_len = int(norm_len)
            if 0 < raw_len <= 65_536:
                drained = self.rfile.read(raw_len)
                if len(drained) != raw_len:
                    self.close_connection = True
            elif raw_len != 0:
                self.close_connection = True

        def _require_admin_observer_auth(self, *, is_post: bool = False) -> bool:
            """Hardened admin gate for ``/api/admin/observer/*`` (404 unconfigured, 5 req/min IP limit, HMAC)."""
            configured = os.environ.get("BKPLAN_ADMIN_TOKEN", "").strip()
            if len(configured) < 32:
                if is_post:
                    self._drain_small_body_or_close()
                self._send_error(
                    HTTPStatus.NOT_FOUND,
                    "Endpoint không tồn tại.",
                    error_code="NOT_FOUND",
                )
                return False

            ip_key = self._client_ip() or "unknown"
            now_m = facade_override("hcmut_planner.webapp", "monotonic", monotonic)()
            with ctx.admin_rate_lock:
                if len(ctx.admin_ip_hits) > 256:
                    stale_ips = [
                        k
                        for k, dq in ctx.admin_ip_hits.items()
                        if not dq or (now_m - dq[-1]) >= 60.0
                    ]
                    for k in stale_ips:
                        del ctx.admin_ip_hits[k]
                hits = ctx.admin_ip_hits.setdefault(ip_key, deque())
                while hits and (now_m - hits[0]) >= 60.0:
                    hits.popleft()
                if len(hits) >= 5:
                    wait_s = max(1, math.ceil(60.0 - (now_m - hits[0])))
                    if is_post:
                        self._drain_small_body_or_close()
                    self._send_error(
                        HTTPStatus.TOO_MANY_REQUESTS,
                        "Quá giới hạn truy cập quản trị (tối đa 5 lượt/phút).",
                        error_code="RATE_LIMITED",
                        retry_after=wait_s,
                    )
                    return False
                hits.append(now_m)

            auth_hdr = self.headers.get("Authorization", "").strip()
            if not auth_hdr.startswith("Bearer "):
                if is_post:
                    self._drain_small_body_or_close()
                self._send_error(
                    HTTPStatus.UNAUTHORIZED,
                    "Thiếu xác thực Bearer token quản trị.",
                    error_code="UNAUTHORIZED",
                )
                return False
            presented = auth_hdr[7:].strip()
            if not hmac.compare_digest(presented.encode("utf-8"), configured.encode("utf-8")):
                if is_post:
                    self._drain_small_body_or_close()
                self._send_error(
                    HTTPStatus.UNAUTHORIZED,
                    "Token quản trị không hợp lệ.",
                    error_code="UNAUTHORIZED",
                )
                return False
            return True

        def _require_csrf(
            self, cur_state: AppState, extra_headers: dict[str, str] | None = None
        ) -> bool:
            token = self.headers.get("X-CSRF-Token", "")
            if not secrets.compare_digest(token, cur_state.csrf_token):
                self._drain_small_body_or_close()
                self._send_error(
                    HTTPStatus.FORBIDDEN,
                    "Phiên làm việc không hợp lệ (thiếu CSRF token). Hãy tải lại trang.",
                    error_code="CSRF_INVALID",
                    extra_headers=extra_headers,
                )
                return False
            return True

        def _run_guarded(self, fn: Callable[[], None]) -> None:
            try:
                fn()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, TimeoutError):
                self.close_connection = True
                return
            except Exception:
                raw_p = getattr(self, "path", "/") or "/"
                parsed_p = _safe_urlsplit(raw_p)
                log_path = parsed_p.path if parsed_p is not None else "<invalid-url>"
                logger.exception(
                    "Unhandled error in %s %s",
                    getattr(self, "command", "UNKNOWN"),
                    log_path,
                )
                self._send_internal_error()

        def do_HEAD(self) -> None:
            self.do_GET()

        def _handle_method_not_allowed(self) -> None:
            self.close_connection = True
            self._run_guarded(
                lambda: self._send_error(
                    HTTPStatus.METHOD_NOT_ALLOWED,
                    error_code="METHOD_NOT_ALLOWED",
                    allow_methods=ALLOWED_METHODS,
                )
            )

        do_PUT = _handle_method_not_allowed
        do_DELETE = _handle_method_not_allowed
        do_PATCH = _handle_method_not_allowed
        do_OPTIONS = _handle_method_not_allowed
        do_TRACE = _handle_method_not_allowed
        do_CONNECT = _handle_method_not_allowed

        def do_GET(self) -> None:
            self._run_guarded(self._dispatch_get)

        def _dispatch_get(self) -> None:
            parsed_url = _safe_urlsplit(self.path)
            if parsed_url is None:
                self._send_error(
                    HTTPStatus.BAD_REQUEST,
                    "Đường dẫn yêu cầu không hợp lệ.",
                    error_code="BAD_REQUEST",
                )
                return
            path = parsed_url.path

            # 1. Pre-maintenance & pre-session health probe
            if path == "/health":
                _handle_public_health_get(self, ctx)
                return

            if _is_maintenance_mode():
                self._send_error(
                    HTTPStatus.SERVICE_UNAVAILABLE,
                    MAINTENANCE_MESSAGE,
                    error_code="MAINTENANCE",
                    retry_after=_maintenance_retry_after(),
                )
                return

            # 2. Pre-session routes (/static/*, /docs, /docs/, /api/updates, /api/admin/*, /api/monitor/status|events)
            #    MUST execute strictly BEFORE _resolve_session() (zero Set-Cookie, zero cloud sessions).
            if _handle_public_pre_session_get(self, ctx, path, parsed_url):
                return
            if _handle_monitor_pre_session_get(self, ctx, path):
                return

            # 3. Explicit bootstrap routes: ONLY / , /index.html , and /api/state allocate cloud sessions.
            if _handle_workspace_bootstrap_get(self, ctx, path):
                return

            # 4. Read-only peek-session GET/SSE routes: never allocate or evict cloud sessions.
            if _handle_workspace_peek_get(self, ctx, path, parsed_url):
                return
            if _handle_monitor_peek_get(self, ctx, path):
                return
            if _handle_radar_peek_get(self, ctx, path, parsed_url):
                return

            # 5. Unknown GET routes must NEVER create or evict cloud sessions.
            self._send_error(
                HTTPStatus.NOT_FOUND,
                "Endpoint không tồn tại.",
                error_code="NOT_FOUND",
            )

        def do_POST(self) -> None:
            self._run_guarded(self._dispatch_post)

        def _dispatch_post(self) -> None:
            parsed_url = _safe_urlsplit(self.path)
            if parsed_url is None:
                self._drain_small_body_or_close()
                self._send_error(
                    HTTPStatus.BAD_REQUEST,
                    "Đường dẫn yêu cầu không hợp lệ.",
                    error_code="BAD_REQUEST",
                )
                return
            path = parsed_url.path
            if _is_maintenance_mode():
                self._drain_small_body_or_close()
                self._send_error(
                    HTTPStatus.SERVICE_UNAVAILABLE,
                    MAINTENANCE_MESSAGE,
                    error_code="MAINTENANCE",
                    retry_after=_maintenance_retry_after(),
                )
                return
            if _handle_public_admin_post(self, ctx, path):
                return

            sid, cur_state_opt, sess_headers = self._peek_session()
            if cur_state_opt is None:
                self._drain_small_body_or_close()
                self._send_error(
                    HTTPStatus.FORBIDDEN,
                    "Phiên làm việc không hợp lệ (thiếu CSRF token). Hãy tải lại trang.",
                    error_code="CSRF_INVALID",
                )
                return
            cur_state = cur_state_opt
            if not self._require_csrf(cur_state, sess_headers):
                return
            try:
                body = self._read_json()
                for route_handler in (
                    _handle_monitor_post,
                    _handle_workspace_post,
                    _handle_planner_post,
                    _handle_radar_post,
                ):
                    if route_handler(self, ctx, path, body, sid, cur_state, sess_headers):
                        return
                self._send_error(
                    HTTPStatus.NOT_FOUND,
                    "Endpoint không tồn tại.",
                    error_code="NOT_FOUND",
                    extra_headers=sess_headers,
                )
            except PayloadTooLargeError as exc:
                self.close_connection = True
                self._send_error(
                    HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                    str(exc),
                    error_code="PAYLOAD_TOO_LARGE",
                    extra_headers=sess_headers,
                )
            except QueueFullError as exc:
                self._send_error(
                    HTTPStatus.SERVICE_UNAVAILABLE,
                    str(exc),
                    error_code="QUEUE_FULL",
                    extra_headers=sess_headers,
                    retry_after=5,
                )
            except PublicDemoForbiddenError as exc:
                self._send_error(
                    HTTPStatus.FORBIDDEN,
                    str(exc),
                    error_code="PUBLIC_DEMO",
                    extra_headers=sess_headers,
                )
            except ValidationError as exc:
                self._send_error(
                    HTTPStatus.BAD_REQUEST,
                    _format_validation_error(exc),
                    error_code="BAD_REQUEST",
                    extra_headers=sess_headers,
                )
            except (ValueError, TypeError) as exc:
                self._send_error(
                    HTTPStatus.BAD_REQUEST,
                    str(exc),
                    error_code="BAD_REQUEST",
                    extra_headers=sess_headers,
                )
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                return
            except Exception:
                logger.exception("Unhandled error in POST %s", path)
                self._send_internal_error(sess_headers)

    return Handler


class _LocalHTTPServer(ThreadingHTTPServer):
    """Disable SO_REUSEADDR so Windows cannot dual-bind a new server behind a stale one."""

    allow_reuse_address = False


def create_server(
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    root_dir: Path | None = None,
    preload_workspace: Path | None = None,
    public_demo: bool = False,
    cloud_mode: bool = False,
    monitor: MybkHealthMonitor | None = None,
    start_monitor: bool = False,
    seat_hub: SeatFeedHub | None = None,
    seat_observer: EphemeralObserverPoller | None = None,
) -> tuple[ThreadingHTTPServer, AppState]:
    """Create HTTP server + state (127.0.0.1 locally; 0.0.0.0 + per-browser sessions on cloud)."""
    is_public_demo = public_demo or os.environ.get("HCMUT_PUBLIC_DEMO") == "1"
    is_cloud_mode = (not is_public_demo) and (
        cloud_mode or os.environ.get("HCMUT_CLOUD_MODE") == "1"
    )
    if not (is_public_demo or is_cloud_mode) and host not in {"127.0.0.1", "localhost"}:
        raise ValueError("Chỉ cho phép chạy máy chủ cục bộ trên 127.0.0.1 / localhost để bảo mật.")
    root = (root_dir or Path.cwd()).resolve()
    local_scan_queue = FifoScanQueue(
        max_concurrent=_env_int("HCMUT_MAX_CONCURRENT_SCANS", 2, min_value=1),
        max_queued=_env_int("HCMUT_MAX_SCAN_QUEUE", 24, min_value=0),
    )
    local_solve_gate = FifoSolveGate(
        max_concurrent=_env_int(
            "HCMUT_MAX_CONCURRENT_SOLVES", 1 if is_cloud_mode else 2, min_value=1
        ),
        timeout_seconds=30.0,
    )
    state = AppState(
        root_dir=root,
        public_demo=is_public_demo,
        cloud_mode=is_cloud_mode,
        scan_queue=local_scan_queue,
        solve_gate=local_solve_gate,
    )
    if not state.is_ephemeral:
        state.catalog_overlay = load_local_overlay(root)
    sessions: SessionManager | None = None
    if is_public_demo:
        demo_res = state.load_workspace(_load_demo_workspace(), save_cache=False)
        demo_tmpl = (
            (state.workspace, state.last_filter, demo_res) if state.workspace is not None else None
        )
        sessions = SessionManager(
            root_dir=root,
            cloud_mode=False,
            public_demo=True,
            demo_template=demo_tmpl,
        )
    elif is_cloud_mode:
        sessions = SessionManager(root_dir=root, cloud_mode=True, public_demo=False)
    elif preload_workspace is not None and preload_workspace.exists():
        ws = WorkspaceData.model_validate_json(preload_workspace.read_text(encoding="utf-8-sig"))
        state.load_workspace(ws, save_cache=False)
    elif state.cache_path.exists():
        try:
            ws = WorkspaceData.model_validate_json(state.cache_path.read_text(encoding="utf-8-sig"))
            state.load_workspace(ws, save_cache=False)
        except (OSError, ValueError) as exc:
            logger.warning("Could not preload cached workspace: %s", exc)
    eff_monitor = monitor if monitor is not None else MybkHealthMonitor()
    if start_monitor and eff_monitor.enabled:
        eff_monitor.start()
    eff_hub = seat_hub if seat_hub is not None else SeatFeedHub()
    eff_observer = (
        seat_observer
        if seat_observer is not None
        else EphemeralObserverPoller(
            eff_hub,
            health_monitor=eff_monitor,
            operator_webhook_url=os.environ.get("BKPLAN_OBSERVER_WEBHOOK", ""),
        )
    )
    handler = make_handler(
        state,
        sessions=sessions,
        monitor=eff_monitor,
        seat_hub=eff_hub,
        seat_observer=eff_observer,
    )
    if port == 0:
        server: ThreadingHTTPServer = _LocalHTTPServer((host, 0), handler)
    else:
        server_bound: ThreadingHTTPServer | None = None
        last_err: OSError | None = None
        for candidate_port in range(port, min(port + 20, 65535)):
            try:
                server_bound = _LocalHTTPServer((host, candidate_port), handler)
                break
            except OSError as exc:
                last_err = exc
        if server_bound is None:
            raise OSError(
                f"Không thể mở cổng từ {port} đến {port + 19} (đang bị chiếm bởi phiên cũ)."
            ) from last_err
        server = server_bound
    return server, state


def _probe_existing_local_server(host: str, port: int, timeout: float = 0.5) -> bool:
    """Return True if an existing local HCMUT Planner server is already healthy on host:port."""
    if port <= 0 or host not in {"127.0.0.1", "localhost"}:
        return False
    url = f"http://{host}:{port}/health"
    try:
        req = Request(url, headers={"Accept": "application/json"}, method="GET")
        with urlopen(req, timeout=timeout) as resp:
            if getattr(resp, "status", HTTPStatus.OK) != HTTPStatus.OK:
                return False
            data = json.loads(resp.read(4096).decode("utf-8", errors="replace"))
        return isinstance(data, dict) and data.get("status") == "ok" and data.get("mode") == "local"
    except (URLError, TimeoutError, OSError, ValueError, json.JSONDecodeError):
        return False


def run_web_server(
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    open_browser: bool = True,
    root_dir: Path | None = None,
    preload_workspace: Path | None = None,
    public_demo: bool = False,
    cloud_mode: bool = False,
) -> None:
    """Start the HCMUT Planner web UI and block until interrupted."""
    is_public_demo = public_demo or os.environ.get("HCMUT_PUBLIC_DEMO") == "1"
    is_cloud_mode = (not is_public_demo) and (
        cloud_mode or os.environ.get("HCMUT_CLOUD_MODE") == "1"
    )
    if (
        not is_public_demo
        and not is_cloud_mode
        and port > 0
        and _probe_existing_local_server(host, port)
    ):
        url = f"http://{host}:{port}"
        print(
            f"Phát hiện HCMUT DKMH Planner đang chạy sẵn tại {url} — tái sử dụng phiên hiện tại.",
            flush=True,
        )
        if open_browser:
            facade_override("hcmut_planner.webapp", "webbrowser", webbrowser).open(url)
        return

    monitor = MybkHealthMonitor()
    server, app_state = facade_override("hcmut_planner.webapp", "create_server", create_server)(
        host=host,
        port=port,
        root_dir=root_dir,
        preload_workspace=preload_workspace,
        public_demo=public_demo,
        cloud_mode=cloud_mode,
        monitor=monitor,
        start_monitor=True,
    )
    actual_port = server.server_address[1]
    url = f"http://{host}:{actual_port}"
    print(f"HCMUT DKMH Planner Web UI đang chạy tại: {url} (Nhấn Ctrl+C để dừng)", flush=True)
    if open_browser:
        threading.Timer(
            0.4, lambda: facade_override("hcmut_planner.webapp", "webbrowser", webbrowser).open(url)
        ).start()
    prev_sigterm: Any = None
    installed_sigterm = False
    if threading.current_thread() is threading.main_thread() and hasattr(signal, "SIGTERM"):

        def _handle_sigterm(_signum: int, _frame: Any) -> None:
            monitor.stop()
            if app_state.seat_observer is not None:
                app_state.seat_observer.stop()
            threading.Thread(target=server.shutdown, daemon=True).start()

        prev_sigterm = signal.getsignal(signal.SIGTERM)
        signal.signal(signal.SIGTERM, _handle_sigterm)
        installed_sigterm = True
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        monitor.stop()
        if app_state.seat_observer is not None:
            app_state.seat_observer.stop()
        if installed_sigterm:
            signal.signal(signal.SIGTERM, prev_sigterm)
        server.server_close()

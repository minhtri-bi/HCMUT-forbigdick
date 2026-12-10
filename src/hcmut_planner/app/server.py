"""HTTP request handler, pre-session routes, SSE stream, and server lifecycle (Layer 5)."""

from __future__ import annotations

import copy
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
from urllib.parse import parse_qs
from urllib.request import Request, urlopen

from pydantic import ValidationError

from ..calendar_export import format_ical_calendar, safe_ics_filename
from ..catalog.demo import build_demo_workspace_for_program
from ..catalog.matcher import lookup_catalog_course, search_all_catalog_courses
from ..catalog.store import (
    empty_overlay,
    get_program_by_id,
    list_faculties_and_programs,
    load_local_overlay,
    save_local_overlay,
)
from ..catalog.sync import check_hcmut_page_updates, fetch_and_ingest_hcmut_updates
from ..domain.models import WorkspaceData
from ..domain.text import facade_override
from ..mybk.http_client import get_shared_dkmh_cache_stats
from ..mybk.monitor import MybkHealthMonitor
from ..mybk.scanner import open_dkmh_with_cached_session_browser
from ..mybk.seat_radar import EphemeralObserverPoller, SeatFeedHub
from ..planner.export import export_clusters_csv, export_plan_detail_csv
from .errors import (
    _MIME,
    _STATIC_BLOCKED_TEMPLATES,
    _WEB_DIR,
    ALLOWED_METHODS,
    CATALOG_FETCH_COOLDOWN_SECONDS,
    INTERNAL_ERROR_MESSAGE,
    MAINTENANCE_MESSAGE,
    MAX_CONCURRENT_SSE,
    MAX_JSON_BODY_BYTES,
    REQUEST_SOCKET_TIMEOUT_SECONDS,
    SSE_WRITE_TIMEOUT_SECONDS,
    PayloadTooLargeError,
    PublicDemoForbiddenError,
    _accepts_html,
    _clamp_retry_after,
    _get_error_spec,
    _is_maintenance_mode,
    _maintenance_retry_after,
    _safe_csv_slug,
    _safe_urlsplit,
    _validate_header_pair,
    load_deploy_updates,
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
from .schemas import (
    CalendarExportRequest,
    CatalogFetchRequest,
    EmptyRequest,
    ExportPlanRequest,
    FetchExtraCoursesRequest,
    LocalOpenDkmhHighlighterRequest,
    MonitorWebhookSetRequest,
    ObserverSessionInjectRequest,
    PlanVariantsRequest,
    RadarCourseGroupsRequest,
    RadarDiscoverRequest,
    RadarExplicitRuleAddRequest,
    RadarPersonalRefreshRequest,
    RadarRuleRemoveRequest,
    RadarSessionWatchRequest,
    RadarSmartConfigRequest,
    RadarWebhookSetRequest,
    RoadmapCheckSatRequest,
    ScanStartRequest,
    SolveRequest,
    WorkspaceLoadRequest,
    WorkspaceProgramRequest,
    _format_validation_error,
    _sanitize_dkmh_highlighter_payload,
)
from .state import (
    AppState,
    SessionManager,
    _build_calendar_bundle_for_state,
    _load_demo_workspace,
)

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
    monitor_sse_lock = threading.Lock()
    monitor_sse_cancels: dict[str, set[threading.Event]] = {}

    def _on_session_evict(evicted_sid: str) -> None:
        eff_monitor.remove_user_webhook(evicted_sid)
        with monitor_sse_lock:
            cancels = list(monitor_sse_cancels.pop(evicted_sid, ()))
        if cancels:
            for cancel_ev in cancels:
                cancel_ev.set()
            with eff_monitor.lock:
                eff_monitor.cond.notify_all()

    if sessions is not None:
        sessions.health_monitor = eff_monitor
        sessions.seat_feed_hub = eff_seat_hub
        sessions.seat_observer = eff_seat_observer
        sessions.set_evict_callback(_on_session_evict)

    sse_per_session_limit = _env_int("HCMUT_MAX_SSE_PER_SESSION", 3, min_value=1)
    default_sse_global = (
        max(MAX_CONCURRENT_SSE, sessions.max_sessions * sse_per_session_limit)
        if sessions is not None
        else max(MAX_CONCURRENT_SSE, 240)
    )
    sse_limiter = SseConnectionLimiter(
        global_limit=_env_int("HCMUT_MAX_CONCURRENT_SSE", default_sse_global, min_value=1),
        per_owner_limit=sse_per_session_limit,
    )
    trust_proxy_headers = os.environ.get("HCMUT_TRUST_PROXY_HEADERS", "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
    admin_rate_lock = threading.Lock()
    admin_ip_hits: dict[str, deque[float]] = {}
    catalog_fetch_lock = threading.Lock()
    catalog_fetch_in_flight = [False]
    catalog_fetch_last_at = [0.0]
    catalog_fetch_cooldown = _env_float(
        "HCMUT_CATALOG_FETCH_COOLDOWN_SECONDS", CATALOG_FETCH_COOLDOWN_SECONDS, min_value=1.0
    )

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
            if trust_proxy_headers:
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
            return f"anon:{self._client_ip() or 'unknown'}", max(sse_per_session_limit, 6)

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
            assert sessions is not None
            is_https = self.headers.get("X-Forwarded-Proto", "").lower() == "https"
            max_age = max(60, int(sessions.ttl_seconds))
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
            if sessions is None:
                return None, state, {}
            sid_in = self._extract_sid_cookie()
            found = sessions.get_existing(sid_in)
            if found is None:
                return None, None, {}
            sid, cur_state = found
            return sid, cur_state, self._slide_cookie_headers(sid, cur_state)

        def _resolve_session(self) -> tuple[str | None, AppState, dict[str, str]]:
            if sessions is None:
                return None, state, {}
            sid_in = self._extract_sid_cookie()
            sid, cur_state, is_new = sessions.get_or_create(sid_in)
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
            """Hardened admin gate for ``/api/admin/observer/*`` (404 when unconfigured, 5 req/min IP limit, HMAC compare)."""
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
            with admin_rate_lock:
                if len(admin_ip_hits) > 256:
                    stale_ips = [
                        k for k, dq in admin_ip_hits.items() if not dq or (now_m - dq[-1]) >= 60.0
                    ]
                    for k in stale_ips:
                        del admin_ip_hits[k]
                hits = admin_ip_hits.setdefault(ip_key, deque())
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
            if path == "/health":
                with state.lock:
                    has_ws = state.workspace is not None
                mode_str = (
                    "public_demo"
                    if state.public_demo
                    else ("cloud" if state.cloud_mode else "local")
                )
                q_obj = sessions.scan_queue if sessions is not None else state.scan_queue
                sg_obj = sessions.solve_gate if sessions is not None else state.solve_gate
                q_stats = (
                    q_obj.stats()
                    if q_obj is not None
                    else {
                        "active_scans": 0,
                        "queued_scans": 0,
                        "max_concurrent_scans": _env_int("HCMUT_MAX_CONCURRENT_SCANS", 2),
                    }
                )
                sg_stats = sg_obj.stats() if sg_obj is not None else {"active_solves": 0}
                cache_stats = get_shared_dkmh_cache_stats()
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "status": "ok",
                        "maintenance": _is_maintenance_mode(),
                        "mode": mode_str,
                        "version": "0.1.0",
                        "has_workspace": has_ws,
                        "active_sessions": sessions.active_count() if sessions else 1,
                        "active_scans": q_stats["active_scans"],
                        "queued_scans": q_stats["queued_scans"],
                        "max_concurrent_scans": q_stats["max_concurrent_scans"],
                        "active_solves": sg_stats["active_solves"],
                        "dkmh_cache_entries": cache_stats["entries"],
                    },
                )
                return

            if _is_maintenance_mode():
                self._send_error(
                    HTTPStatus.SERVICE_UNAVAILABLE,
                    MAINTENANCE_MESSAGE,
                    error_code="MAINTENANCE",
                    retry_after=_maintenance_retry_after(),
                )
                return

            if path.startswith("/static/"):
                rel = path.removeprefix("/static/")
                if (
                    "/" in rel
                    or "\\" in rel
                    or ".." in rel
                    or rel.lower() in _STATIC_BLOCKED_TEMPLATES
                ):
                    self._send_error(
                        HTTPStatus.NOT_FOUND, "Không tìm thấy tệp.", error_code="NOT_FOUND"
                    )
                    return
                target = facade_override("hcmut_planner.webapp", "_WEB_DIR", _WEB_DIR) / rel
                if not target.is_file():
                    self._send_error(
                        HTTPStatus.NOT_FOUND, "Không tìm thấy tệp.", error_code="NOT_FOUND"
                    )
                    return
                mime = _MIME.get(target.suffix.lower(), "application/octet-stream")
                self._send_bytes(HTTPStatus.OK, target.read_bytes(), mime)
                return

            if path in {"/docs", "/docs/"}:
                docs_path = (
                    facade_override("hcmut_planner.webapp", "_WEB_DIR", _WEB_DIR) / "docs.html"
                )
                if not docs_path.is_file():
                    self._send_error(
                        HTTPStatus.NOT_FOUND,
                        "Không tìm thấy trang hướng dẫn.",
                        error_code="NOT_FOUND",
                        extra_headers={"Cache-Control": "no-cache"},
                    )
                    return
                self._send_bytes(
                    HTTPStatus.OK,
                    docs_path.read_bytes(),
                    _MIME[".html"],
                    {
                        "Cache-Control": "no-cache",
                        "X-Frame-Options": "DENY",
                        "Referrer-Policy": "no-referrer",
                    },
                )
                return

            if path == "/api/updates":
                qs = parse_qs(parsed_url.query)
                raw_win = (qs.get("window_hours") or [""])[0].strip()
                try:
                    win_hours = int(raw_win) if raw_win else 24
                except ValueError:
                    win_hours = 24
                payload = load_deploy_updates(window_hours=win_hours)
                self._send_json(
                    HTTPStatus.OK,
                    payload,
                    {"Cache-Control": "no-cache"},
                )
                return

            if path == "/api/admin/observer/status":
                if not self._require_admin_observer_auth(is_post=False):
                    return
                self._send_json(
                    HTTPStatus.OK,
                    {"ok": True, "observer": eff_seat_observer.status_snapshot()},
                    {"Cache-Control": "no-cache, no-store"},
                )
                return

            if path == "/api/monitor/status":
                self._send_json(
                    HTTPStatus.OK,
                    {"ok": True, "monitor": eff_monitor.get_snapshot()},
                    {"Cache-Control": "no-cache, no-store"},
                )
                return

            if path == "/api/monitor/events":
                if self.command == "HEAD":
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                    self.send_header("Cache-Control", "no-cache, no-store")
                    self.send_header("Connection", "keep-alive")
                    self.send_header("X-Accel-Buffering", "no")
                    self.send_header("X-Content-Type-Options", "nosniff")
                    self.end_headers()
                    self.close_connection = True
                    return
                raw_mon_sid = self._extract_sid_cookie()
                mon_sid = (
                    raw_mon_sid
                    if (sessions is not None and raw_mon_sid and sessions.has_session(raw_mon_sid))
                    else None
                )
                mon_owner_key, mon_owner_cap = self._sse_owner_key_and_limit(mon_sid)
                if not sse_limiter.acquire(mon_owner_key, owner_limit_override=mon_owner_cap):
                    self._send_error(
                        HTTPStatus.SERVICE_UNAVAILABLE,
                        "Hệ thống đang có quá nhiều kết nối trực tiếp cùng lúc. Vui lòng thử lại sau vài giây.",
                        error_code="SSE_LIMIT",
                        extra_headers={"Cache-Control": "no-cache, no-store"},
                        retry_after=5,
                    )
                    return
                cancel_ev = threading.Event()
                if mon_sid is not None and sessions is not None:
                    with monitor_sse_lock:
                        monitor_sse_cancels.setdefault(mon_sid, set()).add(cancel_ev)
                    if not sessions.has_session(mon_sid):
                        cancel_ev.set()
                try:
                    if hasattr(self, "connection") and self.connection is not None:
                        with suppress(OSError):
                            self.connection.settimeout(SSE_WRITE_TIMEOUT_SECONDS)
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                    self.send_header("Cache-Control", "no-cache, no-store")
                    self.send_header("Connection", "keep-alive")
                    self.send_header("X-Accel-Buffering", "no")
                    self.send_header("X-Content-Type-Options", "nosniff")
                    self.end_headers()
                    self.close_connection = True

                    def _write_monitor_sse(snap: dict[str, Any]) -> None:
                        ev_json = json.dumps(snap, ensure_ascii=False)
                        self.wfile.write(f"event: monitor\ndata: {ev_json}\n\n".encode())
                        self.wfile.flush()

                    try:
                        with eff_monitor.lock:
                            last_seq = eff_monitor.event_seq
                            initial_snap = eff_monitor._snapshot_locked()
                            running_now = eff_monitor._running
                        _write_monitor_sse(initial_snap)
                        if not running_now or eff_monitor.is_stopped() or cancel_ev.is_set():
                            return

                        deadline = (
                            facade_override("hcmut_planner.webapp", "monotonic", monotonic)()
                            + 300.0
                        )
                        while (
                            facade_override("hcmut_planner.webapp", "monotonic", monotonic)()
                            < deadline
                            and not eff_monitor.is_stopped()
                            and not cancel_ev.is_set()
                        ):
                            updated_snap: dict[str, Any] | None = None
                            with eff_monitor.lock:
                                if (
                                    eff_monitor.event_seq == last_seq
                                    and not eff_monitor.is_stopped()
                                    and not cancel_ev.is_set()
                                ):
                                    eff_monitor.cond.wait(timeout=15.0)
                                if eff_monitor.is_stopped() or cancel_ev.is_set():
                                    return
                                if eff_monitor.event_seq != last_seq:
                                    last_seq = eff_monitor.event_seq
                                    updated_snap = eff_monitor._snapshot_locked()
                            if updated_snap is not None:
                                _write_monitor_sse(updated_snap)
                                if not updated_snap.get("running"):
                                    return
                            else:
                                self.wfile.write(b": keepalive\n\n")
                                self.wfile.flush()
                    except (
                        BrokenPipeError,
                        ConnectionResetError,
                        ConnectionAbortedError,
                        TimeoutError,
                        OSError,
                    ):
                        return
                finally:
                    if mon_sid is not None:
                        with monitor_sse_lock:
                            ev_set = monitor_sse_cancels.get(mon_sid)
                            if ev_set is not None:
                                ev_set.discard(cancel_ev)
                                if not ev_set:
                                    monitor_sse_cancels.pop(mon_sid, None)
                    sse_limiter.release(mon_owner_key)
                return

            # Explicit bootstrap routes: ONLY these allocate a new cloud session.
            if path in {"/", "/index.html"}:
                _sid, cur_state, sess_headers = self._resolve_session()
                html_path = (
                    facade_override("hcmut_planner.webapp", "_WEB_DIR", _WEB_DIR) / "index.html"
                )
                page_html = html_path.read_text(encoding="utf-8").replace(
                    "__CSRF_TOKEN__", cur_state.csrf_token
                )
                self._send_bytes(
                    HTTPStatus.OK,
                    page_html.encode("utf-8"),
                    _MIME[".html"],
                    {
                        **sess_headers,
                        "X-Frame-Options": "DENY",
                        "Referrer-Policy": "no-referrer",
                    },
                )
                return

            if path == "/api/state":
                _sid, cur_state, sess_headers = self._resolve_session()
                payload = cur_state.get_state_payload()
                self._send_json(HTTPStatus.OK, payload, sess_headers)
                return

            # Read-only session-scoped GET routes: peek only, never allocate/evict cloud sessions.
            if path == "/api/catalog/programs":
                _sid, cur_state_opt, sess_headers = self._peek_session()
                if cur_state_opt is not None:
                    with cur_state_opt.lock:
                        overlay_snap = cur_state_opt.catalog_overlay
                else:
                    overlay_snap = empty_overlay()
                catalog_tree = facade_override(
                    "hcmut_planner.webapp",
                    "list_faculties_and_programs",
                    list_faculties_and_programs,
                )(overlay=overlay_snap)
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "ok": True,
                        "meta": catalog_tree["meta"],
                        "faculties": catalog_tree["faculties"],
                    },
                    sess_headers,
                )
                return

            if path == "/api/catalog/tctd-search":
                _sid, cur_state_opt, sess_headers = self._peek_session()
                qs = parse_qs(parsed_url.query)
                q_str = (qs.get("q") or [""])[0].strip()
                raw_mode = (qs.get("mode") or ["all"])[0].strip().lower()
                mode_val = raw_mode if raw_mode in {"recommended", "aux"} else "all"
                raw_fac = (qs.get("bucket") or qs.get("faculty") or [""])[0].strip()
                fac_str = raw_fac.lower() if mode_val == "aux" else raw_fac.upper()
                raw_inc = (qs.get("include_ineligible") or [""])[0].strip().lower()
                include_ineligible = raw_inc in {"1", "true", "yes", "on"}
                raw_limit = (qs.get("limit") or [""])[0].strip()
                try:
                    limit_val = int(raw_limit) if raw_limit else 40
                except ValueError:
                    limit_val = 40
                limit_val = max(1, min(100, limit_val))
                target_state = cur_state_opt if cur_state_opt is not None else state
                payload = target_state.search_tctd_catalog(
                    query=q_str,
                    faculty=fac_str,
                    mode=mode_val,
                    include_ineligible=include_ineligible,
                    limit=limit_val,
                )
                self._send_json(HTTPStatus.OK, payload, sess_headers)
                return

            if path == "/api/scan/status":
                _sid, cur_state_opt, sess_headers = self._peek_session()
                if cur_state_opt is not None:
                    with cur_state_opt.lock:
                        payload = cur_state_opt.scan_status_payload_locked()
                else:
                    payload = {
                        "status": "idle",
                        "stage": "",
                        "percent": 0,
                        "message": "",
                        "allowed_requests": 0,
                        "blocked_requests": 0,
                        "blocked_urls": [],
                        "student_name": "",
                        "queue_position": 0,
                        "queue_total": 0,
                        "queue_eta_seconds": 0,
                        "partial_failed_codes": [],
                        "has_mybk_session": False,
                        "mybk_session_age_seconds": None,
                        "error": "",
                    }
                self._send_json(HTTPStatus.OK, payload, sess_headers)
                return

            if path == "/api/monitor/webhook":
                sid, _cur_state_opt, sess_headers = self._peek_session()
                if sessions is not None and sid is None:
                    wh_payload = eff_monitor.get_user_webhook("")
                else:
                    wh_payload = eff_monitor.get_user_webhook(sid or "local")
                self._send_json(
                    HTTPStatus.OK,
                    {"ok": True, "webhook": wh_payload},
                    sess_headers,
                )
                return

            if path == "/api/radar/state":
                _sid, cur_state_opt, sess_headers = self._peek_session()
                if cur_state_opt is not None:
                    radar_payload = cur_state_opt.get_radar_snapshot()
                else:
                    radar_payload = {
                        "explicit_rules": [],
                        "max_explicit_rules": 12,
                        "smart_config": {
                            "enabled": False,
                            "min_score_gain": 2.0,
                            "focus_pillar": "any",
                            "baseline_rank": 1,
                            "cooldown_seconds": 180,
                            "max_alerts_per_hour": 12,
                        },
                        "opportunities": [],
                        "alerts": [],
                        "watched_courses_count": 0,
                        "has_live_session": False,
                        "public_demo": state.public_demo,
                        "webhook": {"configured": False, "masked": ""},
                        "feed": eff_seat_observer.public_status(),
                        "live_seats": {},
                        "live_summary": {
                            "watched_courses": 0,
                            "open_sections_count": 0,
                            "full_sections_count": 0,
                            "total_seats_left": 0,
                            "last_updated_at": "",
                            "last_age_seconds": None,
                        },
                        "quick_pick_courses": [],
                        "session_watch": {
                            "active": False,
                            "max_duration_minutes": 30,
                            "interval_seconds": 35,
                            "remaining_seconds": 0,
                            "started_at": None,
                            "expires_at": None,
                            "polls_completed": 0,
                            "last_poll_at": None,
                            "paused_reason": "",
                            "cooldown_remaining_s": 0,
                            "min_duration_minutes": 5,
                            "max_duration_limit_minutes": 240,
                            "min_interval_seconds": 30,
                        },
                    }
                self._send_json(
                    HTTPStatus.OK,
                    {"ok": True, "radar": radar_payload},
                    sess_headers,
                )
                return

            if path == "/api/radar/catalog-search":
                _sid, cur_state_opt, sess_headers = self._peek_session()
                qs = parse_qs(parsed_url.query)
                q_str = (qs.get("q", [""])[0] or "").strip()[:80]
                code_str = (qs.get("code", [""])[0] or "").strip().upper()[:16]
                try:
                    lim = max(1, min(30, int(qs.get("limit", ["16"])[0])))
                except (TypeError, ValueError):
                    lim = 16
                if cur_state_opt is not None:
                    res_payload = cur_state_opt.search_radar_catalog(
                        query=q_str, code=code_str, limit=lim
                    )
                else:
                    cat_items = [
                        {
                            "exists": True,
                            "code": cm["code"],
                            "name": cm["name"],
                            "credits": cm["credits"],
                            "in_workspace": False,
                            "in_catalog": True,
                            "has_live_groups": False,
                            "not_open_in_term": False,
                            "can_fetch_live": False,
                            "source": "catalog",
                            "age_seconds": None,
                            "groups_count": 0,
                            "open_groups_count": 0,
                            "full_groups_count": 0,
                            "total_seats_left": 0,
                            "groups": [],
                        }
                        for cm in search_all_catalog_courses(query=q_str, limit=lim)
                    ]
                    exact_hit = lookup_catalog_course(code_str) if code_str else None
                    exact_payload = (
                        {
                            "exists": exact_hit is not None,
                            "code": code_str,
                            "name": exact_hit["name"] if exact_hit else code_str,
                            "credits": exact_hit["credits"] if exact_hit else 0,
                            "in_workspace": False,
                            "in_catalog": exact_hit is not None,
                            "has_live_groups": False,
                            "not_open_in_term": False,
                            "can_fetch_live": False,
                            "source": "catalog" if exact_hit else "",
                            "age_seconds": None,
                            "groups_count": 0,
                            "open_groups_count": 0,
                            "full_groups_count": 0,
                            "total_seats_left": 0,
                            "groups": [],
                        }
                        if code_str
                        else None
                    )
                    res_payload = {
                        "ok": True,
                        "query": q_str,
                        "items": cat_items,
                        "total": len(cat_items),
                        "exact_course": exact_payload,
                        "has_live_session": False,
                    }
                self._send_json(HTTPStatus.OK, res_payload, sess_headers)
                return

            if path == "/api/radar/events":
                _sid, cur_state_opt, sess_headers = self._peek_session()
                if self.command == "HEAD":
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                    self.send_header("Cache-Control", "no-cache, no-store")
                    self.send_header("Connection", "keep-alive")
                    self.send_header("X-Accel-Buffering", "no")
                    self.send_header("X-Content-Type-Options", "nosniff")
                    for k, v in sess_headers.items():
                        _validate_header_pair(k, v)
                        self.send_header(k, v)
                    self.end_headers()
                    self.close_connection = True
                    return
                radar_owner_key, radar_owner_cap = self._sse_owner_key_and_limit(_sid)
                if not sse_limiter.acquire(radar_owner_key, owner_limit_override=radar_owner_cap):
                    self._send_error(
                        HTTPStatus.SERVICE_UNAVAILABLE,
                        "Hệ thống đang có quá nhiều kết nối trực tiếp cùng lúc. Vui lòng thử lại sau vài giây.",
                        error_code="SSE_LIMIT",
                        extra_headers=sess_headers,
                        retry_after=5,
                    )
                    return
                try:
                    if hasattr(self, "connection") and self.connection is not None:
                        with suppress(OSError):
                            self.connection.settimeout(SSE_WRITE_TIMEOUT_SECONDS)
                    for k, v in sess_headers.items():
                        _validate_header_pair(k, v)
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                    self.send_header("Cache-Control", "no-cache, no-store")
                    self.send_header("Connection", "keep-alive")
                    self.send_header("X-Accel-Buffering", "no")
                    self.send_header("X-Content-Type-Options", "nosniff")
                    for k, v in sess_headers.items():
                        self.send_header(k, v)
                    self.end_headers()
                    self.close_connection = True

                    def _write_radar_sse(event_name: str, payload_obj: dict[str, Any]) -> None:
                        ev_json = json.dumps(payload_obj, ensure_ascii=False)
                        self.wfile.write(f"event: {event_name}\ndata: {ev_json}\n\n".encode())
                        self.wfile.flush()

                    try:
                        if cur_state_opt is None:
                            _write_radar_sse("snapshot", {"ok": True, "radar": None})
                            return
                        init_snap, last_seq, seen_ids = cur_state_opt.get_radar_snapshot_with_seq()
                        _write_radar_sse("snapshot", {"ok": True, "radar": init_snap})
                        if cur_state_opt.is_radar_closed():
                            return

                        deadline = (
                            facade_override("hcmut_planner.webapp", "monotonic", monotonic)()
                            + 300.0
                        )
                        while (
                            facade_override("hcmut_planner.webapp", "monotonic", monotonic)()
                            < deadline
                            and not cur_state_opt.is_radar_closed()
                        ):
                            new_alerts: list[dict[str, Any]] = []
                            seq_changed = False
                            with cur_state_opt.lock:
                                if (
                                    cur_state_opt.radar_alert_seq == last_seq
                                    and not cur_state_opt._radar_closed
                                ):
                                    cur_state_opt.radar_alert_cond.wait(timeout=15.0)
                                if cur_state_opt._radar_closed:
                                    return
                                if cur_state_opt.radar_alert_seq != last_seq:
                                    last_seq = cur_state_opt.radar_alert_seq
                                    seq_changed = True
                                    for al in list(cur_state_opt.radar_alerts):
                                        if al.alert_id not in seen_ids:
                                            seen_ids.add(al.alert_id)
                                            new_alerts.append(al.model_dump(mode="json"))
                            if new_alerts:
                                for al_dict in reversed(new_alerts):
                                    _write_radar_sse("seat_alert", al_dict)
                                _write_radar_sse(
                                    "snapshot",
                                    {"ok": True, "radar": cur_state_opt.get_radar_snapshot()},
                                )
                            elif seq_changed:
                                _write_radar_sse(
                                    "snapshot",
                                    {"ok": True, "radar": cur_state_opt.get_radar_snapshot()},
                                )
                            else:
                                self.wfile.write(b": keepalive\n\n")
                                self.wfile.flush()
                    except (
                        BrokenPipeError,
                        ConnectionResetError,
                        ConnectionAbortedError,
                        TimeoutError,
                        OSError,
                    ):
                        return
                finally:
                    sse_limiter.release(radar_owner_key)
                return

            if path == "/api/scan/events":
                _sid, cur_state_opt, sess_headers = self._peek_session()
                if self.command == "HEAD":
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                    self.send_header("Cache-Control", "no-cache, no-store")
                    self.send_header("Connection", "keep-alive")
                    self.send_header("X-Accel-Buffering", "no")
                    self.send_header("X-Content-Type-Options", "nosniff")
                    for k, v in sess_headers.items():
                        _validate_header_pair(k, v)
                        self.send_header(k, v)
                    self.end_headers()
                    self.close_connection = True
                    return
                scan_owner_key, scan_owner_cap = self._sse_owner_key_and_limit(_sid)
                if not sse_limiter.acquire(scan_owner_key, owner_limit_override=scan_owner_cap):
                    self._send_error(
                        HTTPStatus.SERVICE_UNAVAILABLE,
                        "Hệ thống đang có quá nhiều kết nối trực tiếp cùng lúc. Vui lòng thử lại sau vài giây.",
                        error_code="SSE_LIMIT",
                        extra_headers=sess_headers,
                        retry_after=5,
                    )
                    return
                try:
                    if hasattr(self, "connection") and self.connection is not None:
                        with suppress(OSError):
                            self.connection.settimeout(SSE_WRITE_TIMEOUT_SECONDS)
                    for k, v in sess_headers.items():
                        _validate_header_pair(k, v)
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                    self.send_header("Cache-Control", "no-cache, no-store")
                    self.send_header("Connection", "keep-alive")
                    self.send_header("X-Accel-Buffering", "no")
                    self.send_header("X-Content-Type-Options", "nosniff")
                    for k, v in sess_headers.items():
                        self.send_header(k, v)
                    self.end_headers()
                    # Ensure BaseHTTPRequestHandler closes the socket once the SSE stream finishes
                    # (send_header("Connection", "keep-alive") flips close_connection=False).
                    self.close_connection = True

                    def _write_sse_status(scan_dict: dict[str, Any], has_ws_flag: bool) -> None:
                        ev_json = json.dumps(
                            {"scan": scan_dict, "has_workspace": has_ws_flag},
                            ensure_ascii=False,
                        )
                        self.wfile.write(f"event: status\ndata: {ev_json}\n\n".encode())
                        self.wfile.flush()

                    try:
                        if cur_state_opt is None:
                            _write_sse_status(
                                {
                                    "status": "idle",
                                    "stage": "",
                                    "percent": 0,
                                    "message": "",
                                    "allowed_requests": 0,
                                    "blocked_requests": 0,
                                    "blocked_urls": [],
                                    "student_name": "",
                                    "queue_position": 0,
                                    "queue_total": 0,
                                    "queue_eta_seconds": 0,
                                    "partial_failed_codes": [],
                                    "has_mybk_session": False,
                                    "mybk_session_age_seconds": None,
                                    "error": "",
                                },
                                False,
                            )
                            return

                        with cur_state_opt.lock:
                            last_seq = cur_state_opt.scan_event_seq
                            cur_scan = cur_state_opt.scan_status_payload_locked()
                            has_ws_now = cur_state_opt.workspace is not None
                        _write_sse_status(cur_scan, has_ws_now)
                        if cur_scan["status"] in {"done", "error", "idle"}:
                            return

                        deadline = (
                            facade_override("hcmut_planner.webapp", "monotonic", monotonic)()
                            + 300.0
                        )
                        while (
                            facade_override("hcmut_planner.webapp", "monotonic", monotonic)()
                            < deadline
                        ):
                            updated_payload: tuple[dict[str, Any], bool] | None = None
                            with cur_state_opt.lock:
                                if cur_state_opt._radar_closed:
                                    return
                                if cur_state_opt.scan_event_seq == last_seq:
                                    cur_state_opt.scan_event_cond.wait(timeout=10.0)
                                if cur_state_opt._radar_closed:
                                    return
                                if cur_state_opt.scan_event_seq != last_seq:
                                    last_seq = cur_state_opt.scan_event_seq
                                    updated_payload = (
                                        cur_state_opt.scan_status_payload_locked(),
                                        cur_state_opt.workspace is not None,
                                    )
                            if updated_payload is not None:
                                scan_snap, has_ws_snap = updated_payload
                                _write_sse_status(scan_snap, has_ws_snap)
                                if scan_snap["status"] in {"done", "error", "idle"}:
                                    return
                            else:
                                self.wfile.write(b": keepalive\n\n")
                                self.wfile.flush()
                    except (
                        BrokenPipeError,
                        ConnectionResetError,
                        ConnectionAbortedError,
                        TimeoutError,
                        OSError,
                    ):
                        return
                finally:
                    sse_limiter.release(scan_owner_key)
                return

            # Unknown GET routes must NEVER create or evict cloud sessions.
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
            if path in {"/api/admin/observer/session", "/api/admin/observer/stop"}:
                if not self._require_admin_observer_auth(is_post=True):
                    return
                try:
                    admin_body = self._read_json()
                    if path == "/api/admin/observer/session":
                        req_obs = ObserverSessionInjectRequest.model_validate(admin_body)
                        snap = eff_seat_observer.inject_session(
                            req_obs.cookies,
                            ttl_seconds=req_obs.ttl_seconds,
                            dot_id=req_obs.dot_id,
                            hoc_ky_id=req_obs.hoc_ky_id,
                            term=req_obs.term,
                        )
                        self._send_json(
                            HTTPStatus.OK,
                            {"ok": True, "observer": snap},
                            {"Cache-Control": "no-cache, no-store"},
                        )
                        return
                    EmptyRequest.model_validate(admin_body)
                    eff_seat_observer.stop()
                    self._send_json(
                        HTTPStatus.OK,
                        {"ok": True, "observer": eff_seat_observer.status_snapshot()},
                        {"Cache-Control": "no-cache, no-store"},
                    )
                    return
                except PayloadTooLargeError as exc:
                    self.close_connection = True
                    self._send_error(
                        HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                        str(exc),
                        error_code="PAYLOAD_TOO_LARGE",
                    )
                    return
                except ValidationError as exc:
                    self._send_error(
                        HTTPStatus.BAD_REQUEST,
                        _format_validation_error(exc),
                        error_code="BAD_REQUEST",
                    )
                    return
                except (ValueError, TypeError) as exc:
                    self._send_error(
                        HTTPStatus.BAD_REQUEST,
                        str(exc),
                        error_code="BAD_REQUEST",
                    )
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

                if path == "/api/monitor/check-now":
                    EmptyRequest.model_validate(body)
                    accepted, retry_after_s, mon_snap = eff_monitor.trigger_check_now()
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "ok": True,
                            "accepted": accepted,
                            "retry_after_s": retry_after_s,
                            "monitor": mon_snap,
                        },
                        sess_headers,
                    )
                    return

                if path in {
                    "/api/monitor/webhook",
                    "/api/monitor/webhook/test",
                    "/api/monitor/webhook/remove",
                }:
                    if cur_state.public_demo:
                        raise PublicDemoForbiddenError(
                            "Chế độ Demo công khai chỉ đọc không hỗ trợ cấu hình Discord Webhook."
                        )
                    client_ip = self._client_ip()
                    ip_ok, ip_retry_s = eff_monitor.check_webhook_ip_rate_limit(client_ip)
                    if not ip_ok:
                        self._send_json(
                            HTTPStatus.TOO_MANY_REQUESTS,
                            {
                                "ok": False,
                                "error": (
                                    f"Bạn thao tác quá nhanh. Vui lòng chờ {ip_retry_s} giây "
                                    "rồi thử lại."
                                ),
                                "code": "RATE_LIMITED",
                                "retry_after_s": ip_retry_s,
                            },
                            {**sess_headers, "Retry-After": str(ip_retry_s)},
                        )
                        return

                    if path == "/api/monitor/webhook":
                        sub_key = sid or "local"
                        try:
                            req_wh = MonitorWebhookSetRequest.model_validate(body)
                        except ValidationError as exc:
                            self._send_json(
                                HTTPStatus.BAD_REQUEST,
                                {"ok": False, "error": _format_validation_error(exc)},
                                sess_headers,
                            )
                            return
                        try:
                            wh_state = eff_monitor.set_user_webhook(
                                sub_key,
                                req_wh.webhook_url,
                                notify_on=req_wh.notify_on,
                                client_ip=client_ip,
                            )
                        except ValueError as exc:
                            self._send_json(
                                HTTPStatus.BAD_REQUEST,
                                {"ok": False, "error": str(exc)},
                                sess_headers,
                            )
                            return
                        except OverflowError as exc:
                            self._send_json(
                                HTTPStatus.TOO_MANY_REQUESTS,
                                {"ok": False, "error": str(exc), "code": "RATE_LIMITED"},
                                sess_headers,
                            )
                            return
                        if req_wh.send_test:
                            sent, retry_after_s, _test_msg, wh_state = (
                                eff_monitor.send_user_webhook_test(sub_key, client_ip=client_ip)
                            )
                            if sent:
                                msg = "Đã bật & gửi tin thử tới Discord!"
                            elif retry_after_s > 0:
                                msg = f"Đã lưu webhook (chờ {retry_after_s}s để gửi tin thử lại)."
                            else:
                                msg = "Đã lưu webhook nhưng gửi thử tới Discord thất bại — hãy kiểm tra lại link."
                            self._send_json(
                                HTTPStatus.OK,
                                {
                                    "ok": True,
                                    "webhook": wh_state,
                                    "test_sent": sent,
                                    "retry_after_s": retry_after_s,
                                    "message": msg,
                                },
                                sess_headers,
                            )
                            return
                        self._send_json(
                            HTTPStatus.OK,
                            {
                                "ok": True,
                                "webhook": wh_state,
                                "test_sent": False,
                                "retry_after_s": 0,
                                "message": "Đã lưu Discord Webhook.",
                            },
                            sess_headers,
                        )
                        return

                    if path == "/api/monitor/webhook/test":
                        EmptyRequest.model_validate(body)
                        sub_key = sid or "local"
                        sent, retry_after_s, msg, wh_state = eff_monitor.send_user_webhook_test(
                            sub_key, client_ip=client_ip
                        )
                        if not wh_state["configured"]:
                            self._send_json(
                                HTTPStatus.BAD_REQUEST,
                                {"ok": False, "error": msg, "webhook": wh_state},
                                sess_headers,
                            )
                            return
                        if not sent and retry_after_s > 0:
                            self._send_json(
                                HTTPStatus.TOO_MANY_REQUESTS,
                                {
                                    "ok": False,
                                    "error": msg,
                                    "code": "RATE_LIMITED",
                                    "retry_after_s": retry_after_s,
                                    "webhook": wh_state,
                                },
                                {**sess_headers, "Retry-After": str(retry_after_s)},
                            )
                            return
                        self._send_json(
                            HTTPStatus.OK,
                            {
                                "ok": True,
                                "sent": sent,
                                "retry_after_s": 0,
                                "webhook": wh_state,
                                "message": msg,
                            },
                            sess_headers,
                        )
                        return

                    EmptyRequest.model_validate(body)
                    sub_key = sid or "local"
                    wh_state = eff_monitor.remove_user_webhook(sub_key)
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "ok": True,
                            "webhook": wh_state,
                            "message": "Đã tắt báo Discord.",
                        },
                        sess_headers,
                    )
                    return

                if path == "/api/session/clear":
                    EmptyRequest.model_validate(body)
                    eff_monitor.remove_user_webhook(sid or "local")
                    if sessions is not None and sid is not None:
                        new_sid, new_state = sessions.rotate_session(sid)
                        rot_headers = {
                            **sess_headers,
                            "Set-Cookie": self._build_session_cookie_header(new_sid),
                        }
                        self._send_json(
                            HTTPStatus.OK,
                            {"ok": True, "csrf_token": new_state.csrf_token},
                            rot_headers,
                        )
                    else:
                        cur_state.clear_workspace()
                        self._send_json(
                            HTTPStatus.OK,
                            {"ok": True, "csrf_token": cur_state.csrf_token},
                            sess_headers,
                        )
                    return

                if path == "/api/session/ping":
                    EmptyRequest.model_validate(body)
                    ping_res = cur_state.ping_mybk_session()
                    self._send_json(HTTPStatus.OK, ping_res, sess_headers)
                    return

                if path == "/api/session/logout_mybk":
                    EmptyRequest.model_validate(body)
                    cur_state.logout_mybk()
                    self._send_json(
                        HTTPStatus.OK,
                        {"ok": True, "has_mybk_session": False},
                        sess_headers,
                    )
                    return

                if path == "/api/scan/start":
                    if cur_state.public_demo:
                        self._send_json(
                            HTTPStatus.FORBIDDEN,
                            {
                                "error": (
                                    "Chế độ Demo công khai không nhận tài khoản MyBK. "
                                    "Hãy chạy ứng dụng trên máy cá nhân để quét MyBK trực tiếp."
                                )
                            },
                            sess_headers,
                        )
                        return
                    req_scan = ScanStartRequest.model_validate(body)
                    cur_state.start_scan(
                        mode=req_scan.mode,
                        username=req_scan.username,
                        password=req_scan.password,
                        headless=req_scan.headless,
                        target_dot_hint=req_scan.target_dot_hint,
                        only_codes=tuple(req_scan.only_codes),
                        extra_codes=tuple(req_scan.extra_codes),
                        tkb_only=req_scan.tkb_only,
                        custom_busy_slots=tuple(req_scan.custom_busy_slots),
                    )
                    with cur_state.lock:
                        start_payload = {
                            "status": "running",
                            "stage": cur_state.scan_progress.stage,
                            "queue_position": cur_state.scan_progress.queue_position,
                            "queue_total": cur_state.scan_progress.queue_total,
                            "queue_eta_seconds": cur_state.scan_progress.queue_eta_seconds,
                        }
                    self._send_json(HTTPStatus.ACCEPTED, start_payload, sess_headers)
                    return

                if path == "/api/catalog/check_updates":
                    EmptyRequest.model_validate(body)
                    now = facade_override("hcmut_planner.webapp", "monotonic", monotonic)()
                    with cur_state.lock:
                        if (
                            cur_state.last_catalog_check_at > 0.0
                            and (now - cur_state.last_catalog_check_at) < 15.0
                        ):
                            wait_s = max(1, int(15.0 - (now - cur_state.last_catalog_check_at)))
                            self._send_error(
                                HTTPStatus.TOO_MANY_REQUESTS,
                                f"Vui lòng chờ {wait_s} giây trước khi kiểm tra CTĐT mới lại.",
                                error_code="RATE_LIMITED",
                                extra_headers=sess_headers,
                                retry_after=wait_s,
                            )
                            return
                        cur_state.last_catalog_check_at = now
                        overlay_snap = cur_state.catalog_overlay
                    diff = facade_override(
                        "hcmut_planner.webapp", "check_hcmut_page_updates", check_hcmut_page_updates
                    )(min_cohort=2020, overlay=overlay_snap)
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "ok": True,
                            "checked_at": diff["checked_at"],
                            "total_remote_programs": diff["total_remote_programs"],
                            "up_to_date_count": diff["up_to_date_count"],
                            "updates": diff["updates"],
                        },
                        sess_headers,
                    )
                    return

                if path == "/api/catalog/fetch_updates":
                    if cur_state.public_demo:
                        self._send_json(
                            HTTPStatus.FORBIDDEN,
                            {
                                "error": (
                                    "Chế độ Demo công khai chỉ cho phép kiểm tra danh sách, "
                                    "hãy chạy cục bộ để tải thêm CTĐT mới."
                                )
                            },
                            sess_headers,
                        )
                        return
                    req_fetch = CatalogFetchRequest.model_validate(body)
                    now_fetch = facade_override("hcmut_planner.webapp", "monotonic", monotonic)()
                    with catalog_fetch_lock:
                        if catalog_fetch_in_flight[0]:
                            self._send_error(
                                HTTPStatus.TOO_MANY_REQUESTS,
                                "Đang có tiến trình tải CTĐT chạy nền. Vui lòng chờ hoàn tất.",
                                error_code="RATE_LIMITED",
                                extra_headers=sess_headers,
                                retry_after=5,
                            )
                            return
                        if (
                            catalog_fetch_last_at[0] > 0.0
                            and (now_fetch - catalog_fetch_last_at[0]) < catalog_fetch_cooldown
                        ):
                            wait_s = max(
                                1,
                                math.ceil(
                                    catalog_fetch_cooldown - (now_fetch - catalog_fetch_last_at[0])
                                ),
                            )
                            self._send_error(
                                HTTPStatus.TOO_MANY_REQUESTS,
                                f"Vui lòng chờ {wait_s} giây trước khi tải thêm CTĐT mới.",
                                error_code="RATE_LIMITED",
                                extra_headers=sess_headers,
                                retry_after=wait_s,
                            )
                            return
                        catalog_fetch_in_flight[0] = True
                    try:
                        with cur_state.lock:
                            overlay_snap = cur_state.catalog_overlay
                        raw_cache_dir = (
                            None
                            if cur_state.is_ephemeral
                            else (cur_state.root_dir / "data" / "hcmut_pdfs_raw")
                        )
                        updated_overlay, sync_summary = facade_override(
                            "hcmut_planner.webapp",
                            "fetch_and_ingest_hcmut_updates",
                            fetch_and_ingest_hcmut_updates,
                        )(
                            req_fetch.keys,
                            min_cohort=2020,
                            overlay=overlay_snap,
                            raw_pdf_cache_dir=raw_cache_dir,
                            max_items=8,
                        )
                        with cur_state.lock:
                            cur_state.catalog_overlay = updated_overlay
                            cur_state.workspace_version += 1
                            cur_state._clear_memos_locked()
                        if not cur_state.is_ephemeral:
                            save_local_overlay(cur_state.root_dir, updated_overlay)
                    finally:
                        with catalog_fetch_lock:
                            catalog_fetch_in_flight[0] = False
                            catalog_fetch_last_at[0] = facade_override(
                                "hcmut_planner.webapp", "monotonic", monotonic
                            )()
                    ingested_out = [
                        {
                            "program_id": str(item.get("program_id") or item.get("key") or ""),
                            "faculty": str(item.get("faculty") or ""),
                            "major": str(item.get("major") or ""),
                            "cohort": str(item.get("cohort") or ""),
                            "courses_count": int(item.get("courses_count") or 0),
                        }
                        for item in sync_summary.get("ingested", ())
                    ]
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "ok": True,
                            "ingested": ingested_out,
                            "skipped": list(sync_summary.get("skipped", ())),
                            "meta": sync_summary.get("meta", {}),
                        },
                        sess_headers,
                    )
                    return

                if path == "/api/workspace/load":
                    req_load = WorkspaceLoadRequest.model_validate(body)
                    if req_load.source == "demo":
                        ws = _load_demo_workspace()
                    elif req_load.source == "program_demo":
                        with cur_state.lock:
                            overlay_snap = cur_state.catalog_overlay
                        try:
                            ws = build_demo_workspace_for_program(
                                req_load.program_id,
                                target_semester=req_load.target_semester,
                                overlay=overlay_snap,
                            )
                        except KeyError as exc:
                            raise ValueError(
                                f"Không tìm thấy chương trình đào tạo '{req_load.program_id}'."
                            ) from exc
                        prog_meta = get_program_by_id(req_load.program_id, overlay=overlay_snap)
                        if prog_meta is not None:
                            ws = ws.model_copy(
                                update={
                                    "program_id": str(prog_meta.get("id") or req_load.program_id),
                                    "faculty_name": str(prog_meta.get("faculty") or ""),
                                    "cohort_year": (
                                        int(prog_meta["cohort_year"])
                                        if prog_meta.get("cohort_year")
                                        else None
                                    ),
                                }
                            )
                    elif req_load.source == "cache":
                        if cur_state.is_ephemeral or not cur_state.cache_path.exists():
                            raise ValueError(
                                "Chưa có bản quét lưu cục bộ (data/cache/latest_workspace.json)."
                            )
                        ws = WorkspaceData.model_validate_json(
                            cur_state.cache_path.read_text(encoding="utf-8-sig")
                        )
                    else:
                        assert req_load.workspace is not None
                        ws = req_load.workspace
                    result = cur_state.load_workspace(
                        ws, save_cache=(req_load.source == "json" and not cur_state.is_ephemeral)
                    )
                    with cur_state.lock:
                        flt_dump = cur_state.last_filter.model_dump()
                        is_demo_val = cur_state.is_demo_workspace()
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "ok": True,
                            "is_demo": is_demo_val,
                            "filter": flt_dump,
                            "result": result,
                        },
                        sess_headers,
                    )
                    return

                if path == "/api/workspace/program":
                    req_prog = WorkspaceProgramRequest.model_validate(body)
                    try:
                        payload = cur_state.set_workspace_program(req_prog.program_id or "")
                    except LookupError as exc:
                        self._send_json(
                            HTTPStatus.NOT_FOUND,
                            {"error": str(exc)},
                            sess_headers,
                        )
                        return
                    self._send_json(HTTPStatus.OK, payload, sess_headers)
                    return

                if path == "/api/workspace/fetch-extra-courses":
                    req_extra = FetchExtraCoursesRequest.model_validate(body)
                    payload = cur_state.fetch_extra_courses(
                        req_extra.codes,
                        force_include=bool(req_extra.force_include),
                    )
                    self._send_json(HTTPStatus.OK, payload, sess_headers)
                    return

                if path == "/api/solve":
                    ws_pref_ctx = {"workspace_prefixes": cur_state.get_workspace_section_prefixes()}
                    flt = cur_state._clamp_filter_for_mode(
                        SolveRequest.model_validate(body, context=ws_pref_ctx)
                    )
                    result = cur_state.run_solve(flt)
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "ok": True,
                            "filter": flt.model_dump(),
                            "result": result,
                            "requirements_audit": result.get("requirements_audit"),
                        },
                        sess_headers,
                    )
                    return

                if path == "/api/roadmap/check-sat":
                    req_sat = RoadmapCheckSatRequest.model_validate(body)
                    ws_pref_ctx = {"workspace_prefixes": cur_state.get_workspace_section_prefixes()}
                    eff_flt = (
                        cur_state._clamp_filter_for_mode(
                            SolveRequest.model_validate(req_sat.filter, context=ws_pref_ctx)
                        )
                        if isinstance(req_sat.filter, dict) and req_sat.filter
                        else None
                    )
                    sat_payload = cur_state.check_roadmap_sat_candidates(
                        req_sat.codes,
                        flt=eff_flt,
                    )
                    self._send_json(HTTPStatus.OK, sat_payload, sess_headers)
                    return

                if path == "/api/plan/variants":
                    req_var = PlanVariantsRequest.model_validate(body)
                    with cur_state.lock:
                        ws = cur_state.workspace
                        res_snap = cur_state.last_result
                        last_flt = cur_state.last_filter
                    if ws is None or not isinstance(res_snap, dict):
                        self._send_json(
                            HTTPStatus.BAD_REQUEST,
                            {"error": "Chưa nạp dữ liệu MyBK."},
                            sess_headers,
                        )
                        return
                    target_cluster = next(
                        (
                            cl
                            for cl in res_snap.get("clusters", ())
                            if isinstance(cl, dict) and int(cl.get("rank", 0)) == req_var.rank
                        ),
                        None,
                    )
                    if target_cluster is None:
                        self._send_json(
                            HTTPStatus.NOT_FOUND,
                            {"error": f"Không tìm thấy phương án hạng #{req_var.rank}."},
                            sess_headers,
                        )
                        return
                    ws_pref_ctx = {"workspace_prefixes": cur_state.get_workspace_section_prefixes()}
                    eff_flt = cur_state._clamp_filter_for_mode(
                        SolveRequest.model_validate(req_var.filter, context=ws_pref_ctx)
                        if isinstance(req_var.filter, dict) and req_var.filter
                        else last_flt
                    )
                    variants = cur_state.get_cluster_variants(
                        req_var.rank,
                        flt=eff_flt,
                        max_variants=req_var.max_variants,
                    )
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "rank": req_var.rank,
                            "variant_count": len(variants),
                            "variants": variants,
                        },
                        sess_headers,
                    )
                    return

                if path == "/api/export/plan.csv":
                    req_exp = ExportPlanRequest.model_validate(body)
                    with cur_state.lock:
                        ws = cur_state.workspace
                    chosen, resolved_var_idx = cur_state.resolve_plan_variant(
                        req_exp.rank, req_exp.variant_index
                    )
                    if not chosen or not ws:
                        raise ValueError("Chưa có kế hoạch để xuất CSV.")
                    csv_bytes = export_plan_detail_csv(chosen, ws.term)
                    var_suffix = f"_v{resolved_var_idx}" if resolved_var_idx > 1 else ""
                    term_slug = _safe_csv_slug(ws.term)
                    fname = f"hcmut_{term_slug}_plan_{chosen['rank']}{var_suffix}.csv"
                    self._send_bytes(
                        HTTPStatus.OK,
                        csv_bytes,
                        "text/csv; charset=utf-8",
                        {**sess_headers, "Content-Disposition": f'attachment; filename="{fname}"'},
                    )
                    return

                if path == "/api/export/clusters.csv":
                    EmptyRequest.model_validate(body)
                    with cur_state.lock:
                        res = cur_state.last_result
                        ws = cur_state.workspace
                    if not res or not ws:
                        raise ValueError("Chưa có dữ liệu cụm môn để xuất CSV.")
                    csv_bytes = export_clusters_csv(res)
                    term_slug = _safe_csv_slug(ws.term)
                    fname = f"hcmut_{term_slug}_clusters.csv"
                    self._send_bytes(
                        HTTPStatus.OK,
                        csv_bytes,
                        "text/csv; charset=utf-8",
                        {**sess_headers, "Content-Disposition": f'attachment; filename="{fname}"'},
                    )
                    return

                if path in {"/api/calendar/preview", "/api/export/calendar.ics"}:
                    req_cal = CalendarExportRequest.model_validate(body)
                    bundle = _build_calendar_bundle_for_state(cur_state, req_cal)
                    if path == "/api/calendar/preview":
                        clean_events = [
                            {
                                "summary": ev["summary"],
                                "location": ev["location"],
                                "description": ev["description"],
                                "start_iso": ev["start_iso"],
                                "end_iso": ev["end_iso"],
                                "recurrence": ev["recurrence"],
                                "colorId": ev["colorId"],
                                "is_dkmh_reminder": ev["is_dkmh_reminder"],
                                "is_custom_block": bool(ev.get("is_custom_block", False)),
                                "custom_block_id": str(ev.get("custom_block_id") or ""),
                                "custom_kind": str(ev.get("custom_kind") or ""),
                                "google_url": ev["google_url"],
                                "gapi_event": ev["gapi_event"],
                                "code": ev.get("code", ""),
                                "name": ev.get("name", ev["summary"]),
                                "group": ev.get("group", ""),
                                "room": ev.get("room", ""),
                                "campus": ev.get("campus", ""),
                                "weekday": ev.get("weekday"),
                                "start_period": ev.get("start_period"),
                                "end_period": ev.get("end_period"),
                                "periods": ev.get("periods", ""),
                                "weeks_count": ev.get("weeks_count", 1),
                            }
                            for ev in bundle["events"]
                        ]
                        self._send_json(
                            HTTPStatus.OK,
                            {
                                "ok": True,
                                "calendar_name": bundle["calendar_name"],
                                "semester": bundle["semester"],
                                "start_monday": bundle["start_monday"],
                                "single_week_current": bundle["single_week_current"],
                                "week_range_label": bundle["week_range_label"],
                                "event_count": bundle["event_count"],
                                "excluded_holiday_weeks": bundle["excluded_holiday_weeks"],
                                "events": clean_events,
                                "dkmh_reminder": bundle["dkmh_reminder"],
                                "selected_rank": bundle.get("selected_rank"),
                                "selected_variant_index": bundle.get("selected_variant_index"),
                            },
                            sess_headers,
                        )
                        return
                    ics_bytes = format_ical_calendar(
                        bundle["events"], calendar_name=bundle["calendar_name"]
                    )
                    fname = safe_ics_filename(bundle["calendar_name"] or bundle["semester"])
                    self._send_bytes(
                        HTTPStatus.OK,
                        ics_bytes,
                        "text/calendar; charset=utf-8",
                        {
                            **sess_headers,
                            "Content-Disposition": f'attachment; filename="{fname}"',
                        },
                    )
                    return

                if path == "/api/radar/discover":
                    req_disc = RadarDiscoverRequest.model_validate(body)
                    disc_res = cur_state.discover_radar_opportunities(
                        baseline_rank=req_disc.baseline_rank,
                        min_score_gain=req_disc.min_score_gain,
                        focus_pillar=req_disc.focus_pillar,
                        max_opportunities=req_disc.max_opportunities,
                    )
                    self._send_json(HTTPStatus.OK, disc_res, sess_headers)
                    return

                if path == "/api/radar/watch/add":
                    req_add = RadarExplicitRuleAddRequest.model_validate(body)
                    add_res = cur_state.add_radar_rule(
                        course_code=req_add.course_code,
                        target_group=req_add.target_group,
                        allowed_prefixes=req_add.allowed_prefixes,
                        min_seats=req_add.min_seats,
                        fit_current_schedule=req_add.fit_current_schedule,
                        campus_pref=req_add.campus_pref,
                        protect_free_weekdays=req_add.protect_free_weekdays,
                    )
                    self._send_json(HTTPStatus.OK, add_res, sess_headers)
                    return

                if path == "/api/radar/watch/remove":
                    req_rem = RadarRuleRemoveRequest.model_validate(body)
                    rem_res = cur_state.remove_radar_rule(req_rem.rule_id)
                    self._send_json(HTTPStatus.OK, rem_res, sess_headers)
                    return

                if path == "/api/radar/smart":
                    req_sm = RadarSmartConfigRequest.model_validate(body)
                    sm_res = cur_state.update_radar_smart_config(
                        enabled=req_sm.enabled,
                        min_score_gain=req_sm.min_score_gain,
                        focus_pillar=req_sm.focus_pillar,
                        baseline_rank=req_sm.baseline_rank,
                        cooldown_seconds=req_sm.cooldown_seconds,
                        max_alerts_per_hour=req_sm.max_alerts_per_hour,
                    )
                    self._send_json(HTTPStatus.OK, sm_res, sess_headers)
                    return

                if path == "/api/radar/alerts/clear":
                    EmptyRequest.model_validate(body)
                    clr_res = cur_state.clear_radar_alerts()
                    self._send_json(HTTPStatus.OK, clr_res, sess_headers)
                    return

                if path in {"/api/radar/webhook", "/api/radar/webhook/remove"}:
                    if cur_state.public_demo:
                        raise PublicDemoForbiddenError(
                            "Chế độ Demo công khai chỉ đọc không hỗ trợ cấu hình Discord Webhook."
                        )
                    client_ip = self._client_ip()
                    ip_ok, ip_retry_s = eff_monitor.check_webhook_ip_rate_limit(client_ip)
                    if not ip_ok:
                        self._send_json(
                            HTTPStatus.TOO_MANY_REQUESTS,
                            {
                                "ok": False,
                                "error": (
                                    f"Bạn thao tác quá nhanh. Vui lòng chờ {ip_retry_s} giây "
                                    "rồi thử lại."
                                ),
                                "code": "RATE_LIMITED",
                                "retry_after_s": ip_retry_s,
                            },
                            {**sess_headers, "Retry-After": str(ip_retry_s)},
                        )
                        return
                    if path == "/api/radar/webhook":
                        req_rwh = RadarWebhookSetRequest.model_validate(body)
                        rwh_res = cur_state.set_radar_webhook(
                            req_rwh.webhook_url,
                            send_test=req_rwh.send_test,
                        )
                        self._send_json(HTTPStatus.OK, rwh_res, sess_headers)
                        return
                    EmptyRequest.model_validate(body)
                    rm_rwh = cur_state.remove_radar_webhook()
                    self._send_json(HTTPStatus.OK, rm_rwh, sess_headers)
                    return

                if path == "/api/radar/refresh":
                    req_ref = RadarPersonalRefreshRequest.model_validate(body)
                    ref_res = cur_state.trigger_personal_radar_refresh(req_ref.codes)
                    if ref_res.get("rate_limited"):
                        retry_s = int(ref_res.get("retry_after_s", 30))
                        self._send_json(
                            HTTPStatus.TOO_MANY_REQUESTS,
                            ref_res,
                            {**sess_headers, "Retry-After": str(retry_s)},
                        )
                        return
                    self._send_json(HTTPStatus.OK, ref_res, sess_headers)
                    return

                if path == "/api/radar/session-watch":
                    req_sw = RadarSessionWatchRequest.model_validate(body)
                    sw_res = cur_state.set_radar_session_watch(
                        active=req_sw.active,
                        max_duration_minutes=req_sw.max_duration_minutes,
                        interval_seconds=req_sw.interval_seconds,
                    )
                    self._send_json(HTTPStatus.OK, sw_res, sess_headers)
                    return

                if path == "/api/radar/course-groups":
                    req_cg = RadarCourseGroupsRequest.model_validate(body)
                    cg_res = cur_state.fetch_radar_course_groups(req_cg.course_code)
                    if cg_res.get("rate_limited"):
                        retry_s = int(cg_res.get("retry_after_s", 5))
                        self._send_json(
                            HTTPStatus.TOO_MANY_REQUESTS,
                            cg_res,
                            {**sess_headers, "Retry-After": str(retry_s)},
                        )
                        return
                    self._send_json(HTTPStatus.OK, cg_res, sess_headers)
                    return

                if path == "/api/local/open-dkmh-highlighter":
                    if cur_state.public_demo:
                        self._send_json(
                            HTTPStatus.FORBIDDEN,
                            {
                                "error": (
                                    "Chế độ Demo công khai chỉ đọc không hỗ trợ mở "
                                    "trình duyệt Edge cục bộ."
                                ),
                                "code": "PUBLIC_DEMO",
                            },
                            sess_headers,
                        )
                        return
                    if cur_state.cloud_mode:
                        self._send_json(
                            HTTPStatus.BAD_REQUEST,
                            {
                                "error": (
                                    "Tính năng mở Edge với phiên MyBK đã lưu chỉ khả dụng "
                                    "khi chạy cục bộ (localhost)."
                                ),
                                "code": "LOCAL_ONLY",
                            },
                            sess_headers,
                        )
                        return
                    with cur_state.lock:
                        storage_snap = (
                            copy.deepcopy(cur_state.mybk_storage_state)
                            if cur_state.has_mybk_session() and cur_state.mybk_storage_state
                            else None
                        )
                    if storage_snap is None:
                        self._send_json(
                            HTTPStatus.BAD_REQUEST,
                            {
                                "error": (
                                    "Chưa có phiên đăng nhập MyBK trong bộ nhớ. "
                                    "Vui lòng đăng nhập/quét MyBK trước."
                                ),
                                "code": "NO_MYBK_SESSION",
                            },
                            sess_headers,
                        )
                        return

                    req_local = LocalOpenDkmhHighlighterRequest.model_validate(body)
                    clean_payload = _sanitize_dkmh_highlighter_payload(req_local.payload)
                    script_path = (
                        facade_override("hcmut_planner.webapp", "_WEB_DIR", _WEB_DIR)
                        / "bkplan-dkmh-highlighter.user.js"
                    )
                    if not script_path.is_file():
                        self._send_json(
                            HTTPStatus.INTERNAL_SERVER_ERROR,
                            {"error": "Không tìm thấy tệp script tô sáng MyBK cục bộ."},
                            sess_headers,
                        )
                        return
                    userscript_source = script_path.read_text(encoding="utf-8")
                    launch_res = facade_override(
                        "hcmut_planner.webapp",
                        "open_dkmh_with_cached_session_browser",
                        open_dkmh_with_cached_session_browser,
                    )(
                        storage_snap,
                        clean_payload,
                        userscript_source,
                    )
                    self._send_json(HTTPStatus.OK, launch_res, sess_headers)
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

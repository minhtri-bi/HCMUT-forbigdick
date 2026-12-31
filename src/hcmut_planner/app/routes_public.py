"""Pre-session public routes and admin observer routes (Layer 5).

CRITICAL INVARIANT: All GET routes in this module execute BEFORE ``_resolve_session()``.
Docs, deploy updates and campus news MUST return ``Cache-Control: no-cache``,
emit zero ``Set-Cookie`` headers, and allocate zero cloud sessions.
"""

from __future__ import annotations

from http import HTTPStatus
from typing import Any
from urllib.parse import SplitResult, parse_qs

from pydantic import ValidationError

from ..mybk.http_client import get_shared_dkmh_cache_stats
from .errors import (
    _MIME,
    _STATIC_BLOCKED_TEMPLATES,
    PayloadTooLargeError,
    _is_maintenance_mode,
    get_web_dir,
    load_deploy_updates,
)
from .queues import _env_int
from .routes_context import ServerContext
from .schemas import EmptyRequest, ObserverSessionInjectRequest, _format_validation_error


def handle_health_get(handler: Any, ctx: ServerContext) -> None:
    """Serve ``GET /health`` before maintenance mode and before session allocation."""
    with ctx.state.lock:
        has_ws = ctx.state.workspace is not None
    mode_str = (
        "public_demo" if ctx.state.public_demo else ("cloud" if ctx.state.cloud_mode else "local")
    )
    q_obj = ctx.sessions.scan_queue if ctx.sessions is not None else ctx.state.scan_queue
    sg_obj = ctx.sessions.solve_gate if ctx.sessions is not None else ctx.state.solve_gate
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
    handler._send_json(
        HTTPStatus.OK,
        {
            "status": "ok",
            "maintenance": _is_maintenance_mode(),
            "mode": mode_str,
            "version": "0.1.0",
            "has_workspace": has_ws,
            "active_sessions": ctx.sessions.active_count() if ctx.sessions else 1,
            "active_scans": q_stats["active_scans"],
            "queued_scans": q_stats["queued_scans"],
            "max_concurrent_scans": q_stats["max_concurrent_scans"],
            "active_solves": sg_stats["active_solves"],
            "dkmh_cache_entries": cache_stats["entries"],
        },
    )


def handle_pre_session_get(
    handler: Any,
    ctx: ServerContext,
    path: str,
    parsed_url: SplitResult,
) -> bool:
    """Handle pre-session public/static/docs/updates/admin GET routes. Return True if matched."""
    if path.startswith("/static/"):
        rel = path.removeprefix("/static/")
        if "/" in rel or "\\" in rel or ".." in rel or rel.lower() in _STATIC_BLOCKED_TEMPLATES:
            handler._send_error(HTTPStatus.NOT_FOUND, "Không tìm thấy tệp.", error_code="NOT_FOUND")
            return True
        target = get_web_dir() / rel
        if not target.is_file():
            handler._send_error(HTTPStatus.NOT_FOUND, "Không tìm thấy tệp.", error_code="NOT_FOUND")
            return True
        mime = _MIME.get(target.suffix.lower(), "application/octet-stream")
        handler._send_bytes(
            HTTPStatus.OK,
            target.read_bytes(),
            mime,
            extra_headers={"Cache-Control": "no-cache"},
        )
        return True

    if path in {"/docs", "/docs/"}:
        docs_path = get_web_dir() / "docs.html"
        if not docs_path.is_file():
            handler._send_error(
                HTTPStatus.NOT_FOUND,
                "Không tìm thấy trang hướng dẫn.",
                error_code="NOT_FOUND",
                extra_headers={"Cache-Control": "no-cache"},
            )
            return True
        handler._send_bytes(
            HTTPStatus.OK,
            docs_path.read_bytes(),
            _MIME[".html"],
            {
                "Cache-Control": "no-cache",
                "X-Frame-Options": "DENY",
                "Referrer-Policy": "no-referrer",
            },
        )
        return True

    if path == "/api/campus-news":
        # Embedded servers may not have started the background worker at boot.
        ctx.campus_news.start(handler.server.stopping)
        handler._send_json(HTTPStatus.OK, ctx.campus_news.snapshot(), {"Cache-Control": "no-cache"})
        return True

    if path == "/api/updates":
        qs = parse_qs(parsed_url.query)
        raw_win = (qs.get("window_hours") or [""])[0].strip()
        try:
            win_hours = int(raw_win) if raw_win else 24
        except ValueError:
            win_hours = 24
        payload = load_deploy_updates(window_hours=win_hours)
        handler._send_json(
            HTTPStatus.OK,
            payload,
            {"Cache-Control": "no-cache"},
        )
        return True

    if path == "/api/admin/observer/status":
        if not handler._require_admin_observer_auth(is_post=False):
            return True
        handler._send_json(
            HTTPStatus.OK,
            {"ok": True, "observer": ctx.seat_observer.status_snapshot()},
            {"Cache-Control": "no-cache, no-store"},
        )
        return True

    return False


def handle_admin_post(handler: Any, ctx: ServerContext, path: str) -> bool:
    """Handle Bearer-authenticated ``/api/admin/observer/*`` POST routes before session lookup."""
    if path not in {"/api/admin/observer/session", "/api/admin/observer/stop"}:
        return False
    if not handler._require_admin_observer_auth(is_post=True):
        return True
    try:
        admin_body = handler._read_json()
        if path == "/api/admin/observer/session":
            req_obs = ObserverSessionInjectRequest.model_validate(admin_body)
            snap = ctx.seat_observer.inject_session(
                req_obs.cookies,
                ttl_seconds=req_obs.ttl_seconds,
                dot_id=req_obs.dot_id,
                hoc_ky_id=req_obs.hoc_ky_id,
                term=req_obs.term,
            )
            handler._send_json(
                HTTPStatus.OK,
                {"ok": True, "observer": snap},
                {"Cache-Control": "no-cache, no-store"},
            )
            return True
        EmptyRequest.model_validate(admin_body)
        ctx.seat_observer.stop()
        handler._send_json(
            HTTPStatus.OK,
            {"ok": True, "observer": ctx.seat_observer.status_snapshot()},
            {"Cache-Control": "no-cache, no-store"},
        )
        return True
    except PayloadTooLargeError as exc:
        handler.close_connection = True
        handler._send_error(
            HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
            str(exc),
            error_code="PAYLOAD_TOO_LARGE",
        )
        return True
    except ValidationError as exc:
        handler._send_error(
            HTTPStatus.BAD_REQUEST,
            _format_validation_error(exc),
            error_code="BAD_REQUEST",
        )
        return True
    except (ValueError, TypeError) as exc:
        handler._send_error(
            HTTPStatus.BAD_REQUEST,
            str(exc),
            error_code="BAD_REQUEST",
        )
        return True

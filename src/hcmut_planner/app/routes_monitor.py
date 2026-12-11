"""MyBK Health Monitor HTTP & SSE routes (Layer 5)."""

from __future__ import annotations

import threading
from http import HTTPStatus
from typing import Any

from pydantic import ValidationError

from .errors import PublicDemoForbiddenError
from .routes_context import ServerContext
from .schemas import EmptyRequest, MonitorWebhookSetRequest, _format_validation_error
from .sse import SseStepResult, stream_sse
from .state import AppState


def handle_pre_session_get(handler: Any, ctx: ServerContext, path: str) -> bool:
    """Handle pre-session ``/api/monitor/status`` and ``/api/monitor/events`` GET routes."""
    eff_monitor = ctx.monitor
    if path == "/api/monitor/status":
        handler._send_json(
            HTTPStatus.OK,
            {"ok": True, "monitor": eff_monitor.get_snapshot()},
            {"Cache-Control": "no-cache, no-store"},
        )
        return True

    if path == "/api/monitor/events":
        sessions = ctx.sessions
        raw_mon_sid = handler._extract_sid_cookie()
        mon_sid = (
            raw_mon_sid
            if (sessions is not None and raw_mon_sid and sessions.has_session(raw_mon_sid))
            else None
        )
        owner_key, owner_cap = handler._sse_owner_key_and_limit(mon_sid)
        cancel_ev = threading.Event()
        last_seq_box = [0]

        def _on_enter() -> None:
            if mon_sid is not None and sessions is not None:
                with ctx.monitor_sse_lock:
                    ctx.monitor_sse_cancels.setdefault(mon_sid, set()).add(cancel_ev)
                if not sessions.has_session(mon_sid):
                    cancel_ev.set()

        def _on_exit() -> None:
            if mon_sid is not None:
                with ctx.monitor_sse_lock:
                    ev_set = ctx.monitor_sse_cancels.get(mon_sid)
                    if ev_set is not None:
                        ev_set.discard(cancel_ev)
                        if not ev_set:
                            ctx.monitor_sse_cancels.pop(mon_sid, None)

        def _initial_step() -> SseStepResult:
            with eff_monitor.lock:
                last_seq_box[0] = eff_monitor.event_seq
                initial_snap = eff_monitor._snapshot_locked()
                running_now = eff_monitor._running
            keep_going = bool(
                running_now and not eff_monitor.is_stopped() and not cancel_ev.is_set()
            )
            return [("monitor", initial_snap)], keep_going

        def _next_step(timeout_s: float) -> SseStepResult:
            updated_snap: dict[str, Any] | None = None
            with eff_monitor.lock:
                if (
                    eff_monitor.event_seq == last_seq_box[0]
                    and not eff_monitor.is_stopped()
                    and not cancel_ev.is_set()
                ):
                    eff_monitor.cond.wait(timeout=timeout_s)
                if eff_monitor.is_stopped() or cancel_ev.is_set():
                    return [], False
                if eff_monitor.event_seq != last_seq_box[0]:
                    last_seq_box[0] = eff_monitor.event_seq
                    updated_snap = eff_monitor._snapshot_locked()
            if updated_snap is not None:
                return [("monitor", updated_snap)], bool(updated_snap.get("running"))
            return [], True

        stream_sse(
            handler,
            sse_limiter=ctx.sse_limiter,
            owner_key=owner_key,
            owner_limit_override=owner_cap,
            initial_step=_initial_step,
            next_step=_next_step,
            keepalive_interval_seconds=15.0,
            max_duration_seconds=300.0,
            extra_headers=None,
            reject_headers={"Cache-Control": "no-cache, no-store"},
            on_enter=_on_enter,
            on_exit=_on_exit,
            should_continue=lambda: (not eff_monitor.is_stopped()) and (not cancel_ev.is_set()),
        )
        return True

    return False


def handle_peek_get(handler: Any, ctx: ServerContext, path: str) -> bool:
    """Handle read-only peek-session ``GET /api/monitor/webhook``."""
    if path != "/api/monitor/webhook":
        return False
    sid, _cur_state_opt, sess_headers = handler._peek_session()
    if ctx.sessions is not None and sid is None:
        wh_payload = ctx.monitor.get_user_webhook("")
    else:
        wh_payload = ctx.monitor.get_user_webhook(sid or "local")
    handler._send_json(
        HTTPStatus.OK,
        {"ok": True, "webhook": wh_payload},
        sess_headers,
    )
    return True


def handle_post(
    handler: Any,
    ctx: ServerContext,
    path: str,
    body: dict[str, Any],
    sid: str | None,
    cur_state: AppState,
    sess_headers: dict[str, str],
) -> bool:
    """Handle CSRF-validated ``/api/monitor/*`` POST routes."""
    eff_monitor = ctx.monitor
    if path == "/api/monitor/check-now":
        EmptyRequest.model_validate(body)
        accepted, retry_after_s, mon_snap = eff_monitor.trigger_check_now()
        handler._send_json(
            HTTPStatus.OK,
            {
                "ok": True,
                "accepted": accepted,
                "retry_after_s": retry_after_s,
                "monitor": mon_snap,
            },
            sess_headers,
        )
        return True

    if path not in {
        "/api/monitor/webhook",
        "/api/monitor/webhook/test",
        "/api/monitor/webhook/remove",
    }:
        return False

    if cur_state.public_demo:
        raise PublicDemoForbiddenError(
            "Chế độ Demo công khai chỉ đọc không hỗ trợ cấu hình Discord Webhook."
        )
    client_ip = handler._client_ip()
    ip_ok, ip_retry_s = eff_monitor.check_webhook_ip_rate_limit(client_ip)
    if not ip_ok:
        handler._send_json(
            HTTPStatus.TOO_MANY_REQUESTS,
            {
                "ok": False,
                "error": f"Bạn thao tác quá nhanh. Vui lòng chờ {ip_retry_s} giây rồi thử lại.",
                "code": "RATE_LIMITED",
                "retry_after_s": ip_retry_s,
            },
            {**sess_headers, "Retry-After": str(ip_retry_s)},
        )
        return True

    sub_key = sid or "local"
    if path == "/api/monitor/webhook":
        try:
            req_wh = MonitorWebhookSetRequest.model_validate(body)
        except ValidationError as exc:
            handler._send_json(
                HTTPStatus.BAD_REQUEST,
                {"ok": False, "error": _format_validation_error(exc)},
                sess_headers,
            )
            return True
        try:
            wh_state = eff_monitor.set_user_webhook(
                sub_key,
                req_wh.webhook_url,
                notify_on=req_wh.notify_on,
                client_ip=client_ip,
            )
        except ValueError as exc:
            handler._send_json(
                HTTPStatus.BAD_REQUEST,
                {"ok": False, "error": str(exc)},
                sess_headers,
            )
            return True
        except OverflowError as exc:
            handler._send_json(
                HTTPStatus.TOO_MANY_REQUESTS,
                {"ok": False, "error": str(exc), "code": "RATE_LIMITED"},
                sess_headers,
            )
            return True
        if req_wh.send_test:
            sent, retry_after_s, _test_msg, wh_state = eff_monitor.send_user_webhook_test(
                sub_key, client_ip=client_ip
            )
            if sent:
                msg = "Đã bật & gửi tin thử tới Discord!"
            elif retry_after_s > 0:
                msg = f"Đã lưu webhook (chờ {retry_after_s}s để gửi tin thử lại)."
            else:
                msg = "Đã lưu webhook nhưng gửi thử tới Discord thất bại — hãy kiểm tra lại link."
            handler._send_json(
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
            return True
        handler._send_json(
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
        return True

    if path == "/api/monitor/webhook/test":
        EmptyRequest.model_validate(body)
        sent, retry_after_s, msg, wh_state = eff_monitor.send_user_webhook_test(
            sub_key, client_ip=client_ip
        )
        if not wh_state["configured"]:
            handler._send_json(
                HTTPStatus.BAD_REQUEST,
                {"ok": False, "error": msg, "webhook": wh_state},
                sess_headers,
            )
            return True
        if not sent and retry_after_s > 0:
            handler._send_json(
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
            return True
        handler._send_json(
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
        return True

    EmptyRequest.model_validate(body)
    wh_state = eff_monitor.remove_user_webhook(sub_key)
    handler._send_json(
        HTTPStatus.OK,
        {
            "ok": True,
            "webhook": wh_state,
            "message": "Đã tắt báo Discord.",
        },
        sess_headers,
    )
    return True

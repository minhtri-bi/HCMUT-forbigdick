"""Unified Server-Sent Events (SSE) streaming helper for Layer 5 HTTP routes.

Consolidates the identical HEAD-probe, ``SseConnectionLimiter`` admission/release,
socket write timeout, SSE response headers, keep-alive loop, eviction wakeups,
and disconnect cleanup across ``/api/monitor/events``, ``/api/radar/events``,
and ``/api/scan/events``.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Generator, Sequence
from contextlib import suppress
from http import HTTPStatus
from time import monotonic
from typing import Any

from .errors import SSE_WRITE_TIMEOUT_SECONDS, _validate_header_pair
from .http_dispatch import ReadyHTTPServer
from .queues import SseConnectionLimiter

SseEvent = tuple[str, Any]
SseStepResult = tuple[Sequence[SseEvent], bool]


def _write_sse_headers(handler: Any, extra_headers: dict[str, str] | None = None) -> None:
    validated: list[tuple[str, str]] = []
    if extra_headers:
        for k, v in extra_headers.items():
            validated.append(_validate_header_pair(k, v))
    handler.send_response(HTTPStatus.OK)
    handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
    handler.send_header("Cache-Control", "no-cache, no-store")
    handler.send_header("Connection", "keep-alive")
    handler.send_header("X-Accel-Buffering", "no")
    handler.send_header("X-Content-Type-Options", "nosniff")
    for k, v in validated:
        handler.send_header(k, v)
    handler.end_headers()
    # Ensure BaseHTTPRequestHandler closes the socket once the SSE stream finishes
    # (send_header("Connection", "keep-alive") flips close_connection=False).
    handler.close_connection = True


def _write_sse_event(handler: Any, event_name: str, payload: Any) -> None:
    ev_json = json.dumps(payload, ensure_ascii=False)
    handler.wfile.write(f"event: {event_name}\ndata: {ev_json}\n\n".encode())
    handler.wfile.flush()


def stream_sse(
    handler: Any,
    *,
    sse_limiter: SseConnectionLimiter,
    owner_key: str,
    owner_limit_override: int | None,
    initial_step: Callable[[], SseStepResult],
    next_step: Callable[[float], SseStepResult],
    keepalive_interval_seconds: float = 15.0,
    max_duration_seconds: float = 300.0,
    extra_headers: dict[str, str] | None = None,
    reject_headers: dict[str, str] | None = None,
    on_enter: Callable[[], None] | None = None,
    on_exit: Callable[[], None] | None = None,
    should_continue: Callable[[], bool] | None = None,
) -> None:
    """Serve one Server-Sent Events stream with unified admission, headers, keepalive, and cleanup.

    Parameters
    ----------
    handler:
        Active ``BaseHTTPRequestHandler`` instance.
    sse_limiter:
        Shared ``SseConnectionLimiter`` enforcing global + per-owner concurrency caps.
    owner_key / owner_limit_override:
        Accounting owner key and optional per-owner override (e.g., anonymous IP cap).
    initial_step:
        Callable returning ``(initial_events, keep_going)``.
    next_step:
        Callable receiving ``keepalive_interval_seconds`` and returning
        ``(new_events, keep_going)``. When ``new_events`` is empty and ``keep_going``
        is ``True``, a ``: keepalive`` comment frame is emitted.
    on_enter / on_exit:
        Optional lifecycle hooks called after ``sse_limiter.acquire`` succeeds and
        guaranteed to run in ``finally`` before ``sse_limiter.release``.
    should_continue:
        Optional fast predicate checked before each wait cycle (e.g., monitor stopped / evicted).
    """
    if getattr(handler, "command", "GET") == "HEAD":
        _write_sse_headers(handler, extra_headers)
        return

    if not sse_limiter.acquire(owner_key, owner_limit_override=owner_limit_override):
        handler._send_error(
            HTTPStatus.SERVICE_UNAVAILABLE,
            "Hệ thống đang có quá nhiều kết nối trực tiếp cùng lúc. Vui lòng thử lại sau vài giây.",
            error_code="SSE_LIMIT",
            extra_headers=reject_headers if reject_headers is not None else extra_headers,
            retry_after=5,
        )
        return

    server = getattr(handler, "server", None)
    stopping = server.stopping if isinstance(server, ReadyHTTPServer) else None

    def run() -> Generator[bool, None, None]:
        try:
            if on_enter is not None:
                on_enter()
            if hasattr(handler, "connection") and handler.connection is not None:
                with suppress(OSError):
                    handler.connection.settimeout(SSE_WRITE_TIMEOUT_SECONDS)
            _write_sse_headers(handler, extra_headers)
            init_events, keep_going = initial_step()
            for ev_name, ev_payload in init_events:
                _write_sse_event(handler, ev_name, ev_payload)
            if keep_going and stopping is not None:
                # Yield ownership only after the first flush, and only for streams
                # that actually have more work. close() also runs the limiter cleanup.
                yield True
            deadline = monotonic() + max_duration_seconds
            heartbeat = monotonic() + keepalive_interval_seconds
            while keep_going and (should_continue is None or should_continue()):
                now = monotonic()
                if now >= deadline or (stopping is not None and stopping.is_set()):
                    break
                wait = max(0.0, min(deadline, heartbeat) - now)
                if stopping is not None:
                    # Existing route Conditions wake immediately for events/eviction;
                    # also notice server shutdown without waiting a full heartbeat.
                    wait = min(wait, 1.0)
                events, keep_going = next_step(wait)
                if events:
                    for ev_name, ev_payload in events:
                        _write_sse_event(handler, ev_name, ev_payload)
                elif keep_going and monotonic() >= heartbeat:
                    handler.wfile.write(b": keepalive\n\n")
                    handler.wfile.flush()
                else:
                    continue
                heartbeat = monotonic() + keepalive_interval_seconds
        except OSError:
            return
        finally:
            try:
                if on_exit is not None:
                    on_exit()
            finally:
                sse_limiter.release(owner_key)

    frames = run()
    if next(frames, False):
        handler.stream_tail = frames

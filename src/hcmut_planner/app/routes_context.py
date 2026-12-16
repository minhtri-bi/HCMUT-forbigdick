"""Shared immutable server wiring context passed to Layer 5 domain route modules."""

from __future__ import annotations

import threading
from collections import deque
from dataclasses import dataclass, field

from ..mybk.monitor import MybkHealthMonitor
from ..mybk.seat_radar import EphemeralObserverPoller, SeatFeedHub
from .campus_news import CampusNews
from .queues import SseConnectionLimiter
from .state import AppState, SessionManager


@dataclass
class ServerContext:
    """Shared per-server resources injected into ``routes_*.py`` handlers."""

    state: AppState
    sessions: SessionManager | None
    monitor: MybkHealthMonitor
    seat_hub: SeatFeedHub
    seat_observer: EphemeralObserverPoller
    sse_limiter: SseConnectionLimiter
    sse_per_session_limit: int
    trust_proxy_headers: bool
    catalog_fetch_cooldown: float
    campus_news: CampusNews
    monitor_sse_lock: threading.Lock = field(default_factory=threading.Lock)
    monitor_sse_cancels: dict[str, set[threading.Event]] = field(default_factory=dict)
    admin_rate_lock: threading.Lock = field(default_factory=threading.Lock)
    admin_ip_hits: dict[str, deque[float]] = field(default_factory=dict)
    catalog_fetch_lock: threading.Lock = field(default_factory=threading.Lock)
    catalog_fetch_in_flight: list[bool] = field(default_factory=lambda: [False])
    catalog_fetch_last_at: list[float] = field(default_factory=lambda: [0.0])

    def on_session_evict(self, evicted_sid: str) -> None:
        """Remove session's monitor webhook and immediately wake its monitor SSE streams."""
        self.monitor.remove_user_webhook(evicted_sid)
        with self.monitor_sse_lock:
            cancels = list(self.monitor_sse_cancels.pop(evicted_sid, ()))
        if cancels:
            for cancel_ev in cancels:
                cancel_ev.set()
            with self.monitor.lock:
                self.monitor.cond.notify_all()

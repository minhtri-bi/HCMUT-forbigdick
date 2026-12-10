"""FIFO scan concurrency queue and solve gate for single/multi-user deployments (Layer 5)."""

from __future__ import annotations

import logging
import os
import threading
from collections import deque
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass
from time import monotonic

from ..domain.text import facade_override

logger = logging.getLogger(__name__)


def _env_int(name: str, default: int, *, min_value: int = 1) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return max(min_value, int(raw))
    except ValueError:
        return default


def _env_float(name: str, default: float, *, min_value: float = 1.0) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return max(min_value, float(raw))
    except ValueError:
        return default


class QueueFullError(RuntimeError):
    """Raised when the bounded scan queue or CP-SAT solve gate cannot admit another request."""


@dataclass
class _ScanTicket:
    granted: bool = False
    on_queue_update: Callable[[int, int, int], None] | None = None
    started_at: float = 0.0
    released: bool = False


class FifoScanQueue:
    """Strict FIFO bounded concurrency gate for MyBK scans with live position & rolling EMA ETA."""

    QUEUE_FULL_MSG = (
        "Hệ thống đang phục vụ nhiều lượt quét cùng lúc (hàng đợi đã đầy). "
        "Vui lòng thử lại sau vài giây."
    )

    def __init__(
        self,
        *,
        max_concurrent: int | None = None,
        max_queued: int | None = None,
        initial_ema_seconds: float = 8.0,
    ) -> None:
        self._cond = threading.Condition()
        self._max_concurrent = max(
            1,
            int(
                max_concurrent
                if max_concurrent is not None
                else _env_int("HCMUT_MAX_CONCURRENT_SCANS", 2, min_value=1)
            ),
        )
        self._max_queued = max(
            0,
            int(
                max_queued
                if max_queued is not None
                else _env_int("HCMUT_MAX_SCAN_QUEUE", 24, min_value=0)
            ),
        )
        self._active = 0
        self._waiters: deque[_ScanTicket] = deque()
        self._ema_seconds = max(3.0, min(30.0, float(initial_ema_seconds)))

    def _estimate_eta_locked(self, pos: int) -> int:
        if pos <= 0:
            return 0
        return max(1, round((pos * self._ema_seconds) / self._max_concurrent))

    def _snapshot_notifications_locked(
        self,
    ) -> list[tuple[Callable[[int, int, int], None], int, int, int]]:
        total = len(self._waiters)
        out: list[tuple[Callable[[int, int, int], None], int, int, int]] = []
        for idx, waiter in enumerate(self._waiters, start=1):
            if waiter.on_queue_update is not None:
                out.append((waiter.on_queue_update, idx, total, self._estimate_eta_locked(idx)))
        return out

    @staticmethod
    def _fire_notifications(
        notifications: list[tuple[Callable[[int, int, int], None], int, int, int]],
    ) -> None:
        for cb, pos, total, eta in notifications:
            try:
                cb(pos, total, eta)
            except Exception:
                logger.debug("Queue update callback error ignored", exc_info=True)

    def reserve(
        self,
        *,
        on_queue_update: Callable[[int, int, int], None] | None = None,
    ) -> tuple[_ScanTicket, int, int, int]:
        """Reserve an active slot or FIFO queue position (raises QueueFullError when full)."""
        notifications: list[tuple[Callable[[int, int, int], None], int, int, int]] = []
        with self._cond:
            if self._active < self._max_concurrent and not self._waiters:
                self._active += 1
                ticket = _ScanTicket(
                    granted=True,
                    started_at=facade_override("hcmut_planner.webapp", "monotonic", monotonic)(),
                )
                return ticket, 0, 0, 0
            if len(self._waiters) >= self._max_queued:
                raise QueueFullError(self.QUEUE_FULL_MSG)
            ticket = _ScanTicket(granted=False, on_queue_update=on_queue_update)
            self._waiters.append(ticket)
            pos = len(self._waiters)
            total = pos
            eta = self._estimate_eta_locked(pos)
            # Notify waiters whose queue_total changed (excluding the newly reserved ticket,
            # which receives its initial (pos, total, eta) directly from the return tuple).
            for idx, waiter in enumerate(self._waiters, start=1):
                if waiter is not ticket and waiter.on_queue_update is not None:
                    notifications.append(
                        (waiter.on_queue_update, idx, total, self._estimate_eta_locked(idx))
                    )
        self._fire_notifications(notifications)
        return ticket, pos, total, eta

    def wait_for_slot(self, ticket: _ScanTicket) -> None:
        """Block strictly in FIFO order until the reserved ticket is granted (exits cleanly if cancelled)."""
        with self._cond:
            while not ticket.granted and not ticket.released:
                self._cond.wait()
            if not ticket.granted and ticket.released:
                raise RuntimeError("Scan queue ticket cancelled before grant")

    def acquire(
        self,
        *,
        on_queue_update: Callable[[int, int, int], None] | None = None,
    ) -> _ScanTicket:
        """Reserve and wait until granted (convenience blocking API)."""
        ticket, pos, total, eta = self.reserve(on_queue_update=on_queue_update)
        if pos > 0 and on_queue_update is not None:
            self._fire_notifications([(on_queue_update, pos, total, eta)])
        if not ticket.granted:
            self.wait_for_slot(ticket)
        return ticket

    def release(self, ticket: _ScanTicket) -> None:
        """Release an active slot (or cancel a queued ticket) and wake the next FIFO waiter."""
        notifications: list[tuple[Callable[[int, int, int], None], int, int, int]] = []
        with self._cond:
            if ticket.released:
                return
            ticket.released = True
            if not ticket.granted:
                try:
                    self._waiters.remove(ticket)
                except ValueError:
                    pass
                self._cond.notify_all()
                notifications = self._snapshot_notifications_locked()
            else:
                dur = max(
                    0.1,
                    facade_override("hcmut_planner.webapp", "monotonic", monotonic)()
                    - ticket.started_at,
                )
                self._ema_seconds = max(3.0, min(30.0, 0.7 * self._ema_seconds + 0.3 * dur))
                if self._waiters:
                    nxt = self._waiters.popleft()
                    nxt.granted = True
                    nxt.started_at = facade_override(
                        "hcmut_planner.webapp", "monotonic", monotonic
                    )()
                    self._cond.notify_all()
                    notifications = self._snapshot_notifications_locked()
                else:
                    self._active = max(0, self._active - 1)
        self._fire_notifications(notifications)

    def stats(self) -> dict[str, int]:
        with self._cond:
            return {
                "active_scans": self._active,
                "queued_scans": len(self._waiters),
                "max_concurrent_scans": self._max_concurrent,
                "max_queued_scans": self._max_queued,
            }


@dataclass
class _SolveTicket:
    granted: bool = False
    released: bool = False


class FifoSolveGate:
    """Strict FIFO concurrency gate for CPU-bound CP-SAT solves (protects 0.1 vCPU)."""

    SOLVE_BUSY_MSG = (
        "Hệ thống xếp lịch đang phục vụ nhiều lượt tính toán cùng lúc. "
        "Vui lòng thử lại sau vài giây."
    )

    def __init__(
        self,
        *,
        max_concurrent: int = 1,
        timeout_seconds: float = 30.0,
    ) -> None:
        self._cond = threading.Condition()
        self._max_concurrent = max(1, int(max_concurrent))
        self._timeout_seconds = max(0.05, float(timeout_seconds))
        self._active = 0
        self._waiters: deque[_SolveTicket] = deque()

    def acquire(self, *, timeout: float | None = None) -> _SolveTicket:
        eff_timeout = self._timeout_seconds if timeout is None else max(0.01, float(timeout))
        deadline = facade_override("hcmut_planner.webapp", "monotonic", monotonic)() + eff_timeout
        with self._cond:
            if self._active < self._max_concurrent and not self._waiters:
                self._active += 1
                return _SolveTicket(granted=True)
            ticket = _SolveTicket(granted=False)
            self._waiters.append(ticket)
            while not ticket.granted:
                rem = deadline - facade_override("hcmut_planner.webapp", "monotonic", monotonic)()
                if rem <= 0.0:
                    try:
                        self._waiters.remove(ticket)
                    except ValueError:
                        pass
                    raise QueueFullError(self.SOLVE_BUSY_MSG)
                self._cond.wait(timeout=rem)
            return ticket

    def release(self, ticket: _SolveTicket) -> None:
        with self._cond:
            if ticket.released:
                return
            ticket.released = True
            if not ticket.granted:
                try:
                    self._waiters.remove(ticket)
                except ValueError:
                    pass
                return
            if self._waiters:
                nxt = self._waiters.popleft()
                nxt.granted = True
                self._cond.notify_all()
            else:
                self._active = max(0, self._active - 1)

    @contextmanager
    def slot(self, *, timeout: float | None = None) -> Generator[None]:
        ticket = self.acquire(timeout=timeout)
        try:
            yield
        finally:
            self.release(ticket)

    def stats(self) -> dict[str, int]:
        with self._cond:
            return {
                "active_solves": self._active,
                "queued_solves": len(self._waiters),
                "max_concurrent_solves": self._max_concurrent,
            }


class SseConnectionLimiter:
    """Thread-safe global + per-owner SSE connection limiter preventing single-user starvation."""

    def __init__(self, *, global_limit: int = 240, per_owner_limit: int = 3) -> None:
        self._lock = threading.Lock()
        self._global_limit = max(1, int(global_limit))
        self._per_owner_limit = max(1, int(per_owner_limit))
        self._active_total = 0
        self._active_by_owner: dict[str, int] = {}

    @property
    def global_limit(self) -> int:
        return self._global_limit

    @property
    def per_owner_limit(self) -> int:
        return self._per_owner_limit

    def acquire(self, owner_key: str, *, owner_limit_override: int | None = None) -> bool:
        """Atomically admit one SSE stream if both global and per-owner caps allow it."""
        key = owner_key or "anon"
        eff_owner_limit = (
            max(1, int(owner_limit_override))
            if owner_limit_override is not None
            else self._per_owner_limit
        )
        with self._lock:
            if self._active_total >= self._global_limit:
                return False
            cur_owner = self._active_by_owner.get(key, 0)
            if cur_owner >= eff_owner_limit:
                return False
            self._active_total += 1
            self._active_by_owner[key] = cur_owner + 1
            return True

    def release(self, owner_key: str) -> None:
        """Release one previously acquired SSE slot for ``owner_key`` (safe no-op if absent)."""
        key = owner_key or "anon"
        with self._lock:
            cur_owner = self._active_by_owner.get(key, 0)
            if cur_owner <= 0:
                return
            self._active_total = max(0, self._active_total - 1)
            if cur_owner <= 1:
                self._active_by_owner.pop(key, None)
            else:
                self._active_by_owner[key] = cur_owner - 1

    def stats(self) -> dict[str, int]:
        with self._lock:
            return {
                "active_total": self._active_total,
                "active_owners": len(self._active_by_owner),
                "global_limit": self._global_limit,
                "per_owner_limit": self._per_owner_limit,
            }

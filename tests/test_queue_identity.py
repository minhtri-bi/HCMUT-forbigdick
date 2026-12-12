from concurrent.futures import ThreadPoolExecutor
from threading import Event, Thread
from time import monotonic, sleep

import pytest

from hcmut_planner.app.queues import FifoScanQueue, FifoSolveGate, QueueFullError


def _wait_for_queued_solves(gate: FifoSolveGate, count: int) -> None:
    deadline = monotonic() + 2
    while gate.stats()["queued_solves"] != count:
        assert monotonic() < deadline, f"Expected {count} queued solves, got {gate.stats()}"
        sleep(0.001)


@pytest.mark.parametrize("capacity", [1, 3])
def test_later_solve_timeout_preserves_fifo_and_capacity(capacity: int) -> None:
    gate = FifoSolveGate(max_concurrent=capacity, timeout_seconds=5)
    holders = [gate.acquire() for _ in range(capacity)]

    def assert_load(active: int, queued: int) -> None:
        stats = gate.stats()
        assert (stats["active_solves"], stats["queued_solves"]) == (active, queued)

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(gate.acquire)
        _wait_for_queued_solves(gate, 1)
        with pytest.raises(QueueFullError):
            gate.acquire(timeout=0.01)
        assert_load(capacity, 1)

        last = pool.submit(gate.acquire)
        _wait_for_queued_solves(gate, 2)
        gate.release(holders[0])
        first_ticket = first.result(timeout=2)
        gate.release(holders[0])
        assert_load(capacity, 1)
        gate.release(first_ticket)
        last_ticket = last.result(timeout=2)
        assert_load(capacity, 0)
        gate.release(last_ticket)
    for holder in holders[1:]:
        gate.release(holder)
    assert_load(0, 0)
    with gate.slot(timeout=0.1):
        assert_load(1, 0)
    assert_load(0, 0)


def test_cancel_waiting_scan_wakes_only_its_owner_and_preserves_fifo(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queue = FifoScanQueue(max_concurrent=1, max_queued=3)
    holder, *_ = queue.reserve()
    first, *_ = queue.reserve()
    cancelled, *_ = queue.reserve()
    updates: list[tuple[int, int]] = []
    last, *_ = queue.reserve(on_queue_update=lambda p, total, eta: updates.append((p, total)))

    # Observe entry under the condition lock so cancellation cannot precede the blocking wait.
    waiting = Event()
    wait = queue._cond.wait

    def signal_wait(timeout: float | None = None) -> bool:
        waiting.set()
        return wait(timeout)

    monkeypatch.setattr(queue._cond, "wait", signal_wait)
    errors: list[RuntimeError] = []

    def wait_for_cancelled_ticket() -> None:
        try:
            queue.wait_for_slot(cancelled)
        except RuntimeError as exc:
            errors.append(exc)

    waiter = Thread(target=wait_for_cancelled_ticket, daemon=True)
    waiter.start()
    assert waiting.wait(timeout=2)
    assert queue.cancel_waiting(cancelled)
    waiter.join(timeout=2)
    assert not waiter.is_alive() and errors
    assert not cancelled.granted
    assert updates[-1] == (2, 2)
    assert not queue.cancel_waiting(cancelled)
    queue.release(cancelled)
    assert queue.stats()["queued_scans"] == 2
    assert queue.stats()["active_scans"] == 1

    queue.release(holder)
    assert first.granted and not last.granted
    assert not queue.cancel_waiting(first)
    queue.release(holder)
    assert not last.granted
    queue.release(first)
    assert last.granted
    queue.release(last)
    assert queue.stats()["active_scans"] == queue.stats()["queued_scans"] == 0

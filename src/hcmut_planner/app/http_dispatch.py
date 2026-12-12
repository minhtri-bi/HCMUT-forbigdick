"""Bounded HTTP admission. Only the stdlib request handler interprets HTTP bytes."""

from __future__ import annotations

import io
import logging
import selectors
import socket
import threading
from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from time import monotonic
from typing import Any, cast

from .errors import REQUEST_SOCKET_TIMEOUT_SECONDS
from .queues import _env_int

_BUSY = (
    b"HTTP/1.0 503 Service Unavailable\r\nRetry-After: 1\r\nConnection: close\r\n"
    b"Cache-Control: no-store\r\nContent-Length: 0\r\n\r\n"
)
# At the stdlib's per-line threshold let its parser handle large requests/errors.
_PREFETCH_LIMIT = 65_537


class _RequestInput(io.RawIOBase):
    """Replay the selector's bytes, including any over-read POST body, exactly once."""

    def __init__(self, sock: socket.socket, prefix: bytes | bytearray, deadline: float):
        self.sock = sock
        self.prefix = memoryview(prefix)
        self.deadline = deadline

    def readable(self) -> bool:
        return True

    def readinto(self, buf: Any) -> int:
        if self.prefix:
            count = min(len(buf), len(self.prefix))
            buf[:count] = self.prefix[:count]
            self.prefix = self.prefix[count:] if count < len(self.prefix) else memoryview(b"")
            return count
        # Bound the whole upload, not just the gap between two short reads.
        remaining = self.deadline - monotonic()
        if remaining <= 0:
            raise TimeoutError("Request read deadline exceeded")
        self.sock.settimeout(remaining)
        try:
            return self.sock.recv_into(buf)
        finally:
            self.sock.settimeout(REQUEST_SOCKET_TIMEOUT_SECONDS)


class ReadyRequestHandler(BaseHTTPRequestHandler):
    timeout = REQUEST_SOCKET_TIMEOUT_SECONDS
    stream_tail: Generator[bool, None, None] | None = None

    def __init__(
        self,
        request: socket.socket,
        client_address: tuple[str, int],
        server: ThreadingHTTPServer,
        *,
        received: _RequestInput | None = None,
    ):
        self._received = received
        super().__init__(request, client_address, server)

    def setup(self) -> None:
        super().setup()
        if self._received is not None:
            self.rfile.close()
            self.rfile = io.BufferedReader(self._received)
            self._received = None

    def finish(self) -> None:
        # The stream worker owns final flush/close after the ordinary worker yields.
        if self.stream_tail is None:
            super().finish()


@dataclass(slots=True)
class _Pending:
    address: tuple[str, int]
    deadline: float
    prefix: bytearray | None = None

    def receive(self, sock: socket.socket) -> bytes | bytearray | None:
        try:
            data = sock.recv(8192)
        except BlockingIOError:
            return None
        except OSError:
            return b""
        start = 0
        prefix: bytes | bytearray = data
        if self.prefix is not None:
            start = max(0, len(self.prefix) - 2)
            self.prefix.extend(data)
            prefix = self.prefix
        # Framing hint only; the handler receives every byte unmodified.
        if (
            not data
            or len(prefix) >= _PREFETCH_LIMIT
            or prefix.find(b"\n\r\n", start) >= 0
            or prefix.find(b"\n\n", start) >= 0
        ):
            return prefix
        if self.prefix is None:
            self.prefix = bytearray(data)
        return None


class ReadyHTTPServer(ThreadingHTTPServer):
    """Preserve the HTTPServer API; idle accepts never consume an execution slot."""

    # Do not allow Windows to dual-bind a stale planner's listening address.
    allow_reuse_address = False
    request_queue_size = 128

    def __init__(self, address: tuple[str, int], handler: type[ReadyRequestHandler]):
        workers = min(64, _env_int("HCMUT_HTTP_WORKERS", 12))
        # Windows' default selector uses select(), with a 512-socket limit.
        self._pending_limit = min(256, _env_int("HCMUT_HTTP_PENDING", 128))
        queued = min(128, _env_int("HCMUT_HTTP_QUEUE", workers, min_value=0))
        self._slots = threading.BoundedSemaphore(workers + queued)
        self._requests = ThreadPoolExecutor(workers, thread_name_prefix="bkplan-http")
        self._handler = handler
        self.stopping = threading.Event()
        self._stopped = threading.Event()
        self._serving = threading.Event()
        self._active_lock = threading.Condition()
        self._active: set[socket.socket] = set()
        self._wake_read, self._wake_write = socket.socketpair()
        self._wake_write.setblocking(False)
        super().__init__(address, handler)

    def _finish(self, sock: socket.socket) -> None:
        try:
            self.shutdown_request(sock)
        finally:
            with self._active_lock:
                self._active.remove(sock)
                if not self._active:
                    self._active_lock.notify_all()

    def _stream(self, handler: ReadyRequestHandler, tail: Generator[bool, None, None]) -> None:
        try:
            next(tail, None)
        finally:
            try:
                handler.finish()
            finally:
                self._finish(handler.request)

    def _run(self, sock: socket.socket, item: _Pending, prefix: bytes | bytearray) -> None:
        transferred = False
        try:
            if self.stopping.is_set():
                return
            handler = self._handler(
                sock, item.address, self, received=_RequestInput(sock, prefix, item.deadline)
            )
            tail = handler.stream_tail
            if tail is not None:
                handler.stream_tail = None
                # Only admitted, genuinely long-lived streams need a stack. Don't
                # retain an idle pool of SSE threads after a burst of subscribers.
                try:
                    threading.Thread(
                        target=self._stream, args=(handler, tail), name="bkplan-sse", daemon=True
                    ).start()
                except RuntimeError:
                    tail.close()
                    handler.finish()
                    raise
                transferred = True
        except Exception:
            # Pool futures have no waiting result consumer. Surface unexpected failures here.
            logging.getLogger(__name__).exception("HTTP request worker failed")
        finally:
            if not transferred:
                self._finish(sock)
            self._slots.release()

    def _admit(self, sock: socket.socket, item: _Pending, prefix: bytes | bytearray) -> None:
        if not self._slots.acquire(blocking=False):
            self._reject(sock)
            return
        with self._active_lock:
            self._active.add(sock)
        self._requests.submit(self._run, sock, item, prefix)

    def process_request(self, request: Any, client_address: tuple[str, int]) -> None:
        # Also bound explicit, one-shot BaseServer.handle_request() calls.
        deadline = monotonic() + REQUEST_SOCKET_TIMEOUT_SECONDS
        self._admit(request, _Pending(client_address, deadline), b"")

    def _reject(self, sock: socket.socket) -> None:
        # Never wait on an overloaded client's receive window in the selector thread.
        with suppress(OSError):
            sock.setblocking(False)
            sock.send(_BUSY)
        self.shutdown_request(sock)

    def serve_forever(self, poll_interval: float = 0.5) -> None:
        pending: dict[socket.socket, _Pending] = {}
        if self._stopped.is_set():
            # Existing SSE jobs retain the previous run's set cancellation event.
            self.stopping = threading.Event()
        self._stopped.clear()
        self._serving.set()
        try:
            with selectors.DefaultSelector() as sel:
                sel.register(self.socket, selectors.EVENT_READ)
                sel.register(self._wake_read, selectors.EVENT_READ)
                while not self.stopping.is_set():
                    now = monotonic()
                    while pending:
                        oldest = next(iter(pending))
                        if pending[oldest].deadline > now:
                            break
                        del pending[oldest]
                        sel.unregister(oldest)
                        oldest.close()
                    wait = poll_interval
                    if pending:
                        wait = min(wait, next(iter(pending.values())).deadline - now)
                    accept = False
                    for key, _ in sel.select(wait):
                        sock = cast(socket.socket, key.fileobj)
                        if sock is self.socket:
                            accept = True
                            continue
                        if sock is self._wake_read:
                            self._wake_read.recv(4096)
                            continue
                        item: _Pending = key.data
                        prefix = item.receive(sock)
                        if prefix is None:
                            continue
                        sel.unregister(sock)
                        del pending[sock]
                        if prefix:
                            self._admit(sock, item, prefix)
                        else:
                            sock.close()
                    if accept and not self.stopping.is_set():
                        try:
                            sock, addr = self.get_request()
                        except OSError:
                            continue
                        if not self.verify_request(sock, addr):
                            self.shutdown_request(sock)
                            continue
                        # A bank of idle browser preconnects must not lock out new arrivals.
                        if len(pending) >= self._pending_limit:
                            oldest = next(iter(pending))
                            sel.unregister(oldest)
                            del pending[oldest]
                            self._reject(oldest)
                        sock.setblocking(False)
                        item = _Pending(addr, monotonic() + REQUEST_SOCKET_TIMEOUT_SECONDS)
                        pending[sock] = item
                        sel.register(sock, selectors.EVENT_READ, item)
                    self.service_actions()
        finally:
            self.stopping.set()
            for sock in pending:
                sock.close()
            self._interrupt_active()
            self._serving.clear()
            self._stopped.set()

    def _interrupt_active(self) -> None:
        with self._active_lock:
            for sock in self._active:
                with suppress(OSError):
                    sock.shutdown(socket.SHUT_RDWR)

    def shutdown(self) -> None:
        self.stopping.set()
        with suppress(OSError):
            self._wake_write.send(b"\0")
        self._stopped.wait()

    def server_close(self) -> None:
        if self._serving.is_set():
            self.shutdown()
        self.stopping.set()
        self._interrupt_active()
        super().server_close()
        self._requests.shutdown(wait=True)
        with self._active_lock:
            self._active_lock.wait_for(lambda: not self._active)
        self._wake_read.close()
        self._wake_write.close()

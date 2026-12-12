"""Loopback HTTP resource budgets; no student data or upstream services."""

import http.client
import json
import socket
import threading
from contextlib import ExitStack, closing, contextmanager

import pytest

from hcmut_planner.app import server as app_server


@contextmanager
def _serving(tmp_path, *, cloud=False):
    server, state = app_server.create_server(port=0, root_dir=tmp_path, cloud_mode=cloud)
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 20}, daemon=True
    )
    thread.start()
    try:
        yield server, state
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
        assert not thread.is_alive()


def _connect(server):
    return socket.create_connection(server.server_address, timeout=3)


def _response(sock):
    with http.client.HTTPResponse(sock) as resp:
        resp.begin()
        return resp.status, resp.headers, resp.read()


def _get(server, path="/health"):
    with closing(http.client.HTTPConnection(*server.server_address, timeout=3)) as client:
        client.request("GET", path)
        with client.getresponse() as resp:
            return resp.status, resp.headers, resp.read()


def test_preconnects_and_fragmented_headers_leave_worker_available(tmp_path, monkeypatch):
    monkeypatch.setenv("HCMUT_HTTP_WORKERS", "1")
    monkeypatch.setenv("HCMUT_HTTP_PENDING", "2")
    with _serving(tmp_path, cloud=True) as (server, _), ExitStack() as clients:
        oldest = clients.enter_context(_connect(server))
        partial = clients.enter_context(_connect(server))
        partial.sendall(b"GET /health HTTP/1.1\r\nHost: localhost\r\n\r")
        status, headers, body = _get(server)
        health = json.loads(body)
        assert status == 200 and health["mode"] == "cloud" and health["active_sessions"] == 0
        assert headers["Set-Cookie"] is None
        # Even a full waiting room of idle clients cannot monopolize admission.
        status, headers, _ = _response(oldest)
        assert status == 503 and int(headers["Retry-After"]) >= 1
        partial.sendall(b"\n")
        assert _response(partial)[0] == 200


@pytest.mark.parametrize("chunked", [False, True])
def test_prefetched_and_remaining_post_bytes_reach_original_parser(tmp_path, chunked):
    with _serving(tmp_path) as (server, state), _connect(server) as sock:
        payload = json.dumps({"sample": "x" * 12_000}).encode()
        if chunked:
            framing = "Transfer-Encoding: chunked"
            body = f"{len(payload):x}\r\n".encode() + payload + b"\r\n0\r\n\r\n"
        else:
            framing = f"Content-Length: {len(payload)}"
            body = payload
        headers = (
            f"POST /not-an-endpoint HTTP/1.1\r\nHost: localhost\r\n{framing}\r\n"
            f"X-CSRF-Token: {state.csrf_token}\r\n\r\n"
        )
        sock.sendall(headers.encode() + body)
        status, _, response = _response(sock)
        # Only valid CSRF + complete, decoded JSON reaches unknown-route dispatch.
        assert status == 404 and json.loads(response)["code"] == "NOT_FOUND"


def test_admitted_work_is_bounded_and_overflow_is_retryable(tmp_path, monkeypatch):
    monkeypatch.setenv("HCMUT_HTTP_WORKERS", "1")
    monkeypatch.setenv("HCMUT_HTTP_QUEUE", "0")
    entered, release = threading.Event(), threading.Event()
    health = app_server._handle_public_health_get

    def pause_health(handler, ctx):
        entered.set()
        assert release.wait(3)
        return health(handler, ctx)

    monkeypatch.setattr(app_server, "_handle_public_health_get", pause_health)
    with _serving(tmp_path, cloud=True) as (server, _), _connect(server) as first:
        first.sendall(b"GET /health HTTP/1.0\r\n\r\n")
        try:
            assert entered.wait(3)
            status, headers, _ = _get(server, "/api/state")
            assert status == 503 and int(headers["Retry-After"]) >= 1
            assert headers["Set-Cookie"] is None
        finally:
            release.set()
        assert _response(first)[0] == 200


def test_open_stream_preserves_http_capacity_and_shutdown_closes_clients(tmp_path, monkeypatch):
    monkeypatch.setenv("HCMUT_HTTP_WORKERS", "1")
    monkeypatch.setenv("HCMUT_MAX_CONCURRENT_SSE", "1")
    with _serving(tmp_path) as (server, _), ExitStack() as clients:
        stream = clients.enter_context(_connect(server))
        stream.sendall(b"GET /api/radar/events HTTP/1.0\r\n\r\n")
        resp = clients.enter_context(http.client.HTTPResponse(stream))
        resp.begin()
        assert resp.status == 200 and resp.readline() == b"event: snapshot\n"
        idle = clients.enter_context(_connect(server))
        assert _get(server)[0] == 200
        status, headers, data = _get(server, "/api/radar/events")
        assert status == 503 and json.loads(data)["code"] == "SSE_LIMIT"
        assert int(headers["Retry-After"]) >= 1
        # Shutdown wakes the selector (even with a 20-second poll interval) and closes
        # the long-lived stream without needing a client disconnect or a monitor stop.
        closed = threading.Event()

        def stop():
            server.shutdown()
            server.server_close()
            closed.set()

        closer = threading.Thread(target=stop, daemon=True)
        closer.start()
        assert closed.wait(3)
        assert idle.recv(1) == b""
        assert resp.read().endswith(b"\n\n")
        closer.join()

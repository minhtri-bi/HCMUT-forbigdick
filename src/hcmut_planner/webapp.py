"""Thin runnable entrypoint for ``python -m hcmut_planner.webapp`` (delegates to Layer 5 ``app.server``)."""

from __future__ import annotations

from .app.server import create_server, make_handler, run_web_server

__all__ = [
    "create_server",
    "make_handler",
    "run_web_server",
]


if __name__ == "__main__":
    run_web_server()

from __future__ import annotations

import email.message
import re
import time
from pathlib import Path
from typing import Any
from urllib.error import HTTPError

import pytest

from hcmut_planner.app import session_runner as session_runner_mod
from hcmut_planner.app.state import AppState

_VALID_COOKIES: dict[str, Any] = {
    "cookies": [
        {
            "name": "JSESSIONID",
            "value": "dummy-session-cookie",
            "domain": "mybk.hcmut.edu.vn",
            "path": "/dkmh",
        }
    ]
}


def _wait_scan_terminal(state: AppState, timeout: float = 3.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with state.lock:
            if state.scan_status in {"done", "error"}:
                return state.scan_status_payload_locked()
        time.sleep(0.01)
    raise AssertionError("Scan worker did not reach terminal state in time")


def test_scan_status_payload_exposes_session_fields(tmp_path: Path) -> None:
    st = AppState(root_dir=tmp_path)
    with st.lock:
        payload_empty = st.scan_status_payload_locked()
    assert payload_empty["has_mybk_session"] is False
    assert payload_empty["mybk_session_age_seconds"] is None

    with st.lock:
        st.mybk_storage_state = _VALID_COOKIES
        st.mybk_session_updated_at = time.monotonic() - 12.0
        payload_alive = st.scan_status_payload_locked()
    assert payload_alive["has_mybk_session"] is True
    assert isinstance(payload_alive["mybk_session_age_seconds"], int)
    assert payload_alive["mybk_session_age_seconds"] >= 10


def test_worker_error_preserves_ctdt_tkb_cache_and_session_and_formats_http_500(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen_cached: list[Any] = []

    def _fake_scan_fail_500(
        *,
        session_out: dict[str, Any] | None = None,
        ctdt_tkb_out: dict[str, Any] | None = None,
        cached_ctdt_tkb: Any = None,
        **_kwargs: Any,
    ) -> Any:
        seen_cached.append(cached_ctdt_tkb)
        if session_out is not None:
            session_out.update(_VALID_COOKIES)
        if ctdt_tkb_out is not None:
            ctdt_tkb_out["ctdt_data"] = {"courses": [{"code": "CO2003"}]}
            ctdt_tkb_out["tkb_data"] = {"rows": [{"code": "CO2003"}]}
            ctdt_tkb_out["diag_note"] = "ok"
        raise HTTPError(
            url="https://mybk.hcmut.edu.vn/dkmh/getLichDangKy.action;jsessionid=SECRETJSID?token=TOPSECRET&ticket=ST-999",
            code=500,
            msg="Internal Server Error",
            hdrs=email.message.Message(),
            fp=None,
        )

    monkeypatch.setattr(session_runner_mod, "scan_mybk_readonly", _fake_scan_fail_500)

    st = AppState(root_dir=tmp_path)
    st.start_scan(mode="credentials", username="student.test@hcmut.edu.vn", password="pw")
    payload = _wait_scan_terminal(st)

    assert payload["status"] == "error"
    assert payload["has_mybk_session"] is True
    assert isinstance(payload["mybk_session_age_seconds"], int)
    assert "HTTP 500" in payload["error"]
    assert "/dkmh/getLichDangKy.action" in payload["error"]
    assert "Internal Server Error" not in payload["error"]
    assert "SECRETJSID" not in payload["error"]
    assert "TOPSECRET" not in payload["error"]
    assert "ST-999" not in payload["error"]

    with st.lock:
        assert st._ctdt_tkb_cache is not None
        assert st._ctdt_tkb_cache[0] == "student.test"
        assert st._ctdt_tkb_cache[2] == {"courses": [{"code": "CO2003"}]}
        assert st._ctdt_tkb_cache[3] == {"rows": [{"code": "CO2003"}]}
        assert st._last_username_norm == "student.test"

    # A 1-tap session retry should receive the preserved CTĐT/TKB cache
    st.start_scan(mode="session")
    _wait_scan_terminal(st)
    assert len(seen_cached) == 2
    assert seen_cached[0] is None
    assert seen_cached[1] is not None
    assert seen_cached[1][0] == {"courses": [{"code": "CO2003"}]}
    assert seen_cached[1][1] == {"rows": [{"code": "CO2003"}]}


def test_worker_session_expired_still_clears_session_and_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _fake_scan_expired(
        *,
        session_out: dict[str, Any] | None = None,
        ctdt_tkb_out: dict[str, Any] | None = None,
        **_kwargs: Any,
    ) -> Any:
        if session_out is not None:
            session_out.update(_VALID_COOKIES)
        if ctdt_tkb_out is not None:
            ctdt_tkb_out["ctdt_data"] = {"courses": []}
            ctdt_tkb_out["tkb_data"] = {"rows": []}
        raise RuntimeError("SESSION_EXPIRED: Phiên MyBK đã hết hạn.")

    monkeypatch.setattr(session_runner_mod, "scan_mybk_readonly", _fake_scan_expired)

    st = AppState(root_dir=tmp_path)
    st.start_scan(mode="credentials", username="student.test", password="pw")
    payload = _wait_scan_terminal(st)

    assert payload["status"] == "error"
    assert payload["has_mybk_session"] is False
    assert payload["mybk_session_age_seconds"] is None
    with st.lock:
        assert st._ctdt_tkb_cache is None
        assert st._last_username_norm == ""


def test_app_js_scan_error_recovery_contract() -> None:
    app_js = (
        Path(__file__).resolve().parent.parent / "src" / "hcmut_planner" / "web" / "app.js"
    ).read_text(encoding="utf-8")

    # 1. handleScanStatusUpdate syncs has_mybk_session before renderScanScreen("error", scan)
    m_handler = re.search(
        r"async function handleScanStatusUpdate\(scan, runToken\)\s*\{[\s\S]*?renderScanScreen\(\"error\", scan\);",
        app_js,
    )
    assert m_handler is not None
    handler_body = m_handler.group(0)
    assert 'typeof scan.has_mybk_session === "boolean"' in handler_body
    assert "state.hasMybkSession = scan.has_mybk_session;" in handler_body
    assert "scan.mybk_session_age_seconds" in handler_body

    # 2. renderScanScreen humanizes raw Python HTTP Error 5xx
    m_render = re.search(
        r"function renderScanScreen\(mode, scan = null\)\s*\{[\s\S]*?scanScreenErrorBox",
        app_js,
    )
    assert m_render is not None
    render_body = m_render.group(0)
    assert "/^HTTP Error (5\\d\\d)\\b/i" in render_body
    assert "Cổng MyBK ĐKMH vừa trả về lỗi máy chủ tạm thời" in render_body


def test_partial_stage23_empty_ctdt_does_not_populate_webapp_ctdt_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """M-SCAN-1: Partial Stage 2/3 failure (empty CTĐT, non-empty TKB) does not pin empty CTĐT in webapp cache."""

    def _fake_scan_partial_ctdt(
        *,
        session_out: dict[str, Any] | None = None,
        ctdt_tkb_out: dict[str, Any] | None = None,
        **_kwargs: Any,
    ) -> Any:
        if session_out is not None:
            session_out.update(_VALID_COOKIES)
        if ctdt_tkb_out is not None:
            # Independent caching: only tkb_data is written when ctdt_data failed/empty
            ctdt_tkb_out["tkb_data"] = {"tkb_rows": [{"code": "CO2017"}]}
            ctdt_tkb_out["diag_note"] = "partial"
        raise HTTPError(
            url="https://mybk.hcmut.edu.vn/dkmh/getDanhSachDotDK.action",
            code=503,
            msg="Service Unavailable",
            hdrs=email.message.Message(),
            fp=None,
        )

    monkeypatch.setattr(session_runner_mod, "scan_mybk_readonly", _fake_scan_partial_ctdt)
    st = AppState(root_dir=tmp_path)
    st.start_scan(mode="credentials", username="student.partial", password="pw")
    payload = _wait_scan_terminal(st)
    assert payload["status"] == "error"
    with st.lock:
        assert st._ctdt_tkb_cache is None

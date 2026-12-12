"""Wave 4.2 regression tests for L4 (mybk/) and L5 (app/) architectural decomposition.

Covers:
1. ``DkmhBatchScraper`` full-scan vs quick-refresh parity, contention re-prime recovery,
   bounded partial recovery, exact-code rescue, SESSION_EXPIRED cancellation, and failure guards.
2. ``HealthStateMachine`` (``health_prober.py``) & ``DiscordWebhookManager``
   (``discord_webhooks.py``) split parity behind the ``MybkHealthMonitor`` facade.
3. ``WorkspaceStore`` single write-gate invariant (automatic ``workspace_version`` bump and
   memo invalidation across all mutation paths & faculties/tracks).
4. ``MybkSessionRunner`` & ``SessionRadarManager`` collaborator sync and concurrency parity.
5. ``stream_sse()`` unit semantics + live eviction/cleanup parity across all 3 SSE endpoints
   (``/api/monitor/events``, ``/api/radar/events``, ``/api/scan/events``).
6. Pre-session HTTP route invariants (``/health``, ``/docs``, ``/docs/``, ``/api/updates``).
7. Strict 6-layer acyclic backend DAG & backwards-compatible re-export contracts.
"""

from __future__ import annotations

import ast
import http.client
import io
import json
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.error import HTTPError

import pytest

from hcmut_planner import app as app_pkg
from hcmut_planner import mybk as mybk_pkg
from hcmut_planner import webapp
from hcmut_planner.app import session_runner as session_runner_mod
from hcmut_planner.app.queues import FifoScanQueue, SseConnectionLimiter
from hcmut_planner.app.radar_manager import SessionRadarManager
from hcmut_planner.app.server import create_server
from hcmut_planner.app.session_runner import MybkSessionRunner
from hcmut_planner.app.sse import stream_sse
from hcmut_planner.app.state import AppState
from hcmut_planner.app.workspace_store import WorkspaceStore
from hcmut_planner.domain.models import (
    InteractiveFilter,
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
    WorkspaceSlot,
)
from hcmut_planner.mybk.discord_webhooks import DiscordWebhookManager
from hcmut_planner.mybk.dkmh_scraper import DkmhBatchScraper, resolve_dkmh_hocky_ids
from hcmut_planner.mybk.health_prober import (
    VN_TZ,
    HealthStateMachine,
    ProbeResult,
    evaluate_health,
)
from hcmut_planner.mybk.http_client import (
    ScanProgress,
    clear_shared_dkmh_cache,
)
from hcmut_planner.mybk.monitor import MybkHealthMonitor
from hcmut_planner.mybk.seat_radar import SeatFeedHub

REPO_ROOT = Path(__file__).resolve().parent.parent


def _search_html_rows(rows: list[tuple[str, str, str, int]]) -> str:
    """Build realistic DKMH ``searchMonHocDangKy.action`` table rows."""
    trs = []
    for code, mh_id, name, tc in rows:
        trs.append(
            f'<tr onclick="getThongTinNhomLopMonHoc(this, {mh_id})">'
            f"<td>1</td><td>{code}</td><td>{name}</td><td>{tc}</td></tr>"
        )
    return f"<table>{''.join(trs)}</table>"


def _section_html(group: str, day: int, start: int, end: int, room: str, reg: int, cap: int) -> str:
    """Build realistic DKMH ``getThongTinNhomLopMonHoc.action`` HTML."""
    return (
        "<table class='gridTable'>"
        f"<tr><td>{group}</td><td>{reg} / {cap}</td><td></td><td></td><td></td><td></td><td></td><td>Chọn</td></tr>"
        "<tr><td colspan='8'><table>"
        f"<tr><td>Thứ {day}</td><td>{start} - {end}</td><td>{room}</td><td>CS2</td><td>GV</td><td>123--6789</td></tr>"
        "</table></td></tr>"
        "</table>"
    )


def _make_multi_faculty_workspace(
    *,
    term: str = "HK262",
    program_name: str = "Khoa học Máy tính - Kỹ sư Tài năng (CNTN)",
    student_class: str = "MT24KHTN01",
    detected_prefix: str = "TN",
) -> WorkspaceData:
    """Synthetic multi-faculty (CSE/EEE/ME/MT) workspace covering CNTN/CQ/CTTA/DHNB prefixes."""
    return WorkspaceData(
        term=term,
        dot_dk_name="HK262_DOT1",
        program_name=program_name,
        student_class=student_class,
        detected_prefix=detected_prefix,
        target_semester=4,
        earned_credits=48,
        courses=(
            WorkspaceCourse(code="CO2017", name="Hệ điều hành", credits=3, mandatory_term=4),
            WorkspaceCourse(code="EE2003", name="Mạch điện", credits=3, mandatory_term=3),
            WorkspaceCourse(code="ME2001", name="Cơ lý thuyết", credits=3, mandatory_term=3),
            WorkspaceCourse(code="MT1003", name="Giải tích 1", credits=4, mandatory_term=1),
        ),
        sections=(
            WorkspaceSection(
                code="CO2017",
                group="TN01",
                registered=20,
                capacity=40,
                slots=(WorkspaceSlot(day=2, start=2, end=4, room="H6-301", campus="CS2"),),
            ),
            WorkspaceSection(
                code="EE2003",
                group="L01",
                registered=35,
                capacity=50,
                slots=(WorkspaceSlot(day=3, start=2, end=4, room="B1-201", campus="CS1"),),
            ),
            WorkspaceSection(
                code="ME2001",
                group="CC01",
                registered=25,
                capacity=45,
                slots=(WorkspaceSlot(day=4, start=7, end=9, room="C4-102", campus="CS1"),),
            ),
            WorkspaceSection(
                code="MT1003",
                group="A01",
                registered=30,
                capacity=40,
                slots=(WorkspaceSlot(day=5, start=2, end=5, room="H1-101", campus="CS2"),),
            ),
        ),
    )


def test_dkmh_batch_scraper_full_vs_quick_parity_and_recovery(caplog: pytest.LogCaptureFixture):
    """DkmhBatchScraper preserves full-scan & quick-refresh parity across recovery, rescue, and errors."""
    clear_shared_dkmh_cache()

    # 1. Contention zero-hit Struts2 re-prime recovery + exact-code rescue parity
    def _run_mode(only_track_targets: bool) -> None:
        clear_shared_dkmh_cache()
        reprime_calls = [0]
        prefix_attempts: dict[str, int] = {}
        public_hooks: list[tuple[str, str, str, int]] = []

        def _ensure_form() -> str:
            reprime_calls[0] += 1
            return "<html>ok</html>"

        def _post_retry(action: str, data: dict[str, str], timeout: float = 15.0) -> str:
            del timeout
            if action in {"ketQuaDangKyView.action", "getDanhSachMonHocDangKy.action"}:
                return "<html>primed</html>"
            if action == "searchMonHocDangKy.action":
                pref = data["msmh"]
                prefix_attempts[pref] = prefix_attempts.get(pref, 0) + 1
                # Simulate Struts2 Pass-1 contention returning empty HTML until re-primed
                if reprime_calls[0] == 0:
                    return "<table></table>"
                if pref == "CO2":
                    return _search_html_rows(
                        [
                            ("CO2017", "1001", "Hệ điều hành", 3),
                            ("CO2039", "1002", "Lập trình nâng cao", 3),
                        ]
                    )
                if pref == "EE2":
                    return _search_html_rows([("EE2003", "2001", "Mạch điện", 3)])
                if pref == "ME2001":
                    return _search_html_rows([("ME2001", "3001", "Cơ lý thuyết", 3)])
                return "<table></table>"
            if action == "getThongTinNhomLopMonHoc.action":
                mh_id = data["monHocId"]
                sec_map = {
                    "1001": _section_html("TN01", 2, 2, 4, "H6-301", 10, 40),
                    "1002": _section_html("L01", 3, 2, 4, "H6-302", 12, 50),
                    "2001": _section_html("CC01", 4, 2, 4, "B1-201", 15, 45),
                    "3001": _section_html("A01", 5, 7, 9, "C4-101", 20, 40),
                }
                return sec_map[mh_id]
            raise AssertionError(f"Unexpected action: {action}")

        scraper = DkmhBatchScraper(
            selected_hk_id="710",
            selected_dot_id="9001" if not only_track_targets else "9002",
            public_seats_term="HK262",
            workers=2,
            section_timeout=15.0,
            cache_ttl=0.0,
            ensure_dkmh_form=_ensure_form,
            post_with_retry=_post_retry,
            on_public_seats=lambda d, t, c, s: public_hooks.append((d, t, c, len(s))),
            only_track_target_codes=only_track_targets,
        )
        prog = ScanProgress()
        targets = {"CO2017", "EE2003", "ME2001"}

        def _rescue(
            found: dict[str, tuple[str, str, int]],
            searched: set[str],
        ) -> tuple[list[str], bool]:
            missing = [c for c in sorted(targets) if c not in found and c not in searched]
            return missing, not only_track_targets

        res = scraper.scrape(
            target_codes=targets,
            search_prefixes=["CO2", "EE2"],
            prefix_expected={"CO2": ["CO2017"], "EE2": ["EE2003"]},
            found_ids={},
            pre_resolved_codes=set(),
            prog=prog,
            rescue_selector=_rescue,
        )

        # Re-prime triggered on zero-hit contention (and again on full-scan D1 rescue)
        assert reprime_calls[0] >= 1
        assert set(res.sections_by_code.keys()) == {"CO2017", "EE2003", "ME2001"}
        assert res.failed_codes == set()
        assert len(public_hooks) == 3
        # Full scan retains non-target CO2039 in found_ids; quick refresh filters to targets
        if only_track_targets:
            assert "CO2039" not in res.found_ids
        else:
            assert "CO2039" in res.found_ids

    _run_mode(False)
    _run_mode(True)

    # 2. Partial Pass-1 failure recovery credits back failed_ops & clears failed_codes
    clear_shared_dkmh_cache()
    fail_once = {"EE2": True, "1001": True}

    def _post_partial(action: str, data: dict[str, str], timeout: float = 15.0) -> str:
        del timeout
        if action in {"ketQuaDangKyView.action", "getDanhSachMonHocDangKy.action"}:
            return "<html>ok</html>"
        if action == "searchMonHocDangKy.action":
            pref = data["msmh"]
            if pref == "EE2" and fail_once["EE2"]:
                fail_once["EE2"] = False
                raise HTTPError(
                    "https://mybk.hcmut.edu.vn/dkmh/searchMonHocDangKy.action", 500, "Err", {}, None
                )  # type: ignore[arg-type]
            if pref == "CO2":
                return _search_html_rows([("CO2017", "1001", "Hệ điều hành", 3)])
            if pref == "EE2":
                return _search_html_rows([("EE2003", "2001", "Mạch điện", 3)])
            if pref == "MT1":
                return _search_html_rows([("MT1003", "3001", "Giải tích 1", 4)])
        if action == "getThongTinNhomLopMonHoc.action":
            mh_id = data["monHocId"]
            if mh_id == "1001" and fail_once["1001"]:
                fail_once["1001"] = False
                raise TimeoutError("transient timeout")
            return _section_html("L01", 2, 2, 4, "H6-101", 5, 40)
        return ""

    scraper_partial = DkmhBatchScraper(
        selected_hk_id="710",
        selected_dot_id="9003",
        public_seats_term="HK262",
        workers=2,
        section_timeout=15.0,
        cache_ttl=0.0,
        ensure_dkmh_form=lambda: "<html>ok</html>",
        post_with_retry=_post_partial,
    )
    res_partial = scraper_partial.scrape(
        target_codes={"CO2017", "EE2003", "MT1003"},
        search_prefixes=["CO2", "EE2", "MT1"],
        prefix_expected={"CO2": ["CO2017"], "EE2": ["EE2003"], "MT1": ["MT1003"]},
        found_ids={},
        pre_resolved_codes=set(),
        prog=ScanProgress(),
    )
    assert set(res_partial.sections_by_code.keys()) == {"CO2017", "EE2003", "MT1003"}
    assert res_partial.failed_codes == set()
    assert res_partial.failed_ops == 0

    # 3. SESSION_EXPIRED propagates immediately without swallowing
    def _post_expired(action: str, data: dict[str, str], timeout: float = 15.0) -> str:
        del action, data, timeout
        raise ValueError("SESSION_EXPIRED: Phiên đã hết hạn")

    scraper_exp = DkmhBatchScraper(
        selected_hk_id="710",
        selected_dot_id="9004",
        public_seats_term="HK262",
        workers=2,
        section_timeout=15.0,
        cache_ttl=0.0,
        ensure_dkmh_form=lambda: "<html>ok</html>",
        post_with_retry=_post_expired,
    )
    with pytest.raises(ValueError, match="SESSION_EXPIRED"):
        scraper_exp.scrape(
            target_codes={"CO2017", "EE2003"},
            search_prefixes=["CO2", "EE2"],
            prefix_expected={"CO2": ["CO2017"], "EE2": ["EE2003"]},
            found_ids={},
            pre_resolved_codes=set(),
            prog=ScanProgress(),
        )

    # 4. >=50% failure rate raises clear RuntimeError
    def _post_all_fail(action: str, data: dict[str, str], timeout: float = 15.0) -> str:
        del action, data, timeout
        raise TimeoutError("server overloaded")

    scraper_fail = DkmhBatchScraper(
        selected_hk_id="710",
        selected_dot_id="9005",
        public_seats_term="HK262",
        workers=1,
        section_timeout=15.0,
        cache_ttl=0.0,
        ensure_dkmh_form=lambda: "<html>ok</html>",
        post_with_retry=_post_all_fail,
    )
    with pytest.raises(RuntimeError, match="phản hồi lỗi quá nhiều"):
        scraper_fail.scrape(
            target_codes={"CO2017"},
            search_prefixes=["CO2"],
            prefix_expected={"CO2": ["CO2017"]},
            found_ids={},
            pre_resolved_codes=set(),
            prog=ScanProgress(),
        )

    # 5. resolve_dkmh_hocky_ids fallback warning when neither form nor home HTML has numeric IDs
    class _FakeEmptyHttp:
        def get(self, _url: str) -> tuple[int, str, str]:
            return 200, "https://mybk.hcmut.edu.vn/dkmh/home.action", "<html>empty</html>"

    caplog.clear()
    with caplog.at_level("WARNING"):
        hk_ids, sem_map = resolve_dkmh_hocky_ids(
            _FakeEmptyHttp(),  # type: ignore[arg-type]
            "<html>no ids</html>",
            context_label="Wave4Test",
        )
    assert hk_ids == ["710"]
    assert sem_map == {}
    assert any("hocKyId=710" in rec.message for rec in caplog.records)


def test_monitor_health_prober_and_discord_webhooks_split_parity():
    """HealthStateMachine + DiscordWebhookManager split preserves MybkHealthMonitor contracts."""
    now_dt = datetime(2026, 12, 8, 10, 0, 0, tzinfo=VN_TZ)
    sm = HealthStateMachine(
        enabled=True,
        peak_start=datetime(2026, 12, 8, 9, 0, 0, tzinfo=VN_TZ),
        peak_end=datetime(2026, 12, 15, 15, 0, 0, tzinfo=VN_TZ),
        target_open=now_dt,
        cooldown_seconds=12.0,
        initial_mode="peak",
    )
    sm.running = True
    ev_ch = evaluate_health(ProbeResult(True, 429, 80, body_class="CHALLENGE"), None)
    out_ch = sm.apply_evaluation(
        ev_ch,
        now_vn=now_dt,
        now_iso=now_dt.isoformat(timespec="seconds"),
        now_mono=100.0,
        rng_fn=lambda a, _b: a,
    )
    assert out_ch.new_status == "CHALLENGE"
    assert out_ch.next_mode == "backoff"
    assert sm.active_challenge_backoff(110.0) > 0.0

    ev_up = evaluate_health(ProbeResult(True, 200, 120), ProbeResult(True, 200, 110))
    out_up = sm.apply_evaluation(
        ev_up,
        now_vn=now_dt,
        now_iso=now_dt.isoformat(timespec="seconds"),
        now_mono=150.0,
        rng_fn=lambda a, _b: a,
    )
    assert out_up.prev_status == "CHALLENGE"
    assert out_up.new_status == "UP"
    assert out_up.up_streak == 1
    assert sm.active_challenge_backoff(151.0) == 0.0
    snap = sm.build_snapshot(now_mono=151.0, discord_configured=True)
    assert snap["status"] == "UP"
    assert snap["discord_configured"] is True
    assert len(snap["transitions"]) == 2

    # DiscordWebhookManager validation, dedup, and facade parity
    lock = threading.Lock()
    stop_ev = threading.Event()
    sent_payloads: list[tuple[str, dict[str, Any]]] = []
    mgr = DiscordWebhookManager(
        lock=lock,
        stop_event=stop_ev,
        now_fn=lambda: now_dt,
        monotonic_fn=lambda: 200.0,
        discord_sender=lambda u, p: sent_payloads.append((u, p)) or True,
        max_user_webhooks=2,
    )
    hook = "https://discord.com/api/webhooks/123456789012345678/SecretTokenWave4"
    with pytest.raises(ValueError):
        mgr.set_user_webhook("s1", "http://127.0.0.1/api/webhooks/1/a")
    d1 = mgr.set_user_webhook("s1", hook, notify_on="green", client_ip="10.0.0.1")
    assert d1["configured"] is True
    assert d1["masked"] == "discord/...5678"
    # Deduplicating same hook under s2 transfers ownership so only 1 subscriber stays active
    d2 = mgr.set_user_webhook("s2", hook, notify_on="usable", client_ip="10.0.0.2")
    assert d2["configured"] is True
    assert mgr.get_user_webhook("s1")["configured"] is False

    # MybkHealthMonitor facade exposes _status & _running setters/getters cleanly
    mon = MybkHealthMonitor(enabled=True, probe_fn=lambda _u, _t: ProbeResult(True, 200, 90))
    mon._status = "DOWN"
    assert mon.get_snapshot()["status"] == "DOWN"
    assert mon._running is False


def test_workspace_store_single_write_gate_version_bump_and_memo_invalidation(tmp_path: Path):
    """Every workspace mutation flows through WorkspaceStore, bumping version and invalidating memos."""
    st = AppState(root_dir=tmp_path, cloud_mode=True)
    assert isinstance(st.workspace_store, WorkspaceStore)
    assert isinstance(st.session_runner, MybkSessionRunner)
    assert isinstance(st.radar_manager, SessionRadarManager)
    assert st.workspace_version == 0

    ws1 = _make_multi_faculty_workspace()
    st.load_workspace(ws1, save_cache=False)
    v1 = st.workspace_version
    assert v1 == 1

    # Populate both _solve_memo and _variants_memo
    flt = InteractiveFilter(min_credits=3, max_credits=12, allowed_prefixes=("TN", "L", "CC", "A"))
    st.run_solve(flt)
    st.get_cluster_variants(1)
    assert len(st._solve_memo) >= 1
    assert len(st._variants_memo) >= 1

    # 1. Direct AppState.workspace assignment routes through WorkspaceStore write gate
    ws2 = ws1.model_copy(update={"earned_credits": 51})
    with st.lock:
        st.workspace = ws2
    assert st.workspace_version == v1 + 1
    assert len(st._solve_memo) == 0
    assert len(st._variants_memo) == 0

    # 2. Re-populate memos, then merge live radar sections via WorkspaceStore.merge_live_sections_locked
    st.run_solve(flt)
    st.get_cluster_variants(1)
    assert len(st._solve_memo) >= 1
    ws_live = ws2.model_copy(
        update={
            "sections": (
                WorkspaceSection(
                    code="EE2003",
                    group="L01",
                    registered=49,
                    capacity=50,
                    slots=(WorkspaceSlot(day=3, start=2, end=4, room="B1-201", campus="CS1"),),
                ),
            )
        }
    )
    v_before_merge = st.workspace_version
    with st.lock:
        merged_v = st.workspace_store.merge_live_sections_locked(ws_live, {"EE2003"})
    assert merged_v == v_before_merge + 1
    assert st.workspace_version == v_before_merge + 1
    assert len(st._solve_memo) == 0
    assert len(st._variants_memo) == 0
    assert st.workspace is not None
    ee_sec = next(s for s in st.workspace.sections if s.code == "EE2003")
    assert ee_sec.registered == 49

    # 3. set_workspace_program bumps version & clears memos across faculties
    v_before_prog = st.workspace_version
    st.set_workspace_program("")
    assert st.workspace_version == v_before_prog + 1

    # 4. clear_workspace bumps version, clears workspace & memos
    v_before_clear = st.workspace_version
    st.clear_workspace()
    assert st.workspace is None
    assert st.workspace_version == v_before_clear + 1
    assert len(st._solve_memo) == 0
    assert len(st._variants_memo) == 0


def test_session_runner_and_radar_manager_collaborator_invariants(tmp_path: Path):
    """Collaborator properties stay synchronized and respect scan_queue / semaphore caps & logout."""
    st = AppState(root_dir=tmp_path, cloud_mode=True)
    mon = MybkHealthMonitor(enabled=False)
    hub = SeatFeedHub()
    st.health_monitor = mon
    st.seat_feed_hub = hub
    assert st.session_runner.health_monitor is mon
    assert st.radar_manager.health_monitor is mon
    assert st.session_runner.seat_feed_hub is hub
    assert st.radar_manager.seat_feed_hub is hub

    # Semaphore fallback when scan_queue is None caps concurrent executions to 1
    st.scan_queue = None
    st.scan_semaphore = threading.Semaphore(1)
    active = [0]
    peak = [0]
    guard = threading.Lock()

    def _work() -> int:
        with guard:
            active[0] += 1
            peak[0] = max(peak[0], active[0])
        time.sleep(0.05)
        with guard:
            active[0] -= 1
        return 1

    threads = [
        threading.Thread(target=lambda: st.session_runner.run_with_scan_slot(_work))
        for _ in range(4)
    ]
    for th in threads:
        th.start()
    for th in threads:
        th.join(timeout=3.0)
    assert peak[0] == 1

    # FifoScanQueue path also works cleanly
    st.scan_queue = FifoScanQueue(max_concurrent=1, max_queued=4)
    assert st.session_runner.run_with_scan_slot(lambda x: x * 2, 21) == 42

    # Logout pauses active radar watch cleanly
    st.mybk_storage_state = {
        "cookies": [{"name": "JSESSIONID", "value": "x", "domain": "mybk.hcmut.edu.vn"}]
    }
    res_watch = st.set_radar_session_watch(
        active=True, max_duration_minutes=15, interval_seconds=35
    )
    assert res_watch["ok"] is True
    assert st.radar_watch_active is True
    st.logout_mybk()
    assert st.radar_watch_active is False
    assert st.has_mybk_session() is False


def test_stream_sse_unit_and_all_three_endpoints_cleanup_eviction_parity(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    """stream_sse() enforces HEAD/503/BrokenPipe cleanup and eviction closes all 3 live SSE endpoints."""

    class _FakeHandler:
        def __init__(self, *, command: str = "GET", fail_on_write: int | None = None) -> None:
            self.command = command
            self.status: int | None = None
            self.headers_out: dict[str, str] = {}
            self.close_connection = False
            self.errors: list[tuple[int, str | None]] = []
            self._writes = 0
            self._fail_on_write = fail_on_write
            self._buf = io.BytesIO()
            self.wfile = self

        def send_response(self, code: int) -> None:
            self.status = int(code)

        def send_header(self, k: str, v: str) -> None:
            self.headers_out[k] = v

        def end_headers(self) -> None:
            return

        def write(self, data: bytes) -> int:
            self._writes += 1
            if self._fail_on_write is not None and self._writes >= self._fail_on_write:
                raise BrokenPipeError("client disconnected")
            return self._buf.write(data)

        def flush(self) -> None:
            return

        def _send_error(
            self,
            status: int,
            _msg: str | None = None,
            *,
            error_code: str | None = None,
            extra_headers: dict[str, str] | None = None,
            retry_after: int | None = None,
        ) -> None:
            del extra_headers, retry_after
            self.errors.append((int(status), error_code))

    # 1. Unit checks on stream_sse()
    limiter = SseConnectionLimiter(global_limit=1, per_owner_limit=1)
    h_head = _FakeHandler(command="HEAD")
    stream_sse(
        h_head,
        sse_limiter=limiter,
        owner_key="sid:u1",
        owner_limit_override=None,
        initial_step=lambda: ([], False),
        next_step=lambda _t: ([], False),
    )
    assert h_head.status == 200
    assert h_head.headers_out["Content-Type"] == "text/event-stream; charset=utf-8"
    assert h_head.headers_out["Cache-Control"] == "no-cache, no-store"
    assert h_head.headers_out["X-Accel-Buffering"] == "no"
    assert limiter.stats()["active_total"] == 0

    # BrokenPipe mid-stream still invokes on_exit and releases limiter slot
    exited = [False]
    h_broken = _FakeHandler(command="GET", fail_on_write=2)
    ticks = [0]

    def _next_keepalive(_timeout: float) -> tuple[list[tuple[str, Any]], bool]:
        ticks[0] += 1
        return ([], True) if ticks[0] == 1 else ([], False)

    stream_sse(
        h_broken,
        sse_limiter=limiter,
        owner_key="sid:u1",
        owner_limit_override=None,
        initial_step=lambda: ([("status", {"ok": True})], True),
        next_step=_next_keepalive,
        on_enter=lambda: None,
        on_exit=lambda: exited.__setitem__(0, True),
    )
    assert exited[0] is True
    assert limiter.stats()["active_total"] == 0

    # Capacity exhaustion returns 503 SSE_LIMIT cleanly
    assert limiter.acquire("sid:other") is True
    h_full = _FakeHandler(command="GET")
    stream_sse(
        h_full,
        sse_limiter=limiter,
        owner_key="sid:u2",
        owner_limit_override=None,
        initial_step=lambda: ([], False),
        next_step=lambda _t: ([], False),
    )
    assert h_full.errors == [(503, "SSE_LIMIT")]
    limiter.release("sid:other")
    assert limiter.stats()["active_total"] == 0

    # 2. Live HTTP parity across all 3 SSE endpoints (/api/monitor/events, /api/radar/events, /api/scan/events)
    monkeypatch.setenv("HCMUT_MAX_SESSIONS", "2")
    monkeypatch.setenv("HCMUT_MAX_SSE_PER_SESSION", "3")
    monkeypatch.delenv("HCMUT_MAX_CONCURRENT_SSE", raising=False)

    mon = MybkHealthMonitor(
        enabled=True,
        probe_fn=lambda _u, _t: ProbeResult(True, 200, 80),
        now_fn=lambda: datetime(2026, 12, 8, 10, 0, 0, tzinfo=VN_TZ),
    )
    mon.start()
    scan_release = threading.Event()
    scan_entered = threading.Event()

    def _paused_scan(**_kwargs: Any) -> WorkspaceData:
        scan_entered.set()
        scan_release.wait(timeout=10.0)
        return _make_multi_faculty_workspace()

    monkeypatch.setattr(session_runner_mod, "scan_mybk_readonly", _paused_scan)

    server, _root_st = create_server(
        host="127.0.0.1",
        port=0,
        root_dir=tmp_path,
        cloud_mode=True,
        monitor=mon,
        start_monitor=False,
    )
    port = int(server.server_address[1])
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    conns: list[http.client.HTTPConnection] = []

    try:
        # Bootstrap session A
        c_boot = http.client.HTTPConnection("127.0.0.1", port, timeout=5.0)
        c_boot.request("GET", "/")
        r_boot = c_boot.getresponse()
        body_boot = r_boot.read().decode("utf-8")
        set_ck = r_boot.getheader("Set-Cookie") or ""
        c_boot.close()
        sid_cookie = set_ck.split(";", 1)[0]
        assert sid_cookie.startswith("hcmut_sid=")
        import re as _re

        m_csrf = _re.search(r'name="csrf-token"\s+content="([^"]+)"', body_boot)
        assert m_csrf is not None
        csrf_a = m_csrf.group(1)

        # HEAD on all 3 SSE endpoints returns 200 + SSE headers without consuming slots
        for sse_ep in ("/api/monitor/events", "/api/radar/events", "/api/scan/events"):
            c_hd = http.client.HTTPConnection("127.0.0.1", port, timeout=5.0)
            c_hd.request("HEAD", sse_ep, headers={"Cookie": sid_cookie})
            r_hd = c_hd.getresponse()
            r_hd.read()
            c_hd.close()
            assert r_hd.status == 200
            assert "text/event-stream" in (r_hd.getheader("Content-Type") or "")
            assert r_hd.getheader("Cache-Control") == "no-cache, no-store"
            assert r_hd.getheader("X-Accel-Buffering") == "no"

        # Start a paused scan on session A so /api/scan/events stays open streaming
        c_sc = http.client.HTTPConnection("127.0.0.1", port, timeout=5.0)
        c_sc.request(
            "POST",
            "/api/scan/start",
            body=json.dumps({"mode": "credentials", "username": "sv.a", "password": "pw"}).encode(),
            headers={
                "Cookie": sid_cookie,
                "Content-Type": "application/json",
                "X-CSRF-Token": csrf_a,
            },
        )
        r_sc = c_sc.getresponse()
        r_sc.read()
        c_sc.close()
        assert r_sc.status == 202
        assert scan_entered.wait(timeout=3.0)

        def _open_sse(ep: str) -> tuple[http.client.HTTPConnection, http.client.HTTPResponse]:
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=5.0)
            c.request("GET", ep, headers={"Cookie": sid_cookie})
            r = c.getresponse()
            assert r.status == 200
            assert "text/event-stream" in (r.getheader("Content-Type") or "")
            assert r.getheader("Cache-Control") == "no-cache, no-store"
            line = r.fp.readline()
            assert line.startswith(b"event:")
            conns.append(c)
            return c, r

        # Open all 3 SSE endpoints simultaneously (hits per-session cap = 3)
        _, resp_mon = _open_sse("/api/monitor/events")
        _, resp_rad = _open_sse("/api/radar/events")
        _, resp_scn = _open_sse("/api/scan/events")

        # 4th SSE stream for same session MUST be rejected with 503 SSE_LIMIT
        c_4th = http.client.HTTPConnection("127.0.0.1", port, timeout=5.0)
        c_4th.request("GET", "/api/monitor/events", headers={"Cookie": sid_cookie})
        r_4th = c_4th.getresponse()
        body_4th = json.loads(r_4th.read().decode("utf-8"))
        c_4th.close()
        assert r_4th.status == 503
        assert body_4th["code"] == "SSE_LIMIT"

        # Rotating session via /api/session/clear MUST wake & close ALL 3 active SSE streams!
        c_clr = http.client.HTTPConnection("127.0.0.1", port, timeout=5.0)
        c_clr.request(
            "POST",
            "/api/session/clear",
            body=b"{}",
            headers={
                "Cookie": sid_cookie,
                "Content-Type": "application/json",
                "X-CSRF-Token": csrf_a,
            },
        )
        r_clr = c_clr.getresponse()
        r_clr.read()
        c_clr.close()
        assert r_clr.status == 200

        for label, resp in (("monitor", resp_mon), ("radar", resp_rad), ("scan", resp_scn)):
            rest = resp.read()
            assert isinstance(rest, bytes), f"{label} SSE did not close cleanly on eviction"
    finally:
        scan_release.set()
        for c in conns:
            c.close()
        mon.stop()
        server.shutdown()
        server.server_close()


def test_pre_session_route_invariants_cloud_mode(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    """/health, /docs, /docs/, /api/updates stay pre-session: no-cache, 0 Set-Cookie, 0 sessions."""
    monkeypatch.delenv("HCMUT_MAINTENANCE_MODE", raising=False)
    mon = MybkHealthMonitor(enabled=False)
    server, _st = create_server(
        host="127.0.0.1",
        port=0,
        root_dir=tmp_path,
        cloud_mode=True,
        monitor=mon,
        start_monitor=False,
    )
    port = int(server.server_address[1])
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:

        def _get(path: str) -> tuple[int, dict[str, str], bytes]:
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=5.0)
            c.request("GET", path)
            r = c.getresponse()
            raw = r.read()
            hdrs = {k.lower(): v for k, v in r.getheaders()}
            c.close()
            return r.status, hdrs, raw

        # Pre-session /docs, /docs/, /api/updates: 200, Cache-Control: no-cache, zero Set-Cookie
        for ep in ("/docs", "/docs/", "/api/updates", "/api/updates?window_hours=48"):
            st_code, hdrs, raw = _get(ep)
            assert st_code == 200, f"{ep} returned {st_code}"
            assert hdrs.get("cache-control") == "no-cache", (
                f"{ep} Cache-Control={hdrs.get('cache-control')}"
            )
            assert "set-cookie" not in hdrs, f"{ep} leaked Set-Cookie"
            assert raw

        # Peek-only & unknown GET routes also emit zero Set-Cookie & allocate zero cloud sessions
        for ep in (
            "/api/monitor/status",
            "/api/catalog/programs",
            "/api/scan/status",
            "/api/radar/state",
            "/api/monitor/webhook",
            "/static/styles.css",
            "/nonexistent-route-probe",
        ):
            _sc, hdrs, _raw = _get(ep)
            assert "set-cookie" not in hdrs, f"{ep} leaked Set-Cookie"

        # /health confirms ZERO cloud sessions were created by all pre-session + peek calls!
        h_code, h_hdrs, h_raw = _get("/health")
        assert h_code == 200
        assert "set-cookie" not in h_hdrs
        h_data = json.loads(h_raw.decode("utf-8"))
        assert h_data["status"] == "ok"
        assert h_data["mode"] == "cloud"
        assert h_data["active_sessions"] == 0

        # Maintenance mode blocks /docs and /api/state with 503 while /health stays 200
        monkeypatch.setenv("HCMUT_MAINTENANCE_MODE", "1")
        hm_code, _, hm_raw = _get("/health")
        assert hm_code == 200
        assert json.loads(hm_raw.decode("utf-8"))["maintenance"] is True
        dm_code, _, _ = _get("/docs")
        assert dm_code == 503
        monkeypatch.delenv("HCMUT_MAINTENANCE_MODE", raising=False)

        # Explicit bootstrap route /api/state allocates exactly 1 cloud session with Set-Cookie
        s_code, s_hdrs, _ = _get("/api/state")
        assert s_code == 200
        assert "hcmut_sid=" in (s_hdrs.get("set-cookie") or "")
        _, _, h_after = _get("/health")
        assert json.loads(h_after.decode("utf-8"))["active_sessions"] == 1
    finally:
        server.shutdown()
        server.server_close()


def test_wave4_l4_l5_modules_six_layer_acyclic_dag_and_exports():
    """All new Wave 4.2 L4-L5 modules preserve strict 6-layer acyclic DAG and public exports."""
    expected_files = [
        "src/hcmut_planner/mybk/dkmh_scraper.py",
        "src/hcmut_planner/mybk/health_prober.py",
        "src/hcmut_planner/mybk/discord_webhooks.py",
        "src/hcmut_planner/mybk/monitor.py",
        "src/hcmut_planner/app/workspace_store.py",
        "src/hcmut_planner/app/session_runner.py",
        "src/hcmut_planner/app/radar_manager.py",
        "src/hcmut_planner/app/sse.py",
        "src/hcmut_planner/app/routes_context.py",
        "src/hcmut_planner/app/routes_public.py",
        "src/hcmut_planner/app/routes_monitor.py",
        "src/hcmut_planner/app/routes_radar.py",
        "src/hcmut_planner/app/routes_workspace.py",
        "src/hcmut_planner/app/routes_planner.py",
        "src/hcmut_planner/app/server.py",
        "src/hcmut_planner/app/state.py",
    ]
    for rel in expected_files:
        assert (REPO_ROOT / rel).is_file(), f"Missing Wave 4.2 module: {rel}"

    # Verify public L4/L5 package re-export identity and thin webapp entrypoint
    assert mybk_pkg.DkmhBatchScraper is DkmhBatchScraper
    assert mybk_pkg.HealthStateMachine is HealthStateMachine
    assert mybk_pkg.DiscordWebhookManager is DiscordWebhookManager
    assert mybk_pkg.MybkHealthMonitor is MybkHealthMonitor
    from hcmut_planner.mybk import scanner as mybk_scanner_mod

    assert callable(mybk_scanner_mod._scan_mybk_via_http)
    assert callable(mybk_scanner_mod._quick_refresh_dkmh_via_http)
    assert app_pkg.WorkspaceStore is WorkspaceStore
    assert app_pkg.MybkSessionRunner is MybkSessionRunner
    assert app_pkg.SessionRadarManager is SessionRadarManager
    assert app_pkg.stream_sse is stream_sse
    assert app_pkg.AppState is AppState
    assert webapp.create_server is create_server

    # Independent AST DAG verification specifically asserting L4 never imports L5 and 0 cycles
    src_root = REPO_ROOT / "src" / "hcmut_planner"
    layer_rank = {"domain": 0, "rules": 1, "catalog": 2, "planner": 3, "mybk": 4, "app": 5}
    graph: dict[str, set[str]] = {}
    for p in sorted(src_root.rglob("*.py")):
        rel_p = p.relative_to(src_root).with_suffix("")
        parts = rel_p.parts[:-1] if rel_p.name == "__init__" else rel_p.parts
        mod = ".".join(("hcmut_planner", *parts))
        deps: set[str] = set()
        tree = ast.parse(p.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.level > 0:
                base = mod.split(".")
                if p.name != "__init__.py":
                    base = base[:-1]
                if node.level > 1:
                    base = base[: -(node.level - 1)]
                target = ".".join([*base, *(node.module.split(".") if node.module else [])])
                deps.add(target)
            elif (
                isinstance(node, ast.ImportFrom)
                and node.module
                and node.module.startswith("hcmut_planner")
            ):
                deps.add(node.module)
        graph[mod] = deps

    for mod, deps in graph.items():
        mparts = mod.split(".")
        if len(mparts) >= 2 and mparts[1] in layer_rank:
            src_r = layer_rank[mparts[1]]
            for dep in deps:
                dparts = dep.split(".")
                if len(dparts) >= 2 and dparts[1] in layer_rank:
                    assert layer_rank[dparts[1]] <= src_r, f"Upward import: {mod} -> {dep}"


def test_personal_refresh_distinguishes_observations_from_merged_sections(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    from hcmut_planner.app import radar_manager
    from hcmut_planner.domain.models import ScanAudit
    from hcmut_planner.mybk import dkmh_scraper, http_client

    clock = [1000.0]
    monkeypatch.setattr(http_client, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    cache = http_client._SingleFlightTTLCache()
    monkeypatch.setattr(dkmh_scraper, "_SHARED_DKMH_CACHE", cache)
    hub = SeatFeedHub(clock=lambda: clock[0])
    codes = ["CO2017", "EE2003", "CH1003", "ME2001"]
    old = tuple(WorkspaceSection(code=c, group="L01", registered=40, capacity=40) for c in codes)
    state = AppState(
        root_dir=tmp_path,
        workspace=WorkspaceData(term="HK262", dot_dk_name="7", sections=old),
        mybk_storage_state={
            "cookies": [{"name": "JSESSIONID", "value": "synthetic", "domain": "mybk.hcmut.edu.vn"}]
        },
    )
    state.seat_feed_hub = hub
    for sec in old:
        cache.put(("course", "7", sec.code), [sec], ttl_seconds=90, stale_ttl_seconds=300)
        hub.publish_public_sections(
            "7", "HK262", sec.code, [sec], observed_at="2026-11-30T10:00:00+07:00"
        )
    clock[0] += 16
    cache.put(("course", "7", "ME2001"), [old[-1]], ttl_seconds=90)
    inboxes: list[list[Any]] = [[], []]
    for i, inbox in enumerate(inboxes):
        hub.register_session(str(i), codes, callback=inbox.append, dot_id="7")

    def fetch(
        ws: WorkspaceData, requested: list[str], *, on_public_seats: Any, **kwargs: Any
    ) -> WorkspaceData:
        def post(action: str, data: dict[str, str], **options: Any) -> str:
            assert action == "getThongTinNhomLopMonHoc.action"
            return {
                "CO2017": _section_html("L02", 2, 2, 4, "H6-301", 10, 40),
                "EE2003": "<html>interrupted response</html>",
                "CH1003": "<table class='gridTable'></table>",
            }[data["monHocId"]]

        scraper = DkmhBatchScraper(
            selected_hk_id="710",
            selected_dot_id="7",
            public_seats_term=ws.term,
            workers=1,
            section_timeout=5,
            cache_ttl=15,
            ensure_dkmh_form=lambda: "",
            post_with_retry=post,
            only_track_target_codes=True,
            on_public_seats=on_public_seats,
        )
        batch = scraper.scrape(
            target_codes=set(requested),
            search_prefixes=[],
            prefix_expected={},
            found_ids={c: (c, c, 3) for c in requested},
            pre_resolved_codes=set(requested),
            prog=ScanProgress(),
        )
        assert batch.failed_codes == {"EE2003"} and batch.cached_codes == {"ME2001"}
        sections = tuple(s for s in old if s.code not in batch.sections_by_code) + tuple(
            s for group in batch.sections_by_code.values() for s in group
        )
        return ws.model_copy(
            update={
                "sections": sections,
                "scan_audit": ScanAudit(
                    cached_codes=tuple(batch.cached_codes), failed_codes=tuple(batch.failed_codes)
                ),
            }
        )

    monkeypatch.setattr(radar_manager, "quick_fetch_extra_courses_via_http", fetch)
    result = state.trigger_personal_radar_refresh(codes)
    assert result["refreshed_codes"] == ["CO2017"] and result["not_open_codes"] == ["CH1003"]
    assert result["failed_codes"] == ["EE2003"] and result["cached_codes"] == ["ME2001"]
    assert state.workspace is not None
    assert {(s.code, s.group) for s in state.workspace.sections} == {
        ("CO2017", "L02"),
        ("EE2003", "L01"),
        ("ME2001", "L01"),
    }
    for events in inboxes:
        assert {e.course_code: len(e.sections) for e in events} == {"CO2017": 1, "CH1003": 0}
        assert len(events) == 2
    for code in ("EE2003", "ME2001"):
        meta = hub.cache.get_with_meta(code, dot_id="7", term="HK262")
        assert meta is not None
        event, age, _ = meta
        assert age == 16 and event.observed_at == "2026-11-30T10:00:00+07:00"

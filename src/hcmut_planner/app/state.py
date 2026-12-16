"""Per-session application state facade, RAM session manager, and calendar builder (Layer 5).

``AppState`` is a thin, 100% backwards-compatible facade composing three focused collaborators:
- ``WorkspaceStore`` (``workspace_store.py``): single write gate for ``workspace`` with
  automatic ``workspace_version`` bumping and CP-SAT memo invalidation.
- ``MybkSessionRunner`` (``session_runner.py``): MyBK RAM cookie lifecycle, scan worker
  coordination, and FIFO queue admission.
- ``SessionRadarManager`` (``radar_manager.py``): Seat Radar subscriptions, personal watch,
  live seat views, and SSE alert stream.
"""

from __future__ import annotations

import copy
import json
import logging
import os
import re
import secrets
import threading
from collections import Counter
from collections.abc import Callable, Sequence
from importlib.resources import files
from pathlib import Path
from time import monotonic
from typing import Any, Literal

from pydantic_core import to_json

from ..domain.calendar_math import parse_semester_number
from ..domain.models import (
    CustomBusySlot,
    Grade,
    InteractiveFilter,
    RadarCampusPref,
    RadarFocusPillar,
    RubricUpgradeOpportunity,
    Rule,
    ScanAudit,
    SeatAlertEvent,
    SeatSnapshotEvent,
    SeatWatchRule,
    SmartRubricWatchConfig,
    TkbCalendarRow,
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
    WorkspaceSlot,
)
from ..domain.text import canonical_term
from ..mybk.http_client import ScanProgress
from ..mybk.monitor import MybkHealthMonitor
from ..mybk.seat_radar import (
    EphemeralObserverPoller,
    SeatFeedHub,
    dispatch_radar_discord_alert,
    send_radar_discord_alert,
)
from ..mybk.tkb_paste_parser import parse_bkalendar_paste
from ..planner.calendar_ics import (
    build_calendar_export_bundle,
    build_dkmh_window_event,
    build_exam_calendar_bundle,
    rows_from_selected_plan,
)
from ..rules.term_policy import term_policy
from ..rules.tracks import get_track_prefix_presets, summarize_workspace_prefixes
from .campus_scene import campus_scene
from .errors import DEFAULT_GOOGLE_OAUTH_CLIENT_ID
from .queues import FifoScanQueue, FifoSolveGate, _env_float, _env_int
from .radar_manager import (
    _RADAR_WATCH_DEFAULT_INTERVAL_SECONDS,
    _RADAR_WATCH_DEFAULT_MINUTES,
    SessionRadarManager,
    _format_live_slots_label,
    _now_vn_iso,
)
from .schemas import CalendarExportRequest
from .session_runner import (
    _CTDT_TKB_SESSION_CACHE_TTL_SECONDS,
    MybkSessionRunner,
    _format_scan_worker_error,
    _scan_fn_accepts_ctdt_cache,
    _scan_fn_accepts_extra_codes,
)
from .workspace_store import (
    WorkspaceStore,
    _fn_accepts_kwarg,
    _same_offering_term,
    _update_filter_after_extra_courses,
    _workspace_d1_credits,
)

logger = logging.getLogger(__name__)


class AppState:
    """Backwards-compatible per-session state facade delegating to L5 collaborators."""

    def __init__(
        self,
        root_dir: Path,
        public_demo: bool = False,
        cloud_mode: bool = False,
        scan_semaphore: threading.Semaphore | None = None,
        scan_queue: FifoScanQueue | None = None,
        solve_gate: FifoSolveGate | None = None,
        health_monitor: MybkHealthMonitor | None = None,
        seat_feed_hub: SeatFeedHub | None = None,
        seat_observer: EphemeralObserverPoller | None = None,
        radar_session_id: str | None = None,
        csrf_token: str | None = None,
        lock: threading.Lock | None = None,
        last_seen: float | None = None,
        last_seen_seq: int = 0,
        workspace: WorkspaceData | None = None,
        workspace_version: int = 0,
        default_prefixes: tuple[str, ...] = (),
        last_filter: InteractiveFilter | None = None,
        last_result: dict[str, Any] | None = None,
        scan_status: Literal["idle", "running", "done", "error"] = "idle",
        scan_progress: ScanProgress | None = None,
        scan_error: str = "",
        mybk_storage_state: dict[str, Any] | None = None,
        mybk_session_updated_at: float | None = None,
        student_name: str = "",
        last_ping_at: float = 0.0,
        cookie_issued_at: float | None = None,
        catalog_overlay: dict[str, Any] | None = None,
        last_catalog_check_at: float = 0.0,
    ) -> None:
        self.root_dir: Path = root_dir
        self.public_demo: bool = public_demo
        self.cloud_mode: bool = cloud_mode
        self.csrf_token: str = csrf_token if csrf_token is not None else secrets.token_urlsafe(24)
        self._scene_scope = secrets.token_hex(12)
        self.lock: threading.Lock = lock if lock is not None else threading.Lock()
        self.last_seen: float = float(last_seen) if last_seen is not None else monotonic()
        self.last_seen_seq: int = int(last_seen_seq)

        self.workspace_store = WorkspaceStore(
            root_dir=root_dir,
            lock=self.lock,
            public_demo=public_demo,
            cloud_mode=cloud_mode,
            solve_gate=solve_gate,
            workspace=workspace,
            workspace_version=workspace_version,
            default_prefixes=default_prefixes,
            last_filter=last_filter,
            last_result=last_result,
            catalog_overlay=catalog_overlay,
            last_catalog_check_at=last_catalog_check_at,
        )
        self.session_runner = MybkSessionRunner(
            root_dir=root_dir,
            lock=self.lock,
            workspace_store=self.workspace_store,
            public_demo=public_demo,
            cloud_mode=cloud_mode,
            scan_semaphore=scan_semaphore,
            scan_queue=scan_queue,
            health_monitor=health_monitor,
            seat_feed_hub=seat_feed_hub,
            scan_status=scan_status,
            scan_progress=scan_progress,
            scan_error=scan_error,
            mybk_storage_state=mybk_storage_state,
            mybk_session_updated_at=mybk_session_updated_at,
            student_name=student_name,
            last_ping_at=last_ping_at,
            cookie_issued_at=cookie_issued_at,
        )
        self.radar_manager = SessionRadarManager(
            lock=self.lock,
            workspace_store=self.workspace_store,
            session_runner=self.session_runner,
            public_demo=public_demo,
            radar_session_id=radar_session_id,
            health_monitor=health_monitor,
            seat_feed_hub=seat_feed_hub,
            seat_observer=seat_observer,
        )

        # Shared condition & mutable container references for existing callers/tests.
        self.scan_event_cond = self.session_runner.scan_event_cond
        self.radar_alert_cond = self.radar_manager.alert_cond
        self._solve_memo = self.workspace_store._solve_memo
        self._variants_memo = self.workspace_store._variants_memo
        self.radar_alerts = self.radar_manager.alerts
        self.radar_unavailable_courses = self.radar_manager.unavailable_courses

    # ── Synchronized service collaborator properties ─────────────────────────

    @property
    def scan_semaphore(self) -> threading.Semaphore | None:
        return self.session_runner.scan_semaphore

    @scan_semaphore.setter
    def scan_semaphore(self, value: threading.Semaphore | None) -> None:
        self.session_runner.scan_semaphore = value

    @property
    def scan_queue(self) -> FifoScanQueue | None:
        return self.session_runner.scan_queue

    @scan_queue.setter
    def scan_queue(self, value: FifoScanQueue | None) -> None:
        self.session_runner.scan_queue = value

    @property
    def solve_gate(self) -> FifoSolveGate | None:
        return self.workspace_store.solve_gate

    @solve_gate.setter
    def solve_gate(self, value: FifoSolveGate | None) -> None:
        self.workspace_store.solve_gate = value

    @property
    def health_monitor(self) -> MybkHealthMonitor | None:
        return self.session_runner.health_monitor

    @health_monitor.setter
    def health_monitor(self, value: MybkHealthMonitor | None) -> None:
        self.session_runner.health_monitor = value
        self.radar_manager.health_monitor = value

    @property
    def seat_feed_hub(self) -> SeatFeedHub | None:
        return self.radar_manager.seat_feed_hub

    @seat_feed_hub.setter
    def seat_feed_hub(self, value: SeatFeedHub | None) -> None:
        self.session_runner.seat_feed_hub = value
        self.radar_manager.seat_feed_hub = value

    @property
    def seat_observer(self) -> EphemeralObserverPoller | None:
        return self.radar_manager.seat_observer

    @seat_observer.setter
    def seat_observer(self, value: EphemeralObserverPoller | None) -> None:
        self.radar_manager.seat_observer = value

    # ── WorkspaceStore delegated properties ──────────────────────────────────

    @property
    def workspace(self) -> WorkspaceData | None:
        return self.workspace_store.workspace

    @workspace.setter
    def workspace(self, value: WorkspaceData | None) -> None:
        self.workspace_store.set_workspace_locked(value)

    @property
    def workspace_version(self) -> int:
        return self.workspace_store.version

    @workspace_version.setter
    def workspace_version(self, value: int) -> None:
        self.workspace_store.version = int(value)

    @property
    def default_prefixes(self) -> tuple[str, ...]:
        return self.workspace_store.default_prefixes

    @default_prefixes.setter
    def default_prefixes(self, value: tuple[str, ...]) -> None:
        self.workspace_store.default_prefixes = tuple(value)

    @property
    def last_filter(self) -> InteractiveFilter:
        return self.workspace_store.last_filter

    @last_filter.setter
    def last_filter(self, value: InteractiveFilter) -> None:
        store = self.workspace_store
        store.publish_locked(store.version, store.request_revision, value, None)

    @property
    def last_result(self) -> dict[str, Any] | None:
        return self.workspace_store.last_result

    @last_result.setter
    def last_result(self, value: dict[str, Any] | None) -> None:
        store = self.workspace_store
        store.publish_locked(store.version, store.request_revision, store.last_filter, value)

    @property
    def catalog_overlay(self) -> dict[str, Any]:
        return self.workspace_store.catalog_overlay

    @catalog_overlay.setter
    def catalog_overlay(self, value: dict[str, Any]) -> None:
        self.workspace_store.catalog_overlay = value

    @property
    def last_catalog_check_at(self) -> float:
        return self.workspace_store.last_catalog_check_at

    @last_catalog_check_at.setter
    def last_catalog_check_at(self, value: float) -> None:
        self.workspace_store.last_catalog_check_at = float(value)

    @property
    def _orig_program_meta(self) -> tuple[str, str, str, int | None, int] | None:
        return self.workspace_store._orig_program_meta

    @_orig_program_meta.setter
    def _orig_program_meta(self, value: tuple[str, str, str, int | None, int] | None) -> None:
        self.workspace_store._orig_program_meta = value

    @property
    def _orig_courses(self) -> tuple[WorkspaceCourse, ...] | None:
        return self.workspace_store._orig_courses

    @_orig_courses.setter
    def _orig_courses(self, value: tuple[WorkspaceCourse, ...] | None) -> None:
        self.workspace_store._orig_courses = value

    # ── MybkSessionRunner delegated properties ───────────────────────────────

    @property
    def scan_status(self) -> Literal["idle", "running", "done", "error"]:
        return self.session_runner.scan_status

    @scan_status.setter
    def scan_status(self, value: Literal["idle", "running", "done", "error"]) -> None:
        self.session_runner.scan_status = value

    @property
    def scan_progress(self) -> ScanProgress:
        return self.session_runner.scan_progress

    @scan_progress.setter
    def scan_progress(self, value: ScanProgress) -> None:
        self.session_runner.scan_progress = value

    @property
    def scan_error(self) -> str:
        return self.session_runner.scan_error

    @scan_error.setter
    def scan_error(self, value: str) -> None:
        self.session_runner.scan_error = value

    @property
    def scan_event_seq(self) -> int:
        return self.session_runner.scan_event_seq

    @scan_event_seq.setter
    def scan_event_seq(self, value: int) -> None:
        self.session_runner.scan_event_seq = int(value)

    @property
    def mybk_storage_state(self) -> dict[str, Any] | None:
        return self.session_runner.mybk_storage_state

    @mybk_storage_state.setter
    def mybk_storage_state(self, value: dict[str, Any] | None) -> None:
        self.session_runner.mybk_storage_state = value

    @property
    def mybk_session_updated_at(self) -> float | None:
        return self.session_runner.mybk_session_updated_at

    @mybk_session_updated_at.setter
    def mybk_session_updated_at(self, value: float | None) -> None:
        self.session_runner.mybk_session_updated_at = value

    @property
    def student_name(self) -> str:
        return self.session_runner.student_name

    @student_name.setter
    def student_name(self, value: str) -> None:
        self.session_runner.student_name = value

    @property
    def last_ping_at(self) -> float:
        return self.session_runner.last_ping_at

    @last_ping_at.setter
    def last_ping_at(self, value: float) -> None:
        self.session_runner.last_ping_at = float(value)

    @property
    def cookie_issued_at(self) -> float:
        return self.session_runner.cookie_issued_at

    @cookie_issued_at.setter
    def cookie_issued_at(self, value: float) -> None:
        self.session_runner.cookie_issued_at = float(value)

    @property
    def _ctdt_tkb_cache(self) -> tuple[str, float, dict[str, Any], dict[str, Any], str] | None:
        return self.session_runner._ctdt_tkb_cache

    @_ctdt_tkb_cache.setter
    def _ctdt_tkb_cache(
        self, value: tuple[str, float, dict[str, Any], dict[str, Any], str] | None
    ) -> None:
        self.session_runner._ctdt_tkb_cache = value

    @property
    def _last_username_norm(self) -> str:
        return self.session_runner._last_username_norm

    @_last_username_norm.setter
    def _last_username_norm(self, value: str) -> None:
        self.session_runner._last_username_norm = value

    @property
    def _auth_generation(self) -> int:
        return self.session_runner._auth_generation

    @_auth_generation.setter
    def _auth_generation(self, value: int) -> None:
        self.session_runner._auth_generation = int(value)

    @property
    def _extra_fetch_in_flight(self) -> bool:
        return self.session_runner._extra_fetch_in_flight

    @_extra_fetch_in_flight.setter
    def _extra_fetch_in_flight(self, value: bool) -> None:
        self.session_runner._extra_fetch_in_flight = bool(value)

    # ── SessionRadarManager delegated properties ─────────────────────────────

    @property
    def radar_session_id(self) -> str:
        return self.radar_manager.radar_session_id

    @radar_session_id.setter
    def radar_session_id(self, value: str) -> None:
        self.radar_manager.radar_session_id = value

    @property
    def radar_explicit_rules(self) -> list[SeatWatchRule]:
        return self.radar_manager.explicit_rules

    @radar_explicit_rules.setter
    def radar_explicit_rules(self, value: list[SeatWatchRule]) -> None:
        self.radar_manager.explicit_rules = value

    @property
    def radar_smart_config(self) -> SmartRubricWatchConfig:
        return self.radar_manager.smart_config

    @radar_smart_config.setter
    def radar_smart_config(self, value: SmartRubricWatchConfig) -> None:
        self.radar_manager.smart_config = value

    @property
    def radar_opportunities(self) -> list[RubricUpgradeOpportunity]:
        return self.radar_manager.opportunities

    @radar_opportunities.setter
    def radar_opportunities(self, value: list[RubricUpgradeOpportunity]) -> None:
        self.radar_manager.opportunities = value

    @property
    def radar_alert_seq(self) -> int:
        return self.radar_manager.alert_seq

    @radar_alert_seq.setter
    def radar_alert_seq(self, value: int) -> None:
        self.radar_manager.alert_seq = int(value)

    @property
    def radar_discord_webhook(self) -> str:
        return self.radar_manager.discord_webhook

    @radar_discord_webhook.setter
    def radar_discord_webhook(self, value: str) -> None:
        self.radar_manager.discord_webhook = value

    @property
    def radar_last_personal_refresh_at(self) -> float:
        return self.radar_manager.last_personal_refresh_at

    @radar_last_personal_refresh_at.setter
    def radar_last_personal_refresh_at(self, value: float) -> None:
        self.radar_manager.last_personal_refresh_at = float(value)

    @property
    def radar_last_webhook_test_at(self) -> float:
        return self.radar_manager.last_webhook_test_at

    @radar_last_webhook_test_at.setter
    def radar_last_webhook_test_at(self, value: float) -> None:
        self.radar_manager.last_webhook_test_at = float(value)

    @property
    def radar_watch_active(self) -> bool:
        return self.radar_manager.watch_active

    @radar_watch_active.setter
    def radar_watch_active(self, value: bool) -> None:
        self.radar_manager.watch_active = bool(value)

    @property
    def radar_watch_max_minutes(self) -> int:
        return self.radar_manager.watch_max_minutes

    @radar_watch_max_minutes.setter
    def radar_watch_max_minutes(self, value: int) -> None:
        self.radar_manager.watch_max_minutes = int(value)

    @property
    def radar_watch_interval_s(self) -> int:
        return self.radar_manager.watch_interval_s

    @radar_watch_interval_s.setter
    def radar_watch_interval_s(self, value: int) -> None:
        self.radar_manager.watch_interval_s = int(value)

    @property
    def radar_watch_started_at(self) -> str:
        return self.radar_manager.watch_started_at

    @radar_watch_started_at.setter
    def radar_watch_started_at(self, value: str) -> None:
        self.radar_manager.watch_started_at = value

    @property
    def radar_watch_expires_at(self) -> str:
        return self.radar_manager.watch_expires_at

    @radar_watch_expires_at.setter
    def radar_watch_expires_at(self, value: str) -> None:
        self.radar_manager.watch_expires_at = value

    @property
    def radar_watch_expires_mono(self) -> float:
        return self.radar_manager.watch_expires_mono

    @radar_watch_expires_mono.setter
    def radar_watch_expires_mono(self, value: float) -> None:
        self.radar_manager.watch_expires_mono = float(value)

    @property
    def radar_watch_polls(self) -> int:
        return self.radar_manager.watch_polls

    @radar_watch_polls.setter
    def radar_watch_polls(self, value: int) -> None:
        self.radar_manager.watch_polls = int(value)

    @property
    def radar_watch_last_poll_at(self) -> str:
        return self.radar_manager.watch_last_poll_at

    @radar_watch_last_poll_at.setter
    def radar_watch_last_poll_at(self, value: str) -> None:
        self.radar_manager.watch_last_poll_at = value

    @property
    def radar_watch_paused_reason(self) -> str:
        return self.radar_manager.watch_paused_reason

    @radar_watch_paused_reason.setter
    def radar_watch_paused_reason(self, value: str) -> None:
        self.radar_manager.watch_paused_reason = value

    @property
    def radar_refresh_cursor(self) -> int:
        return self.radar_manager.refresh_cursor

    @radar_refresh_cursor.setter
    def radar_refresh_cursor(self, value: int) -> None:
        self.radar_manager.refresh_cursor = int(value)

    @property
    def radar_last_group_lookup_at(self) -> float:
        return self.radar_manager.last_group_lookup_at

    @radar_last_group_lookup_at.setter
    def radar_last_group_lookup_at(self, value: float) -> None:
        self.radar_manager.last_group_lookup_at = float(value)

    @property
    def _radar_closed(self) -> bool:
        return self.radar_manager.closed

    @_radar_closed.setter
    def _radar_closed(self, value: bool) -> None:
        self.radar_manager.closed = bool(value)

    # ── Core state & helper facade methods ───────────────────────────────────

    def _clear_memos_locked(self) -> None:
        self.workspace_store.clear_memos_locked()

    def _notify_scan_event_locked(self) -> None:
        self.session_runner.notify_scan_event_locked()

    def _current_mybk_health_status(self) -> str:
        return self.session_runner.current_mybk_health_status()

    def scan_status_payload_locked(self) -> dict[str, Any]:
        return self.session_runner.scan_status_payload_locked()

    @property
    def is_ephemeral(self) -> bool:
        return self.workspace_store.is_ephemeral

    @property
    def cache_path(self) -> Path:
        return self.workspace_store.cache_path

    def has_cache(self) -> bool:
        return self.workspace_store.has_cache()

    def has_mybk_session(self) -> bool:
        return self.session_runner.has_mybk_session()

    def mybk_session_age_seconds(self) -> int | None:
        return self.session_runner.mybk_session_age_seconds()

    def is_demo_workspace(self) -> bool:
        return self.workspace_store.is_demo_workspace()

    def get_state_payload_locked(self) -> dict[str, Any]:
        ws = self.workspace_store.workspace
        is_demo = self.is_demo_workspace()
        verified_scan = self.workspace_store.scan_generation == self._auth_generation
        res_snap = self.workspace_store.last_result
        top_plan = (
            res_snap["clusters"][0]
            if isinstance(res_snap, dict) and res_snap.get("clusters")
            else None
        )
        dkmh_ev = (
            build_dkmh_window_event(
                ws.dot_dk_name,
                ws.dot_start,
                ws.dot_end,
                plan=top_plan,
                term=ws.term,
            )
            if ws is not None and ws.dot_start
            else None
        )
        dkmh_google_url = str(dkmh_ev["google_url"]) if dkmh_ev is not None else ""
        return {
            "has_workspace": ws is not None,
            "workspace_version": self.workspace_store.version,
            "solve_revision": self.workspace_store.snapshot.revision,
            "has_cache": self.has_cache(),
            "has_mybk_session": self.has_mybk_session(),
            "mybk_session_age_seconds": self.mybk_session_age_seconds(),
            "student_name": self.student_name,
            "has_current_tkb": bool(ws is not None and ws.current_tkb_rows),
            "current_tkb_count": len(ws.current_tkb_rows) if ws is not None else 0,
            "active_term": ws.active_term if ws is not None else "",
            "google_client_id": (
                os.environ.get("HCMUT_GOOGLE_CLIENT_ID", "").strip()
                or DEFAULT_GOOGLE_OAUTH_CLIENT_ID
            ),
            "dkmh_google_url": dkmh_google_url,
            "public_demo": self.public_demo,
            "is_demo": is_demo,
            "cloud_mode": self.cloud_mode,
            "allow_interactive_browser": not self.cloud_mode,
            "allow_local_dkmh_browser": bool(not self.cloud_mode and not self.public_demo),
            "workspace_meta": (
                {
                    "term": ws.term,
                    "dot_dk_name": ws.dot_dk_name,
                    "available_dots": list(ws.available_dots),
                    "dot_start": ws.dot_start,
                    "dot_end": ws.dot_end,
                    "dot_is_open": ws.dot_is_open,
                    "dot_status_note": ws.dot_status_note,
                    "active_term": ws.active_term,
                    "program_name": ws.program_name,
                    "program_id": ws.program_id,
                    "program_code": ws.program_code,
                    "faculty_name": ws.faculty_name,
                    "cohort_year": ws.cohort_year,
                    "student_class": ws.student_class,
                    "campus_scene": campus_scene(
                        ws,
                        account=self._last_username_norm if verified_scan and not is_demo else "",
                        fallback_scope="demo"
                        if is_demo
                        else f"{self._scene_scope}-{self.workspace_store.version}",
                    ),
                    "total_credits_required": (
                        ws.total_credits_required
                        or (
                            int(res_snap["curriculum_health"]["total_credits_required"])
                            if isinstance(res_snap, dict)
                            and isinstance(res_snap.get("curriculum_health"), dict)
                            and res_snap["curriculum_health"].get("total_credits_required")
                            else 0
                        )
                    ),
                    "manual_program_override": bool(ws.manual_program_override),
                    "target_semester": ws.target_semester,
                    "earned_credits": ws.earned_credits,
                    "gpa_4": ws.gpa_4,
                    "gpa_10": ws.gpa_10,
                    "source_mode": ws.scan_audit.source_mode,
                    "detected_prefix": ws.detected_prefix,
                    "default_prefixes": list(self.default_prefixes)
                    if self.default_prefixes
                    else ([ws.detected_prefix] if ws.detected_prefix else ["L"]),
                    "available_prefixes": summarize_workspace_prefixes(
                        s.group for s in ws.sections
                    ),
                    "track_prefix_presets": get_track_prefix_presets(),
                    "sections_count": len(ws.sections),
                    "courses_count": len(ws.courses),
                    "scan_audit": ws.scan_audit.model_dump(),
                }
                if ws is not None
                else None
            ),
            "filter": self.last_filter.model_dump(),
            "result": res_snap,
            "requirements_audit": (
                res_snap.get("requirements_audit") if isinstance(res_snap, dict) else None
            ),
            "scan": self.scan_status_payload_locked(),
        }

    def get_state_payload(self) -> dict[str, Any]:
        with self.lock:
            return self.get_state_payload_locked()

    # ── Workspace & Solver facade methods ────────────────────────────────────

    def search_tctd_catalog(
        self,
        *,
        query: str = "",
        faculty: str = "",
        mode: str = "all",
        include_ineligible: bool = False,
        limit: int = 40,
    ) -> dict[str, Any]:
        return self.workspace_store.search_tctd_catalog(
            query=query,
            faculty=faculty,
            mode=mode,
            include_ineligible=include_ineligible,
            limit=limit,
            has_mybk_session_locked=self.session_runner.has_mybk_session,
        )

    def get_cluster_variants(
        self,
        rank: int,
        *,
        flt: InteractiveFilter | None = None,
        max_variants: int = 24,
        base_selection_id: str | None = None,
    ) -> list[dict[str, Any]]:
        return self.workspace_store.get_cluster_variants(
            rank, flt=flt, max_variants=max_variants, base_selection_id=base_selection_id
        )

    def _clamp_filter_for_mode(self, flt: InteractiveFilter) -> InteractiveFilter:
        return self.workspace_store.clamp_filter_for_mode(flt)

    def _solve_with_gate_and_memo(
        self,
        ws: WorkspaceData,
        flt: InteractiveFilter,
        overlay: dict[str, Any],
        ws_ver: int,
    ) -> dict[str, Any]:
        return self.workspace_store.solve_with_gate_and_memo(ws, flt, overlay, ws_ver)

    def load_workspace(
        self,
        ws: WorkspaceData,
        *,
        save_cache: bool = False,
        custom_busy_slots: tuple[CustomBusySlot, ...] = (),
        expected_auth_gen: int | None = None,
        expected_version: int | None = None,
        expected_revision: int | None = None,
        partial_refresh: bool = False,
    ) -> dict[str, Any]:
        return self.workspace_store.load_workspace(
            ws,
            save_cache=save_cache,
            custom_busy_slots=custom_busy_slots,
            expected_auth_gen=expected_auth_gen,
            expected_version=expected_version,
            expected_revision=expected_revision,
            partial_refresh=partial_refresh,
            auth_gen_getter=lambda: self.session_runner._auth_generation,
            on_workspace_changed_locked=self.radar_manager.opportunities.clear,
            on_after_load=self.radar_manager.refresh_after_workspace_change,
        )

    def set_workspace_program(self, program_id: str) -> dict[str, Any]:
        return self.workspace_store.set_workspace_program(
            program_id,
            on_workspace_changed_locked=self.radar_manager.opportunities.clear,
            on_after_change=self.radar_manager.refresh_after_workspace_change,
            state_payload_locked_getter=self.get_state_payload_locked,
        )

    def get_workspace_section_prefixes(self) -> frozenset[str]:
        return self.workspace_store.get_workspace_section_prefixes()

    def clear_workspace(self) -> None:
        with self.lock:
            self.session_runner.clear_auth_locked(bump_generation=True, reset_ping=True)
            self.workspace_store.clear_locked()
            self.radar_manager.clear_locked()
        self.radar_manager.unregister_from_hub()

    def run_solve(self, flt: InteractiveFilter) -> dict[str, Any]:
        return self.workspace_store.run_solve(
            flt,
            on_result_applied_locked=self.radar_manager.prepare_post_solve_refresh_locked,
            on_after_solve=self.radar_manager.finish_post_solve_refresh,
        )

    def check_roadmap_sat_candidates(
        self,
        codes: list[str],
        flt: InteractiveFilter | None = None,
    ) -> dict[str, Any]:
        return self.workspace_store.check_roadmap_sat_candidates(codes, flt=flt)

    # ── Session & Scan facade methods ────────────────────────────────────────

    def fetch_extra_courses(
        self,
        codes: list[str],
        *,
        force_include: bool = False,
    ) -> dict[str, Any]:
        result = self.session_runner.fetch_extra_courses(
            codes,
            force_include=force_include,
            state_payload_locked_getter=self.get_state_payload_locked,
        )
        if result.get("ok"):
            self.radar_manager.refresh_after_workspace_change()
        return result

    def logout_mybk(self) -> None:
        self.session_runner.logout_mybk(on_logout_locked=self.radar_manager.pause_watch_locked)

    def ping_mybk_session(self, *, min_interval_seconds: float = 60.0) -> dict[str, Any]:
        return self.session_runner.ping_mybk_session(min_interval_seconds=min_interval_seconds)

    def start_scan(
        self,
        *,
        mode: Literal["credentials", "interactive", "session"],
        username: str = "",
        password: str = "",
        headless: bool = True,
        target_dot_hint: str = "",
        only_codes: tuple[str, ...] = (),
        extra_codes: tuple[str, ...] = (),
        tkb_only: bool = False,
        custom_busy_slots: tuple[CustomBusySlot, ...] = (),
    ) -> None:
        self.session_runner.start_scan(
            mode=mode,
            username=username,
            password=password,
            headless=headless,
            target_dot_hint=target_dot_hint,
            only_codes=only_codes,
            extra_codes=extra_codes,
            tkb_only=tkb_only,
            custom_busy_slots=custom_busy_slots,
            load_workspace_fn=self.load_workspace,
        )

    # ── Seat Radar facade methods ────────────────────────────────────────────

    def _clear_radar_locked(self) -> None:
        self.radar_manager.clear_locked()

    def close_radar(self) -> None:
        self.radar_manager.close()

    def is_radar_closed(self) -> bool:
        return self.radar_manager.is_closed()

    def _watched_codes_locked(self) -> set[str]:
        return self.radar_manager.watched_codes_locked()

    def _sync_radar_subscription(self) -> None:
        self.radar_manager.sync_subscription()

    def _resolve_baseline_cluster_locked(self, baseline_rank: int) -> dict[str, Any] | None:
        return self.workspace_store.resolve_baseline_cluster_locked(baseline_rank)

    @staticmethod
    def _build_baseline_sections_map(
        ws: WorkspaceData | None,
        baseline: dict[str, Any] | None,
        ws_secs_by_code: dict[str, list[WorkspaceSection]],
    ) -> dict[str, WorkspaceSection]:
        return SessionRadarManager.build_baseline_sections_map(ws, baseline, ws_secs_by_code)

    def _build_course_live_entry(
        self,
        code_u: str,
        *,
        flt: InteractiveFilter,
        base_sections_by_code: dict[str, WorkspaceSection],
        ws_secs_by_code: dict[str, list[WorkspaceSection]],
        courses_by_code: dict[str, WorkspaceCourse],
        active_prefixes: tuple[str, ...],
        dot_id: str,
        unavailable_codes: set[str],
        overlay: dict[str, Any] | None,
        max_sections: int | None = 12,
        term: str = "",
    ) -> tuple[dict[str, Any], float | None]:
        return self.radar_manager.build_course_live_entry(
            code_u,
            flt=flt,
            base_sections_by_code=base_sections_by_code,
            ws_secs_by_code=ws_secs_by_code,
            courses_by_code=courses_by_code,
            active_prefixes=active_prefixes,
            dot_id=dot_id,
            unavailable_codes=unavailable_codes,
            overlay=overlay,
            max_sections=max_sections,
            term=term,
        )

    def _build_radar_live_view(
        self,
        *,
        ws: WorkspaceData | None,
        flt: InteractiveFilter,
        baseline: dict[str, Any] | None,
        rules: Sequence[SeatWatchRule],
        opps: Sequence[RubricUpgradeOpportunity],
        unavailable_codes: set[str] | None = None,
        overlay: dict[str, Any] | None = None,
    ) -> tuple[dict[str, dict[str, Any]], dict[str, Any], list[dict[str, Any]]]:
        return self.radar_manager.build_live_view(
            ws=ws,
            flt=flt,
            baseline=baseline,
            rules=rules,
            opps=opps,
            unavailable_codes=unavailable_codes,
            overlay=overlay,
        )

    def get_radar_snapshot_with_seq(self) -> tuple[dict[str, Any], int, set[str]]:
        return self.radar_manager.get_snapshot_with_seq()

    def set_radar_session_watch(
        self,
        *,
        active: bool,
        max_duration_minutes: int = _RADAR_WATCH_DEFAULT_MINUTES,
        interval_seconds: int = _RADAR_WATCH_DEFAULT_INTERVAL_SECONDS,
    ) -> dict[str, Any]:
        return self.radar_manager.set_session_watch(
            active=active,
            max_duration_minutes=max_duration_minutes,
            interval_seconds=interval_seconds,
        )

    def get_radar_snapshot(self) -> dict[str, Any]:
        return self.radar_manager.get_snapshot()

    def discover_radar_opportunities(
        self,
        *,
        baseline_rank: int = 1,
        min_score_gain: float = 1.0,
        focus_pillar: RadarFocusPillar = "any",
        max_opportunities: int = 10,
    ) -> dict[str, Any]:
        return self.radar_manager.discover_opportunities(
            baseline_rank=baseline_rank,
            min_score_gain=min_score_gain,
            focus_pillar=focus_pillar,
            max_opportunities=max_opportunities,
        )

    def add_radar_rule(
        self,
        *,
        course_code: str,
        target_group: str = "",
        allowed_prefixes: Sequence[str] = (),
        min_seats: int = 1,
        fit_current_schedule: bool = True,
        campus_pref: RadarCampusPref = "ANY",
        protect_free_weekdays: bool = False,
    ) -> dict[str, Any]:
        return self.radar_manager.add_rule(
            course_code=course_code,
            target_group=target_group,
            allowed_prefixes=allowed_prefixes,
            min_seats=min_seats,
            fit_current_schedule=fit_current_schedule,
            campus_pref=campus_pref,
            protect_free_weekdays=protect_free_weekdays,
        )

    def search_radar_catalog(
        self,
        *,
        query: str = "",
        code: str = "",
        limit: int = 16,
    ) -> dict[str, Any]:
        return self.radar_manager.search_catalog(query=query, code=code, limit=limit)

    def fetch_radar_course_groups(self, course_code: str) -> dict[str, Any]:
        return self.radar_manager.fetch_course_groups(course_code)

    def remove_radar_rule(self, rule_id: str) -> dict[str, Any]:
        return self.radar_manager.remove_rule(rule_id)

    def update_radar_smart_config(
        self,
        *,
        enabled: bool,
        min_score_gain: float,
        focus_pillar: RadarFocusPillar,
        baseline_rank: int,
        cooldown_seconds: int,
        max_alerts_per_hour: int,
    ) -> dict[str, Any]:
        return self.radar_manager.update_smart_config(
            enabled=enabled,
            min_score_gain=min_score_gain,
            focus_pillar=focus_pillar,
            baseline_rank=baseline_rank,
            cooldown_seconds=cooldown_seconds,
            max_alerts_per_hour=max_alerts_per_hour,
        )

    def set_radar_webhook(self, webhook_url: str, *, send_test: bool = False) -> dict[str, Any]:
        return self.radar_manager.set_webhook(webhook_url, send_test=send_test)

    def remove_radar_webhook(self) -> dict[str, Any]:
        return self.radar_manager.remove_webhook()

    def clear_radar_alerts(self) -> dict[str, Any]:
        return self.radar_manager.clear_alerts()

    def on_seat_snapshot_event(self, event: SeatSnapshotEvent) -> list[SeatAlertEvent]:
        return self.radar_manager.on_seat_snapshot_event(event)

    def trigger_personal_radar_refresh(self, codes: Sequence[str] = ()) -> dict[str, Any]:
        return self.radar_manager.trigger_personal_refresh(codes)


def _load_demo_workspace() -> WorkspaceData:
    """Load the packaged synthetic ``demo.json`` directly into a ``WorkspaceData`` instance."""
    raw = json.loads(files("hcmut_planner").joinpath("demo.json").read_text(encoding="utf-8"))
    term = canonical_term(str(raw.get("term") or "DEMO-ONLY"))
    courses = tuple(
        WorkspaceCourse(
            code=str(c["code"]).strip().upper(),
            name=str(c.get("name") or c["code"]),
            credits=int(c.get("credits") or 0),
            mandatory_term=c.get("mandatory_term"),
            groups=(str(c["block"]),) if c.get("block") else (),
            rules=tuple(Rule.model_validate(r) for r in (c.get("rules") or ())),
        )
        for c in (raw.get("courses") or ())
    )
    sections = tuple(
        WorkspaceSection(
            code=str(s["code"]).strip().upper(),
            group=str(s["group"]),
            subgroup=str(s.get("subgroup") or ""),
            registered=s.get("registered"),
            capacity=s.get("capacity"),
            slots=tuple(
                WorkspaceSlot(
                    day=int(sl["day"]),
                    start=int(sl["start"]),
                    end=int(sl["end"]),
                    room=str(sl.get("room") or ""),
                    campus=sl.get("campus") or "UNKNOWN",
                    weeks=tuple(int(w) for w in (sl.get("weeks") or ())),
                )
                for sl in (s.get("slots") or ())
            ),
        )
        for s in (raw.get("sections") or ())
    )
    grades = tuple(Grade.model_validate(g) for g in (raw.get("grades") or ()))
    active = tuple(str(code).strip().upper() for code in (raw.get("active") or ()))
    prefixes = [
        m.group(0).upper() for s in sections if (m := re.match(r"^[A-Za-z]+", s.group)) is not None
    ]
    detected = Counter(prefixes).most_common(1)[0][0] if prefixes else "L"
    return WorkspaceData(
        term=term,
        dot_dk_name=f"{term} (demo)",
        program_name="Dữ liệu mẫu HCMUT (Demo)",
        detected_prefix=detected,
        target_semester=5,
        courses=courses,
        grades=grades,
        active=active,
        registered_d1={},
        sections=sections,
        scan_audit=ScanAudit(source_mode="demo", read_only_verified=True),
    )


class SessionManager:
    """Thread-safe per-browser RAM session store with TTL eviction for multi-user cloud mode."""

    COOKIE_NAME = "hcmut_sid"

    def __init__(
        self,
        *,
        root_dir: Path,
        cloud_mode: bool,
        public_demo: bool,
        ttl_seconds: float | None = None,
        max_sessions: int | None = None,
        on_evict: Callable[[str], Any] | None = None,
        demo_template: tuple[WorkspaceData, InteractiveFilter, dict[str, Any]] | None = None,
    ) -> None:
        self.root_dir = root_dir
        self.cloud_mode = cloud_mode
        self.public_demo = public_demo
        self.ttl_seconds = (
            float(ttl_seconds)
            if ttl_seconds is not None
            else _env_float("HCMUT_SESSION_TTL_SECONDS", 1800.0, min_value=60.0)
        )
        default_max_sessions = 40 if cloud_mode else 100
        self.max_sessions = (
            max(1, int(max_sessions))
            if max_sessions is not None
            else _env_int("HCMUT_MAX_SESSIONS", default_max_sessions, min_value=1)
        )
        max_scans = _env_int("HCMUT_MAX_CONCURRENT_SCANS", 2, min_value=1)
        max_queued = _env_int("HCMUT_MAX_SCAN_QUEUE", 24, min_value=0)
        default_solves = 1 if cloud_mode else 2
        max_solves = _env_int("HCMUT_MAX_CONCURRENT_SOLVES", default_solves, min_value=1)
        self.scan_queue = FifoScanQueue(max_concurrent=max_scans, max_queued=max_queued)
        self.solve_gate = FifoSolveGate(max_concurrent=max_solves, timeout_seconds=30.0)
        self.scan_semaphore = threading.Semaphore(max_scans)
        self._lock = threading.Lock()
        self.sessions: dict[str, AppState] = {}
        self._touch_seq: int = 0
        self._on_evict: Callable[[str], Any] | None = on_evict
        self.health_monitor: MybkHealthMonitor | None = None
        self.seat_feed_hub: SeatFeedHub | None = None
        self.seat_observer: EphemeralObserverPoller | None = None
        self._demo_template: tuple[WorkspaceData, InteractiveFilter, bytes] | None = None
        if self.public_demo:
            if demo_template is not None:
                self._demo_template = (
                    copy.deepcopy(demo_template[0]),
                    copy.deepcopy(demo_template[1]),
                    to_json(demo_template[2]),
                )
            else:
                seed_state = AppState(
                    root_dir=self.root_dir,
                    public_demo=True,
                    cloud_mode=self.cloud_mode,
                    scan_semaphore=self.scan_semaphore,
                    scan_queue=self.scan_queue,
                    solve_gate=self.solve_gate,
                )
                seed_res = seed_state.load_workspace(_load_demo_workspace(), save_cache=False)
                assert seed_state.workspace is not None
                self._demo_template = (
                    seed_state.workspace,
                    seed_state.last_filter,
                    to_json(seed_res),
                )

    def set_evict_callback(self, cb: Callable[[str], Any] | None) -> None:
        with self._lock:
            self._on_evict = cb

    def _notify_evicted(self, evicted_sids: list[str]) -> None:
        if not evicted_sids:
            return
        with self._lock:
            cb = self._on_evict
        if cb is None:
            return
        for evicted_sid in evicted_sids:
            try:
                cb(evicted_sid)
            except Exception:
                logger.debug("Session eviction callback failed", exc_info=True)

    def _new_state(self) -> AppState:
        """Build a fresh per-browser ``AppState`` (MUST be called WITHOUT holding ``self._lock``)."""
        st = AppState(
            root_dir=self.root_dir,
            public_demo=self.public_demo,
            cloud_mode=self.cloud_mode,
            scan_semaphore=self.scan_semaphore,
            scan_queue=self.scan_queue,
            solve_gate=self.solve_gate,
            health_monitor=self.health_monitor,
            seat_feed_hub=self.seat_feed_hub,
            seat_observer=self.seat_observer,
        )
        if self.public_demo and self._demo_template is not None:
            tmpl_ws, tmpl_flt, tmpl_res = self._demo_template
            st.workspace_store.set_workspace_locked(
                tmpl_ws.model_copy(
                    update={
                        "registered_d1": tmpl_ws.registered_d1.copy(),
                        "offering_states": tmpl_ws.offering_states.copy(),
                        "demand_groups": tmpl_ws.demand_groups.copy(),
                        "scan_audit": tmpl_ws.scan_audit.model_copy(),
                    }
                ),
                filter_override=tmpl_flt.model_copy(deep=True),
                demo_result=tmpl_res,
                default_prefixes=tuple(tmpl_flt.allowed_prefixes),
            )
        return st

    def _cleanup_evicted_states(self, evicted_states: Sequence[AppState]) -> None:
        """Unregister radar subscriptions and wake SSE streams outside SessionManager._lock."""
        for st in evicted_states:
            try:
                st.close_radar()
            except Exception:
                logger.debug("Radar close failed on session cleanup", exc_info=True)

    def _evict_expired_locked(self, now: float) -> tuple[list[str], list[AppState]]:
        expired = [
            sid
            for sid, st in self.sessions.items()
            if (now - st.last_seen) > self.ttl_seconds and st.scan_status != "running"
        ]
        evicted_states: list[AppState] = []
        for sid in expired:
            popped = self.sessions.pop(sid, None)
            if popped is not None:
                evicted_states.append(popped)
        return expired, evicted_states

    def _touch_locked(self, st: AppState, now: float) -> None:
        self._touch_seq += 1
        st.last_seen = now
        st.last_seen_seq = self._touch_seq

    def _evict_locked(self, now: float) -> tuple[list[str], list[AppState]]:
        evicted, evicted_states = self._evict_expired_locked(now)
        while len(self.sessions) >= self.max_sessions:
            idle_candidates = [
                (st.last_seen, st.last_seen_seq, sid)
                for sid, st in self.sessions.items()
                if st.scan_status != "running"
            ]
            if not idle_candidates:
                break
            _, _, oldest_sid = min(idle_candidates)
            popped = self.sessions.pop(oldest_sid, None)
            if popped is not None:
                evicted_states.append(popped)
                evicted.append(oldest_sid)
        return evicted, evicted_states

    def has_session(self, sid: str | None) -> bool:
        """Pure membership check without allocating, evicting, or refreshing TTL."""
        if not sid:
            return False
        with self._lock:
            return sid in self.sessions

    def get_existing(self, sid: str | None) -> tuple[str, AppState] | None:
        """Read-only lookup for an existing session; never allocates or capacity-evicts."""
        now = monotonic()
        with self._lock:
            expired, evicted_states = self._evict_expired_locked(now)
            st = self.sessions.get(sid) if sid else None
            if st is not None and sid:
                self._touch_locked(st, now)
                found: tuple[str, AppState] | None = (sid, st)
            else:
                found = None
        self._cleanup_evicted_states(evicted_states)
        self._notify_evicted(expired)
        return found

    def get_or_create(self, sid: str | None) -> tuple[str, AppState, bool]:
        now = monotonic()
        with self._lock:
            expired, evicted_states = self._evict_expired_locked(now)
            if sid and sid in self.sessions:
                st = self.sessions[sid]
                self._touch_locked(st, now)
                existing_found: tuple[str, AppState, bool] | None = (sid, st, False)
            else:
                existing_found = None
        self._cleanup_evicted_states(evicted_states)
        self._notify_evicted(expired)
        if existing_found is not None:
            return existing_found

        new_st = self._new_state()
        new_sid = secrets.token_urlsafe(24)
        now_insert = monotonic()
        with self._lock:
            evicted, cap_evicted_states = self._evict_locked(now_insert)
            self._touch_locked(new_st, now_insert)
            new_st.cookie_issued_at = now_insert
            self.sessions[new_sid] = new_st
        self._cleanup_evicted_states(cap_evicted_states)
        self._notify_evicted(evicted)
        return new_sid, new_st, True

    def reset_session(self, sid: str) -> AppState:
        new_st = self._new_state()
        now = monotonic()
        with self._lock:
            old_popped = self.sessions.get(sid)
            self._touch_locked(new_st, now)
            new_st.cookie_issued_at = now
            self.sessions[sid] = new_st
        if old_popped is not None:
            self._cleanup_evicted_states([old_popped])
        return new_st

    def rotate_session(self, old_sid: str) -> tuple[str, AppState]:
        """Destroy ``old_sid`` and issue a fresh session ID + state outside the global lock."""
        new_st = self._new_state()
        new_sid = secrets.token_urlsafe(24)
        now = monotonic()
        with self._lock:
            old_popped = self.sessions.pop(old_sid, None)
            evicted, evicted_states = self._evict_locked(now)
            if old_popped is not None:
                evicted_states.append(old_popped)
                evicted.append(old_sid)
            self._touch_locked(new_st, now)
            new_st.cookie_issued_at = now
            self.sessions[new_sid] = new_st
        self._cleanup_evicted_states(evicted_states)
        self._notify_evicted(evicted)
        return new_sid, new_st

    def active_count(self) -> int:
        with self._lock:
            expired, evicted_states = self._evict_expired_locked(monotonic())
            count = len(self.sessions)
        self._cleanup_evicted_states(evicted_states)
        self._notify_evicted(expired)
        return count


def _build_calendar_bundle_for_state(
    cur_state: AppState, req: CalendarExportRequest
) -> dict[str, Any]:
    """Resolve schedule source + DKMH window for calendar preview and .ics export."""
    if req.source == "exam_schedule":
        if req.exam_kind is None:
            raise ValueError("Chọn Giữa kỳ hoặc Cuối kỳ trước khi xuất lịch thi.")
        with cur_state.lock:
            exams = cur_state.session_runner.exam_events_locked(
                req.exam_revision, req.semester, req.exam_kind
            )
        return build_exam_calendar_bundle(exams, reminder_minutes=req.reminder_minutes)

    with cur_state.lock:
        ws = cur_state.workspace
        chosen_plan = None
        if req.source == "plan" or (
            (req.source == "dkmh_window" or req.include_dkmh_window) and req.selection_id
        ):
            chosen_plan = cur_state.workspace_store.resolve_plan_variant_locked(
                req.rank, req.selection_id
            )

    dot_dk_name = ws.dot_dk_name if ws is not None else ""
    dot_start = req.custom_dkmh_start or (ws.dot_start if ws is not None else "")
    dot_end = req.custom_dkmh_end or (ws.dot_end if ws is not None else "")

    rows: list[TkbCalendarRow] = []
    if req.source == "paste":
        sem_num, rows = parse_bkalendar_paste(req.raw_paste, semester_hint=req.semester)
    elif req.source == "current_tkb":
        if ws is None or not ws.current_tkb_rows:
            raise ValueError("Chưa có TKB MyBK — hãy quét lại hoặc dán tay.")
        rows = list(ws.current_tkb_rows)
        sem_hint = req.semester or ws.active_term or (rows[0].semester if rows else "") or ws.term
        sem_num = parse_semester_number(sem_hint)
    elif req.source == "plan":
        if chosen_plan is None:
            raise ValueError("Chưa có phương án xếp lịch nào để xuất.")
        assert ws is not None
        term_str = req.semester or ws.term
        if term_policy(ws.term).is_summer or term_policy(term_str).is_summer:
            if not _same_offering_term(ws.term, term_str):
                raise ValueError("Học kỳ xuất lịch không khớp với học kỳ của phương án.")
            if not parse_semester_number(term_str.replace("_", " "), default=0):
                raise ValueError("Chưa xác định được năm học của phương án hè để xuất lịch.")
            term_str = ws.term.replace("_", " ")
        rows = rows_from_selected_plan(chosen_plan, term=term_str)
        if not rows:
            raise ValueError("Phương án hiện tại chưa có lịch học để xuất.")
        sem_num = parse_semester_number(term_str)
    else:
        if not dot_start:
            raise ValueError(
                "Chưa có thời gian mở đợt ĐKMH. Hãy nhập ngày giờ bắt đầu (DD/MM/YYYY HH:MM)."
            )
        sem_num = parse_semester_number(
            req.semester or (ws.term if ws is not None else "") or dot_dk_name
        )

    bundle = build_calendar_export_bundle(
        rows=rows,
        semester=sem_num,
        calendar_name=req.calendar_name,
        reminder_minutes=req.reminder_minutes,
        color_mode=req.color_mode,
        include_dkmh_window=req.include_dkmh_window,
        dot_dk_name=dot_dk_name,
        dot_start=dot_start,
        dot_end=dot_end,
        plan=chosen_plan,
        dkmh_only=(req.source == "dkmh_window"),
        single_week_current=(req.source == "plan" and req.plan_scope == "current_week"),
        custom_blocks=[b.model_dump() for b in req.custom_blocks],
    )
    if req.source == "dkmh_window" and not bundle["dkmh_reminder"]["available"]:
        raise ValueError(
            "Định dạng thời gian mở ĐKMH không hợp lệ (hãy dùng dạng DD/MM/YYYY HH:MM)."
        )
    bundle["selected_rank"] = chosen_plan.get("rank") if isinstance(chosen_plan, dict) else None
    bundle["selected_variant_index"] = chosen_plan.get("variant_index", 1) if chosen_plan else None
    return bundle


__all__ = [
    "_CTDT_TKB_SESSION_CACHE_TTL_SECONDS",
    "AppState",
    "MybkSessionRunner",
    "SessionManager",
    "SessionRadarManager",
    "WorkspaceStore",
    "_build_calendar_bundle_for_state",
    "_fn_accepts_kwarg",
    "_format_live_slots_label",
    "_format_scan_worker_error",
    "_load_demo_workspace",
    "_now_vn_iso",
    "_scan_fn_accepts_ctdt_cache",
    "_scan_fn_accepts_extra_codes",
    "_update_filter_after_extra_courses",
    "_workspace_d1_credits",
    "dispatch_radar_discord_alert",
    "send_radar_discord_alert",
]

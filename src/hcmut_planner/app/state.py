"""Per-session application state, RAM session manager, and workspace orchestration (Layer 5)."""

from __future__ import annotations

import copy
import inspect
import logging
import os
import re
import secrets
import threading
from collections import OrderedDict, deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from importlib.resources import files
from pathlib import Path
from time import monotonic
from typing import Any, Literal
from urllib.error import HTTPError, URLError

from ..calendar_export import (
    TkbCalendarRow,
    build_calendar_export_bundle,
    build_dkmh_window_event,
    parse_bkalendar_paste,
    parse_semester_number,
    rows_from_selected_plan,
)
from ..catalog.demo import (
    build_demo_extra_course_and_sections,
)
from ..catalog.matcher import (
    build_program_enrichment,
    lookup_catalog_course,
    match_program_for_workspace,
    search_all_catalog_courses,
    search_aux_catalog_courses,
    search_tctd_catalog_courses,
)
from ..catalog.store import (
    empty_overlay,
    get_program_by_id,
)
from ..domain.models import (
    _VALID_CLASS_PREFIXES,
    CustomBusySlot,
    InteractiveFilter,
    RadarCampusPref,
    RadarFocusPillar,
    RubricUpgradeOpportunity,
    Rule,
    SeatAlertEvent,
    SeatSnapshotEvent,
    SeatWatchRule,
    SmartRubricWatchConfig,
    Snapshot,
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
)
from ..domain.schedule import (
    find_matching_section_for_group,
    section_has_internal_campus_violation,
    sections_conflict,
)
from ..domain.text import facade_override, fold_vi, norm_group_key
from ..mybk.http_client import ScanProgress, _normalize_hcmut_username
from ..mybk.monitor import (
    MybkHealthMonitor,
    mask_discord_webhook,
    parse_discord_webhook,
)
from ..mybk.scanner import (
    _is_playwright_error,
    ping_mybk_session_readonly,
    quick_fetch_extra_courses_via_http,
    scan_mybk_readonly,
)
from ..mybk.seat_radar import (
    EphemeralObserverPoller,
    SeatFeedHub,
    dispatch_radar_discord_alert,
    send_radar_discord_alert,
)
from ..mybk.security import has_valid_mybk_cookies
from ..planner.eligibility import workspace_from_snapshot
from ..planner.scoring import _section_hits_busy_slots
from ..planner.solver import solve_interactive
from ..planner.upgrade_radar import (
    discover_rubric_upgrade_targets,
    evaluate_seat_event_for_session,
)
from ..planner.variants import enumerate_cluster_variants
from ..rules.academic import is_non_gpa_category_or_code
from ..rules.tctd import TctdStudentContext
from ..rules.tracks import (
    detect_class_prefix_from_progress,
    get_track_prefix_presets,
    group_matches_prefixes,
    summarize_workspace_prefixes,
)
from ..rules.zero_credit import classify_zero_credit_course
from ..tables import canonicalize_mybk_grade_letter
from .errors import (
    CLOUD_MAX_SOLVE_TIME_SECONDS,
    DEFAULT_GOOGLE_OAUTH_CLIENT_ID,
    PublicDemoForbiddenError,
    _safe_urlsplit,
    _sanitize_error_path,
)
from .queues import FifoScanQueue, FifoSolveGate, QueueFullError, _env_float, _env_int, _ScanTicket
from .schemas import CalendarExportRequest, _sanitize_extra_course_codes

logger = logging.getLogger(__name__)

_CTDT_TKB_SESSION_CACHE_TTL_SECONDS = 1800.0
_MAX_RADAR_EXPLICIT_RULES = 12
_RADAR_PERSONAL_REFRESH_COOLDOWN_SECONDS = 30.0
_RADAR_WEBHOOK_TEST_COOLDOWN_SECONDS = 60.0
_RADAR_WATCH_MIN_MINUTES = 5
_RADAR_WATCH_MAX_MINUTES = 240
_RADAR_WATCH_DEFAULT_MINUTES = 30
_RADAR_WATCH_MIN_INTERVAL_SECONDS = 30
_RADAR_WATCH_MAX_INTERVAL_SECONDS = 180
_RADAR_WATCH_DEFAULT_INTERVAL_SECONDS = 35
_RADAR_CROWD_FRESH_SKIP_SECONDS = 20.0
_RADAR_GROUP_LOOKUP_COOLDOWN_SECONDS = 5.0
_RADAR_COURSE_CODE_RE = re.compile(r"^[A-Z0-9]{4,10}$")
_VN_TZ = timezone(timedelta(hours=7))


def _now_vn_iso() -> str:
    return datetime.now(_VN_TZ).isoformat(timespec="seconds")


def _format_live_slots_label(slots: Sequence[Any]) -> str:
    parts: list[str] = []
    for sl in slots[:2]:
        day = int(getattr(sl, "day", 0) or 0)
        st = int(getattr(sl, "start", 0) or 0)
        en = int(getattr(sl, "end", 0) or 0)
        if day <= 0 or st <= 0:
            continue
        d_lbl = "CN" if day == 8 else f"T{day}"
        p_lbl = f"P{st}" if en <= st else f"P{st}–{en}"
        parts.append(f"{d_lbl} {p_lbl}")
    return " · ".join(parts)


def _scan_fn_accepts_ctdt_cache(fn: Callable[..., Any]) -> bool:
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False
    if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
        return True
    return "cached_ctdt_tkb" in params and "ctdt_tkb_out" in params


def _scan_fn_accepts_extra_codes(fn: Callable[..., Any]) -> bool:
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False
    if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
        return True
    return "extra_codes" in params


def _fn_accepts_kwarg(fn: Callable[..., Any], kwarg_name: str) -> bool:
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False
    if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
        return True
    return kwarg_name in params


def _format_scan_worker_error(exc: Exception) -> str:
    """Format scan worker exceptions into clear, sanitized Vietnamese diagnostics."""
    if isinstance(exc, HTTPError):
        code = int(getattr(exc, "code", 0) or 0)
        raw_url = str(getattr(exc, "url", "") or getattr(exc, "filename", "") or "")
        parsed_url = _safe_urlsplit(raw_url) if raw_url else None
        path_only = parsed_url.path.split(";", 1)[0] if parsed_url is not None else ""
        safe_path = _sanitize_error_path(path_only)
        path_suffix = f" tại {safe_path}" if safe_path else ""
        if code >= 500:
            return (
                f"Cổng MyBK đang gặp lỗi máy chủ tạm thời (HTTP {code}){path_suffix}. "
                "Hãy bấm Thử quét lại sau vài giây."
            )
        if code == 429:
            return (
                f"Cổng MyBK đang giới hạn tần suất truy cập (HTTP 429){path_suffix}. "
                "Vui lòng chờ vài giây rồi thử quét lại."
            )
        if code in {401, 403}:
            return (
                f"Phiên truy cập MyBK bị từ chối (HTTP {code}){path_suffix}. "
                "Vui lòng thử quét lại hoặc đăng nhập lại."
            )
        return f"Cổng MyBK trả về lỗi HTTP {code}{path_suffix}. Vui lòng thử quét lại sau vài giây."
    return str(exc)


def _update_filter_after_extra_courses(
    cur_flt: InteractiveFilter,
    target_codes: list[str],
    *,
    force_include: bool = False,
) -> tuple[InteractiveFilter, list[str]]:
    """Unhide added/restored codes from excluded_codes and optionally force-include them."""
    target_set = {c.strip().upper() for c in target_codes if c and c.strip()}
    if not target_set:
        return cur_flt, []

    unhidden_codes: list[str] = []
    next_excluded_list: list[str] = []
    for raw_ex in cur_flt.excluded_codes:
        norm_ex = raw_ex.strip().upper()
        if norm_ex in target_set:
            if norm_ex not in unhidden_codes:
                unhidden_codes.append(norm_ex)
        else:
            next_excluded_list.append(raw_ex)

    updates: dict[str, Any] = {}
    next_excluded = tuple(next_excluded_list)
    if next_excluded != cur_flt.excluded_codes:
        updates["excluded_codes"] = next_excluded

    if force_include:
        merged_force = tuple(dict.fromkeys([*cur_flt.force_include_codes, *target_codes]))
        if merged_force != cur_flt.force_include_codes:
            updates["force_include_codes"] = merged_force

    if not updates:
        return cur_flt, unhidden_codes
    return cur_flt.model_copy(update=updates), unhidden_codes


def _workspace_d1_credits(ws: WorkspaceData) -> int:
    """Return total credits across already-registered D1/Đ2 courses present in ``ws``."""
    courses_by_code = {c.code.strip().upper(): c for c in ws.courses if c.code.strip()}
    return sum(
        courses_by_code[code.strip().upper()].credits
        for code in ws.registered_d1
        if code.strip().upper() in courses_by_code
    )


@dataclass
class AppState:
    root_dir: Path
    public_demo: bool = False
    cloud_mode: bool = False
    scan_semaphore: threading.Semaphore | None = None
    scan_queue: FifoScanQueue | None = None
    solve_gate: FifoSolveGate | None = None
    health_monitor: MybkHealthMonitor | None = field(default=None, repr=False)
    seat_feed_hub: SeatFeedHub | None = field(default=None, repr=False)
    seat_observer: EphemeralObserverPoller | None = field(default=None, repr=False)
    radar_session_id: str = field(default_factory=lambda: f"rad_{secrets.token_hex(8)}", repr=False)
    csrf_token: str = field(default_factory=lambda: secrets.token_urlsafe(24))
    lock: threading.Lock = field(default_factory=threading.Lock)
    last_seen: float = field(default_factory=monotonic)
    last_seen_seq: int = field(default=0, repr=False)
    workspace: WorkspaceData | None = None
    workspace_version: int = field(default=0, repr=False)
    default_prefixes: tuple[str, ...] = ()
    last_filter: InteractiveFilter = field(default_factory=InteractiveFilter)
    last_result: dict[str, Any] | None = None
    scan_status: Literal["idle", "running", "done", "error"] = "idle"
    scan_progress: ScanProgress = field(default_factory=ScanProgress)
    scan_error: str = ""
    scan_event_seq: int = field(default=0, repr=False)
    scan_event_cond: threading.Condition = field(init=False, repr=False)
    mybk_storage_state: dict[str, Any] | None = field(default=None, repr=False)
    mybk_session_updated_at: float | None = field(default=None, repr=False)
    student_name: str = field(default="", repr=False)
    last_ping_at: float = field(default=0.0, repr=False)
    cookie_issued_at: float = field(default_factory=monotonic, repr=False)
    catalog_overlay: dict[str, Any] = field(default_factory=empty_overlay, repr=False)
    last_catalog_check_at: float = field(default=0.0, repr=False)
    _solve_memo: OrderedDict[tuple[int, str], dict[str, Any]] = field(
        default_factory=OrderedDict, repr=False
    )
    _variants_memo: OrderedDict[tuple[int, str, int, int], list[dict[str, Any]]] = field(
        default_factory=OrderedDict, repr=False
    )
    # Strictly private per-session RAM cache: (username_norm, fetched_at, ctdt_data, tkb_data, diag_note)
    _ctdt_tkb_cache: tuple[str, float, dict[str, Any], dict[str, Any], str] | None = field(
        default=None, repr=False
    )
    _last_username_norm: str = field(default="", repr=False)
    # Original auto-detected/MyBK program metadata before manual CTĐT override:
    # (program_name, program_code, faculty_name, cohort_year, total_credits_required)
    _orig_program_meta: tuple[str, str, str, int | None, int] | None = field(
        default=None, repr=False
    )
    _orig_courses: tuple[WorkspaceCourse, ...] | None = field(default=None, repr=False)
    _auth_generation: int = field(default=0, repr=False)
    _extra_fetch_in_flight: bool = field(default=False, repr=False)
    # Per-session RAM-only Seat Radar state (auto-cleared with workspace/session eviction)
    radar_explicit_rules: list[SeatWatchRule] = field(default_factory=list, repr=False)
    radar_smart_config: SmartRubricWatchConfig = field(
        default_factory=SmartRubricWatchConfig, repr=False
    )
    radar_opportunities: list[RubricUpgradeOpportunity] = field(default_factory=list, repr=False)
    radar_alerts: deque[SeatAlertEvent] = field(
        default_factory=lambda: deque(maxlen=50), repr=False
    )
    radar_alert_seq: int = field(default=0, repr=False)
    radar_alert_cond: threading.Condition = field(init=False, repr=False)
    radar_discord_webhook: str = field(default="", repr=False)
    radar_last_personal_refresh_at: float = field(default=0.0, repr=False)
    radar_last_webhook_test_at: float = field(default=0.0, repr=False)
    radar_watch_active: bool = field(default=False, repr=False)
    radar_watch_max_minutes: int = field(default=_RADAR_WATCH_DEFAULT_MINUTES, repr=False)
    radar_watch_interval_s: int = field(default=_RADAR_WATCH_DEFAULT_INTERVAL_SECONDS, repr=False)
    radar_watch_started_at: str = field(default="", repr=False)
    radar_watch_expires_at: str = field(default="", repr=False)
    radar_watch_expires_mono: float = field(default=0.0, repr=False)
    radar_watch_polls: int = field(default=0, repr=False)
    radar_watch_last_poll_at: str = field(default="", repr=False)
    radar_watch_paused_reason: str = field(default="", repr=False)
    radar_refresh_cursor: int = field(default=0, repr=False)
    radar_unavailable_courses: set[str] = field(default_factory=set, repr=False)
    radar_last_group_lookup_at: float = field(default=0.0, repr=False)
    _radar_closed: bool = field(default=False, repr=False)

    def __post_init__(self) -> None:
        self.scan_event_cond = threading.Condition(self.lock)
        self.radar_alert_cond = threading.Condition(self.lock)

    def _clear_memos_locked(self) -> None:
        self._solve_memo.clear()
        self._variants_memo.clear()

    def _notify_scan_event_locked(self) -> None:
        self.scan_event_seq += 1
        self.scan_event_cond.notify_all()

    def _current_mybk_health_status(self) -> str:
        mon = self.health_monitor
        if mon is None:
            return ""
        try:
            snap = mon.get_snapshot()
        except (AttributeError, TypeError, ValueError, RuntimeError):
            return ""
        return str(snap.get("status") or "").strip().upper()

    def scan_status_payload_locked(self) -> dict[str, Any]:
        return {
            "status": self.scan_status,
            "stage": self.scan_progress.stage,
            "percent": self.scan_progress.percent,
            "message": self.scan_progress.message,
            "allowed_requests": self.scan_progress.allowed_requests,
            "blocked_requests": self.scan_progress.blocked_requests,
            "blocked_urls": list(self.scan_progress.blocked_urls),
            "student_name": self.scan_progress.student_name or self.student_name,
            "queue_position": self.scan_progress.queue_position,
            "queue_total": self.scan_progress.queue_total,
            "queue_eta_seconds": self.scan_progress.queue_eta_seconds,
            "partial_failed_codes": list(self.scan_progress.partial_failed_codes),
            "has_mybk_session": self.has_mybk_session(),
            "mybk_session_age_seconds": self.mybk_session_age_seconds(),
            "error": self.scan_error,
        }

    @property
    def is_ephemeral(self) -> bool:
        return self.public_demo or self.cloud_mode

    @property
    def cache_path(self) -> Path:
        return self.root_dir / "data" / "cache" / "latest_workspace.json"

    def has_cache(self) -> bool:
        return (not self.is_ephemeral) and self.cache_path.exists()

    def has_mybk_session(self) -> bool:
        return has_valid_mybk_cookies(self.mybk_storage_state)

    def mybk_session_age_seconds(self) -> int | None:
        if not self.has_mybk_session() or self.mybk_session_updated_at is None:
            return None
        return max(
            0,
            int(
                facade_override("hcmut_planner.webapp", "monotonic", monotonic)()
                - self.mybk_session_updated_at
            ),
        )

    def is_demo_workspace(self) -> bool:
        ws = self.workspace
        if ws is None:
            return False
        mode = str(ws.scan_audit.source_mode or "").strip().lower()
        return mode == "demo" or mode.startswith("catalog_demo:")

    def get_state_payload_locked(self) -> dict[str, Any]:
        ws = self.workspace
        res_snap = self.last_result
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
            "is_demo": self.is_demo_workspace(),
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
            "result": self.last_result,
            "requirements_audit": (
                res_snap.get("requirements_audit") if isinstance(res_snap, dict) else None
            ),
            "scan": self.scan_status_payload_locked(),
        }

    def get_state_payload(self) -> dict[str, Any]:
        with self.lock:
            return self.get_state_payload_locked()

    def search_tctd_catalog(
        self,
        *,
        query: str = "",
        faculty: str = "",
        mode: str = "all",
        include_ineligible: bool = False,
        limit: int = 40,
    ) -> dict[str, Any]:
        eff_limit = max(1, min(100, int(limit)))
        raw_mode = (mode or "").strip().lower()
        eff_mode = raw_mode if raw_mode in {"recommended", "aux"} else "all"
        with self.lock:
            ws = self.workspace
            overlay_snap = self.catalog_overlay
            cur_flt = self.last_filter
            inferred_prog_id = ""
            fe_summary: dict[str, Any] | None = None
            projected_tctl: int | None = None
            if isinstance(self.last_result, dict):
                res_meta = self.last_result.get("summary") or self.last_result.get("workspace_meta")
                if isinstance(res_meta, dict):
                    inferred_prog_id = str(res_meta.get("program_id") or "").strip()
                raw_fe = self.last_result.get("free_elective_summary")
                if isinstance(raw_fe, dict):
                    fe_summary = copy.deepcopy(raw_fe)
                raw_st = self.last_result.get("standing")
                if isinstance(raw_st, dict) and raw_st.get("projected_tctl") is not None:
                    projected_tctl = int(raw_st["projected_tctl"])
            program_id = (
                (str(ws.program_id or "").strip() if ws is not None else "")
                or inferred_prog_id
                or (str(ws.faculty_name or "").strip() if ws is not None else "")
                or (str(ws.program_name or "").strip() if ws is not None else "")
            )
            faculty_name = str(ws.faculty_name or "").strip() if ws is not None else ""
            exclude_codes: set[str] = set()
            ctdt_codes: set[str] = set()
            taken_codes: set[str] = set()
            effective_passed_codes: set[str] = set()
            if ws is not None:
                for c in ws.courses:
                    if c.code:
                        cu = c.code.strip().upper()
                        exclude_codes.add(cu)
                        if not c.outside_ctdt and c.canonical_category != "free_elective":
                            ctdt_codes.add(cu)
                for code_act in ws.active:
                    if code_act:
                        cu = code_act.strip().upper()
                        exclude_codes.add(cu)
                        taken_codes.add(cu)
                        if cur_flt.assume_current_term_passed:
                            effective_passed_codes.add(cu)
                for g in ws.grades:
                    if g.code:
                        cu = g.code.strip().upper()
                        exclude_codes.add(cu)
                        if (g.letter or "").strip().upper() not in {
                            "F",
                            "RT",
                            "VT",
                            "CT",
                            "CH",
                            "I",
                            "W",
                        }:
                            taken_codes.add(cu)
                            effective_passed_codes.add(cu)
                for d1_code in ws.registered_d1:
                    if d1_code:
                        taken_codes.add(str(d1_code).strip().upper())
            is_demo = self.is_demo_workspace()
            has_live_session = (not is_demo) and (not self.public_demo) and self.has_mybk_session()

        if program_id and "__" in program_id:
            matched_prog = get_program_by_id(program_id, overlay=overlay_snap)
            if isinstance(matched_prog, dict):
                for p_code in matched_prog.get("courses") or ():
                    ctdt_codes.add(str(p_code).strip().upper())

        fe_quota = int((fe_summary or {}).get("quota") or 0)
        fe_rem = (
            int(fe_summary["remaining"])
            if isinstance(fe_summary, dict) and fe_summary.get("remaining") is not None
            else None
        )
        fe_sat = bool(fe_summary and fe_summary.get("status") == "satisfied")
        student_ctx = TctdStudentContext(
            program_id=program_id,
            faculty_name=faculty_name,
            ctdt_codes=frozenset(ctdt_codes),
            taken_codes=frozenset(taken_codes),
            effective_passed_codes=frozenset(effective_passed_codes),
            projected_tctl=projected_tctl,
            free_elective_quota=fe_quota,
            free_elective_remaining=fe_rem,
            free_elective_satisfied=fe_sat,
            rank_mode=cur_flt.rank_mode,
        )

        search_kwargs: dict[str, Any] = {
            "query": query,
            "faculty": faculty,
            "exclude_codes": frozenset(exclude_codes),
            "program_id": program_id,
            "include_ineligible": include_ineligible,
            "limit": eff_limit,
        }
        if _fn_accepts_kwarg(search_tctd_catalog_courses, "overlay"):
            search_kwargs["overlay"] = overlay_snap
        if _fn_accepts_kwarg(search_tctd_catalog_courses, "mode"):
            search_kwargs["mode"] = eff_mode
        if _fn_accepts_kwarg(search_tctd_catalog_courses, "student_context"):
            search_kwargs["student_context"] = student_ctx

        if eff_mode == "aux":
            aux_res = search_aux_catalog_courses(
                query=query,
                bucket=faculty,
                exclude_codes=frozenset(exclude_codes),
                limit=eff_limit,
                overlay=overlay_snap,
            )
            return {
                **aux_res,
                "audit": fe_summary,
                "is_demo": is_demo,
                "has_live_session": has_live_session,
                "public_demo": self.public_demo,
            }

        res = search_tctd_catalog_courses(**search_kwargs)
        return {
            **res,
            "audit": fe_summary,
            "is_demo": is_demo,
            "has_live_session": has_live_session,
            "public_demo": self.public_demo,
        }

    def fetch_extra_courses(
        self,
        codes: list[str],
        *,
        force_include: bool = False,
    ) -> dict[str, Any]:
        clean_codes = _sanitize_extra_course_codes(codes, max_items=10)
        if not clean_codes:
            raise ValueError("Vui lòng chọn ít nhất 1 mã môn hợp lệ (VD: IM1003).")

        with self.lock:
            ws = self.workspace
            if ws is None:
                raise ValueError("Chưa nạp dữ liệu lịch học.")
            if self._extra_fetch_in_flight:
                raise ValueError("Đang có lượt tải thêm môn chạy nền; vui lòng chờ hoàn tất.")
            is_demo = self.is_demo_workspace()
            has_live = (not is_demo) and (not self.public_demo) and self.has_mybk_session()
            storage_snap = (
                copy.deepcopy(self.mybk_storage_state)
                if has_live and self.mybk_storage_state
                else None
            )
            cur_flt = self.last_filter
            overlay_snap = self.catalog_overlay
            queue = self.scan_queue
            scan_running = self.scan_status == "running"
            auth_gen = self._auth_generation
            if not is_demo and self.public_demo:
                raise PublicDemoForbiddenError(
                    "Chế độ Demo công khai chỉ đọc không hỗ trợ quét lớp mở MyBK cho file JSON tải lên. "
                    "Hãy chuyển sang dữ liệu mẫu (Demo) hoặc chạy ứng dụng cục bộ để quét MyBK."
                )
            if not is_demo and storage_snap is None:
                return {
                    "ok": False,
                    "needs_login": True,
                    "codes": clean_codes,
                    "message": "Cần đăng nhập MyBK để quét lớp mở cho các mã môn vừa chọn.",
                }
            if not is_demo and scan_running:
                raise ValueError("Đang có phiên quét MyBK chạy nền; vui lòng chờ hoàn tất.")
            self._extra_fetch_in_flight = True

        try:
            if is_demo:
                new_courses = list(ws.courses)
                new_sections = list(ws.sections)
                existing_course_codes = {c.code.strip().upper() for c in new_courses}
                existing_sec_codes = {s.code.strip().upper() for s in new_sections}
                existing_sec_keys = {
                    (s.code.strip().upper(), s.group.strip().upper(), s.subgroup.strip().upper())
                    for s in new_sections
                }
                added_codes: list[str] = []
                not_found_codes: list[str] = []
                build_accepts_overlay = _fn_accepts_kwarg(
                    build_demo_extra_course_and_sections, "overlay"
                )
                build_accepts_prefix = _fn_accepts_kwarg(
                    build_demo_extra_course_and_sections, "class_prefix"
                )
                demo_pref = (
                    cur_flt.allowed_prefixes[0] if cur_flt.allowed_prefixes else ws.detected_prefix
                ) or "L"

                for code in clean_codes:
                    if code in existing_course_codes and code in existing_sec_codes:
                        continue
                    build_kwargs: dict[str, Any] = {
                        "existing_sections": tuple(new_sections),
                        "outside_ctdt": True,
                    }
                    if build_accepts_overlay:
                        build_kwargs["overlay"] = overlay_snap
                    if build_accepts_prefix:
                        build_kwargs["class_prefix"] = demo_pref
                    built = build_demo_extra_course_and_sections(code, **build_kwargs)
                    if built is None:
                        not_found_codes.append(code)
                        continue
                    course_dict, sec_dicts = built
                    if code not in existing_course_codes:
                        new_courses.append(WorkspaceCourse.model_validate(course_dict))
                        existing_course_codes.add(code)
                    added_sec = False
                    for sd in sec_dicts:
                        sec_obj = WorkspaceSection.model_validate(sd)
                        sec_key = (
                            sec_obj.code.strip().upper(),
                            sec_obj.group.strip().upper(),
                            sec_obj.subgroup.strip().upper(),
                        )
                        if sec_key not in existing_sec_keys:
                            new_sections.append(sec_obj)
                            existing_sec_keys.add(sec_key)
                            existing_sec_codes.add(sec_obj.code.strip().upper())
                            added_sec = True
                    if added_sec or code in existing_sec_codes:
                        added_codes.append(code)

                updated_ws = ws.model_copy(
                    update={
                        "courses": tuple(new_courses),
                        "sections": tuple(new_sections),
                    }
                )
                target_codes = [c for c in clean_codes if c not in not_found_codes]
                updated_flt, unhidden_codes = _update_filter_after_extra_courses(
                    cur_flt, target_codes, force_include=force_include
                )

                with self.lock:
                    if self._auth_generation != auth_gen:
                        return {
                            "ok": False,
                            "needs_login": False,
                            "codes": clean_codes,
                            "message": "Phiên làm việc đã được đặt lại trong lúc tải môn.",
                        }
                    self.workspace = updated_ws
                    self.workspace_version += 1
                    ws_ver = self.workspace_version
                    self._clear_memos_locked()
                    self.last_filter = updated_flt

                res = self._solve_with_gate_and_memo(updated_ws, updated_flt, overlay_snap, ws_ver)
                with self.lock:
                    if self.workspace_version == ws_ver and self._auth_generation == auth_gen:
                        self.last_result = res
                    state_payload = self.get_state_payload_locked()

                return {
                    "ok": True,
                    "mode": "demo",
                    "added_codes": added_codes,
                    "unhidden_codes": unhidden_codes,
                    "not_found_codes": not_found_codes,
                    "state": state_payload,
                }

            ticket: _ScanTicket | None = None
            fresh_session_box: dict[str, Any] = {}
            if queue is not None:
                ticket = queue.acquire()
            try:
                extra_kwargs: dict[str, Any] = {
                    "storage_state": storage_snap,
                    "target_dot_hint": ws.dot_dk_name or "",
                    "session_out": fresh_session_box,
                }
                if _fn_accepts_kwarg(
                    facade_override(
                        "hcmut_planner.webapp",
                        "quick_fetch_extra_courses_via_http",
                        quick_fetch_extra_courses_via_http,
                    ),
                    "mybk_health",
                ):
                    extra_kwargs["mybk_health"] = self._current_mybk_health_status()
                if self.seat_feed_hub is not None and _fn_accepts_kwarg(
                    facade_override(
                        "hcmut_planner.webapp",
                        "quick_fetch_extra_courses_via_http",
                        quick_fetch_extra_courses_via_http,
                    ),
                    "on_public_seats",
                ):
                    hub_ref = self.seat_feed_hub
                    extra_kwargs["on_public_seats"] = lambda dot_id, term_s, code_s, secs_t: (
                        hub_ref.publish_public_sections(
                            dot_id, term_s, code_s, secs_t, source="crowd"
                        )
                    )
                updated_ws = facade_override(
                    "hcmut_planner.webapp",
                    "quick_fetch_extra_courses_via_http",
                    quick_fetch_extra_courses_via_http,
                )(
                    ws,
                    clean_codes,
                    **extra_kwargs,
                )
            except (ValueError, RuntimeError, HTTPError, URLError, TimeoutError, OSError) as exc:
                if "SESSION_EXPIRED" in str(exc):
                    with self.lock:
                        if self._auth_generation == auth_gen:
                            self.mybk_storage_state = None
                            self.mybk_session_updated_at = None
                            self.student_name = ""
                            self.scan_progress.student_name = ""
                            self._ctdt_tkb_cache = None
                            self._last_username_norm = ""
                            self._auth_generation += 1
                    return {
                        "ok": False,
                        "needs_login": True,
                        "codes": clean_codes,
                        "message": "Cần đăng nhập MyBK để quét lớp mở cho các mã môn vừa chọn.",
                    }
                raise ValueError(_format_scan_worker_error(exc)) from exc
            finally:
                if queue is not None and ticket is not None:
                    queue.release(ticket)

            sec_codes_after = {s.code.strip().upper() for s in updated_ws.sections}
            added_codes = [c for c in clean_codes if c in sec_codes_after]
            not_found_codes = [c for c in clean_codes if c not in sec_codes_after]

            updated_flt, unhidden_codes = _update_filter_after_extra_courses(
                cur_flt, added_codes, force_include=force_include
            )

            with self.lock:
                if self._auth_generation != auth_gen:
                    return {
                        "ok": False,
                        "needs_login": True,
                        "codes": clean_codes,
                        "message": "Phiên MyBK đã bị đăng xuất trong lúc tải thêm môn.",
                    }
                self.workspace = updated_ws
                self.workspace_version += 1
                ws_ver = self.workspace_version
                self._clear_memos_locked()
                self.last_filter = updated_flt
                if fresh_session_box and has_valid_mybk_cookies(fresh_session_box):
                    self.mybk_storage_state = fresh_session_box
                    self.mybk_session_updated_at = facade_override(
                        "hcmut_planner.webapp", "monotonic", monotonic
                    )()
                if not self.is_ephemeral:
                    self.cache_path.parent.mkdir(parents=True, exist_ok=True)
                    self.cache_path.write_text(
                        updated_ws.model_dump_json(indent=2), encoding="utf-8"
                    )

            res = self._solve_with_gate_and_memo(updated_ws, updated_flt, overlay_snap, ws_ver)
            with self.lock:
                if self.workspace_version == ws_ver and self._auth_generation == auth_gen:
                    self.last_result = res
                state_payload = self.get_state_payload_locked()

            return {
                "ok": True,
                "mode": "live",
                "added_codes": added_codes,
                "unhidden_codes": unhidden_codes,
                "not_found_codes": not_found_codes,
                "state": state_payload,
            }
        finally:
            with self.lock:
                self._extra_fetch_in_flight = False

    def get_cluster_variants(
        self,
        rank: int,
        *,
        flt: InteractiveFilter | None = None,
        max_variants: int = 24,
    ) -> list[dict[str, Any]]:
        """Enumerate (and LRU-cache) conflict-free variants for one solved cluster rank.

        MUST be called WITHOUT holding ``self.lock``.
        """
        eff_max = max(1, min(30, int(max_variants)))
        with self.lock:
            ws = self.workspace
            res_snap = self.last_result
            last_flt = self.last_filter
            overlay_snap = self.catalog_overlay
            ws_ver = self.workspace_version
            if ws is None or not isinstance(res_snap, dict):
                return []
            target_cluster = next(
                (
                    cl
                    for cl in res_snap.get("clusters", ())
                    if isinstance(cl, dict) and int(cl.get("rank", 0)) == rank
                ),
                None,
            )
            if target_cluster is None:
                return []
            eff_flt = flt if flt is not None else (last_flt or InteractiveFilter())
            memo_key = (ws_ver, eff_flt.model_dump_json(), int(rank), eff_max)
            cached = self._variants_memo.get(memo_key)
            if cached is not None:
                self._variants_memo.move_to_end(memo_key)
                return copy.deepcopy(cached)
            cluster_snap = copy.deepcopy(target_cluster)

        variants = facade_override(
            "hcmut_planner.webapp", "enumerate_cluster_variants", enumerate_cluster_variants
        )(
            ws,
            eff_flt,
            cluster_snap,
            max_variants=eff_max,
            catalog_overlay=overlay_snap,
        )
        with self.lock:
            if self.workspace_version == ws_ver:
                self._variants_memo[memo_key] = copy.deepcopy(variants)
                self._variants_memo.move_to_end(memo_key)
                while len(self._variants_memo) > 8:
                    self._variants_memo.popitem(last=False)
        return variants

    def resolve_plan_variant(
        self,
        rank: int,
        variant_index: int = 1,
    ) -> tuple[dict[str, Any] | None, int]:
        """Resolve a cluster plan + concrete variant_index for CSV / BKalendar export.

        Fast-paths ``variant_index <= 1`` directly to Variant #1 (base cluster) without
        re-enumeration, and safely falls back to Variant #1 if out of bounds or empty.
        MUST be called WITHOUT holding ``self.lock``.
        """
        with self.lock:
            ws = self.workspace
            res_snap = self.last_result
            if not isinstance(res_snap, dict):
                return None, 1
            clusters = res_snap.get("clusters")
            if not isinstance(clusters, list) or not clusters:
                return None, 1
            base_cluster = next(
                (c for c in clusters if isinstance(c, dict) and int(c.get("rank", 0)) == rank),
                clusters[0] if isinstance(clusters[0], dict) else None,
            )
            if base_cluster is None:
                return None, 1
            base_snap = copy.deepcopy(base_cluster)
            base_rank = int(base_snap.get("rank", rank))

        req_var_idx = int(variant_index)
        if req_var_idx <= 1 or ws is None:
            return base_snap, 1

        eff_max = max(24, min(30, req_var_idx))
        variants = self.get_cluster_variants(base_rank, max_variants=eff_max)
        if not variants:
            return base_snap, 1

        chosen = next(
            (
                v
                for idx, v in enumerate(variants, start=1)
                if isinstance(v, dict) and int(v.get("variant_index") or idx) == req_var_idx
            ),
            None,
        )
        if chosen is None:
            return base_snap, 1
        resolved_idx = int(chosen.get("variant_index") or req_var_idx)
        return chosen, resolved_idx

    def _clamp_filter_for_mode(self, flt: InteractiveFilter) -> InteractiveFilter:
        if (
            self.cloud_mode or self.public_demo
        ) and flt.time_limit_seconds > CLOUD_MAX_SOLVE_TIME_SECONDS:
            return flt.model_copy(update={"time_limit_seconds": CLOUD_MAX_SOLVE_TIME_SECONDS})
        return flt

    def _solve_with_gate_and_memo(
        self,
        ws: WorkspaceData,
        flt: InteractiveFilter,
        overlay: dict[str, Any],
        ws_ver: int,
    ) -> dict[str, Any]:
        """Run CP-SAT solve through FifoSolveGate with 4-entry per-session LRU memoization.

        MUST be called WITHOUT holding ``self.lock``.
        """
        eff_flt = self._clamp_filter_for_mode(flt)
        memo_key = (ws_ver, eff_flt.model_dump_json())
        with self.lock:
            cached = self._solve_memo.get(memo_key)
            if cached is not None:
                self._solve_memo.move_to_end(memo_key)
                return copy.deepcopy(cached)
            gate = self.solve_gate

        if gate is not None:
            with gate.slot():
                res = facade_override(
                    "hcmut_planner.webapp", "solve_interactive", solve_interactive
                )(ws, eff_flt, catalog_overlay=overlay)
        else:
            res = facade_override("hcmut_planner.webapp", "solve_interactive", solve_interactive)(
                ws, eff_flt, catalog_overlay=overlay
            )

        with self.lock:
            if self.workspace_version == ws_ver:
                self._solve_memo[memo_key] = copy.deepcopy(res)
                self._solve_memo.move_to_end(memo_key)
                while len(self._solve_memo) > 4:
                    self._solve_memo.popitem(last=False)
        return res

    def load_workspace(
        self,
        ws: WorkspaceData,
        *,
        save_cache: bool = False,
        custom_busy_slots: tuple[CustomBusySlot, ...] = (),
        expected_auth_gen: int | None = None,
    ) -> dict[str, Any]:
        with self.lock:
            if expected_auth_gen is not None and self._auth_generation != expected_auth_gen:
                return {}
            overlay = self.catalog_overlay
            # Attach matched program_id / faculty_name / cohort_year lazily via Tier 0/1/2/3
            matched_fac_id = ""
            if not ws.program_id or not ws.faculty_name:
                match_name_query = ws.program_name
                if ws.program_code and ws.program_code.upper() not in match_name_query.upper():
                    match_name_query = f"{match_name_query} {ws.program_code}".strip()
                prog = (
                    get_program_by_id(ws.program_id, overlay=overlay)
                    if ws.program_id
                    else facade_override(
                        "hcmut_planner.webapp",
                        "match_program_for_workspace",
                        match_program_for_workspace,
                    )(
                        match_name_query,
                        [c.code for c in ws.courses] + list(ws.registered_d1),
                        preferred_cohort=ws.cohort_year,
                        student_class=ws.student_class,
                        overlay=overlay,
                    )
                )
                if prog is not None:
                    matched_fac_id = str(prog.get("faculty_id") or "")
                    ws = ws.model_copy(
                        update={
                            "program_id": ws.program_id or str(prog.get("id") or ""),
                            "program_code": ws.program_code or str(prog.get("program_code") or ""),
                            "faculty_name": ws.faculty_name or str(prog.get("faculty") or ""),
                            "cohort_year": (
                                ws.cohort_year
                                if ws.cohort_year is not None
                                else (int(prog["cohort_year"]) if prog.get("cohort_year") else None)
                            ),
                        }
                    )
            self.workspace = ws
            self._orig_program_meta = None
            self._orig_courses = None
            self.workspace_version += 1
            ws_ver = self.workspace_version
            self._clear_memos_locked()
            # Align default filter prefix with workspace's detected prefix, falling back smartly
            # via multi-signal detection if detected_prefix is missing or absent from open sections.
            det_pref = ws.detected_prefix.strip().upper() if ws.detected_prefix else ""
            avail_prefixes = {
                p["code"] for p in summarize_workspace_prefixes(s.group for s in ws.sections)
            }
            inferred_cls = detect_class_prefix_from_progress(
                registered_d1=ws.registered_d1,
                course_codes=[c.code for c in ws.courses] + list(ws.registered_d1),
                course_names=[c.name for c in ws.courses],
                program_name=ws.program_name,
                student_class=ws.student_class,
                faculty_id=matched_fac_id,
                section_groups=[s.group for s in ws.sections],
                fallback_prefix=det_pref,
            )
            if (
                det_pref
                and (det_pref in _VALID_CLASS_PREFIXES or det_pref in avail_prefixes)
                and (not avail_prefixes or det_pref in avail_prefixes)
            ):
                # Honor multi-prefix presets for CNTN (TN+L), CTTT (TT+CC), CTQT (CN+DT+CC), SN (L+K)
                # when those companion prefixes are actually open in the workspace.
                rec_prefs = list(inferred_cls.get("recommended_prefixes") or ())
                if len(rec_prefs) > 1 and det_pref in rec_prefs:
                    default_pref: tuple[str, ...] = tuple(rec_prefs)
                else:
                    default_pref = (det_pref,)
            else:
                default_pref = tuple(inferred_cls["recommended_prefixes"])
            default_max_credits = min(30, max(18, _workspace_d1_credits(ws)))
            flt_snap = InteractiveFilter.model_validate(
                {
                    "max_credits": default_max_credits,
                    "allowed_prefixes": default_pref,
                    "focus_track": "all",
                    "max_workload": 5,
                    "tier2_mode": "prefer_new",
                    "retake_min_grade": "C+",
                    "max_retakes": None,
                    "exclude_projects": True,
                    "custom_busy_slots": tuple(custom_busy_slots[:60]),
                },
                context={"workspace_prefixes": avail_prefixes},
            )
            self.default_prefixes = tuple(flt_snap.allowed_prefixes)
            self.last_filter = flt_snap
            self.radar_opportunities.clear()
            if save_cache and not self.is_ephemeral:
                self.cache_path.parent.mkdir(parents=True, exist_ok=True)
                self.cache_path.write_text(ws.model_dump_json(indent=2), encoding="utf-8")

        res = self._solve_with_gate_and_memo(ws, flt_snap, overlay, ws_ver)
        with self.lock:
            if self.workspace_version == ws_ver and (
                expected_auth_gen is None or self._auth_generation == expected_auth_gen
            ):
                self.last_result = res
        self._sync_radar_subscription()
        return res

    def set_workspace_program(self, program_id: str) -> dict[str, Any]:
        """Re-bind the live workspace to a selected catalog CTĐT (or reset to auto-detect) without losing grades."""
        clean_pid = str(program_id or "").strip()
        with self.lock:
            ws = self.workspace
            if ws is None:
                raise ValueError("Chưa nạp dữ liệu MyBK hoặc workspace.")
            overlay_snap = self.catalog_overlay
            cur_flt = self.last_filter
            orig_meta = self._orig_program_meta
            orig_courses = self._orig_courses
            if orig_meta is None:
                orig_meta = (
                    ws.program_name,
                    ws.program_code,
                    ws.faculty_name,
                    ws.cohort_year,
                    ws.total_credits_required,
                )
            if orig_courses is None:
                orig_courses = ws.courses
            is_demo = self.is_demo_workspace()

        def _rebind_courses(
            base_ws: WorkspaceData,
            prog_enr: dict[str, Any] | None,
        ) -> tuple[WorkspaceCourse, ...]:
            existing_map = {c.code.strip().upper(): c for c in base_ws.courses if c.code.strip()}
            student_codes = (
                {g.code.strip().upper() for g in base_ws.grades if g.code.strip()}
                | {c.strip().upper() for c in base_ws.active if c.strip()}
                | {k.strip().upper() for k in base_ws.registered_d1 if k.strip()}
                | {s.code.strip().upper() for s in base_ws.sections if s.code.strip()}
            )
            if prog_enr is None:
                return tuple(existing_map.values())

            rebound: dict[str, WorkspaceCourse] = {}
            enr_courses: dict[str, dict[str, Any]] = prog_enr.get("courses") or {}
            enr_codes_upper = {k.strip().upper() for k in enr_courses}
            english_codes = {"LA1003", "LA1005", "LA1007", "LA1009"}

            for raw_code, meta in enr_courses.items():
                code_u = raw_code.strip().upper()
                valid_rules = tuple(
                    Rule.model_validate(r)
                    for r in meta.get("rules", ())
                    if re.fullmatch(r"^[A-Z][A-Z0-9_]{1,19}$", str(r.get("code", "")))
                )
                eff_cat = (
                    "foreign_lang" if code_u.startswith("LA") else str(meta.get("category") or "")
                )
                meta_mand = bool(meta.get("mandatory", False))
                meta_credits = int(meta.get("credits", 0))
                meta_groups = tuple(meta.get("groups", ()))
                force_zero_non_gpa = meta_credits == 0 and is_non_gpa_category_or_code(
                    code_u, str(meta.get("name") or code_u), meta_groups, canonical_category=eff_cat
                )
                old = existing_map.get(code_u)
                if old is not None:
                    eff_mand = (
                        (bool(old.is_mandatory) or meta_mand)
                        if code_u in english_codes
                        else meta_mand
                    )
                    eff_credits = (
                        0
                        if force_zero_non_gpa
                        else (
                            old.credits if (old.credits > 0 or meta_credits == 0) else meta_credits
                        )
                    )
                    rebound[code_u] = WorkspaceCourse(
                        code=code_u,
                        name=(
                            old.name
                            if len(old.name) > len(str(meta.get("name") or ""))
                            else str(meta.get("name") or code_u)
                        ),
                        credits=eff_credits,
                        mandatory_term=meta.get("mandatory_term"),
                        groups=meta_groups,
                        rules=valid_rules,
                        catalog=old.catalog,
                        canonical_category=eff_cat,
                        is_mandatory=eff_mand,
                        outside_ctdt=False,
                    )
                else:
                    rebound[code_u] = WorkspaceCourse(
                        code=code_u,
                        name=str(meta.get("name") or code_u),
                        credits=meta_credits,
                        mandatory_term=meta.get("mandatory_term"),
                        groups=meta_groups,
                        rules=valid_rules,
                        canonical_category=eff_cat,
                        is_mandatory=meta_mand,
                        outside_ctdt=False,
                    )

            for code_u in sorted(student_codes - enr_codes_upper):
                old = existing_map.get(code_u)
                if old is None:
                    continue
                if old.canonical_category in {
                    "pe",
                    "defense",
                    "grad_condition",
                    "soft_skills_env",
                    "political_law",
                }:
                    eff_out_cat = old.canonical_category
                elif code_u.startswith("SK"):
                    eff_out_cat = "soft_skills_env"
                elif code_u.startswith("SP"):
                    eff_out_cat = (
                        "soft_skills_env"
                        if classify_zero_credit_course(
                            code_u, old.name, credits=old.credits
                        ).is_zero_credit
                        else "political_law"
                    )
                elif code_u.startswith("LA"):
                    eff_out_cat = "foreign_lang"
                else:
                    eff_out_cat = "free_elective"
                rebound[code_u] = old.model_copy(
                    update={
                        "mandatory_term": None,
                        "is_mandatory": False,
                        "canonical_category": eff_out_cat,
                        "outside_ctdt": True,
                    }
                )
            return tuple(rebound.values())

        if clean_pid:
            prog = get_program_by_id(clean_pid, overlay=overlay_snap)
            if prog is None:
                raise LookupError(f"Không tìm thấy chương trình đào tạo '{clean_pid}'.")
            prog_enr = build_program_enrichment(prog, overlay=overlay_snap)
            major_label = str(prog_enr.get("major") or "").strip()
            cohort_label = str(prog_enr.get("cohort") or "").strip()
            new_prog_name = (
                f"{major_label} ({cohort_label})"
                if (major_label and cohort_label)
                else (major_label or ws.program_name)
            )
            raw_cy = prog_enr.get("cohort_year")
            updated_ws = ws.model_copy(
                update={
                    "program_id": str(prog_enr.get("program_id") or clean_pid),
                    "program_name": new_prog_name,
                    "program_code": str(prog_enr.get("program_code") or ""),
                    "faculty_name": str(prog_enr.get("faculty") or ""),
                    "cohort_year": int(raw_cy) if raw_cy else None,
                    "total_credits_required": int(prog_enr.get("total_credits") or 0),
                    "manual_program_override": True,
                    "courses": _rebind_courses(ws, prog_enr),
                }
            )
        else:
            orig_pname, orig_pcode, orig_fac, orig_cy, orig_total_req = orig_meta
            student_codes_for_match = (
                [g.code for g in ws.grades]
                + list(ws.active)
                + list(ws.registered_d1)
                + [s.code for s in ws.sections]
            )
            if not student_codes_for_match:
                student_codes_for_match = [c.code for c in orig_courses]
            match_query = (
                f"{orig_pname} {orig_pcode}".strip()
                if orig_pcode and orig_pcode.upper() not in orig_pname.upper()
                else orig_pname
            )
            auto_prog = facade_override(
                "hcmut_planner.webapp", "match_program_for_workspace", match_program_for_workspace
            )(
                match_query,
                student_codes_for_match,
                preferred_cohort=orig_cy,
                student_class=ws.student_class,
                overlay=overlay_snap,
            )
            orig_codes_upper = {c.code.strip().upper() for c in orig_courses if c.code.strip()}
            open_sec_codes = {s.code.strip().upper() for s in ws.sections if s.code.strip()}
            extra_fetched = tuple(
                c
                for c in ws.courses
                if c.code.strip().upper() in open_sec_codes
                and c.code.strip().upper() not in orig_codes_upper
            )
            restored_courses = orig_courses + extra_fetched
            if auto_prog is not None:
                prog_enr = build_program_enrichment(auto_prog, overlay=overlay_snap)
                raw_cy = prog_enr.get("cohort_year")
                base_ws_for_rebind = ws.model_copy(update={"courses": restored_courses})
                updated_ws = ws.model_copy(
                    update={
                        "program_id": str(prog_enr.get("program_id") or ""),
                        "program_name": orig_pname or str(prog_enr.get("major") or ""),
                        "program_code": orig_pcode or str(prog_enr.get("program_code") or ""),
                        "faculty_name": str(prog_enr.get("faculty") or "") or orig_fac,
                        "cohort_year": int(raw_cy) if raw_cy else orig_cy,
                        "total_credits_required": orig_total_req,
                        "manual_program_override": False,
                        "courses": _rebind_courses(base_ws_for_rebind, prog_enr),
                    }
                )
            else:
                updated_ws = ws.model_copy(
                    update={
                        "program_id": "",
                        "program_name": orig_pname,
                        "program_code": orig_pcode,
                        "faculty_name": orig_fac,
                        "cohort_year": orig_cy,
                        "total_credits_required": orig_total_req,
                        "manual_program_override": False,
                        "courses": restored_courses,
                    }
                )

        with self.lock:
            self._orig_program_meta = orig_meta
            self._orig_courses = orig_courses
            self.workspace = updated_ws
            self.workspace_version += 1
            ws_ver = self.workspace_version
            self._clear_memos_locked()
            self.radar_opportunities.clear()
            if not self.is_ephemeral and not is_demo:
                self.cache_path.parent.mkdir(parents=True, exist_ok=True)
                self.cache_path.write_text(updated_ws.model_dump_json(indent=2), encoding="utf-8")

        res = self._solve_with_gate_and_memo(updated_ws, cur_flt, overlay_snap, ws_ver)
        with self.lock:
            if self.workspace_version == ws_ver:
                self.last_result = res
            state_payload = self.get_state_payload_locked()
        self._sync_radar_subscription()

        return {
            "ok": True,
            "workspace_meta": state_payload["workspace_meta"],
            "result": res,
        }

    def get_workspace_section_prefixes(self) -> frozenset[str]:
        """Return all real class-group prefixes currently open in ``self.workspace.sections``."""
        with self.lock:
            ws = self.workspace
            if ws is None or not ws.sections:
                return frozenset()
            return frozenset(
                p["code"] for p in summarize_workspace_prefixes(s.group for s in ws.sections)
            )

    def clear_workspace(self) -> None:
        with self.lock:
            self._auth_generation += 1
            self.workspace = None
            self._orig_program_meta = None
            self._orig_courses = None
            self.workspace_version += 1
            self._clear_memos_locked()
            self.default_prefixes = ()
            self.last_filter = InteractiveFilter()
            self.last_result = None
            self.mybk_storage_state = None
            self.mybk_session_updated_at = None
            self.student_name = ""
            self.scan_progress.student_name = ""
            self.last_ping_at = 0.0
            self._ctdt_tkb_cache = None
            self._last_username_norm = ""
            self._clear_radar_locked()
        if self.seat_feed_hub is not None:
            self.seat_feed_hub.unregister_session(self.radar_session_id)

    def _clear_radar_locked(self) -> None:
        self.radar_explicit_rules.clear()
        self.radar_smart_config = SmartRubricWatchConfig()
        self.radar_opportunities.clear()
        self.radar_alerts.clear()
        self.radar_discord_webhook = ""
        self.radar_last_personal_refresh_at = 0.0
        self.radar_last_webhook_test_at = 0.0
        self.radar_watch_active = False
        self.radar_watch_started_at = ""
        self.radar_watch_expires_at = ""
        self.radar_watch_expires_mono = 0.0
        self.radar_watch_polls = 0
        self.radar_watch_last_poll_at = ""
        self.radar_watch_paused_reason = ""
        self.radar_refresh_cursor = 0
        self.radar_unavailable_courses.clear()
        self.radar_last_group_lookup_at = 0.0
        self.radar_alert_seq += 1
        self.radar_alert_cond.notify_all()

    def close_radar(self) -> None:
        """Mark session streams closed and wake any waiting radar/scan SSE clients."""
        with self.lock:
            self._radar_closed = True
            self.radar_alert_seq += 1
            self.radar_alert_cond.notify_all()
            self.scan_event_seq += 1
            self.scan_event_cond.notify_all()

    def is_radar_closed(self) -> bool:
        with self.lock:
            return self._radar_closed

    def _watched_codes_locked(self) -> set[str]:
        codes: set[str] = {r.course_code.upper() for r in self.radar_explicit_rules}
        if self.radar_smart_config.enabled:
            for opp in self.radar_opportunities[:10]:
                codes.add(opp.target_code.upper())
        return codes

    def _sync_radar_subscription(self) -> None:
        hub = self.seat_feed_hub
        if hub is None:
            return
        with self.lock:
            codes = self._watched_codes_locked()
            dot_id = self.workspace.dot_dk_name if self.workspace is not None else ""
            sid = self.radar_session_id
        if codes:
            hub.register_session(
                sid,
                codes,
                callback=self.on_seat_snapshot_event,
                dot_id=dot_id,
            )
        else:
            hub.unregister_session(sid)

    def _resolve_baseline_cluster_locked(self, baseline_rank: int) -> dict[str, Any] | None:
        if not isinstance(self.last_result, dict):
            return None
        clusters = self.last_result.get("clusters")
        if not isinstance(clusters, list) or not clusters:
            return None
        for cl in clusters:
            if isinstance(cl, dict) and int(cl.get("rank", 0)) == baseline_rank:
                return copy.deepcopy(cl)
        return copy.deepcopy(clusters[0]) if isinstance(clusters[0], dict) else None

    @staticmethod
    def _build_baseline_sections_map(
        ws: WorkspaceData | None,
        baseline: dict[str, Any] | None,
        ws_secs_by_code: dict[str, list[WorkspaceSection]],
    ) -> dict[str, WorkspaceSection]:
        """Build occupied baseline sections map (selected plan or D1) for week-aware fit checks."""
        base_sections_by_code: dict[str, WorkspaceSection] = {}
        if baseline is not None:
            base_groups: dict[str, str] = {}
            for st in baseline.get("steps", ()):
                if isinstance(st, dict) and st.get("code") and st.get("to_group"):
                    base_groups[str(st["code"]).strip().upper()] = str(st["to_group"]).strip()
            for item in baseline.get("added_courses", ()):
                if isinstance(item, dict) and item.get("code") and item.get("group"):
                    base_groups.setdefault(
                        str(item["code"]).strip().upper(), str(item["group"]).strip()
                    )
            for day_slots in (baseline.get("day_schedule") or {}).values():
                if not isinstance(day_slots, list):
                    continue
                for sl in day_slots:
                    if isinstance(sl, dict) and sl.get("code") and sl.get("group"):
                        base_groups.setdefault(
                            str(sl["code"]).strip().upper(), str(sl["group"]).strip()
                        )
            for code_k, grp_v in base_groups.items():
                secs_k = ws_secs_by_code.get(code_k, ())
                match_sec = find_matching_section_for_group(secs_k, grp_v)
                if match_sec is not None:
                    base_sections_by_code[code_k] = match_sec
        elif ws is not None:
            for d1_code, d1_grp in ws.registered_d1.items():
                cu = d1_code.strip().upper()
                secs_k = ws_secs_by_code.get(cu, ())
                match_sec = find_matching_section_for_group(secs_k, str(d1_grp))
                if match_sec is not None:
                    base_sections_by_code[cu] = match_sec
        return base_sections_by_code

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
        """Single source of truth for per-course live seat rows, deltas & week-aware fit."""

        def _fits_current_schedule(sec_obj: WorkspaceSection) -> bool:
            if not sec_obj.slots:
                return True
            if section_has_internal_campus_violation(
                sec_obj, flt.min_gap_periods, flt.forbid_same_day_switch
            ):
                return False
            if _section_hits_busy_slots(sec_obj, flt.custom_busy_slots):
                return False
            for other_code, other_sec in base_sections_by_code.items():
                if other_code == code_u:
                    continue
                if sections_conflict(
                    sec_obj,
                    other_sec,
                    flt.min_gap_periods,
                    flt.forbid_same_day_switch,
                ):
                    return False
            return True

        hub = self.seat_feed_hub
        meta = (
            hub.cache.get_with_meta(code_u, dot_id=dot_id, term=term) if hub is not None else None
        )
        cat_hit = lookup_catalog_course(code_u, overlay=overlay)
        c_obj = courses_by_code.get(code_u)
        c_name = (
            c_obj.name
            if c_obj is not None and c_obj.name
            else (str(cat_hit["name"]) if cat_hit is not None else code_u)
        )
        c_credits = (
            int(c_obj.credits)
            if c_obj is not None
            else (int(cat_hit["credits"]) if cat_hit is not None else 0)
        )
        rows: list[dict[str, Any]] = []
        src_label = "workspace"
        obs_at = ""
        age_f: float | None = None
        age_s: int | None = None

        if meta is not None:
            ev, age_f, prev_rem_map = meta
            src_label = ev.source
            obs_at = ev.observed_at
            age_s = round(age_f)
            for sec in ev.sections:
                ws_sec = WorkspaceSection(
                    code=code_u,
                    group=sec.group,
                    subgroup=sec.subgroup,
                    registered=sec.registered,
                    capacity=sec.capacity,
                    restriction_note=sec.restriction_note,
                    slots=sec.slots,
                )
                rem = sec.remaining
                prev_r = prev_rem_map.get(sec.label)
                delta = (rem - prev_r) if prev_r is not None else 0
                m_pref = (
                    group_matches_prefixes(sec.group, active_prefixes) if active_prefixes else True
                )
                fits = _fits_current_schedule(ws_sec)
                camp = sec.slots[0].campus if sec.slots else ""
                rows.append(
                    {
                        "group": sec.label,
                        "registered": sec.registered,
                        "capacity": sec.capacity,
                        "remaining": rem,
                        "prev_remaining": prev_r,
                        "delta": delta,
                        "is_full": sec.capacity > 0 and rem <= 0,
                        "is_tight": 0 < rem <= 5,
                        "campus": camp,
                        "slots_label": _format_live_slots_label(sec.slots),
                        "matches_prefix": m_pref,
                        "fits_schedule": fits,
                        "restriction_note": sec.restriction_note,
                    }
                )
        else:
            for ws_sec in ws_secs_by_code.get(code_u, ()):
                reg = int(ws_sec.registered or 0)
                cap = int(ws_sec.capacity or 0)
                rem = max(0, cap - reg) if cap > 0 else 0
                m_pref = (
                    group_matches_prefixes(ws_sec.group, active_prefixes)
                    if active_prefixes
                    else True
                )
                fits = _fits_current_schedule(ws_sec)
                camp = ws_sec.slots[0].campus if ws_sec.slots else ""
                rows.append(
                    {
                        "group": ws_sec.label,
                        "registered": reg,
                        "capacity": cap,
                        "remaining": rem,
                        "prev_remaining": None,
                        "delta": 0,
                        "is_full": cap > 0 and rem <= 0,
                        "is_tight": 0 < rem <= 5,
                        "campus": camp,
                        "slots_label": _format_live_slots_label(ws_sec.slots),
                        "matches_prefix": m_pref,
                        "fits_schedule": fits,
                        "restriction_note": ws_sec.restriction_note,
                    }
                )

        rows.sort(
            key=lambda r: (
                0 if r["matches_prefix"] else 1,
                0 if r["remaining"] > 0 else 1,
                0 if r["fits_schedule"] else 1,
                -int(r["remaining"]),
                str(r["group"]),
            )
        )
        relevant = [r for r in rows if r["matches_prefix"]] or rows
        open_cnt = sum(1 for r in relevant if r["remaining"] > 0)
        full_cnt = sum(1 for r in relevant if r["is_full"])
        seats_sum = sum(int(r["remaining"]) for r in relevant if r["remaining"] > 0)
        best_open = next(
            (r["group"] for r in relevant if r["remaining"] > 0 and r["fits_schedule"]),
            next((r["group"] for r in relevant if r["remaining"] > 0), ""),
        )
        entry = {
            "course_code": code_u,
            "course_name": c_name,
            "credits": c_credits,
            "source": src_label,
            "observed_at": obs_at,
            "age_seconds": age_s,
            "open_count": open_cnt,
            "full_count": full_cnt,
            "groups_count": len(rows),
            "total_seats_left": seats_sum,
            "best_open_group": best_open,
            "not_open_in_term": (code_u in unavailable_codes and len(rows) == 0),
            "sections": rows if max_sections is None else rows[:max_sections],
        }
        return entry, age_f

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
        """Compute live per-course seat telemetry, summary counters, and 1-click quick-pick courses."""
        dot_id = (ws.dot_dk_name or "") if ws is not None else ""
        courses_by_code: dict[str, WorkspaceCourse] = (
            {c.code.strip().upper(): c for c in ws.courses if c.code.strip()} if ws else {}
        )
        ws_secs_by_code: dict[str, list[WorkspaceSection]] = {}
        if ws is not None:
            for s in ws.sections:
                cu = s.code.strip().upper()
                if cu:
                    ws_secs_by_code.setdefault(cu, []).append(s)

        base_sections_by_code = self._build_baseline_sections_map(ws, baseline, ws_secs_by_code)
        active_prefixes = tuple(p.strip().upper() for p in flt.allowed_prefixes if str(p).strip())
        unavail = unavailable_codes if unavailable_codes is not None else set()

        watched_order: list[str] = []
        seen_watch: set[str] = set()
        for r in rules:
            cu = r.course_code.strip().upper()
            if cu and cu not in seen_watch:
                seen_watch.add(cu)
                watched_order.append(cu)
        for opp in opps[:10]:
            cu = opp.target_code.strip().upper()
            if cu and cu not in seen_watch:
                seen_watch.add(cu)
                watched_order.append(cu)

        live_seats: dict[str, dict[str, Any]] = {}
        total_open_secs = 0
        total_full_secs = 0
        total_seats_left = 0
        freshest_age: float | None = None
        freshest_at = ""

        for code_u in watched_order:
            entry, age_f = self._build_course_live_entry(
                code_u,
                flt=flt,
                base_sections_by_code=base_sections_by_code,
                ws_secs_by_code=ws_secs_by_code,
                courses_by_code=courses_by_code,
                active_prefixes=active_prefixes,
                dot_id=dot_id,
                unavailable_codes=unavail,
                overlay=overlay,
                max_sections=12,
                term=(ws.term if ws is not None else ""),
            )
            if age_f is not None and (freshest_age is None or age_f < freshest_age):
                freshest_age = age_f
                freshest_at = str(entry["observed_at"] or "")
            total_open_secs += int(entry["open_count"])
            total_full_secs += int(entry["full_count"])
            total_seats_left += int(entry["total_seats_left"])
            live_seats[code_u] = entry

        # 1-click quick-pick courses from workspace (tight/full first, all 13 faculties)
        explicit_set = {r.course_code.strip().upper() for r in rules}
        qp_candidates: list[tuple[tuple[int, int, int, str], dict[str, Any]]] = []
        for cu, secs_list in ws_secs_by_code.items():
            if cu in explicit_set or not secs_list:
                continue
            rel_secs = [
                s
                for s in secs_list
                if not active_prefixes or group_matches_prefixes(s.group, active_prefixes)
            ] or secs_list
            full_c = sum(1 for s in rel_secs if s.capacity and (s.registered or 0) >= s.capacity)
            tight_c = sum(
                1 for s in rel_secs if s.capacity and 0 < (s.capacity - (s.registered or 0)) <= 5
            )
            open_c = sum(1 for s in rel_secs if s.capacity and (s.registered or 0) < s.capacity)
            c_obj = courses_by_code.get(cu)
            in_plan = cu in base_sections_by_code
            qp_candidates.append(
                (
                    (
                        0 if full_c > 0 else (1 if tight_c > 0 else 2),
                        0 if in_plan else 1,
                        -full_c,
                        cu,
                    ),
                    {
                        "code": cu,
                        "name": c_obj.name if c_obj else cu,
                        "full_count": full_c,
                        "open_count": open_c,
                    },
                )
            )
        qp_candidates.sort(key=lambda pair: pair[0])
        quick_picks = [item for _, item in qp_candidates[:6]]

        live_summary = {
            "watched_courses": len(watched_order),
            "open_sections_count": total_open_secs,
            "full_sections_count": total_full_secs,
            "total_seats_left": total_seats_left,
            "last_updated_at": freshest_at,
            "last_age_seconds": round(freshest_age) if freshest_age is not None else None,
        }
        return live_seats, live_summary, quick_picks

    def get_radar_snapshot_with_seq(self) -> tuple[dict[str, Any], int, set[str]]:
        """Atomically capture radar snapshot, alert sequence, and alert IDs for SSE sync."""
        now = facade_override("hcmut_planner.webapp", "monotonic", monotonic)()
        with self.lock:
            if (
                self.radar_watch_active
                and self.radar_watch_expires_mono > 0.0
                and now >= self.radar_watch_expires_mono
            ):
                self.radar_watch_active = False
                self.radar_watch_expires_mono = 0.0
                self.radar_watch_expires_at = ""
                self.radar_watch_paused_reason = "Đã hết thời gian theo dõi tối đa bạn đặt."
            if self.radar_watch_active and not self.has_mybk_session():
                self.radar_watch_active = False
                self.radar_watch_expires_mono = 0.0
                self.radar_watch_expires_at = ""
                self.radar_watch_paused_reason = "Phiên MyBK không còn hiệu lực."

            seq = self.radar_alert_seq
            rules_obj = tuple(self.radar_explicit_rules)
            opps_obj = tuple(self.radar_opportunities)
            rules = [r.model_dump(mode="json") for r in rules_obj]
            smart = self.radar_smart_config.model_dump(mode="json")
            opps = [o.model_dump(mode="json") for o in opps_obj]
            alerts = [a.model_dump(mode="json") for a in self.radar_alerts]
            seen_ids = {a.alert_id for a in self.radar_alerts}
            wh_masked = (
                mask_discord_webhook(self.radar_discord_webhook)
                if self.radar_discord_webhook
                else ""
            )
            has_live_session = (not self.public_demo) and self.has_mybk_session()
            watched_count = len(self._watched_codes_locked())
            ws = self.workspace
            flt = self.last_filter
            overlay = self.catalog_overlay
            unavailable_snap = set(self.radar_unavailable_courses)
            baseline = self._resolve_baseline_cluster_locked(self.radar_smart_config.baseline_rank)
            rem_watch_s = (
                max(0, int(self.radar_watch_expires_mono - now))
                if (self.radar_watch_active and self.radar_watch_expires_mono > 0.0)
                else 0
            )
            cooldown_rem_s = (
                max(
                    0,
                    int(
                        _RADAR_PERSONAL_REFRESH_COOLDOWN_SECONDS
                        - (now - self.radar_last_personal_refresh_at)
                    ),
                )
                if self.radar_last_personal_refresh_at > 0.0
                else 0
            )
            session_watch = {
                "active": bool(self.radar_watch_active and has_live_session and rem_watch_s > 0),
                "max_duration_minutes": self.radar_watch_max_minutes,
                "interval_seconds": self.radar_watch_interval_s,
                "remaining_seconds": rem_watch_s,
                "started_at": self.radar_watch_started_at or None,
                "expires_at": self.radar_watch_expires_at or None,
                "polls_completed": self.radar_watch_polls,
                "last_poll_at": self.radar_watch_last_poll_at or None,
                "paused_reason": self.radar_watch_paused_reason,
                "cooldown_remaining_s": cooldown_rem_s,
                "min_duration_minutes": _RADAR_WATCH_MIN_MINUTES,
                "max_duration_limit_minutes": _RADAR_WATCH_MAX_MINUTES,
                "min_interval_seconds": _RADAR_WATCH_MIN_INTERVAL_SECONDS,
            }

        live_seats, live_summary, quick_picks = self._build_radar_live_view(
            ws=ws,
            flt=flt,
            baseline=baseline,
            rules=rules_obj,
            opps=opps_obj,
            unavailable_codes=unavailable_snap,
            overlay=overlay,
        )
        feed_status = (
            self.seat_observer.public_status()
            if self.seat_observer is not None
            else {
                "mode": "crowd_only",
                "observer_active": False,
                "dot_scope": "",
                "cached_courses": (
                    self.seat_feed_hub.cache.stats()["cached_courses"]
                    if self.seat_feed_hub is not None
                    else 0
                ),
            }
        )
        snap = {
            "explicit_rules": rules,
            "max_explicit_rules": _MAX_RADAR_EXPLICIT_RULES,
            "smart_config": smart,
            "opportunities": opps,
            "alerts": alerts,
            "watched_courses_count": watched_count,
            "has_live_session": has_live_session,
            "public_demo": self.public_demo,
            "webhook": {
                "configured": bool(wh_masked),
                "masked": wh_masked,
            },
            "feed": feed_status,
            "live_seats": live_seats,
            "live_summary": live_summary,
            "quick_pick_courses": quick_picks,
            "session_watch": session_watch,
        }
        return snap, seq, seen_ids

    def set_radar_session_watch(
        self,
        *,
        active: bool,
        max_duration_minutes: int = _RADAR_WATCH_DEFAULT_MINUTES,
        interval_seconds: int = _RADAR_WATCH_DEFAULT_INTERVAL_SECONDS,
    ) -> dict[str, Any]:
        """Start/stop continuous live seat polling using the logged-in user's own MyBK session."""
        if self.public_demo:
            raise PublicDemoForbiddenError(
                "Chế độ Demo công khai chỉ đọc không hỗ trợ tự quét bằng tài khoản MyBK."
            )
        clamped_min = max(
            _RADAR_WATCH_MIN_MINUTES, min(_RADAR_WATCH_MAX_MINUTES, int(max_duration_minutes))
        )
        clamped_int = max(
            _RADAR_WATCH_MIN_INTERVAL_SECONDS,
            min(_RADAR_WATCH_MAX_INTERVAL_SECONDS, int(interval_seconds)),
        )
        now = facade_override("hcmut_planner.webapp", "monotonic", monotonic)()
        if not active:
            with self.lock:
                self.radar_watch_active = False
                self.radar_watch_max_minutes = clamped_min
                self.radar_watch_interval_s = clamped_int
                self.radar_watch_expires_mono = 0.0
                self.radar_watch_expires_at = ""
                self.radar_watch_paused_reason = ""
                self.radar_alert_seq += 1
                self.radar_alert_cond.notify_all()
            return {"ok": True, "radar": self.get_radar_snapshot()}

        needs_login = False
        with self.lock:
            if not self.has_mybk_session() or not self.mybk_storage_state:
                needs_login = True
            else:
                now_dt = datetime.now(_VN_TZ)
                exp_dt = now_dt + timedelta(minutes=clamped_min)
                self.radar_watch_active = True
                self.radar_watch_max_minutes = clamped_min
                self.radar_watch_interval_s = clamped_int
                self.radar_watch_started_at = now_dt.isoformat(timespec="seconds")
                self.radar_watch_expires_at = exp_dt.isoformat(timespec="seconds")
                self.radar_watch_expires_mono = now + clamped_min * 60.0
                self.radar_watch_paused_reason = ""
                self.radar_alert_seq += 1
                self.radar_alert_cond.notify_all()
        if needs_login:
            return {
                "ok": False,
                "needs_login": True,
                "error": "Cần đăng nhập tài khoản MyBK trước khi bật tự quét liên tục.",
                "radar": self.get_radar_snapshot(),
            }
        return {"ok": True, "radar": self.get_radar_snapshot()}

    def get_radar_snapshot(self) -> dict[str, Any]:
        snap, _seq, _seen = self.get_radar_snapshot_with_seq()
        return snap

    def discover_radar_opportunities(
        self,
        *,
        baseline_rank: int = 1,
        min_score_gain: float = 1.0,
        focus_pillar: RadarFocusPillar = "any",
        max_opportunities: int = 10,
    ) -> dict[str, Any]:
        with self.lock:
            ws = self.workspace
            flt = self.last_filter
            overlay = self.catalog_overlay
            baseline = self._resolve_baseline_cluster_locked(baseline_rank)
        if ws is None or baseline is None:
            raise ValueError("Chưa có phương án xếp lịch hiện tại để quét cơ hội nâng điểm.")
        opps = discover_rubric_upgrade_targets(
            ws,
            flt,
            baseline,
            min_score_gain=min_score_gain,
            focus_pillar=focus_pillar,
            max_opportunities=max_opportunities,
            catalog_overlay=overlay,
        )
        with self.lock:
            self.radar_opportunities = list(opps)
            self.radar_smart_config = self.radar_smart_config.model_copy(
                update={"baseline_rank": int(baseline.get("rank", baseline_rank))}
            )
        self._sync_radar_subscription()
        return {
            "ok": True,
            "baseline_rank": int(baseline.get("rank", baseline_rank)),
            "baseline_score": float(baseline.get("rubric_score", 0.0)),
            "opportunities": [o.model_dump(mode="json") for o in opps],
            "radar": self.get_radar_snapshot(),
        }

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
        code_up = course_code.strip().upper()
        grp_up = target_group.strip().upper()
        if not code_up or not _RADAR_COURSE_CODE_RE.fullmatch(code_up):
            raise ValueError("Mã môn không hợp lệ (VD: CO2039, EE2003, MT1003).")
        prefs = tuple(p.strip().upper() for p in allowed_prefixes if str(p).strip())
        with self.lock:
            ws = self.workspace
            overlay = self.catalog_overlay
            unavailable_snap = set(self.radar_unavailable_courses)
        dot_id = (ws.dot_dk_name or "") if ws is not None else ""
        ws_term = (ws.term or "") if ws is not None else ""
        hub = self.seat_feed_hub
        hub_ev = hub.cache.get(code_up, dot_id=dot_id, term=ws_term) if hub is not None else None
        ws_courses_hit = (
            any(c.code.strip().upper() == code_up for c in ws.courses) if ws is not None else False
        )
        ws_secs = (
            [s for s in ws.sections if s.code.strip().upper() == code_up] if ws is not None else []
        )
        cat_hit = lookup_catalog_course(code_up, overlay=overlay)

        if code_up in unavailable_snap and hub_ev is None and not ws_secs:
            cname = str(cat_hit["name"]) if cat_hit is not None else code_up
            raise ValueError(
                f"Môn {code_up} ({cname}) hiện không có lớp mở trong đợt ĐKMH này trên MyBK."
            )
        if not ws_courses_hit and not ws_secs and hub_ev is None and cat_hit is None:
            raise ValueError(
                f"Không tìm thấy mã môn {code_up} trong đợt ĐKMH hiện tại hoặc danh mục học phần HCMUT. "
                "Vui lòng tìm theo tên/mã môn và chọn từ danh sách gợi ý."
            )

        known_sections: Sequence[Any] = hub_ev.sections if hub_ev is not None else ws_secs
        if grp_up and known_sections:
            grp_norm = norm_group_key(grp_up)
            matched_grp = any(
                s.label.upper() == grp_up
                or s.group.upper() == grp_up
                or norm_group_key(s.label) == grp_norm
                or norm_group_key(s.group) == grp_norm
                for s in known_sections
            )
            if not matched_grp:
                all_labels = sorted({str(s.label) for s in known_sections if str(s.label).strip()})
                preview = ", ".join(all_labels[:8])
                extra_txt = f" (+{len(all_labels) - 8} nhóm)" if len(all_labels) > 8 else ""
                raise ValueError(
                    f"Môn {code_up} không có nhóm lớp {grp_up}. Nhóm hiện có: {preview}{extra_txt}."
                )

        with self.lock:
            for existing in self.radar_explicit_rules:
                if existing.course_code == code_up and existing.target_group == grp_up:
                    raise ValueError(
                        f"Môn {code_up}{f' ({grp_up})' if grp_up else ''} đã có trong danh sách theo dõi."
                    )
            if len(self.radar_explicit_rules) >= _MAX_RADAR_EXPLICIT_RULES:
                raise ValueError(
                    f"Chỉ theo dõi tối đa {_MAX_RADAR_EXPLICIT_RULES} quy tắc trong một phiên."
                )
            if not prefs and self.last_filter.allowed_prefixes:
                prefs = tuple(self.last_filter.allowed_prefixes)
            rule = SeatWatchRule(
                rule_id=f"rw_{secrets.token_hex(5)}",
                course_code=code_up,
                target_group=grp_up,
                allowed_prefixes=prefs,
                min_seats=min_seats,
                fit_current_schedule=fit_current_schedule,
                campus_pref=campus_pref,
                protect_free_weekdays=protect_free_weekdays,
                created_at=_now_vn_iso(),
            )
            self.radar_explicit_rules.append(rule)
            self.radar_alert_seq += 1
            self.radar_alert_cond.notify_all()
        self._sync_radar_subscription()
        return {
            "ok": True,
            "rule": rule.model_dump(mode="json"),
            "radar": self.get_radar_snapshot(),
        }

    def search_radar_catalog(
        self,
        *,
        query: str = "",
        code: str = "",
        limit: int = 16,
    ) -> dict[str, Any]:
        """Autocomplete courses by code or Vietnamese name & spread out live groups for a course."""
        raw_q = str(query or "").strip()
        q_up = raw_q.upper()
        q_fold = fold_vi(raw_q)
        q_tokens = [tok for tok in re.findall(r"[a-z0-9]+", q_fold) if tok]
        exact_code_req = str(code or "").strip().upper()
        eff_limit = max(1, min(30, int(limit)))

        with self.lock:
            ws = self.workspace
            flt = self.last_filter
            overlay = self.catalog_overlay
            unavailable_snap = set(self.radar_unavailable_courses)
            baseline = self._resolve_baseline_cluster_locked(self.radar_smart_config.baseline_rank)
            has_live_session = (not self.public_demo) and self.has_mybk_session()

        dot_id = (ws.dot_dk_name or "") if ws is not None else ""
        courses_by_code: dict[str, WorkspaceCourse] = (
            {c.code.strip().upper(): c for c in ws.courses if c.code.strip()} if ws else {}
        )
        ws_secs_by_code: dict[str, list[WorkspaceSection]] = {}
        if ws is not None:
            for s in ws.sections:
                cu = s.code.strip().upper()
                if cu:
                    ws_secs_by_code.setdefault(cu, []).append(s)

        base_sections_by_code = self._build_baseline_sections_map(ws, baseline, ws_secs_by_code)
        active_prefixes = tuple(p.strip().upper() for p in flt.allowed_prefixes if str(p).strip())
        hub = self.seat_feed_hub

        def _course_detail_payload(cu: str) -> dict[str, Any]:
            entry, _age = self._build_course_live_entry(
                cu,
                flt=flt,
                base_sections_by_code=base_sections_by_code,
                ws_secs_by_code=ws_secs_by_code,
                courses_by_code=courses_by_code,
                active_prefixes=active_prefixes,
                dot_id=dot_id,
                unavailable_codes=unavailable_snap,
                overlay=overlay,
                max_sections=None,
                term=(ws.term if ws is not None else ""),
            )
            cat_hit = lookup_catalog_course(cu, overlay=overlay)
            in_ws = cu in courses_by_code or cu in ws_secs_by_code
            has_live_groups = len(entry["sections"]) > 0
            exists = in_ws or has_live_groups or (cat_hit is not None)
            return {
                "exists": exists,
                "code": cu,
                "name": entry["course_name"],
                "credits": entry["credits"],
                "in_workspace": in_ws,
                "in_catalog": cat_hit is not None,
                "has_live_groups": has_live_groups,
                "not_open_in_term": bool(entry["not_open_in_term"]),
                "can_fetch_live": bool(has_live_session and ws is not None and not has_live_groups),
                "source": entry["source"] if has_live_groups else ("catalog" if cat_hit else ""),
                "age_seconds": entry["age_seconds"],
                "groups_count": entry["groups_count"],
                "open_groups_count": entry["open_count"],
                "full_groups_count": entry["full_count"],
                "total_seats_left": entry["total_seats_left"],
                "groups": entry["sections"],
            }

        ws_all_codes = sorted(set(courses_by_code.keys()) | set(ws_secs_by_code.keys()))
        ranked_ws: list[tuple[tuple[int, int, int, str], dict[str, Any]]] = []
        for cu in ws_all_codes:
            c_obj = courses_by_code.get(cu)
            cat_hit = lookup_catalog_course(cu, overlay=overlay)
            c_name = (
                c_obj.name
                if c_obj is not None and c_obj.name
                else (str(cat_hit["name"]) if cat_hit is not None else cu)
            )
            name_fold = fold_vi(c_name)
            code_low = cu.lower()
            if not q_fold:
                match_rank = 2
            elif cu == q_up:
                match_rank = 0
            elif q_up and cu.startswith(q_up):
                match_rank = 1
            elif name_fold.startswith(q_fold):
                match_rank = 2
            elif q_tokens and all((tok in code_low or tok in name_fold) for tok in q_tokens):
                match_rank = 3
            elif (q_up and q_up in cu) or q_fold in name_fold:
                match_rank = 4
            else:
                continue

            detail = _course_detail_payload(cu)
            in_plan = cu in base_sections_by_code
            full_priority = 0 if detail["full_groups_count"] > 0 else (1 if in_plan else 2)
            ranked_ws.append(
                (
                    (
                        match_rank,
                        full_priority if not q_fold else 0,
                        0 if detail["has_live_groups"] else 1,
                        cu,
                    ),
                    detail,
                )
            )
        ranked_ws.sort(key=lambda pair: pair[0])
        items: list[dict[str, Any]] = [item for _, item in ranked_ws[:eff_limit]]
        seen_codes = {it["code"] for it in items}

        # Supplement with school-wide HCMUT catalog across all 13 faculties + aux buckets
        if len(items) < eff_limit and (q_fold or not ws_all_codes):
            cat_matches = search_all_catalog_courses(
                query=raw_q,
                exclude_codes=seen_codes,
                limit=eff_limit - len(items),
                overlay=overlay,
            )
            ws_term_s = (ws.term or "") if ws is not None else ""
            for cm in cat_matches:
                cu = cm["code"]
                has_hub = (
                    hub is not None and hub.cache.get(cu, dot_id=dot_id, term=ws_term_s) is not None
                )
                if has_hub:
                    items.append(_course_detail_payload(cu))
                else:
                    items.append(
                        {
                            "exists": True,
                            "code": cu,
                            "name": cm["name"],
                            "credits": cm["credits"],
                            "in_workspace": False,
                            "in_catalog": True,
                            "has_live_groups": False,
                            "not_open_in_term": cu in unavailable_snap,
                            "can_fetch_live": bool(has_live_session and ws is not None),
                            "source": "catalog",
                            "age_seconds": None,
                            "groups_count": 0,
                            "open_groups_count": 0,
                            "full_groups_count": 0,
                            "total_seats_left": 0,
                            "groups": [],
                        }
                    )
                seen_codes.add(cu)

        exact_target = exact_code_req or (q_up if _RADAR_COURSE_CODE_RE.fullmatch(q_up) else "")
        exact_course = _course_detail_payload(exact_target) if exact_target else None
        return {
            "ok": True,
            "query": raw_q,
            "items": items[:eff_limit],
            "total": len(items),
            "exact_course": exact_course,
            "has_live_session": has_live_session,
        }

    def fetch_radar_course_groups(self, course_code: str) -> dict[str, Any]:
        """Return live spread-out groups for a course (fetching read-only via user MyBK session if absent)."""
        code_up = str(course_code or "").strip().upper()
        if not code_up or not _RADAR_COURSE_CODE_RE.fullmatch(code_up):
            raise ValueError("Mã môn không hợp lệ (VD: CO2039, EE2003, MT1003).")

        now = facade_override("hcmut_planner.webapp", "monotonic", monotonic)()
        with self.lock:
            ws = self.workspace
            overlay = self.catalog_overlay
            has_live = (not self.public_demo) and self.has_mybk_session()
            storage_snap = copy.deepcopy(self.mybk_storage_state) if has_live else None
            auth_gen = self._auth_generation
            last_lookup = self.radar_last_group_lookup_at

        dot_id = (ws.dot_dk_name or "") if ws is not None else ""
        ws_term = (ws.term or "") if ws is not None else ""
        hub = self.seat_feed_hub
        hub_ev = hub.cache.get(code_up, dot_id=dot_id, term=ws_term) if hub is not None else None
        ws_secs = (
            [s for s in ws.sections if s.code.strip().upper() == code_up] if ws is not None else []
        )
        cat_hit = lookup_catalog_course(code_up, overlay=overlay)

        # Fast path: already loaded in SeatFeedHub or workspace -> 0 MyBK requests!
        if hub_ev is not None or ws_secs:
            res = self.search_radar_catalog(code=code_up, limit=1)
            return {"ok": True, "cached": True, "course": res["exact_course"]}

        if not has_live or ws is None or not storage_snap:
            if cat_hit is None:
                return {
                    "ok": False,
                    "not_found": True,
                    "error": (
                        f"Không tìm thấy mã môn {code_up} trong đợt ĐKMH hiện tại "
                        "hoặc danh mục học phần HCMUT."
                    ),
                }
            res = self.search_radar_catalog(code=code_up, limit=1)
            return {
                "ok": True,
                "cached": False,
                "needs_login": True,
                "course": res["exact_course"],
            }

        if last_lookup > 0.0 and (now - last_lookup) < _RADAR_GROUP_LOOKUP_COOLDOWN_SECONDS:
            wait_s = max(1, int(_RADAR_GROUP_LOOKUP_COOLDOWN_SECONDS - (now - last_lookup)))
            return {
                "ok": False,
                "rate_limited": True,
                "retry_after_s": wait_s,
                "error": f"Vui lòng chờ {wait_s} giây trước khi tra cứu nhóm lớp môn khác trên MyBK.",
            }

        with self.lock:
            self.radar_last_group_lookup_at = now

        fresh_box: dict[str, Any] = {}
        published_via_hook: set[str] = set()
        extra_kw: dict[str, Any] = {
            "storage_state": storage_snap,
            "target_dot_hint": dot_id,
            "session_out": fresh_box,
        }
        fetch_fn = facade_override(
            "hcmut_planner.webapp",
            "quick_fetch_extra_courses_via_http",
            quick_fetch_extra_courses_via_http,
        )
        if _fn_accepts_kwarg(fetch_fn, "mybk_health"):
            extra_kw["mybk_health"] = self._current_mybk_health_status()
        if hub is not None and _fn_accepts_kwarg(fetch_fn, "on_public_seats"):

            def _emit_lookup(
                d_id: str, term_s: str, c_s: str, secs_t: tuple[WorkspaceSection, ...]
            ) -> None:
                published_via_hook.add(c_s.strip().upper())
                hub.publish_public_sections(d_id, term_s, c_s, secs_t, source="personal")

            extra_kw["on_public_seats"] = _emit_lookup

        try:
            if self.scan_queue is not None:
                ticket = self.scan_queue.acquire()
                try:
                    updated_ws = fetch_fn(ws, [code_up], **extra_kw)
                finally:
                    self.scan_queue.release(ticket)
            elif self.scan_semaphore is not None:
                with self.scan_semaphore:
                    updated_ws = fetch_fn(ws, [code_up], **extra_kw)
            else:
                updated_ws = fetch_fn(ws, [code_up], **extra_kw)
        except QueueFullError as exc:
            return {
                "ok": False,
                "rate_limited": True,
                "retry_after_s": 10,
                "error": str(exc),
            }
        except (HTTPError, URLError, TimeoutError, RuntimeError, OSError, ValueError) as exc:
            msg = _format_scan_worker_error(exc)
            low_msg = msg.lower()
            is_auth_err = any(
                tok in low_msg
                for tok in ("hết hạn", "đăng nhập lại", "session", "sso", "401", "403")
            )
            if is_auth_err:
                with self.lock:
                    self.radar_watch_active = False
                    self.radar_watch_expires_mono = 0.0
                    self.radar_watch_expires_at = ""
                    self.radar_watch_paused_reason = msg
                    self.radar_alert_seq += 1
                    self.radar_alert_cond.notify_all()
            return {
                "ok": False,
                "session_expired": is_auth_err,
                "error": msg,
            }

        finished_at = facade_override("hcmut_planner.webapp", "monotonic", monotonic)()
        found_secs = [s for s in updated_ws.sections if s.code.strip().upper() == code_up]
        with self.lock:
            if self._auth_generation == auth_gen:
                if fresh_box.get("cookies"):
                    self.mybk_storage_state = fresh_box
                    self.mybk_session_updated_at = finished_at
                if found_secs:
                    self.radar_unavailable_courses.discard(code_up)
                    if self.workspace is not None:
                        cur_ws = self.workspace
                        kept_secs = [
                            s for s in cur_ws.sections if s.code.strip().upper() != code_up
                        ]
                        cur_codes = {c.code.strip().upper() for c in cur_ws.courses}
                        extra_courses = [
                            c
                            for c in updated_ws.courses
                            if c.code.strip().upper() == code_up
                            and c.code.strip().upper() not in cur_codes
                        ]
                        self.workspace = cur_ws.model_copy(
                            update={
                                "courses": (*cur_ws.courses, *extra_courses),
                                "sections": (*kept_secs, *found_secs),
                            }
                        )
                        self.workspace_version += 1
                else:
                    self.radar_unavailable_courses.add(code_up)

        if hub is not None and found_secs and code_up not in published_via_hook:
            hub.publish_public_sections(
                updated_ws.dot_dk_name or "",
                updated_ws.term,
                code_up,
                found_secs,
                source="personal",
            )

        detail_res = self.search_radar_catalog(code=code_up, limit=1)
        course_detail = detail_res["exact_course"]
        if not found_secs:
            cname = str(cat_hit["name"]) if cat_hit is not None else code_up
            err_msg = (
                f"Môn {code_up} ({cname}) hiện không có lớp mở trong đợt ĐKMH này trên MyBK."
                if cat_hit is not None
                else f"Không tìm thấy mã môn {code_up} trên hệ thống ĐKMH MyBK."
            )
            return {
                "ok": False,
                "not_open_in_term": True,
                "error": err_msg,
                "course": course_detail,
            }
        return {"ok": True, "fetched": True, "course": course_detail}

    def remove_radar_rule(self, rule_id: str) -> dict[str, Any]:
        with self.lock:
            before = len(self.radar_explicit_rules)
            self.radar_explicit_rules = [
                r for r in self.radar_explicit_rules if r.rule_id != rule_id
            ]
            removed = len(self.radar_explicit_rules) < before
        self._sync_radar_subscription()
        return {"ok": True, "removed": removed, "radar": self.get_radar_snapshot()}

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
        cfg = SmartRubricWatchConfig(
            enabled=enabled,
            min_score_gain=min_score_gain,
            focus_pillar=focus_pillar,
            baseline_rank=baseline_rank,
            cooldown_seconds=cooldown_seconds,
            max_alerts_per_hour=max_alerts_per_hour,
        )
        with self.lock:
            self.radar_smart_config = cfg
            ws = self.workspace
            flt = self.last_filter
            overlay = self.catalog_overlay
            baseline = self._resolve_baseline_cluster_locked(baseline_rank)
        if enabled and ws is not None and baseline is not None:
            opps = discover_rubric_upgrade_targets(
                ws,
                flt,
                baseline,
                min_score_gain=min_score_gain,
                focus_pillar=focus_pillar,
                max_opportunities=10,
                catalog_overlay=overlay,
            )
            with self.lock:
                self.radar_opportunities = list(opps)
        self._sync_radar_subscription()
        return {"ok": True, "radar": self.get_radar_snapshot()}

    def set_radar_webhook(self, webhook_url: str, *, send_test: bool = False) -> dict[str, Any]:
        if self.public_demo:
            raise PublicDemoForbiddenError(
                "Chế độ Demo công khai chỉ đọc không hỗ trợ cấu hình Discord Webhook."
            )
        parsed = parse_discord_webhook(webhook_url)
        if parsed is None:
            raise ValueError(
                "Chỉ hỗ trợ link Discord Webhook hợp lệ (https://discord.com/api/webhooks/...)."
            )
        canonical = parsed[0]
        now = facade_override("hcmut_planner.webapp", "monotonic", monotonic)()
        can_send_test = False
        retry_after_s = 0
        with self.lock:
            self.radar_discord_webhook = canonical
            if send_test:
                elapsed = now - self.radar_last_webhook_test_at
                if (
                    self.radar_last_webhook_test_at > 0.0
                    and elapsed < _RADAR_WEBHOOK_TEST_COOLDOWN_SECONDS
                ):
                    retry_after_s = max(1, int(_RADAR_WEBHOOK_TEST_COOLDOWN_SECONDS - elapsed))
                else:
                    self.radar_last_webhook_test_at = now
                    can_send_test = True
        test_sent = False
        if can_send_test:
            sample = SeatAlertEvent(
                alert_id=f"test_{secrets.token_hex(4)}",
                kind="explicit_watch",
                course_code="CO2039",
                course_name="Kết nối thử BK Seat Radar",
                group="TEST01",
                registered=49,
                capacity=50,
                remaining=1,
                source="personal",
                triggered_at=_now_vn_iso(),
                title_vi="Đã kết nối BK Plan · Seat Radar!",
                detail_vi="Bạn sẽ nhận báo ngay khi môn theo dõi hoặc cơ hội nâng điểm Rubric v2 mở suất trống (100% chỉ đọc).",
            )
            test_sent = send_radar_discord_alert(canonical, sample)
        return {
            "ok": True,
            "test_sent": test_sent,
            "retry_after_s": retry_after_s,
            "radar": self.get_radar_snapshot(),
        }

    def remove_radar_webhook(self) -> dict[str, Any]:
        with self.lock:
            self.radar_discord_webhook = ""
        return {"ok": True, "radar": self.get_radar_snapshot()}

    def clear_radar_alerts(self) -> dict[str, Any]:
        with self.lock:
            self.radar_alerts.clear()
            self.radar_alert_seq += 1
            self.radar_alert_cond.notify_all()
        return {"ok": True, "radar": self.get_radar_snapshot()}

    def on_seat_snapshot_event(self, event: SeatSnapshotEvent) -> list[SeatAlertEvent]:
        """In-RAM seat-event evaluator invoked by SeatFeedHub (zero MyBK I/O)."""
        with self.lock:
            ws = self.workspace
            flt = self.last_filter
            rules = tuple(self.radar_explicit_rules)
            smart_cfg = self.radar_smart_config
            overlay = self.catalog_overlay
            baseline = self._resolve_baseline_cluster_locked(smart_cfg.baseline_rank)
            wh_url = self.radar_discord_webhook
            sid = self.radar_session_id
        if ws is None or (not rules and not smart_cfg.enabled):
            return []

        hub = self.seat_feed_hub
        candidate_alerts = evaluate_seat_event_for_session(
            event,
            workspace=ws,
            flt=flt,
            baseline_cluster=baseline,
            explicit_rules=rules,
            smart_config=smart_cfg,
            catalog_overlay=overlay,
        )
        if hub is not None:
            matched_groups = {al.group for al in candidate_alerts}
            for sec in event.sections:
                if sec.remaining <= 0 or sec.label not in matched_groups:
                    hub.record_group_closed(sid, event.course_code, sec.label)

        accepted: list[SeatAlertEvent] = []
        if candidate_alerts:
            # Prioritize richer rubric_upgrade alerts over plain explicit_watch for the same section
            candidate_alerts.sort(
                key=lambda al: (
                    0 if al.kind == "rubric_upgrade" else 1,
                    -(al.score_delta or 0.0),
                    al.course_code,
                    al.group,
                )
            )
            for al in candidate_alerts:
                if hub is not None and not hub.should_emit_alert(
                    sid,
                    al.course_code,
                    al.group,
                    cooldown_seconds=float(smart_cfg.cooldown_seconds),
                    max_alerts_per_hour=smart_cfg.max_alerts_per_hour,
                ):
                    continue
                accepted.append(al)

        # Always notify waiting SSE clients so the live seat ticker reflects every real-time count change.
        with self.lock:
            for al in accepted:
                self.radar_alerts.appendleft(al)
            self.radar_alert_seq += 1
            self.radar_alert_cond.notify_all()

        if wh_url and accepted:
            for al in accepted:
                dispatch_radar_discord_alert(wh_url, al, health_monitor=self.health_monitor)
        return accepted

    def trigger_personal_radar_refresh(self, codes: Sequence[str] = ()) -> dict[str, Any]:
        """Tier 3 personal watcher: refresh watched codes on student's own MyBK session (1x/30s)."""
        if self.public_demo:
            raise PublicDemoForbiddenError(
                "Chế độ Demo công khai chỉ đọc không hỗ trợ kiểm tra trực tiếp trên MyBK."
            )
        now = facade_override("hcmut_planner.webapp", "monotonic", monotonic)()
        explicit_request = bool([c for c in codes if str(c).strip()])
        expired_msg = ""
        with self.lock:
            ws = self.workspace
            if ws is None:
                raise ValueError("Chưa nạp dữ liệu lịch học.")
            if (
                self.radar_watch_active
                and self.radar_watch_expires_mono > 0.0
                and now >= self.radar_watch_expires_mono
            ):
                self.radar_watch_active = False
                self.radar_watch_expires_mono = 0.0
                self.radar_watch_expires_at = ""
                self.radar_watch_paused_reason = "Đã hết thời gian theo dõi tối đa bạn đặt."
                self.radar_alert_seq += 1
                self.radar_alert_cond.notify_all()
                expired_msg = self.radar_watch_paused_reason
            elif (
                self.radar_last_personal_refresh_at > 0.0
                and (now - self.radar_last_personal_refresh_at)
                < _RADAR_PERSONAL_REFRESH_COOLDOWN_SECONDS
            ):
                wait_s = max(
                    1,
                    int(
                        _RADAR_PERSONAL_REFRESH_COOLDOWN_SECONDS
                        - (now - self.radar_last_personal_refresh_at)
                    ),
                )
                return {
                    "ok": False,
                    "rate_limited": True,
                    "retry_after_s": wait_s,
                    "error": f"Vui lòng chờ {wait_s} giây trước khi kiểm tra lại.",
                }
            if not expired_msg:
                if explicit_request:
                    target_codes = [c.strip().upper() for c in codes if str(c).strip()][:6]
                else:
                    all_watched = sorted(self._watched_codes_locked())
                    if len(all_watched) <= 6:
                        target_codes = all_watched
                    else:
                        start = self.radar_refresh_cursor % len(all_watched)
                        target_codes = [
                            all_watched[(start + i) % len(all_watched)] for i in range(6)
                        ]
                        self.radar_refresh_cursor = (start + 6) % len(all_watched)
                if not target_codes:
                    raise ValueError(
                        "Chưa có môn nào trong danh sách theo dõi hoặc cơ hội nâng điểm."
                    )
                if not self.has_mybk_session() or not self.mybk_storage_state:
                    self.radar_watch_active = False
                    self.radar_watch_expires_mono = 0.0
                    self.radar_watch_expires_at = ""
                    self.radar_watch_paused_reason = "Phiên MyBK chưa đăng nhập hoặc đã hết hạn."
                    return {
                        "ok": False,
                        "needs_login": True,
                        "error": "Cần đăng nhập phiên MyBK đang hoạt động để tự kiểm tra sĩ số.",
                    }
                storage_snap = copy.deepcopy(self.mybk_storage_state)
                auth_gen = self._auth_generation
                dot_hint = ws.dot_dk_name or ""

        if expired_msg:
            return {
                "ok": False,
                "expired": True,
                "error": expired_msg,
                "radar": self.get_radar_snapshot(),
            }

        hub = self.seat_feed_hub
        # On automatic ticks, skip MyBK call for courses already refreshed via Crowd/Observer <= 20s ago.
        codes_to_fetch = list(target_codes)
        skipped_crowd: list[str] = []
        if not explicit_request and hub is not None:
            stale_codes: list[str] = []
            for cu in target_codes:
                if hub.cache.is_fresh(
                    cu,
                    dot_id=dot_hint,
                    term=ws.term,
                    max_age_seconds=_RADAR_CROWD_FRESH_SKIP_SECONDS,
                ):
                    skipped_crowd.append(cu)
                else:
                    stale_codes.append(cu)
            codes_to_fetch = stale_codes

        with self.lock:
            self.radar_last_personal_refresh_at = now
            if not codes_to_fetch:
                self.radar_watch_polls += 1
                self.radar_watch_last_poll_at = _now_vn_iso()
                self.radar_alert_seq += 1
                self.radar_alert_cond.notify_all()
        if not codes_to_fetch:
            return {
                "ok": True,
                "refreshed_codes": [],
                "crowd_reused_codes": skipped_crowd,
                "radar": self.get_radar_snapshot(),
            }

        fresh_box: dict[str, Any] = {}
        published_via_hook: set[str] = set()
        extra_kw: dict[str, Any] = {
            "storage_state": storage_snap,
            "target_dot_hint": dot_hint,
            "session_out": fresh_box,
        }
        fetch_fn = facade_override(
            "hcmut_planner.webapp",
            "quick_fetch_extra_courses_via_http",
            quick_fetch_extra_courses_via_http,
        )
        if _fn_accepts_kwarg(fetch_fn, "mybk_health"):
            extra_kw["mybk_health"] = self._current_mybk_health_status()
        if hub is not None and _fn_accepts_kwarg(fetch_fn, "on_public_seats"):

            def _emit_personal(
                dot_id: str, term_s: str, code_s: str, secs_t: tuple[WorkspaceSection, ...]
            ) -> None:
                published_via_hook.add(code_s.strip().upper())
                hub.publish_public_sections(dot_id, term_s, code_s, secs_t, source="personal")

            extra_kw["on_public_seats"] = _emit_personal

        try:
            if self.scan_queue is not None:
                ticket = self.scan_queue.acquire()
                try:
                    updated_ws = fetch_fn(ws, codes_to_fetch, **extra_kw)
                finally:
                    self.scan_queue.release(ticket)
            elif self.scan_semaphore is not None:
                with self.scan_semaphore:
                    updated_ws = fetch_fn(ws, codes_to_fetch, **extra_kw)
            else:
                updated_ws = fetch_fn(ws, codes_to_fetch, **extra_kw)
        except QueueFullError as exc:
            return {
                "ok": False,
                "rate_limited": True,
                "retry_after_s": 10,
                "error": str(exc),
                "radar": self.get_radar_snapshot(),
            }
        except HTTPError as exc:
            http_code = int(getattr(exc, "code", 0) or 0)
            msg = _format_scan_worker_error(exc)
            is_auth_err = http_code in {401, 403}
            is_rate_err = http_code == 429
            if is_auth_err or is_rate_err:
                with self.lock:
                    self.radar_watch_active = False
                    self.radar_watch_expires_mono = 0.0
                    self.radar_watch_expires_at = ""
                    self.radar_watch_paused_reason = msg
                    self.radar_alert_seq += 1
                    self.radar_alert_cond.notify_all()
            return {
                "ok": False,
                "session_expired": is_auth_err,
                "rate_limited": is_rate_err,
                "retry_after_s": 60 if is_rate_err else 0,
                "error": msg,
                "radar": self.get_radar_snapshot(),
            }
        except (URLError, TimeoutError, RuntimeError, OSError, ValueError) as exc:
            msg = _format_scan_worker_error(exc)
            low_msg = msg.lower()
            is_auth_err = any(
                tok in low_msg
                for tok in ("hết hạn", "đăng nhập lại", "session", "sso", "401", "403")
            )
            is_rate_err = any(
                tok in low_msg for tok in ("429", "quá tải", "challenge", "rate limit", "tạm đóng")
            )
            if is_auth_err or is_rate_err:
                with self.lock:
                    self.radar_watch_active = False
                    self.radar_watch_expires_mono = 0.0
                    self.radar_watch_expires_at = ""
                    self.radar_watch_paused_reason = msg
                    self.radar_alert_seq += 1
                    self.radar_alert_cond.notify_all()
            return {
                "ok": False,
                "session_expired": is_auth_err,
                "rate_limited": is_rate_err,
                "retry_after_s": 60 if is_rate_err else 0,
                "error": msg,
                "radar": self.get_radar_snapshot(),
            }

        finished_at = facade_override("hcmut_planner.webapp", "monotonic", monotonic)()
        fetched_set = set(codes_to_fetch)
        found_codes_in_fetch = {
            s.code.strip().upper()
            for s in updated_ws.sections
            if s.code.strip().upper() in fetched_set
        }
        not_open_codes = [
            cu
            for cu in codes_to_fetch
            if cu not in found_codes_in_fetch
            and (hub is None or hub.cache.get(cu, dot_id=dot_hint, term=updated_ws.term) is None)
        ]
        with self.lock:
            if self._auth_generation == auth_gen:
                if fresh_box.get("cookies"):
                    self.mybk_storage_state = fresh_box
                    self.mybk_session_updated_at = finished_at
                for cu_ok in found_codes_in_fetch:
                    self.radar_unavailable_courses.discard(cu_ok)
                for cu_missing in not_open_codes:
                    self.radar_unavailable_courses.add(cu_missing)
                # Keep RAM workspace section seat counts synchronized with live MyBK results.
                if self.workspace is not None:
                    cur_ws = self.workspace
                    new_secs_for_fetched = [
                        s for s in updated_ws.sections if s.code.strip().upper() in fetched_set
                    ]
                    if new_secs_for_fetched:
                        kept_secs = [
                            s for s in cur_ws.sections if s.code.strip().upper() not in fetched_set
                        ]
                        cur_course_codes = {c.code.strip().upper() for c in cur_ws.courses}
                        extra_courses = [
                            c
                            for c in updated_ws.courses
                            if c.code.strip().upper() in fetched_set
                            and c.code.strip().upper() not in cur_course_codes
                        ]
                        self.workspace = cur_ws.model_copy(
                            update={
                                "courses": (*cur_ws.courses, *extra_courses),
                                "sections": (*kept_secs, *new_secs_for_fetched),
                            }
                        )
                        self.workspace_version += 1
            self.radar_watch_polls += 1
            self.radar_watch_last_poll_at = _now_vn_iso()
            self.radar_alert_seq += 1
            self.radar_alert_cond.notify_all()

        if hub is not None:
            secs_by_c: dict[str, list[WorkspaceSection]] = {}
            target_set = fetched_set - published_via_hook
            if target_set:
                for s in updated_ws.sections:
                    cu = s.code.upper()
                    if cu in target_set:
                        secs_by_c.setdefault(cu, []).append(s)
                for cu, s_list in secs_by_c.items():
                    hub.publish_public_sections(
                        updated_ws.dot_dk_name or "",
                        updated_ws.term,
                        cu,
                        s_list,
                        source="personal",
                    )
        return {
            "ok": True,
            "refreshed_codes": codes_to_fetch,
            "crowd_reused_codes": skipped_crowd,
            "not_open_codes": not_open_codes,
            "radar": self.get_radar_snapshot(),
        }

    def logout_mybk(self) -> None:
        with self.lock:
            self._auth_generation += 1
            self.mybk_storage_state = None
            self.mybk_session_updated_at = None
            self.student_name = ""
            self.scan_progress.student_name = ""
            self.last_ping_at = 0.0
            self._ctdt_tkb_cache = None
            self._last_username_norm = ""
            self.radar_watch_active = False
            self.radar_watch_expires_mono = 0.0
            self.radar_watch_expires_at = ""
            self.radar_watch_paused_reason = ""
            self.radar_alert_seq += 1
            self.radar_alert_cond.notify_all()

    def ping_mybk_session(self, *, min_interval_seconds: float = 60.0) -> dict[str, Any]:
        now = facade_override("hcmut_planner.webapp", "monotonic", monotonic)()
        with self.lock:
            if not self.has_mybk_session():
                self.mybk_storage_state = None
                self.mybk_session_updated_at = None
                self.student_name = ""
                self.scan_progress.student_name = ""
                return {
                    "ok": True,
                    "has_mybk_session": False,
                    "refreshed": False,
                    "mybk_session_age_seconds": None,
                }
            if self.scan_status == "running":
                return {
                    "ok": True,
                    "has_mybk_session": True,
                    "refreshed": False,
                    "mybk_session_age_seconds": self.mybk_session_age_seconds(),
                }
            if self.last_ping_at > 0.0 and (now - self.last_ping_at) < min_interval_seconds:
                return {
                    "ok": True,
                    "has_mybk_session": True,
                    "refreshed": False,
                    "mybk_session_age_seconds": self.mybk_session_age_seconds(),
                }
            storage_snapshot = self.mybk_storage_state
            auth_gen = self._auth_generation
            self.last_ping_at = now

        status, updated_state = facade_override(
            "hcmut_planner.webapp", "ping_mybk_session_readonly", ping_mybk_session_readonly
        )(storage_snapshot)
        finished_at = facade_override("hcmut_planner.webapp", "monotonic", monotonic)()
        with self.lock:
            if self._auth_generation == auth_gen and self.mybk_storage_state is storage_snapshot:
                if status == "alive" and updated_state is not None:
                    self.mybk_storage_state = updated_state
                    self.mybk_session_updated_at = finished_at
                elif status == "expired":
                    self.mybk_storage_state = None
                    self.mybk_session_updated_at = None
                    self.student_name = ""
                    self.scan_progress.student_name = ""
            has_sess = self.has_mybk_session()
            age = self.mybk_session_age_seconds()
        return {
            "ok": True,
            "has_mybk_session": has_sess,
            "refreshed": status == "alive" and has_sess,
            "mybk_session_age_seconds": age,
        }

    def run_solve(self, flt: InteractiveFilter) -> dict[str, Any]:
        eff_flt = self._clamp_filter_for_mode(flt)
        with self.lock:
            if self.workspace is None:
                raise ValueError("Chưa nạp dữ liệu MyBK.")
            ws = self.workspace
            overlay = self.catalog_overlay
            ws_ver = self.workspace_version
            filter_changed = eff_flt != self.last_filter
            self.last_filter = eff_flt
        res = self._solve_with_gate_and_memo(ws, eff_flt, overlay, ws_ver)
        smart_to_refresh: tuple[SmartRubricWatchConfig, dict[str, Any]] | None = None
        should_sync_sub = False
        with self.lock:
            if self.workspace_version == ws_ver:
                self.last_result = res
                if filter_changed:
                    if self.radar_opportunities:
                        self.radar_opportunities.clear()
                        should_sync_sub = True
                    if self.radar_smart_config.enabled:
                        base_cl = self._resolve_baseline_cluster_locked(
                            self.radar_smart_config.baseline_rank
                        )
                        if base_cl is not None:
                            smart_to_refresh = (self.radar_smart_config, base_cl)
                        should_sync_sub = True
        if smart_to_refresh is not None:
            scfg, base_cl = smart_to_refresh
            refreshed_opps = discover_rubric_upgrade_targets(
                ws,
                eff_flt,
                base_cl,
                min_score_gain=scfg.min_score_gain,
                focus_pillar=scfg.focus_pillar,
                max_opportunities=10,
                catalog_overlay=overlay,
            )
            with self.lock:
                if self.workspace_version == ws_ver and self.last_filter == eff_flt:
                    self.radar_opportunities = list(refreshed_opps)
        if should_sync_sub:
            self._sync_radar_subscription()
        return res

    def check_roadmap_sat_candidates(
        self,
        codes: list[str],
        flt: InteractiveFilter | None = None,
    ) -> dict[str, Any]:
        """Probe CP-SAT feasibility for adding each candidate course to the current filter."""
        with self.lock:
            if self.workspace is None:
                raise ValueError("Chưa nạp dữ liệu MyBK.")
            ws = self.workspace
            overlay = self.catalog_overlay
            base_flt = self._clamp_filter_for_mode(flt or self.last_filter)
            gate = self.solve_gate

        credits_map: dict[str, int] = {
            c.code.strip().upper(): int(c.credits or 0) for c in ws.courses
        }

        def _probe_once(probe_flt: InteractiveFilter) -> dict[str, Any]:
            if gate is not None:
                with gate.slot():
                    return facade_override(
                        "hcmut_planner.webapp", "solve_interactive", solve_interactive
                    )(ws, probe_flt, catalog_overlay=overlay)
            return facade_override("hcmut_planner.webapp", "solve_interactive", solve_interactive)(
                ws, probe_flt, catalog_overlay=overlay
            )

        def _extract_match(res: dict[str, Any], target_code: str) -> dict[str, Any] | None:
            clusters = res.get("clusters") or []
            if not clusters:
                return None
            top = clusters[0]
            group = ""
            schedule = ""
            seats = ""
            for st in top.get("steps") or ():
                if str(st.get("code") or "").strip().upper() == target_code:
                    group = str(st.get("to_group") or st.get("group") or "").strip()
                    schedule = str(st.get("schedule") or "").strip()
                    seats = str(st.get("seats") or "").strip()
                    break
            return {
                "plans_count": len(clusters),
                "total_credits": int(top.get("total_credits") or 0),
                "score": float(top.get("score") or 0.0),
                "group": group,
                "schedule": schedule,
                "seats": seats,
            }

        items: dict[str, dict[str, Any]] = {}
        for raw_code in codes:
            code = str(raw_code).strip().upper()
            if not code or code in items:
                continue
            pinned = tuple(dict.fromkeys((*base_flt.pinned_codes, code)))
            excluded = tuple(c for c in base_flt.excluded_codes if c.strip().upper() != code)
            probe_flt = base_flt.model_copy(
                update={
                    "pinned_codes": pinned,
                    "excluded_codes": excluded,
                    "max_clusters": 5,
                    "time_limit_seconds": 1.0,
                }
            )
            res = _probe_once(probe_flt)
            matched = _extract_match(res, code)
            if matched is not None:
                items[code] = {
                    "code": code,
                    "feasible": True,
                    "needs_cap_raise": False,
                    "needed_max_credits": base_flt.max_credits,
                    **matched,
                }
                continue

            # Retry once with raised max_credits to distinguish credit-cap vs time-clash UNSAT
            course_cr = max(1, credits_map.get(code, 3))
            raised_cap = min(30, max(base_flt.max_credits + course_cr, base_flt.min_credits))
            if raised_cap > base_flt.max_credits:
                cap_flt = probe_flt.model_copy(update={"max_credits": raised_cap})
                cap_res = _probe_once(cap_flt)
                cap_match = _extract_match(cap_res, code)
                if cap_match is not None:
                    needed = max(base_flt.max_credits + 1, int(cap_match["total_credits"]))
                    items[code] = {
                        "code": code,
                        "feasible": True,
                        "needs_cap_raise": True,
                        "needed_max_credits": min(30, needed),
                        **cap_match,
                    }
                    continue

            items[code] = {
                "code": code,
                "feasible": False,
                "needs_cap_raise": False,
                "needed_max_credits": base_flt.max_credits,
                "reason": "Trùng lịch hoặc không thỏa ràng buộc lọc hiện tại",
            }

        return {"ok": True, "results": items}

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
        if self.cloud_mode and mode == "interactive":
            raise ValueError(
                "Trên bản web trực tuyến, vui lòng dùng chế độ Nhập trực tiếp (trình duyệt chạy nền bảo mật)."
            )
        eff_headless = True if self.cloud_mode else headless
        eff_user_norm = _normalize_hcmut_username(username) if mode == "credentials" else ""
        extra_codes_snap = tuple(_sanitize_extra_course_codes(extra_codes, max_items=20))
        busy_slots_snap = tuple(custom_busy_slots[:60])
        with self.lock:
            if self.scan_status == "running":
                raise ValueError("Đang có phiên quét MyBK chạy nền; vui lòng chờ hoàn tất.")
            saved_storage_state = self.mybk_storage_state if mode == "session" else None
            if mode == "session" and not has_valid_mybk_cookies(saved_storage_state):
                self.mybk_storage_state = None
                self.mybk_session_updated_at = None
                self.student_name = ""
                self.scan_progress.student_name = ""
                self._ctdt_tkb_cache = None
                self._last_username_norm = ""
                raise ValueError(
                    "SESSION_EXPIRED: Phiên MyBK đã hết hạn hoặc chưa đăng nhập, vui lòng đăng nhập lại."
                )
            if mode == "interactive":
                # Anonymous interactive login has no stable username key; never reuse another user's cache.
                self._ctdt_tkb_cache = None
                self._last_username_norm = ""
            elif mode == "credentials" and eff_user_norm != self._last_username_norm:
                self._ctdt_tkb_cache = None
            elif mode == "session":
                eff_user_norm = self._last_username_norm

            same_live_user = (
                not tkb_only
                and not only_codes
                and self.workspace is not None
                and self.workspace.scan_audit is not None
                and str(self.workspace.scan_audit.source_mode or "").startswith("mybk_")
                and (
                    mode == "session"
                    or (
                        mode == "credentials"
                        and bool(eff_user_norm)
                        and eff_user_norm == self._last_username_norm
                    )
                )
            )
            if same_live_user and self.workspace is not None:
                ws_sec_codes = {s.code.strip().upper() for s in self.workspace.sections}
                ws_passed_codes: set[str] = set()
                for g_item in self.workspace.grades:
                    canon_lt = canonicalize_mybk_grade_letter(g_item.letter) or ""
                    if canon_lt in {"A+", "A", "B+", "B", "C+", "C", "D+", "D", "MT", "DT"} or (
                        not canon_lt and g_item.score is not None and g_item.score >= 4.0
                    ):
                        ws_passed_codes.add(g_item.code.strip().upper())
                carried_outside = [
                    c.code.strip().upper()
                    for c in self.workspace.courses
                    if c.outside_ctdt
                    and c.code.strip().upper() in ws_sec_codes
                    and c.code.strip().upper() not in ws_passed_codes
                ]
                if carried_outside:
                    extra_codes_snap = tuple(
                        _sanitize_extra_course_codes(
                            (*extra_codes_snap, *carried_outside), max_items=20
                        )
                    )

            cached_ctdt_tkb: tuple[dict[str, Any], dict[str, Any], str] | None = None
            if (
                not tkb_only
                and eff_user_norm
                and self._ctdt_tkb_cache is not None
                and self._ctdt_tkb_cache[0] == eff_user_norm
                and (
                    facade_override("hcmut_planner.webapp", "monotonic", monotonic)()
                    - self._ctdt_tkb_cache[1]
                )
                < _CTDT_TKB_SESSION_CACHE_TTL_SECONDS
            ):
                cached_ctdt_tkb = (
                    copy.deepcopy(self._ctdt_tkb_cache[2]),
                    copy.deepcopy(self._ctdt_tkb_cache[3]),
                    self._ctdt_tkb_cache[4],
                )

            existing_ws = self.workspace if (only_codes or tkb_only) else None
            existing_flt = self.last_filter if (only_codes or tkb_only) else None
            auth_gen = self._auth_generation
            self.scan_status = "running"
            self.scan_error = ""
            self.scan_progress = ScanProgress(
                stage="starting",
                percent=2,
                message="Đang chuẩn bị phiên quét chỉ đọc...",
                student_name=self.student_name,
            )
            self._notify_scan_event_locked()
            queue = self.scan_queue
            sem = self.scan_semaphore if queue is None else None

        def _on_queue_update(pos: int, total: int, eta: int) -> None:
            with self.lock:
                if self.scan_status != "running" or self._auth_generation != auth_gen:
                    return
                self.scan_progress = ScanProgress(
                    stage="queued",
                    percent=3,
                    message=f"Đang xếp hàng quét MyBK (lượt #{pos}/{total}, dự kiến ~{eta}s)...",
                    student_name=self.student_name,
                    queue_position=pos,
                    queue_total=total,
                    queue_eta_seconds=eta,
                )
                self._notify_scan_event_locked()

        ticket: _ScanTicket | None = None
        if queue is not None:
            try:
                ticket, q_pos, q_total, q_eta = queue.reserve(on_queue_update=_on_queue_update)
            except QueueFullError:
                with self.lock:
                    self.scan_status = "idle"
                    self.scan_progress = ScanProgress(student_name=self.student_name)
                    self._notify_scan_event_locked()
                raise
            if q_pos > 0:
                _on_queue_update(q_pos, q_total, q_eta)

        def _worker(u: str, p: str) -> None:
            acquired_sem = False
            slot_released = False
            fresh_session_box: dict[str, Any] = {}
            ctdt_tkb_box: dict[str, Any] = {}
            scan_kwargs: dict[str, Any] = {}

            def _release_scan_slot() -> None:
                nonlocal slot_released
                if slot_released:
                    return
                slot_released = True
                if queue is not None and ticket is not None:
                    queue.release(ticket)
                elif acquired_sem and sem is not None:
                    sem.release()

            try:

                def _on_prog(pr: ScanProgress) -> None:
                    with self.lock:
                        if self._auth_generation != auth_gen:
                            return
                        if pr.student_name:
                            self.student_name = pr.student_name
                        eff_name = pr.student_name or self.student_name
                        # Cap network-scan progress at 90% until CP-SAT solve finishes.
                        eff_stage = pr.stage
                        eff_pct = pr.percent
                        if eff_stage == "done":
                            eff_stage = "solving"
                            eff_pct = 92
                        self.scan_progress = ScanProgress(
                            stage=eff_stage,
                            percent=eff_pct,
                            message=pr.message,
                            allowed_requests=pr.allowed_requests,
                            blocked_requests=pr.blocked_requests,
                            blocked_urls=list(pr.blocked_urls),
                            student_name=eff_name,
                            queue_position=pr.queue_position,
                            queue_total=pr.queue_total,
                            queue_eta_seconds=pr.queue_eta_seconds,
                            partial_failed_codes=list(pr.partial_failed_codes),
                        )
                        self._notify_scan_event_locked()

                if queue is not None and ticket is not None:
                    if not ticket.granted:
                        queue.wait_for_slot(ticket)
                elif sem is not None:
                    if not sem.acquire(blocking=False):
                        with self.lock:
                            if self._auth_generation == auth_gen:
                                self.scan_progress = ScanProgress(
                                    stage="queued",
                                    percent=3,
                                    message="Đang chờ lượt quét (hệ thống đang phục vụ 1 phiên khác)...",
                                    student_name=self.student_name,
                                )
                                self._notify_scan_event_locked()
                        sem.acquire()
                    acquired_sem = True

                with self.lock:
                    if self._auth_generation != auth_gen:
                        self.scan_status = "idle"
                        self.scan_error = ""
                        self.scan_progress = ScanProgress()
                        self._notify_scan_event_locked()
                        return

                scan_kwargs.update(
                    {
                        "mode": mode,
                        "username": u,
                        "password": p,
                        "headless": eff_headless,
                        "root_dir": self.root_dir,
                        "target_dot_hint": target_dot_hint,
                        "only_codes": only_codes,
                        "existing_workspace": existing_ws,
                        "storage_state": saved_storage_state,
                        "session_out": fresh_session_box,
                        "progress_cb": _on_prog,
                        "tkb_only": tkb_only,
                    }
                )
                if _scan_fn_accepts_ctdt_cache(
                    facade_override(
                        "hcmut_planner.webapp", "scan_mybk_readonly", scan_mybk_readonly
                    )
                ):
                    scan_kwargs["cached_ctdt_tkb"] = cached_ctdt_tkb
                    scan_kwargs["ctdt_tkb_out"] = ctdt_tkb_box
                if _scan_fn_accepts_extra_codes(
                    facade_override(
                        "hcmut_planner.webapp", "scan_mybk_readonly", scan_mybk_readonly
                    )
                ):
                    scan_kwargs["extra_codes"] = extra_codes_snap
                if _fn_accepts_kwarg(
                    facade_override(
                        "hcmut_planner.webapp", "scan_mybk_readonly", scan_mybk_readonly
                    ),
                    "mybk_health",
                ):
                    scan_kwargs["mybk_health"] = self._current_mybk_health_status()
                if self.seat_feed_hub is not None and _fn_accepts_kwarg(
                    facade_override(
                        "hcmut_planner.webapp", "scan_mybk_readonly", scan_mybk_readonly
                    ),
                    "on_public_seats",
                ):
                    hub_scan_ref = self.seat_feed_hub
                    scan_kwargs["on_public_seats"] = lambda dot_id, term_s, code_s, secs_t: (
                        hub_scan_ref.publish_public_sections(
                            dot_id, term_s, code_s, secs_t, source="crowd"
                        )
                    )

                try:
                    ws = facade_override(
                        "hcmut_planner.webapp", "scan_mybk_readonly", scan_mybk_readonly
                    )(**scan_kwargs)
                finally:
                    scan_kwargs.clear()
                    u = ""
                    p = ""

                # Decouple FifoScanQueue BEFORE CPU-bound CP-SAT solve so waiting users start scraping immediately!
                _release_scan_slot()

                with self.lock:
                    if self._auth_generation != auth_gen:
                        self.scan_status = "idle"
                        self.scan_error = ""
                        self.scan_progress = ScanProgress()
                        self._notify_scan_event_locked()
                        return
                    if (
                        eff_user_norm
                        and ctdt_tkb_box
                        and "ctdt_data" in ctdt_tkb_box
                        and "tkb_data" in ctdt_tkb_box
                    ):
                        self._ctdt_tkb_cache = (
                            eff_user_norm,
                            facade_override("hcmut_planner.webapp", "monotonic", monotonic)(),
                            copy.deepcopy(ctdt_tkb_box["ctdt_data"]),
                            copy.deepcopy(ctdt_tkb_box["tkb_data"]),
                            str(ctdt_tkb_box.get("diag_note") or ""),
                        )
                    if mode == "credentials" and eff_user_norm:
                        self._last_username_norm = eff_user_norm
                    self.scan_progress = ScanProgress(
                        stage="solving",
                        percent=92,
                        message="Đang tối ưu lịch học...",
                        allowed_requests=self.scan_progress.allowed_requests,
                        blocked_requests=self.scan_progress.blocked_requests,
                        blocked_urls=list(self.scan_progress.blocked_urls),
                        student_name=self.scan_progress.student_name or self.student_name,
                        partial_failed_codes=list(self.scan_progress.partial_failed_codes),
                    )
                    self._notify_scan_event_locked()

                if existing_ws is not None and existing_flt is not None:
                    flt_updates: dict[str, Any] = {}
                    if busy_slots_snap:
                        flt_updates["custom_busy_slots"] = busy_slots_snap
                    refreshed_d1_credits = _workspace_d1_credits(ws)
                    if refreshed_d1_credits > existing_flt.max_credits:
                        flt_updates["max_credits"] = min(30, refreshed_d1_credits)
                    eff_flt = (
                        existing_flt.model_copy(update=flt_updates) if flt_updates else existing_flt
                    )
                    with self.lock:
                        if self._auth_generation != auth_gen:
                            self.scan_status = "idle"
                            self.scan_error = ""
                            self.scan_progress = ScanProgress()
                            self._notify_scan_event_locked()
                            return
                        self.workspace = ws
                        self._orig_program_meta = None
                        self._orig_courses = None
                        self.workspace_version += 1
                        ws_ver = self.workspace_version
                        self._clear_memos_locked()
                        self.last_filter = eff_flt
                        if fresh_session_box:
                            self.mybk_storage_state = fresh_session_box
                            self.mybk_session_updated_at = facade_override(
                                "hcmut_planner.webapp", "monotonic", monotonic
                            )()
                        if not self.is_ephemeral:
                            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
                            self.cache_path.write_text(
                                ws.model_dump_json(indent=2), encoding="utf-8"
                            )
                        overlay_snap = self.catalog_overlay
                    res = self._solve_with_gate_and_memo(ws, eff_flt, overlay_snap, ws_ver)
                    with self.lock:
                        if self._auth_generation != auth_gen:
                            self.scan_status = "idle"
                            self.scan_error = ""
                            self.scan_progress = ScanProgress()
                            self._notify_scan_event_locked()
                            return
                        if self.workspace_version == ws_ver:
                            self.last_result = res
                        self.scan_progress.stage = "done"
                        self.scan_progress.percent = 100
                        self.scan_status = "done"
                        self._notify_scan_event_locked()
                else:
                    self.load_workspace(
                        ws,
                        save_cache=not self.is_ephemeral,
                        custom_busy_slots=busy_slots_snap,
                        expected_auth_gen=auth_gen,
                    )
                    with self.lock:
                        if self._auth_generation != auth_gen:
                            self.scan_status = "idle"
                            self.scan_error = ""
                            self.scan_progress = ScanProgress()
                            self._notify_scan_event_locked()
                            return
                        if fresh_session_box:
                            self.mybk_storage_state = fresh_session_box
                            self.mybk_session_updated_at = facade_override(
                                "hcmut_planner.webapp", "monotonic", monotonic
                            )()
                        self.scan_progress.stage = "done"
                        self.scan_progress.percent = 100
                        self.scan_status = "done"
                        self._notify_scan_event_locked()
            except Exception as exc:
                scan_kwargs.clear()
                u = ""
                p = ""
                is_expected_err = isinstance(
                    exc, (ValueError, RuntimeError, OSError)
                ) or _is_playwright_error(exc)
                if not is_expected_err:
                    logger.exception("Unexpected error in MyBK scan worker")
                    err_msg = (
                        "Quét MyBK gặp sự cố kết nối hoặc xử lý không mong muốn. "
                        "Vui lòng thử quét lại."
                    )
                else:
                    err_msg = _format_scan_worker_error(exc)
                with self.lock:
                    if self._auth_generation != auth_gen:
                        self.scan_status = "idle"
                        self.scan_error = ""
                        self.scan_progress = ScanProgress()
                        self._notify_scan_event_locked()
                        return
                    if "SESSION_EXPIRED" in str(exc):
                        self.mybk_storage_state = None
                        self.mybk_session_updated_at = None
                        self.student_name = ""
                        self.scan_progress.student_name = ""
                        self._ctdt_tkb_cache = None
                        self._last_username_norm = ""
                    else:
                        if fresh_session_box and has_valid_mybk_cookies(fresh_session_box):
                            self.mybk_storage_state = fresh_session_box
                            self.mybk_session_updated_at = facade_override(
                                "hcmut_planner.webapp", "monotonic", monotonic
                            )()
                        if (
                            eff_user_norm
                            and ctdt_tkb_box
                            and "ctdt_data" in ctdt_tkb_box
                            and "tkb_data" in ctdt_tkb_box
                        ):
                            self._ctdt_tkb_cache = (
                                eff_user_norm,
                                facade_override("hcmut_planner.webapp", "monotonic", monotonic)(),
                                copy.deepcopy(ctdt_tkb_box["ctdt_data"]),
                                copy.deepcopy(ctdt_tkb_box["tkb_data"]),
                                str(ctdt_tkb_box.get("diag_note") or ""),
                            )
                        if mode == "credentials" and eff_user_norm:
                            self._last_username_norm = eff_user_norm
                    self.scan_status = "error"
                    self.scan_error = err_msg
                    self._notify_scan_event_locked()
            finally:
                scan_kwargs.clear()
                u = ""
                p = ""
                _release_scan_slot()

        thread = threading.Thread(target=_worker, args=(username, password), daemon=True)
        username = ""
        password = ""
        try:
            thread.start()
        except Exception:
            if queue is not None and ticket is not None:
                queue.release(ticket)
            with self.lock:
                self.scan_status = "error"
                self.scan_error = "Không thể khởi chạy tiến trình quét nền. Vui lòng thử lại."
                self._notify_scan_event_locked()
            raise


def _load_demo_workspace() -> WorkspaceData:
    snap = Snapshot.model_validate_json(files("hcmut_planner").joinpath("demo.json").read_bytes())
    return workspace_from_snapshot(snap, "demo")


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
        self._demo_template: tuple[WorkspaceData, InteractiveFilter, dict[str, Any]] | None = None
        if self.public_demo:
            if demo_template is not None:
                self._demo_template = (
                    copy.deepcopy(demo_template[0]),
                    copy.deepcopy(demo_template[1]),
                    copy.deepcopy(demo_template[2]),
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
                    copy.deepcopy(seed_state.workspace),
                    copy.deepcopy(seed_state.last_filter),
                    copy.deepcopy(seed_res),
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
            st.workspace = copy.deepcopy(tmpl_ws)
            st.workspace_version = 1
            st.default_prefixes = tuple(tmpl_flt.allowed_prefixes)
            st.last_filter = copy.deepcopy(tmpl_flt)
            st.last_result = copy.deepcopy(tmpl_res)
        return st

    def _cleanup_evicted_states(self, evicted_states: Sequence[AppState]) -> None:
        """Unregister radar subscriptions and wake SSE streams outside SessionManager._lock."""
        for st in evicted_states:
            if self.seat_feed_hub is not None:
                try:
                    self.seat_feed_hub.unregister_session(st.radar_session_id)
                except Exception:
                    logger.debug("SeatFeedHub unregister failed on session cleanup", exc_info=True)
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
        now = facade_override("hcmut_planner.webapp", "monotonic", monotonic)()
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
        now = facade_override("hcmut_planner.webapp", "monotonic", monotonic)()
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

        # Construct & deepcopy outside self._lock so public_demo never blocks the global lock.
        new_st = self._new_state()
        new_sid = secrets.token_urlsafe(24)
        now_insert = facade_override("hcmut_planner.webapp", "monotonic", monotonic)()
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
        now = facade_override("hcmut_planner.webapp", "monotonic", monotonic)()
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
        now = facade_override("hcmut_planner.webapp", "monotonic", monotonic)()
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
            expired, evicted_states = self._evict_expired_locked(
                facade_override("hcmut_planner.webapp", "monotonic", monotonic)()
            )
            count = len(self.sessions)
        self._cleanup_evicted_states(evicted_states)
        self._notify_evicted(expired)
        return count


def _build_calendar_bundle_for_state(
    cur_state: AppState, req: CalendarExportRequest
) -> dict[str, Any]:
    """Resolve schedule source + DKMH window for calendar preview and .ics export."""
    with cur_state.lock:
        ws = cur_state.workspace

    needs_plan_variant = req.source in {"plan", "dkmh_window"} or bool(req.include_dkmh_window)
    chosen_plan, resolved_var_idx = cur_state.resolve_plan_variant(
        req.rank,
        req.variant_index if needs_plan_variant else 1,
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
        term_str = req.semester or (ws.term if ws is not None else "HK262")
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
    bundle["selected_variant_index"] = resolved_var_idx if isinstance(chosen_plan, dict) else None
    return bundle

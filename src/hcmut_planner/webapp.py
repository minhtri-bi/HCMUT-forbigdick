"""Localhost-only interactive web app server for HCMUT DKMH Planner.

Uses Python's standard library ``ThreadingHTTPServer`` (zero extra dependencies),
binds strictly to ``127.0.0.1``, enforces a random per-session CSRF token on all
POST mutations, never logs or writes MyBK credentials to disk, and serves the
interactive CP-SAT planning workbench.
"""

from __future__ import annotations

import json
import logging
import os
import secrets
import threading
import webbrowser
from dataclasses import dataclass, field
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path
from time import monotonic
from typing import Any, Literal, Self
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from pydantic import BaseModel, ConfigDict, Field, StrictBool, ValidationError, model_validator

logger = logging.getLogger(__name__)

from .calendar_export import (
    TkbCalendarRow,
    build_calendar_export_bundle,
    build_dkmh_window_event,
    format_ical_calendar,
    parse_bkalendar_paste,
    parse_semester_number,
    rows_from_selected_plan,
    safe_ics_filename,
)
from .curriculum_catalog import (
    build_demo_workspace_for_program,
    check_hcmut_page_updates,
    empty_overlay,
    fetch_and_ingest_hcmut_updates,
    get_program_by_id,
    list_faculties_and_programs,
    load_local_overlay,
    match_program_for_workspace,
    save_local_overlay,
)
from .hcmut_rules import (
    HCMUT_CLASS_PREFIXES,
    detect_class_prefix_from_progress,
    summarize_workspace_prefixes,
)
from .models import Snapshot
from .mybk_scanner import (
    ScanProgress,
    _is_playwright_error,
    has_valid_mybk_cookies,
    ping_mybk_session_readonly,
    scan_mybk_readonly,
)
from .planner_advanced import (
    InteractiveFilter,
    WorkspaceData,
    export_clusters_csv,
    export_plan_detail_csv,
    solve_interactive,
    workspace_from_snapshot,
)

_WEB_DIR = Path(__file__).resolve().parent / "web"
DEFAULT_GOOGLE_OAUTH_CLIENT_ID = (
    "86874240427-hol3472kru3o8jjr02do37mbmvjbmf63.apps.googleusercontent.com"
)
_MIME: dict[str, str] = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".json": "application/json; charset=utf-8",
}


class _RequestDto(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ScanStartRequest(_RequestDto):
    mode: Literal["credentials", "interactive", "session"] = "credentials"
    username: str = ""
    password: str = ""
    headless: StrictBool = True
    target_dot_hint: str = ""
    only_codes: list[str] = Field(default_factory=list, max_length=20)
    tkb_only: StrictBool = False

    @model_validator(mode="after")
    def _validate_credentials(self) -> Self:
        if self.mode == "credentials" and (not self.username or not self.password):
            raise ValueError("Vui lòng nhập đầy đủ tài khoản và mật khẩu MyBK.")
        cleaned: list[str] = []
        for raw in self.only_codes:
            c = raw.strip().upper()
            if c and c not in cleaned:
                cleaned.append(c)
        self.only_codes = cleaned
        return self


class WorkspaceLoadRequest(_RequestDto):
    source: Literal["cache", "demo", "json", "program_demo"] = "cache"
    workspace: WorkspaceData | None = None
    program_id: str = ""
    target_semester: int = Field(default=4, ge=1, le=8)

    @model_validator(mode="after")
    def _validate_workspace_payload(self) -> Self:
        if self.source == "json" and self.workspace is None:
            raise ValueError("Thiếu dữ liệu workspace khi nạp từ nguồn JSON.")
        if self.source == "program_demo" and not self.program_id:
            raise ValueError("Thiếu mã chương trình đào tạo (program_id).")
        return self


class SolveRequest(InteractiveFilter):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ExportPlanRequest(_RequestDto):
    rank: int = Field(default=1, ge=1, le=500)


class CalendarExportRequest(_RequestDto):
    source: Literal["current_tkb", "plan", "paste", "dkmh_window"] = "current_tkb"
    rank: int = Field(default=1, ge=1, le=200)
    raw_paste: str = Field(default="", max_length=120_000)
    semester: str = Field(default="", max_length=32)
    include_dkmh_window: StrictBool = True
    reminder_minutes: int = Field(default=15, ge=0, le=1440)
    color_mode: Literal["rainbow", "mono"] = "rainbow"
    calendar_name: str = Field(default="", max_length=120)
    custom_dkmh_start: str = Field(default="", max_length=40)
    custom_dkmh_end: str = Field(default="", max_length=40)
    plan_scope: Literal["current_week", "full_semester"] = "current_week"


class EmptyRequest(_RequestDto):
    pass


class CatalogFetchRequest(_RequestDto):
    keys: list[str] = Field(min_length=1, max_length=8)

    @model_validator(mode="after")
    def _validate_keys(self) -> Self:
        cleaned = list(dict.fromkeys(k.strip() for k in self.keys if k.strip()))
        if not cleaned:
            raise ValueError("Danh sách mã CTĐT cần tải không được để trống.")
        self.keys = cleaned
        return self


def _format_validation_error(exc: ValidationError) -> str:
    errs = exc.errors()
    if not errs:
        return "Dữ liệu yêu cầu không hợp lệ."
    first = errs[0]
    msg = str(first.get("msg", "Dữ liệu không hợp lệ"))
    if msg.startswith("Value error, "):
        msg = msg.removeprefix("Value error, ")
    loc = ".".join(str(p) for p in first.get("loc", ()) if p != "__root__")
    return f"{loc}: {msg}" if loc else msg


@dataclass
class AppState:
    root_dir: Path
    public_demo: bool = False
    cloud_mode: bool = False
    scan_semaphore: threading.Semaphore | None = None
    csrf_token: str = field(default_factory=lambda: secrets.token_urlsafe(24))
    lock: threading.Lock = field(default_factory=threading.Lock)
    last_seen: float = field(default_factory=monotonic)
    workspace: WorkspaceData | None = None
    last_filter: InteractiveFilter = field(default_factory=InteractiveFilter)
    last_result: dict[str, Any] | None = None
    scan_status: Literal["idle", "running", "done", "error"] = "idle"
    scan_progress: ScanProgress = field(default_factory=ScanProgress)
    scan_error: str = ""
    mybk_storage_state: dict[str, Any] | None = field(default=None, repr=False)
    mybk_session_updated_at: float | None = field(default=None, repr=False)
    student_name: str = field(default="", repr=False)
    last_ping_at: float = field(default=0.0, repr=False)
    cookie_issued_at: float = field(default_factory=monotonic, repr=False)
    catalog_overlay: dict[str, Any] = field(default_factory=empty_overlay, repr=False)
    last_catalog_check_at: float = field(default=0.0, repr=False)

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
        return max(0, int(monotonic() - self.mybk_session_updated_at))

    def load_workspace(self, ws: WorkspaceData, *, save_cache: bool = False) -> dict[str, Any]:
        with self.lock:
            overlay = self.catalog_overlay
            # Attach matched program_id / faculty_name / cohort_year lazily via Tier 0/1/2/3
            matched_fac_id = ""
            if not ws.program_id or not ws.faculty_name:
                prog = (
                    get_program_by_id(ws.program_id, overlay=overlay)
                    if ws.program_id
                    else match_program_for_workspace(
                        ws.program_name,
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
                            "faculty_name": ws.faculty_name or str(prog.get("faculty") or ""),
                            "cohort_year": (
                                ws.cohort_year
                                if ws.cohort_year is not None
                                else (int(prog["cohort_year"]) if prog.get("cohort_year") else None)
                            ),
                        }
                    )
            self.workspace = ws
            # Align default filter prefix with workspace's detected prefix, falling back smartly
            # via multi-signal detection if detected_prefix is missing or absent from open sections.
            det_pref = ws.detected_prefix.strip().upper() if ws.detected_prefix else ""
            avail_prefixes = {
                p["code"] for p in summarize_workspace_prefixes(s.group for s in ws.sections)
            }
            if det_pref in HCMUT_CLASS_PREFIXES and (
                not avail_prefixes or det_pref in avail_prefixes
            ):
                default_pref: tuple[str, ...] = (det_pref,)
            else:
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
                default_pref = tuple(inferred_cls["recommended_prefixes"])
            has_data_courses = any(c.code in {"CO3135", "CO3029"} for c in ws.courses)
            self.last_filter = InteractiveFilter(
                allowed_prefixes=default_pref,
                focus_track="data" if has_data_courses else "all",
                max_workload=3 if has_data_courses else 5,
                tier2_mode="balanced",
                retake_min_grade="C+",
                max_retakes=None,
                exclude_projects=True,
            )
            if save_cache and not self.is_ephemeral:
                self.cache_path.parent.mkdir(parents=True, exist_ok=True)
                self.cache_path.write_text(ws.model_dump_json(indent=2), encoding="utf-8")
            res = solve_interactive(ws, self.last_filter, catalog_overlay=overlay)
            self.last_result = res
            return res

    def clear_workspace(self) -> None:
        with self.lock:
            self.workspace = None
            self.last_result = None
            self.mybk_storage_state = None
            self.mybk_session_updated_at = None
            self.student_name = ""
            self.scan_progress.student_name = ""
            self.last_ping_at = 0.0

    def logout_mybk(self) -> None:
        with self.lock:
            self.mybk_storage_state = None
            self.mybk_session_updated_at = None
            self.student_name = ""
            self.scan_progress.student_name = ""
            self.last_ping_at = 0.0

    def ping_mybk_session(self, *, min_interval_seconds: float = 60.0) -> dict[str, Any]:
        now = monotonic()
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
            self.last_ping_at = now

        status, updated_state = ping_mybk_session_readonly(storage_snapshot)
        finished_at = monotonic()
        with self.lock:
            if self.mybk_storage_state is storage_snapshot:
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
        with self.lock:
            if self.workspace is None:
                raise ValueError("Chưa nạp dữ liệu MyBK.")
            ws = self.workspace
            overlay = self.catalog_overlay
            self.last_filter = flt
        res = solve_interactive(ws, flt, catalog_overlay=overlay)
        with self.lock:
            self.last_result = res
        return res

    def start_scan(
        self,
        *,
        mode: Literal["credentials", "interactive", "session"],
        username: str = "",
        password: str = "",
        headless: bool = True,
        target_dot_hint: str = "",
        only_codes: tuple[str, ...] = (),
        tkb_only: bool = False,
    ) -> None:
        if self.cloud_mode and mode == "interactive":
            raise ValueError(
                "Trên bản web trực tuyến, vui lòng dùng chế độ Nhập trực tiếp (trình duyệt chạy nền bảo mật)."
            )
        eff_headless = True if self.cloud_mode else headless
        with self.lock:
            if self.scan_status == "running":
                raise ValueError("Đang có phiên quét MyBK chạy nền; vui lòng chờ hoàn tất.")
            saved_storage_state = self.mybk_storage_state if mode == "session" else None
            if mode == "session" and not has_valid_mybk_cookies(saved_storage_state):
                self.mybk_storage_state = None
                self.mybk_session_updated_at = None
                self.student_name = ""
                self.scan_progress.student_name = ""
                raise ValueError(
                    "SESSION_EXPIRED: Phiên MyBK đã hết hạn hoặc chưa đăng nhập, vui lòng đăng nhập lại."
                )
            existing_ws = self.workspace if (only_codes or tkb_only) else None
            existing_flt = self.last_filter if (only_codes or tkb_only) else None
            self.scan_status = "running"
            self.scan_error = ""
            self.scan_progress = ScanProgress(
                stage="starting",
                percent=2,
                message="Đang chuẩn bị phiên quét chỉ đọc...",
                student_name=self.student_name,
            )

        sem = self.scan_semaphore

        def _worker(u: str, p: str) -> None:
            acquired = False
            fresh_session_box: dict[str, Any] = {}
            try:

                def _on_prog(pr: ScanProgress) -> None:
                    with self.lock:
                        if pr.student_name:
                            self.student_name = pr.student_name
                        eff_name = pr.student_name or self.student_name
                        self.scan_progress = ScanProgress(
                            stage=pr.stage,
                            percent=pr.percent,
                            message=pr.message,
                            allowed_requests=pr.allowed_requests,
                            blocked_requests=pr.blocked_requests,
                            blocked_urls=list(pr.blocked_urls),
                            student_name=eff_name,
                        )

                if sem is not None:
                    if not sem.acquire(blocking=False):
                        with self.lock:
                            self.scan_progress = ScanProgress(
                                stage="queued",
                                percent=3,
                                message="Đang chờ lượt quét (hệ thống đang phục vụ 1 phiên khác)...",
                                student_name=self.student_name,
                            )
                        sem.acquire()
                    acquired = True

                ws = scan_mybk_readonly(
                    mode=mode,
                    username=u,
                    password=p,
                    headless=eff_headless,
                    root_dir=self.root_dir,
                    target_dot_hint=target_dot_hint,
                    only_codes=only_codes,
                    existing_workspace=existing_ws,
                    storage_state=saved_storage_state,
                    session_out=fresh_session_box,
                    progress_cb=_on_prog,
                    tkb_only=tkb_only,
                )
                u = ""
                p = ""
                if existing_ws is not None and existing_flt is not None:
                    with self.lock:
                        self.workspace = ws
                        if fresh_session_box:
                            self.mybk_storage_state = fresh_session_box
                            self.mybk_session_updated_at = monotonic()
                        if not self.is_ephemeral:
                            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
                            self.cache_path.write_text(
                                ws.model_dump_json(indent=2), encoding="utf-8"
                            )
                        overlay_snap = self.catalog_overlay
                    res = solve_interactive(ws, existing_flt, catalog_overlay=overlay_snap)
                    with self.lock:
                        self.last_result = res
                        self.scan_status = "done"
                else:
                    self.load_workspace(ws, save_cache=not self.is_ephemeral)
                    with self.lock:
                        if fresh_session_box:
                            self.mybk_storage_state = fresh_session_box
                            self.mybk_session_updated_at = monotonic()
                        self.scan_status = "done"
            except Exception as exc:
                u = ""
                p = ""
                if not isinstance(
                    exc, (ValueError, RuntimeError, OSError)
                ) and not _is_playwright_error(exc):
                    raise
                with self.lock:
                    if "SESSION_EXPIRED" in str(exc):
                        self.mybk_storage_state = None
                        self.mybk_session_updated_at = None
                        self.student_name = ""
                        self.scan_progress.student_name = ""
                    elif fresh_session_box and has_valid_mybk_cookies(fresh_session_box):
                        self.mybk_storage_state = fresh_session_box
                        self.mybk_session_updated_at = monotonic()
                    self.scan_status = "error"
                    self.scan_error = str(exc)
            finally:
                if acquired and sem is not None:
                    sem.release()

        thread = threading.Thread(target=_worker, args=(username, password), daemon=True)
        username = ""
        password = ""
        thread.start()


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
        ttl_seconds: float = 1800.0,
        max_sessions: int = 100,
    ) -> None:
        self.root_dir = root_dir
        self.cloud_mode = cloud_mode
        self.public_demo = public_demo
        self.ttl_seconds = ttl_seconds
        self.max_sessions = max_sessions
        try:
            max_scans = max(1, int(os.environ.get("HCMUT_MAX_CONCURRENT_SCANS", "4")))
        except ValueError:
            max_scans = 4
        self.scan_semaphore = threading.Semaphore(max_scans)
        self._lock = threading.Lock()
        self.sessions: dict[str, AppState] = {}

    def _new_state(self) -> AppState:
        st = AppState(
            root_dir=self.root_dir,
            public_demo=self.public_demo,
            cloud_mode=self.cloud_mode,
            scan_semaphore=self.scan_semaphore,
        )
        if self.public_demo:
            st.load_workspace(_load_demo_workspace(), save_cache=False)
        return st

    def _evict_locked(self, now: float) -> None:
        expired = [
            sid
            for sid, st in self.sessions.items()
            if (now - st.last_seen) > self.ttl_seconds and st.scan_status != "running"
        ]
        for sid in expired:
            self.sessions.pop(sid, None)
        while len(self.sessions) >= self.max_sessions:
            idle_candidates = [
                (st.last_seen, sid)
                for sid, st in self.sessions.items()
                if st.scan_status != "running"
            ]
            if not idle_candidates:
                break
            _, oldest_sid = min(idle_candidates)
            self.sessions.pop(oldest_sid, None)

    def get_or_create(self, sid: str | None) -> tuple[str, AppState, bool]:
        now = monotonic()
        with self._lock:
            self._evict_locked(now)
            if sid and sid in self.sessions:
                st = self.sessions[sid]
                st.last_seen = now
                return sid, st, False
            new_sid = secrets.token_urlsafe(24)
            st = self._new_state()
            st.last_seen = now
            st.cookie_issued_at = now
            self.sessions[new_sid] = st
            return new_sid, st, True

    def reset_session(self, sid: str) -> AppState:
        now = monotonic()
        with self._lock:
            st = self._new_state()
            st.last_seen = now
            st.cookie_issued_at = now
            self.sessions[sid] = st
            return st

    def active_count(self) -> int:
        with self._lock:
            self._evict_locked(monotonic())
            return len(self.sessions)


def _build_calendar_bundle_for_state(
    cur_state: AppState, req: CalendarExportRequest
) -> dict[str, Any]:
    """Resolve schedule source + DKMH window for calendar preview and .ics export."""
    with cur_state.lock:
        ws = cur_state.workspace
        res = cur_state.last_result

    chosen_plan: dict[str, Any] | None = None
    if isinstance(res, dict) and res.get("clusters"):
        chosen_plan = next(
            (c for c in res["clusters"] if c.get("rank") == req.rank),
            res["clusters"][0],
        )

    dot_dk_name = ws.dot_dk_name if ws is not None else ""
    dot_start = req.custom_dkmh_start or (ws.dot_start if ws is not None else "")
    dot_end = req.custom_dkmh_end or (ws.dot_end if ws is not None else "")

    rows: list[TkbCalendarRow] = []
    if req.source == "paste":
        sem_num, rows = parse_bkalendar_paste(req.raw_paste, semester_hint=req.semester)
    elif req.source == "current_tkb":
        if ws is None or not ws.current_tkb_rows:
            raise ValueError(
                "Chưa có Thời khóa biểu hiện tại từ MyBK. Hãy quét MyBK hoặc dán thủ công từ trang TKB MyBK."
            )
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
    )
    if req.source == "dkmh_window" and not bundle["dkmh_reminder"]["available"]:
        raise ValueError(
            "Định dạng thời gian mở ĐKMH không hợp lệ (hãy dùng dạng DD/MM/YYYY HH:MM)."
        )
    bundle["selected_rank"] = chosen_plan.get("rank") if isinstance(chosen_plan, dict) else None
    return bundle


def make_handler(
    state: AppState, sessions: SessionManager | None = None
) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            # Silence default request logging so sensitive URLs or errors never spam console.
            return

        def _resolve_session(self) -> tuple[str | None, AppState, dict[str, str]]:
            if sessions is None:
                return None, state, {}
            raw_cookie = self.headers.get("Cookie", "")
            sid_in: str | None = None
            if raw_cookie:
                jar = SimpleCookie()
                try:
                    jar.load(raw_cookie)
                except ValueError:
                    jar = SimpleCookie()
                morsel = jar.get(SessionManager.COOKIE_NAME)
                if morsel is not None:
                    sid_in = morsel.value
            sid, cur_state, is_new = sessions.get_or_create(sid_in)
            headers: dict[str, str] = {}
            now = monotonic()
            should_emit_cookie = is_new
            if not should_emit_cookie:
                with cur_state.lock:
                    if (now - cur_state.cookie_issued_at) >= 300.0:
                        cur_state.cookie_issued_at = now
                        should_emit_cookie = True
            else:
                with cur_state.lock:
                    cur_state.cookie_issued_at = now
            if should_emit_cookie:
                is_https = self.headers.get("X-Forwarded-Proto", "").lower() == "https"
                max_age = max(60, int(sessions.ttl_seconds))
                cookie_val = (
                    f"{SessionManager.COOKIE_NAME}={sid}; HttpOnly; SameSite=Lax; Path=/; "
                    f"Max-Age={max_age}"
                )
                if is_https:
                    cookie_val += "; Secure"
                headers["Set-Cookie"] = cookie_val
            return sid, cur_state, headers

        def _send_bytes(
            self,
            status: int,
            body: bytes,
            content_type: str,
            extra_headers: dict[str, str] | None = None,
        ) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            if extra_headers:
                for k, v in extra_headers.items():
                    self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _send_json(
            self,
            status: int,
            payload: Any,
            extra_headers: dict[str, str] | None = None,
        ) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self._send_bytes(status, raw, "application/json; charset=utf-8", extra_headers)

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0"))
            if length < 0:
                raise ValueError("Content-Length không hợp lệ.")
            if length > 2_000_000:
                raise ValueError("Payload vượt quá giới hạn cho phép.")
            body = self.rfile.read(length) if length > 0 else b"{}"
            data = json.loads(body.decode("utf-8"))
            if not isinstance(data, dict):
                raise TypeError("Dữ liệu JSON phải là object.")
            return data

        def _require_csrf(
            self, cur_state: AppState, extra_headers: dict[str, str] | None = None
        ) -> bool:
            token = self.headers.get("X-CSRF-Token", "")
            if not secrets.compare_digest(token, cur_state.csrf_token):
                self._send_json(
                    HTTPStatus.FORBIDDEN,
                    {"error": "Phiên làm việc không hợp lệ (thiếu CSRF token). Hãy tải lại trang."},
                    extra_headers,
                )
                return False
            return True

        def do_GET(self) -> None:
            path = urlsplit(self.path).path
            if path.startswith("/static/"):
                rel = path.removeprefix("/static/")
                if "/" in rel or "\\" in rel or ".." in rel:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Không tìm thấy tệp."})
                    return
                target = _WEB_DIR / rel
                if not target.is_file():
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Không tìm thấy tệp."})
                    return
                mime = _MIME.get(target.suffix.lower(), "application/octet-stream")
                self._send_bytes(HTTPStatus.OK, target.read_bytes(), mime)
                return

            if path == "/health":
                with state.lock:
                    has_ws = state.workspace is not None
                mode_str = (
                    "public_demo"
                    if state.public_demo
                    else ("cloud" if state.cloud_mode else "local")
                )
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "status": "ok",
                        "mode": mode_str,
                        "version": "0.1.0",
                        "has_workspace": has_ws,
                        "active_sessions": sessions.active_count() if sessions else 1,
                    },
                )
                return

            _sid, cur_state, sess_headers = self._resolve_session()

            if path in {"/", "/index.html"}:
                html_path = _WEB_DIR / "index.html"
                html = html_path.read_text(encoding="utf-8").replace(
                    "__CSRF_TOKEN__", cur_state.csrf_token
                )
                self._send_bytes(HTTPStatus.OK, html.encode("utf-8"), _MIME[".html"], sess_headers)
                return

            if path == "/api/catalog/programs":
                with cur_state.lock:
                    overlay_snap = cur_state.catalog_overlay
                catalog_tree = list_faculties_and_programs(overlay=overlay_snap)
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "ok": True,
                        "meta": catalog_tree["meta"],
                        "faculties": catalog_tree["faculties"],
                    },
                    sess_headers,
                )
                return

            if path == "/api/state":
                with cur_state.lock:
                    ws = cur_state.workspace
                    res_snap = cur_state.last_result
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
                    payload = {
                        "has_workspace": ws is not None,
                        "has_cache": cur_state.has_cache(),
                        "has_mybk_session": cur_state.has_mybk_session(),
                        "mybk_session_age_seconds": cur_state.mybk_session_age_seconds(),
                        "student_name": cur_state.student_name,
                        "has_current_tkb": bool(ws is not None and ws.current_tkb_rows),
                        "current_tkb_count": len(ws.current_tkb_rows) if ws is not None else 0,
                        "active_term": ws.active_term if ws is not None else "",
                        "google_client_id": (
                            os.environ.get("HCMUT_GOOGLE_CLIENT_ID", "").strip()
                            or DEFAULT_GOOGLE_OAUTH_CLIENT_ID
                        ),
                        "dkmh_google_url": dkmh_google_url,
                        "public_demo": cur_state.public_demo,
                        "cloud_mode": cur_state.cloud_mode,
                        "allow_interactive_browser": not cur_state.cloud_mode,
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
                                "faculty_name": ws.faculty_name,
                                "cohort_year": ws.cohort_year,
                                "detected_prefix": ws.detected_prefix,
                                "available_prefixes": summarize_workspace_prefixes(
                                    s.group for s in ws.sections
                                ),
                                "sections_count": len(ws.sections),
                                "courses_count": len(ws.courses),
                                "scan_audit": ws.scan_audit.model_dump(),
                            }
                            if ws is not None
                            else None
                        ),
                        "filter": cur_state.last_filter.model_dump(),
                        "result": cur_state.last_result,
                        "scan": {
                            "status": cur_state.scan_status,
                            "stage": cur_state.scan_progress.stage,
                            "percent": cur_state.scan_progress.percent,
                            "message": cur_state.scan_progress.message,
                            "allowed_requests": cur_state.scan_progress.allowed_requests,
                            "blocked_requests": cur_state.scan_progress.blocked_requests,
                            "blocked_urls": list(cur_state.scan_progress.blocked_urls),
                            "student_name": cur_state.scan_progress.student_name
                            or cur_state.student_name,
                            "error": cur_state.scan_error,
                        },
                    }
                self._send_json(HTTPStatus.OK, payload, sess_headers)
                return

            if path == "/api/scan/status":
                with cur_state.lock:
                    payload = {
                        "status": cur_state.scan_status,
                        "stage": cur_state.scan_progress.stage,
                        "percent": cur_state.scan_progress.percent,
                        "message": cur_state.scan_progress.message,
                        "allowed_requests": cur_state.scan_progress.allowed_requests,
                        "blocked_requests": cur_state.scan_progress.blocked_requests,
                        "blocked_urls": cur_state.scan_progress.blocked_urls,
                        "student_name": cur_state.scan_progress.student_name
                        or cur_state.student_name,
                        "error": cur_state.scan_error,
                    }
                self._send_json(HTTPStatus.OK, payload, sess_headers)
                return

            self._send_json(
                HTTPStatus.NOT_FOUND, {"error": "Endpoint không tồn tại."}, sess_headers
            )

        def do_POST(self) -> None:
            sid, cur_state, sess_headers = self._resolve_session()
            if not self._require_csrf(cur_state, sess_headers):
                return
            path = urlsplit(self.path).path
            try:
                body = self._read_json()

                if path == "/api/session/clear":
                    if sessions is not None and sid is not None:
                        new_state = sessions.reset_session(sid)
                        self._send_json(
                            HTTPStatus.OK,
                            {"ok": True, "csrf_token": new_state.csrf_token},
                            sess_headers,
                        )
                    else:
                        cur_state.clear_workspace()
                        self._send_json(
                            HTTPStatus.OK,
                            {"ok": True, "csrf_token": cur_state.csrf_token},
                            sess_headers,
                        )
                    return

                if path == "/api/session/ping":
                    EmptyRequest.model_validate(body)
                    ping_res = cur_state.ping_mybk_session()
                    self._send_json(HTTPStatus.OK, ping_res, sess_headers)
                    return

                if path == "/api/session/logout_mybk":
                    EmptyRequest.model_validate(body)
                    cur_state.logout_mybk()
                    self._send_json(
                        HTTPStatus.OK,
                        {"ok": True, "has_mybk_session": False},
                        sess_headers,
                    )
                    return

                if path == "/api/scan/start":
                    if cur_state.public_demo:
                        self._send_json(
                            HTTPStatus.FORBIDDEN,
                            {
                                "error": (
                                    "Chế độ Demo công khai không nhận tài khoản MyBK. "
                                    "Hãy chạy ứng dụng trên máy cá nhân để quét MyBK trực tiếp."
                                )
                            },
                            sess_headers,
                        )
                        return
                    req_scan = ScanStartRequest.model_validate(body)
                    cur_state.start_scan(
                        mode=req_scan.mode,
                        username=req_scan.username,
                        password=req_scan.password,
                        headless=req_scan.headless,
                        target_dot_hint=req_scan.target_dot_hint,
                        only_codes=tuple(req_scan.only_codes),
                        tkb_only=req_scan.tkb_only,
                    )
                    self._send_json(HTTPStatus.ACCEPTED, {"status": "running"}, sess_headers)
                    return

                if path == "/api/catalog/check_updates":
                    EmptyRequest.model_validate(body)
                    now = monotonic()
                    with cur_state.lock:
                        if (
                            cur_state.last_catalog_check_at > 0.0
                            and (now - cur_state.last_catalog_check_at) < 15.0
                        ):
                            wait_s = max(1, int(15.0 - (now - cur_state.last_catalog_check_at)))
                            self._send_json(
                                HTTPStatus.TOO_MANY_REQUESTS,
                                {
                                    "error": (
                                        f"Vui lòng chờ {wait_s} giây trước khi kiểm tra CTĐT mới lại."
                                    )
                                },
                                sess_headers,
                            )
                            return
                        cur_state.last_catalog_check_at = now
                        overlay_snap = cur_state.catalog_overlay
                    diff = check_hcmut_page_updates(min_cohort=2020, overlay=overlay_snap)
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "ok": True,
                            "checked_at": diff["checked_at"],
                            "total_remote_programs": diff["total_remote_programs"],
                            "up_to_date_count": diff["up_to_date_count"],
                            "updates": diff["updates"],
                        },
                        sess_headers,
                    )
                    return

                if path == "/api/catalog/fetch_updates":
                    if cur_state.public_demo:
                        self._send_json(
                            HTTPStatus.FORBIDDEN,
                            {
                                "error": (
                                    "Chế độ Demo công khai chỉ cho phép kiểm tra danh sách, "
                                    "hãy chạy cục bộ để tải thêm CTĐT mới."
                                )
                            },
                            sess_headers,
                        )
                        return
                    req_fetch = CatalogFetchRequest.model_validate(body)
                    with cur_state.lock:
                        overlay_snap = cur_state.catalog_overlay
                    raw_cache_dir = (
                        None
                        if cur_state.is_ephemeral
                        else (cur_state.root_dir / "data" / "hcmut_pdfs_raw")
                    )
                    updated_overlay, sync_summary = fetch_and_ingest_hcmut_updates(
                        req_fetch.keys,
                        min_cohort=2020,
                        overlay=overlay_snap,
                        raw_pdf_cache_dir=raw_cache_dir,
                        max_items=8,
                    )
                    with cur_state.lock:
                        cur_state.catalog_overlay = updated_overlay
                    if not cur_state.is_ephemeral:
                        save_local_overlay(cur_state.root_dir, updated_overlay)
                    ingested_out = [
                        {
                            "program_id": str(item.get("program_id") or item.get("key") or ""),
                            "faculty": str(item.get("faculty") or ""),
                            "major": str(item.get("major") or ""),
                            "cohort": str(item.get("cohort") or ""),
                            "courses_count": int(item.get("courses_count") or 0),
                        }
                        for item in sync_summary.get("ingested", ())
                    ]
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "ok": True,
                            "ingested": ingested_out,
                            "skipped": list(sync_summary.get("skipped", ())),
                            "meta": sync_summary.get("meta", {}),
                        },
                        sess_headers,
                    )
                    return

                if path == "/api/workspace/load":
                    req_load = WorkspaceLoadRequest.model_validate(body)
                    if req_load.source == "demo":
                        ws = _load_demo_workspace()
                    elif req_load.source == "program_demo":
                        with cur_state.lock:
                            overlay_snap = cur_state.catalog_overlay
                        try:
                            ws = build_demo_workspace_for_program(
                                req_load.program_id,
                                target_semester=req_load.target_semester,
                                overlay=overlay_snap,
                            )
                        except KeyError as exc:
                            raise ValueError(
                                f"Không tìm thấy chương trình đào tạo '{req_load.program_id}'."
                            ) from exc
                        prog_meta = get_program_by_id(req_load.program_id, overlay=overlay_snap)
                        if prog_meta is not None:
                            ws = ws.model_copy(
                                update={
                                    "program_id": str(prog_meta.get("id") or req_load.program_id),
                                    "faculty_name": str(prog_meta.get("faculty") or ""),
                                    "cohort_year": (
                                        int(prog_meta["cohort_year"])
                                        if prog_meta.get("cohort_year")
                                        else None
                                    ),
                                }
                            )
                    elif req_load.source == "cache":
                        if cur_state.is_ephemeral or not cur_state.cache_path.exists():
                            raise ValueError(
                                "Chưa có bản quét lưu cục bộ (data/cache/latest_workspace.json)."
                            )
                        ws = WorkspaceData.model_validate_json(
                            cur_state.cache_path.read_text(encoding="utf-8-sig")
                        )
                    else:
                        assert req_load.workspace is not None
                        ws = req_load.workspace
                    result = cur_state.load_workspace(
                        ws, save_cache=(req_load.source == "json" and not cur_state.is_ephemeral)
                    )
                    with cur_state.lock:
                        flt_dump = cur_state.last_filter.model_dump()
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "ok": True,
                            "filter": flt_dump,
                            "result": result,
                        },
                        sess_headers,
                    )
                    return

                if path == "/api/solve":
                    flt = SolveRequest.model_validate(body)
                    result = cur_state.run_solve(flt)
                    self._send_json(
                        HTTPStatus.OK,
                        {"ok": True, "filter": flt.model_dump(), "result": result},
                        sess_headers,
                    )
                    return

                if path == "/api/export/plan.csv":
                    req_exp = ExportPlanRequest.model_validate(body)
                    rank = req_exp.rank
                    with cur_state.lock:
                        res = cur_state.last_result
                        ws = cur_state.workspace
                    if not res or not ws or not res.get("clusters"):
                        raise ValueError("Chưa có kế hoạch để xuất CSV.")
                    chosen = next(
                        (c for c in res["clusters"] if c["rank"] == rank),
                        res["clusters"][0],
                    )
                    csv_bytes = export_plan_detail_csv(chosen, ws.term)
                    fname = f"hcmut_{ws.term.lower()}_plan_{chosen['rank']}.csv"
                    self._send_bytes(
                        HTTPStatus.OK,
                        csv_bytes,
                        "text/csv; charset=utf-8",
                        {**sess_headers, "Content-Disposition": f'attachment; filename="{fname}"'},
                    )
                    return

                if path == "/api/export/clusters.csv":
                    with cur_state.lock:
                        res = cur_state.last_result
                        ws = cur_state.workspace
                    if not res or not ws:
                        raise ValueError("Chưa có dữ liệu cụm môn để xuất CSV.")
                    csv_bytes = export_clusters_csv(res)
                    fname = f"hcmut_{ws.term.lower()}_clusters.csv"
                    self._send_bytes(
                        HTTPStatus.OK,
                        csv_bytes,
                        "text/csv; charset=utf-8",
                        {**sess_headers, "Content-Disposition": f'attachment; filename="{fname}"'},
                    )
                    return

                if path in {"/api/calendar/preview", "/api/export/calendar.ics"}:
                    req_cal = CalendarExportRequest.model_validate(body)
                    bundle = _build_calendar_bundle_for_state(cur_state, req_cal)
                    if path == "/api/calendar/preview":
                        clean_events = [
                            {
                                "summary": ev["summary"],
                                "location": ev["location"],
                                "description": ev["description"],
                                "start_iso": ev["start_iso"],
                                "end_iso": ev["end_iso"],
                                "recurrence": ev["recurrence"],
                                "colorId": ev["colorId"],
                                "is_dkmh_reminder": ev["is_dkmh_reminder"],
                                "google_url": ev["google_url"],
                                "gapi_event": ev["gapi_event"],
                                "code": ev.get("code", ""),
                                "name": ev.get("name", ev["summary"]),
                                "group": ev.get("group", ""),
                                "room": ev.get("room", ""),
                                "campus": ev.get("campus", ""),
                                "weekday": ev.get("weekday"),
                                "start_period": ev.get("start_period"),
                                "end_period": ev.get("end_period"),
                                "periods": ev.get("periods", ""),
                                "weeks_count": ev.get("weeks_count", 1),
                            }
                            for ev in bundle["events"]
                        ]
                        self._send_json(
                            HTTPStatus.OK,
                            {
                                "ok": True,
                                "calendar_name": bundle["calendar_name"],
                                "semester": bundle["semester"],
                                "start_monday": bundle["start_monday"],
                                "single_week_current": bundle["single_week_current"],
                                "week_range_label": bundle["week_range_label"],
                                "event_count": bundle["event_count"],
                                "excluded_holiday_weeks": bundle["excluded_holiday_weeks"],
                                "events": clean_events,
                                "dkmh_reminder": bundle["dkmh_reminder"],
                                "selected_rank": bundle.get("selected_rank"),
                            },
                            sess_headers,
                        )
                        return
                    ics_bytes = format_ical_calendar(
                        bundle["events"], calendar_name=bundle["calendar_name"]
                    )
                    fname = safe_ics_filename(bundle["calendar_name"] or bundle["semester"])
                    self._send_bytes(
                        HTTPStatus.OK,
                        ics_bytes,
                        "text/calendar; charset=utf-8",
                        {
                            **sess_headers,
                            "Content-Disposition": f'attachment; filename="{fname}"',
                        },
                    )
                    return

                self._send_json(
                    HTTPStatus.NOT_FOUND, {"error": "Endpoint không tồn tại."}, sess_headers
                )
            except ValidationError as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST, {"error": _format_validation_error(exc)}, sess_headers
                )
            except (ValueError, TypeError) as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)}, sess_headers)
            except Exception as exc:
                if not isinstance(exc, (OSError, RuntimeError)) and not _is_playwright_error(exc):
                    raise
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR, {"error": f"Lỗi xử lý: {exc}"}, sess_headers
                )

    return Handler


class _LocalHTTPServer(ThreadingHTTPServer):
    """Disable SO_REUSEADDR so Windows cannot dual-bind a new server behind a stale one."""

    allow_reuse_address = False


def create_server(
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    root_dir: Path | None = None,
    preload_workspace: Path | None = None,
    public_demo: bool = False,
    cloud_mode: bool = False,
) -> tuple[ThreadingHTTPServer, AppState]:
    """Create HTTP server + state (127.0.0.1 locally; 0.0.0.0 + per-browser sessions on cloud)."""
    is_public_demo = public_demo or os.environ.get("HCMUT_PUBLIC_DEMO") == "1"
    is_cloud_mode = (not is_public_demo) and (
        cloud_mode or os.environ.get("HCMUT_CLOUD_MODE") == "1"
    )
    if not (is_public_demo or is_cloud_mode) and host not in {"127.0.0.1", "localhost"}:
        raise ValueError("Chỉ cho phép chạy máy chủ cục bộ trên 127.0.0.1 / localhost để bảo mật.")
    root = (root_dir or Path.cwd()).resolve()
    state = AppState(root_dir=root, public_demo=is_public_demo, cloud_mode=is_cloud_mode)
    if not state.is_ephemeral:
        state.catalog_overlay = load_local_overlay(root)
    sessions: SessionManager | None = None
    if is_public_demo:
        state.load_workspace(_load_demo_workspace(), save_cache=False)
        sessions = SessionManager(root_dir=root, cloud_mode=False, public_demo=True)
    elif is_cloud_mode:
        sessions = SessionManager(root_dir=root, cloud_mode=True, public_demo=False)
    elif preload_workspace is not None and preload_workspace.exists():
        ws = WorkspaceData.model_validate_json(preload_workspace.read_text(encoding="utf-8-sig"))
        state.load_workspace(ws, save_cache=False)
    elif state.cache_path.exists():
        try:
            ws = WorkspaceData.model_validate_json(state.cache_path.read_text(encoding="utf-8-sig"))
            state.load_workspace(ws, save_cache=False)
        except (OSError, ValueError) as exc:
            logger.warning("Could not preload cached workspace: %s", exc)
    handler = make_handler(state, sessions=sessions)
    if port == 0:
        server: ThreadingHTTPServer = _LocalHTTPServer((host, 0), handler)
    else:
        server_bound: ThreadingHTTPServer | None = None
        last_err: OSError | None = None
        for candidate_port in range(port, min(port + 20, 65535)):
            try:
                server_bound = _LocalHTTPServer((host, candidate_port), handler)
                break
            except OSError as exc:
                last_err = exc
        if server_bound is None:
            raise OSError(
                f"Không thể mở cổng từ {port} đến {port + 19} (đang bị chiếm bởi phiên cũ)."
            ) from last_err
        server = server_bound
    return server, state


def _probe_existing_local_server(host: str, port: int, timeout: float = 0.5) -> bool:
    """Return True if an existing local HCMUT Planner server is already healthy on host:port."""
    if port <= 0 or host not in {"127.0.0.1", "localhost"}:
        return False
    url = f"http://{host}:{port}/health"
    try:
        req = Request(url, headers={"Accept": "application/json"}, method="GET")
        with urlopen(req, timeout=timeout) as resp:
            if getattr(resp, "status", HTTPStatus.OK) != HTTPStatus.OK:
                return False
            data = json.loads(resp.read(4096).decode("utf-8", errors="replace"))
        return isinstance(data, dict) and data.get("status") == "ok" and data.get("mode") == "local"
    except (URLError, TimeoutError, OSError, ValueError, json.JSONDecodeError):
        return False


def run_web_server(
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    open_browser: bool = True,
    root_dir: Path | None = None,
    preload_workspace: Path | None = None,
    public_demo: bool = False,
    cloud_mode: bool = False,
) -> None:
    """Start the HCMUT Planner web UI and block until interrupted."""
    is_public_demo = public_demo or os.environ.get("HCMUT_PUBLIC_DEMO") == "1"
    is_cloud_mode = (not is_public_demo) and (
        cloud_mode or os.environ.get("HCMUT_CLOUD_MODE") == "1"
    )
    if (
        not is_public_demo
        and not is_cloud_mode
        and port > 0
        and _probe_existing_local_server(host, port)
    ):
        url = f"http://{host}:{port}"
        print(
            f"Phát hiện HCMUT DKMH Planner đang chạy sẵn tại {url} — tái sử dụng phiên hiện tại.",
            flush=True,
        )
        if open_browser:
            webbrowser.open(url)
        return

    server, _state = create_server(
        host=host,
        port=port,
        root_dir=root_dir,
        preload_workspace=preload_workspace,
        public_demo=public_demo,
        cloud_mode=cloud_mode,
    )
    actual_port = server.server_address[1]
    url = f"http://{host}:{actual_port}"
    print(f"HCMUT DKMH Planner Web UI đang chạy tại: {url} (Nhấn Ctrl+C để dừng)", flush=True)
    if open_browser:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()

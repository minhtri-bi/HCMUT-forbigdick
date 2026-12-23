"""Per-session MyBK authentication lifecycle, RAM cookie management, and scan worker runner (Layer 5).

Coordinates ``FifoScanQueue`` / ``scan_semaphore`` admission, CAS/MyBK RAM cookie refresh &
expiration handling, CTĐT/TKB warm-rescan RAM cache, ``fetch_extra_courses``, ``ping_mybk_session``,
``logout_mybk``, and the background ``start_scan`` worker thread.
"""

from __future__ import annotations

import copy
import inspect
import logging
import secrets
import threading
from collections.abc import Callable
from pathlib import Path
from time import monotonic
from typing import Any, Literal
from urllib.error import HTTPError, URLError

from ..catalog.demo import build_demo_extra_course_and_sections
from ..domain.calendar_math import format_semester_label, parse_semester_number
from ..domain.grade import is_grade_passed
from ..domain.models import (
    CustomBusySlot,
    ExamEvent,
    WorkspaceCourse,
    WorkspaceSection,
)
from ..mybk.exam_schedule import scan_exam_schedule_readonly
from ..mybk.http_client import ScanProgress, _normalize_hcmut_username
from ..mybk.monitor import MybkHealthMonitor
from ..mybk.scanner import (
    _is_playwright_error,
    ping_mybk_session_readonly,
    quick_fetch_extra_courses_via_http,
    scan_mybk_readonly,
)
from ..mybk.seat_radar import SeatFeedHub
from ..mybk.security import _SESSION_EXPIRED_MSG, has_valid_mybk_cookies
from ..rules.term_policy import term_policy
from .errors import (
    _VN_TZ,
    PublicDemoForbiddenError,
    StaleWorkspaceError,
    _safe_urlsplit,
    _sanitize_error_path,
)
from .queues import FifoScanQueue, QueueFullError, _ScanTicket
from .schemas import _sanitize_extra_course_codes
from .workspace_store import (
    WorkspaceStore,
    _fn_accepts_kwarg,
    _same_offering_term,
    _update_filter_after_extra_courses,
)

logger = logging.getLogger(__name__)

_CTDT_TKB_SESSION_CACHE_TTL_SECONDS = 1800.0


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


class MybkSessionRunner:
    """Manages MyBK RAM cookies, scan worker threads, queue slots, and scan SSE progress."""

    def __init__(
        self,
        *,
        root_dir: Path,
        lock: threading.Lock,
        workspace_store: WorkspaceStore,
        public_demo: bool = False,
        cloud_mode: bool = False,
        scan_semaphore: threading.Semaphore | None = None,
        scan_queue: FifoScanQueue | None = None,
        health_monitor: MybkHealthMonitor | None = None,
        seat_feed_hub: SeatFeedHub | None = None,
        scan_status: Literal["idle", "running", "done", "error"] = "idle",
        scan_progress: ScanProgress | None = None,
        scan_error: str = "",
        mybk_storage_state: dict[str, Any] | None = None,
        mybk_session_updated_at: float | None = None,
        student_name: str = "",
        last_ping_at: float = 0.0,
        cookie_issued_at: float | None = None,
    ) -> None:
        self.root_dir = root_dir
        self.lock = lock
        self.workspace_store = workspace_store
        self.public_demo = public_demo
        self.cloud_mode = cloud_mode
        self.scan_semaphore = scan_semaphore
        self.scan_queue = scan_queue
        self.health_monitor = health_monitor
        self.seat_feed_hub = seat_feed_hub

        self.scan_status: Literal["idle", "running", "done", "error"] = scan_status
        self.scan_progress: ScanProgress = (
            scan_progress if scan_progress is not None else ScanProgress()
        )
        self.scan_error: str = scan_error
        self.scan_event_seq: int = 0
        self.scan_event_cond: threading.Condition = threading.Condition(self.lock)
        self.mybk_storage_state: dict[str, Any] | None = mybk_storage_state
        self.mybk_session_updated_at: float | None = mybk_session_updated_at
        self.student_name: str = student_name
        self.last_ping_at: float = last_ping_at
        self.cookie_issued_at: float = (
            float(cookie_issued_at) if cookie_issued_at is not None else monotonic()
        )
        self._ctdt_tkb_cache: tuple[str, float, dict[str, Any], dict[str, Any], str] | None = None
        self._last_username_norm: str = ""
        self._auth_generation: int = 0
        self._exam_student_code = ""
        self._exam_revision = ""
        self._exams: tuple[ExamEvent, ...] = ()
        self._exam_workspace_version = -1
        self._extra_fetch_in_flight: bool = False
        self._tickets: dict[_ScanTicket, FifoScanQueue] = {}

    def notify_scan_event_locked(self) -> None:
        if self.workspace_store.closed:
            return
        self.scan_event_seq += 1
        self.scan_event_cond.notify_all()

    def current_mybk_health_status(self) -> str:
        mon = self.health_monitor
        if mon is None:
            return ""
        try:
            snap = mon.get_snapshot()
        except (AttributeError, TypeError, ValueError, RuntimeError):
            return ""
        return str(snap.get("status") or "").strip().upper()

    def has_mybk_session(self) -> bool:
        return has_valid_mybk_cookies(self.mybk_storage_state)

    def mybk_session_age_seconds(self) -> int | None:
        if not self.has_mybk_session() or self.mybk_session_updated_at is None:
            return None
        return max(0, int(monotonic() - self.mybk_session_updated_at))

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

    def clear_auth_locked(self, *, bump_generation: bool = True, reset_ping: bool = False) -> None:
        """Clear RAM cookies, student name, and CTĐT/TKB cache (caller holds ``self.lock``)."""
        if bump_generation:
            self._auth_generation += 1
        self.mybk_storage_state = None
        self._exam_student_code = ""
        self._exam_revision = ""
        self._exams = ()
        self.workspace_store.scan_generation = None
        self.mybk_session_updated_at = None
        self.student_name = ""
        self.scan_progress.student_name = ""
        if reset_ping:
            self.last_ping_at = 0.0
        self._ctdt_tkb_cache = None
        self._last_username_norm = ""

    def close_locked(self) -> dict[_ScanTicket, FifoScanQueue]:
        self.clear_auth_locked(reset_ping=True)
        self.scan_status = "idle"
        self.scan_progress = ScanProgress()
        self.scan_error = ""
        self.notify_scan_event_locked()
        tickets, self._tickets = self._tickets, {}
        return tickets

    def _track_ticket(self, queue: FifoScanQueue, ticket: _ScanTicket, generation: int) -> None:
        with self.lock:
            if not self.workspace_store.closed and generation == self._auth_generation:
                self._tickets[ticket] = queue
                return
        queue.release(ticket)
        raise StaleWorkspaceError()

    def _release_ticket(self, queue: FifoScanQueue, ticket: _ScanTicket) -> None:
        with self.lock:
            self._tickets.pop(ticket, None)
        queue.release(ticket)

    def _crowd_callback(self, hub: SeatFeedHub, generation: int) -> Callable[..., None]:
        def emit(dot: str, term: str, code: str, sections: Any) -> None:
            with self.lock:
                if generation != self._auth_generation or self.workspace_store.closed:
                    return
            hub.publish_public_sections(dot, term, code, sections, source="crowd")

        return emit

    def run_with_scan_slot[T](self, fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
        """Execute ``fn`` inside ``scan_queue`` (or fallback ``scan_semaphore``) concurrency cap."""
        with self.lock:
            generation = self._auth_generation
            queue = self.scan_queue

        def run() -> T:
            with self.lock:
                if self.workspace_store.closed or generation != self._auth_generation:
                    raise StaleWorkspaceError()
            return fn(*args, **kwargs)

        if queue is not None:
            ticket, *_ = queue.reserve()
            self._track_ticket(queue, ticket, generation)
            try:
                queue.wait_for_slot(ticket)
                return run()
            finally:
                self._release_ticket(queue, ticket)
        if self.scan_semaphore is not None:
            with self.scan_semaphore:
                return run()
        return run()

    def scan_exams(self, semester: str) -> dict[str, Any]:
        """Keep private results outside the workspace, disk cache and solver revision."""
        store = self.workspace_store
        with self.lock:
            if self.public_demo or store.is_demo_workspace():
                raise PublicDemoForbiddenError("Dữ liệu mẫu không có lịch thi MyBK.")
            if not self.has_mybk_session():
                raise ValueError(_SESSION_EXPIRED_MSG)
            if self.scan_status == "running":
                raise ValueError("Hãy chờ MyBK quét xong rồi mở lại Lịch thi.")
            version = store.version
            generation = self._auth_generation
            hint = semester or (store.workspace.active_term if store.workspace else "")
            storage = self.mybk_storage_state
            student = self._exam_student_code
            revision = self._exam_revision = secrets.token_hex(12)
            self._exams = ()

        def read_page() -> tuple[list[ExamEvent], list[str]]:
            with self.lock:
                if generation != self._auth_generation or revision != self._exam_revision:
                    raise StaleWorkspaceError()
            return scan_exam_schedule_readonly(
                storage_state=storage, term_hint=hint, student_code=student
            )

        events, warnings = self.run_with_scan_slot(read_page)
        with self.lock:
            if (
                store.closed
                or version != store.version
                or generation != self._auth_generation
                or revision != self._exam_revision
                or not self.has_mybk_session()
            ):
                raise StaleWorkspaceError()
            self._exam_workspace_version = version
            self._exams = tuple(events)
        counts: dict[str, dict[str, int]] = {}
        for event in events:
            counts.setdefault(event.term, {"midterm": 0, "final": 0})[event.kind] += 1
        return {
            "ok": True,
            "revision": revision,
            "terms": counts,
            "warnings": warnings,
            "exam_days": sorted(
                {event.start_at.astimezone(_VN_TZ).date().isoformat() for event in events}
            ),
        }

    def exam_events_locked(self, revision: str, semester: str, kind: str) -> tuple[ExamEvent, ...]:
        if (
            not revision
            or revision != self._exam_revision
            or self.workspace_store.closed
            or self._exam_workspace_version != self.workspace_store.version
            or not self.has_mybk_session()
        ):
            raise StaleWorkspaceError()
        target_sem_num = parse_semester_number(semester, default=0)
        target_term = (
            format_semester_label(target_sem_num) if target_sem_num else semester.strip().upper()
        )
        events = tuple(
            e
            for e in self._exams
            if format_semester_label(parse_semester_number(e.term, default=0)) == target_term
            and e.kind == kind
        )
        if not events:
            raise ValueError("Không có ca thi cho học kỳ và loại thi đã chọn.")
        return events

    def logout_mybk(self, *, on_logout_locked: Callable[[], None] | None = None) -> None:
        with self.lock:
            self.clear_auth_locked(bump_generation=True, reset_ping=True)
            if on_logout_locked is not None:
                on_logout_locked()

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
            auth_gen = self._auth_generation
            self.last_ping_at = now

        status, updated_state = ping_mybk_session_readonly(storage_snapshot)
        finished_at = monotonic()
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

    def fetch_extra_courses(
        self,
        codes: list[str],
        *,
        force_include: bool = False,
        state_payload_locked_getter: Callable[[], dict[str, Any]],
    ) -> dict[str, Any]:
        clean_codes = _sanitize_extra_course_codes(codes, max_items=10)
        if not clean_codes:
            raise ValueError("Vui lòng chọn ít nhất 1 mã môn hợp lệ (VD: IM1003).")

        store = self.workspace_store
        with self.lock:
            ws = store.workspace
            version, revision = store.version, store.request_revision
            if ws is None:
                raise ValueError("Chưa nạp dữ liệu lịch học.")
            if self._extra_fetch_in_flight:
                raise ValueError("Đang có lượt tải thêm môn chạy nền; vui lòng chờ hoàn tất.")
            is_demo = store.is_demo_workspace()
            has_live = (not is_demo) and (not self.public_demo) and self.has_mybk_session()
            storage_snap = (
                copy.deepcopy(self.mybk_storage_state)
                if has_live and self.mybk_storage_state
                else None
            )
            cur_flt = store.last_filter
            overlay_snap = store.catalog_overlay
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
                summer = term_policy(ws.term).is_summer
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
                    if code in existing_course_codes and (
                        code in existing_sec_codes
                        or (summer and ws.offering_states.get(code) in {"demand", "tba"})
                    ):
                        continue
                    if summer:
                        # A sample class from the standard term is not summer offering evidence.
                        not_found_codes.append(code)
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
                    store.require_current_locked(version, revision)
                    ws_ver = store.set_workspace_locked(
                        updated_ws,
                        clear_orig_meta=False,
                        clear_memos=True,
                        filter_override=updated_flt,
                        reuse_unchanged=True,
                    )
                    revision = store.request_revision

                res = store.solve_with_gate_and_memo(updated_ws, updated_flt, overlay_snap, ws_ver)
                with self.lock:
                    if self._auth_generation != auth_gen:
                        raise StaleWorkspaceError()
                    store.publish_locked(ws_ver, revision, updated_flt, res)
                    state_payload = state_payload_locked_getter()

                return {
                    "ok": True,
                    "mode": "demo",
                    "added_codes": added_codes,
                    "unhidden_codes": unhidden_codes,
                    "not_found_codes": not_found_codes,
                    "state": state_payload,
                }

            fresh_session_box: dict[str, Any] = {}
            try:
                fetch_fn = quick_fetch_extra_courses_via_http
                extra_kwargs: dict[str, Any] = {
                    "storage_state": storage_snap,
                    "target_dot_hint": ws.term or "",
                    "session_out": fresh_session_box,
                }
                if _fn_accepts_kwarg(fetch_fn, "mybk_health"):
                    extra_kwargs["mybk_health"] = self.current_mybk_health_status()
                if self.seat_feed_hub is not None and _fn_accepts_kwarg(
                    fetch_fn, "on_public_seats"
                ):
                    extra_kwargs["on_public_seats"] = self._crowd_callback(
                        self.seat_feed_hub, auth_gen
                    )
                updated_ws = self.run_with_scan_slot(fetch_fn, ws, clean_codes, **extra_kwargs)
            except (QueueFullError, StaleWorkspaceError):
                raise
            except (ValueError, RuntimeError, HTTPError, URLError, TimeoutError, OSError) as exc:
                if "SESSION_EXPIRED" in str(exc):
                    with self.lock:
                        if self._auth_generation == auth_gen:
                            self.clear_auth_locked(bump_generation=True)
                    return {
                        "ok": False,
                        "needs_login": True,
                        "codes": clean_codes,
                        "message": "Cần đăng nhập MyBK để quét lớp mở cho các mã môn vừa chọn.",
                    }
                raise ValueError(_format_scan_worker_error(exc)) from exc

            if not _same_offering_term(ws.term, updated_ws.term):
                raise StaleWorkspaceError()
            found_codes = {s.code.strip().upper() for s in updated_ws.sections}
            failed = set(updated_ws.scan_audit.failed_codes)
            if term_policy(ws.term).is_summer:
                found_codes.update(
                    c
                    for c, state in updated_ws.offering_states.items()
                    if state in {"demand", "tba"}
                )
                failed.update(
                    c for c, state in updated_ws.offering_states.items() if state == "failed"
                )
            added_codes = [c for c in clean_codes if c in found_codes and c not in failed]
            not_found_codes = [c for c in clean_codes if c not in found_codes and c not in failed]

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
                store.require_current_locked(version, revision)
                ws_ver = store.set_workspace_locked(
                    updated_ws,
                    clear_orig_meta=False,
                    clear_memos=True,
                    save_cache=True,
                    filter_override=updated_flt,
                    reuse_unchanged=True,
                )
                revision = store.request_revision
                if fresh_session_box and has_valid_mybk_cookies(fresh_session_box):
                    self.mybk_storage_state = fresh_session_box
                    self.mybk_session_updated_at = monotonic()

            res = store.solve_with_gate_and_memo(updated_ws, updated_flt, overlay_snap, ws_ver)
            with self.lock:
                if self._auth_generation != auth_gen:
                    raise StaleWorkspaceError()
                store.publish_locked(ws_ver, revision, updated_flt, res)
                state_payload = state_payload_locked_getter()

            return {
                "ok": True,
                "mode": "live",
                "added_codes": added_codes,
                "unhidden_codes": unhidden_codes,
                "not_found_codes": not_found_codes,
                "state": state_payload,
                "failed_codes": [c for c in clean_codes if c in failed],
            }
        finally:
            with self.lock:
                self._extra_fetch_in_flight = False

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
        load_workspace_fn: Callable[..., dict[str, Any]],
    ) -> None:
        if self.cloud_mode and mode == "interactive":
            raise ValueError(
                "Trên bản web trực tuyến, vui lòng dùng chế độ Nhập trực tiếp (trình duyệt chạy nền bảo mật)."
            )
        eff_headless = True if self.cloud_mode else headless
        eff_user_norm = _normalize_hcmut_username(username) if mode == "credentials" else ""
        extra_codes_snap = tuple(_sanitize_extra_course_codes(extra_codes, max_items=20))
        busy_slots_snap = custom_busy_slots
        store = self.workspace_store

        with self.lock:
            if store.closed:
                raise StaleWorkspaceError()
            version, revision_at_start = store.version, store.request_revision
            if self.scan_status == "running":
                raise ValueError("Đang có phiên quét MyBK chạy nền; vui lòng chờ hoàn tất.")
            saved_storage_state = self.mybk_storage_state if mode == "session" else None
            if mode == "session" and not has_valid_mybk_cookies(saved_storage_state):
                self.clear_auth_locked(bump_generation=False)
                raise ValueError(
                    "SESSION_EXPIRED: Phiên MyBK đã hết hạn hoặc chưa đăng nhập, vui lòng đăng nhập lại."
                )
            if mode == "session":
                eff_user_norm = self._last_username_norm
            elif not eff_user_norm or eff_user_norm != self._last_username_norm:
                # Invalidate old cookies even if the next login fails after CAS.
                self.clear_auth_locked(reset_ping=True)

            cur_ws = store.workspace
            # Only a successful server-side scan can bind a workspace to this login.
            # Imported audit metadata and the last attempted username are not proof.
            same_login = store.scan_generation == self._auth_generation
            if cur_ws is not None and not same_login:
                busy_slots_snap = ()
                only_codes = ()
            if same_login and cur_ws is not None and not (tkb_only or only_codes):
                ws_sec_codes = {s.code.strip().upper() for s in cur_ws.sections}
                ws_sec_codes.update(
                    c for c, state in cur_ws.offering_states.items() if state in {"demand", "tba"}
                )
                ws_passed_codes = {
                    g.code.strip().upper() for g in cur_ws.grades if is_grade_passed(g)
                }
                carried_outside = [
                    c.code.strip().upper()
                    for c in cur_ws.courses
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
                and (monotonic() - self._ctdt_tkb_cache[1]) < _CTDT_TKB_SESSION_CACHE_TTL_SECONDS
            ):
                # The scanner copies inputs on use and returns detached cache data.
                cached_ctdt_tkb = self._ctdt_tkb_cache[2:]

            existing_ws = cur_ws if same_login and (only_codes or tkb_only) else None
            auth_gen = self._auth_generation
            self.scan_status = "running"
            self.scan_error = ""
            self.scan_progress = ScanProgress(
                stage="starting",
                percent=2,
                message="Đang chuẩn bị phiên quét chỉ đọc...",
                student_name=self.student_name,
            )
            self.notify_scan_event_locked()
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
                self.notify_scan_event_locked()

        ticket: _ScanTicket | None = None
        if queue is not None:
            try:
                ticket, q_pos, q_total, q_eta = queue.reserve(on_queue_update=_on_queue_update)
            except QueueFullError:
                with self.lock:
                    self.scan_status = "idle"
                    self.scan_progress = ScanProgress(student_name=self.student_name)
                    self.notify_scan_event_locked()
                raise
            self._track_ticket(queue, ticket, auth_gen)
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
                    self._release_ticket(queue, ticket)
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
                        self.notify_scan_event_locked()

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
                                self.notify_scan_event_locked()
                        sem.acquire()
                    acquired_sem = True

                with self.lock:
                    if self._auth_generation != auth_gen:
                        self.scan_status = "idle"
                        self.scan_error = ""
                        self.scan_progress = ScanProgress()
                        self.notify_scan_event_locked()
                        return

                scan_fn = scan_mybk_readonly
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
                if _scan_fn_accepts_ctdt_cache(scan_fn):
                    scan_kwargs["cached_ctdt_tkb"] = cached_ctdt_tkb
                    scan_kwargs["ctdt_tkb_out"] = ctdt_tkb_box
                if _scan_fn_accepts_extra_codes(scan_fn):
                    scan_kwargs["extra_codes"] = extra_codes_snap
                if _fn_accepts_kwarg(scan_fn, "mybk_health"):
                    scan_kwargs["mybk_health"] = self.current_mybk_health_status()
                if self.seat_feed_hub is not None and _fn_accepts_kwarg(scan_fn, "on_public_seats"):
                    scan_kwargs["on_public_seats"] = self._crowd_callback(
                        self.seat_feed_hub, auth_gen
                    )

                try:
                    ws = scan_fn(**scan_kwargs)
                finally:
                    scan_kwargs.clear()
                    u = ""
                    p = ""

                _release_scan_slot()

                with self.lock:
                    if self._auth_generation != auth_gen:
                        self.scan_status = "idle"
                        self.scan_error = ""
                        self.scan_progress = ScanProgress()
                        self.notify_scan_event_locked()
                        return
                    if (
                        eff_user_norm
                        and ctdt_tkb_box
                        and "ctdt_data" in ctdt_tkb_box
                        and "tkb_data" in ctdt_tkb_box
                    ):
                        self._ctdt_tkb_cache = (
                            eff_user_norm,
                            monotonic(),
                            ctdt_tkb_box["ctdt_data"],
                            ctdt_tkb_box["tkb_data"],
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
                    self.notify_scan_event_locked()

                load_workspace_fn(
                    ws,
                    save_cache=not store.is_ephemeral,
                    custom_busy_slots=busy_slots_snap,
                    expected_auth_gen=auth_gen,
                    expected_version=version,
                    expected_revision=revision_at_start,
                    partial_refresh=existing_ws is not None,
                )
                with self.lock:
                    if self._auth_generation != auth_gen:
                        self.scan_status = "idle"
                        self.scan_error = ""
                        self.scan_progress = ScanProgress()
                        self.notify_scan_event_locked()
                        return
                    if fresh_session_box:
                        self.mybk_storage_state = fresh_session_box
                        self.mybk_session_updated_at = monotonic()
                        if ctdt_tkb_box.get("exam_student_code"):
                            self._exam_student_code = ctdt_tkb_box["exam_student_code"]
                    self.scan_progress.stage = "done"
                    self.scan_progress.percent = 100
                    self.scan_status = "done"
                    self.notify_scan_event_locked()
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
                        self.notify_scan_event_locked()
                        return
                    if "SESSION_EXPIRED" in str(exc):
                        self.clear_auth_locked(bump_generation=False)
                    elif cur_ws is None or same_login:
                        if fresh_session_box and has_valid_mybk_cookies(fresh_session_box):
                            self.mybk_storage_state = fresh_session_box
                            self.mybk_session_updated_at = monotonic()
                        if (
                            eff_user_norm
                            and ctdt_tkb_box
                            and "ctdt_data" in ctdt_tkb_box
                            and "tkb_data" in ctdt_tkb_box
                        ):
                            self._ctdt_tkb_cache = (
                                eff_user_norm,
                                monotonic(),
                                ctdt_tkb_box["ctdt_data"],
                                ctdt_tkb_box["tkb_data"],
                                str(ctdt_tkb_box.get("diag_note") or ""),
                            )
                        if mode == "credentials" and eff_user_norm:
                            self._last_username_norm = eff_user_norm
                    self.scan_status = "error"
                    self.scan_error = err_msg
                    self.notify_scan_event_locked()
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
                self._release_ticket(queue, ticket)
            with self.lock:
                self.scan_status = "error"
                self.scan_error = "Không thể khởi chạy tiến trình quét nền. Vui lòng thử lại."
                self.notify_scan_event_locked()
            raise

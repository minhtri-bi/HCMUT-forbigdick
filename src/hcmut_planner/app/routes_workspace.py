"""Bootstrap, session, scan, catalog, workspace, and local Edge helper routes (Layer 5)."""

from __future__ import annotations

import copy
import math
from http import HTTPStatus
from time import monotonic
from typing import Any
from urllib.parse import SplitResult, parse_qs

from ..catalog.demo import build_demo_workspace_for_program
from ..catalog.store import (
    empty_overlay,
    get_program_by_id,
    list_faculties_and_programs,
    save_local_overlay,
)
from ..catalog.sync import check_hcmut_page_updates, fetch_and_ingest_hcmut_updates
from ..domain.models import WorkspaceData
from ..domain.text import facade_override
from ..mybk.scanner import open_dkmh_with_cached_session_browser
from .errors import _MIME, _WEB_DIR
from .routes_context import ServerContext
from .schemas import (
    CatalogFetchRequest,
    EmptyRequest,
    FetchExtraCoursesRequest,
    LocalOpenDkmhHighlighterRequest,
    ScanStartRequest,
    WorkspaceLoadRequest,
    WorkspaceProgramRequest,
    _sanitize_dkmh_highlighter_payload,
)
from .sse import SseStepResult, stream_sse
from .state import AppState, _load_demo_workspace


def _idle_scan_status_payload() -> dict[str, Any]:
    return {
        "status": "idle",
        "stage": "",
        "percent": 0,
        "message": "",
        "allowed_requests": 0,
        "blocked_requests": 0,
        "blocked_urls": [],
        "student_name": "",
        "queue_position": 0,
        "queue_total": 0,
        "queue_eta_seconds": 0,
        "partial_failed_codes": [],
        "has_mybk_session": False,
        "mybk_session_age_seconds": None,
        "error": "",
    }


def handle_bootstrap_get(handler: Any, _ctx: ServerContext, path: str) -> bool:
    """Handle explicit session-allocating bootstrap GET routes (``/``, ``/index.html``, ``/api/state``)."""
    if path in {"/", "/index.html"}:
        _sid, cur_state, sess_headers = handler._resolve_session()
        html_path = facade_override("hcmut_planner.webapp", "_WEB_DIR", _WEB_DIR) / "index.html"
        page_html = html_path.read_text(encoding="utf-8").replace(
            "__CSRF_TOKEN__", cur_state.csrf_token
        )
        handler._send_bytes(
            HTTPStatus.OK,
            page_html.encode("utf-8"),
            _MIME[".html"],
            {
                **sess_headers,
                "X-Frame-Options": "DENY",
                "Referrer-Policy": "no-referrer",
            },
        )
        return True

    if path == "/api/state":
        _sid, cur_state, sess_headers = handler._resolve_session()
        payload = cur_state.get_state_payload()
        handler._send_json(HTTPStatus.OK, payload, sess_headers)
        return True

    return False


def handle_peek_get(
    handler: Any,
    ctx: ServerContext,
    path: str,
    parsed_url: SplitResult,
) -> bool:
    """Handle read-only peek-session catalog & scan GET/SSE routes."""
    if path == "/api/catalog/programs":
        _sid, cur_state_opt, sess_headers = handler._peek_session()
        if cur_state_opt is not None:
            with cur_state_opt.lock:
                overlay_snap = cur_state_opt.catalog_overlay
        else:
            overlay_snap = empty_overlay()
        catalog_tree = facade_override(
            "hcmut_planner.webapp",
            "list_faculties_and_programs",
            list_faculties_and_programs,
        )(overlay=overlay_snap)
        handler._send_json(
            HTTPStatus.OK,
            {
                "ok": True,
                "meta": catalog_tree["meta"],
                "faculties": catalog_tree["faculties"],
            },
            sess_headers,
        )
        return True

    if path == "/api/catalog/tctd-search":
        _sid, cur_state_opt, sess_headers = handler._peek_session()
        qs = parse_qs(parsed_url.query)
        q_str = (qs.get("q") or [""])[0].strip()
        raw_mode = (qs.get("mode") or ["all"])[0].strip().lower()
        mode_val = raw_mode if raw_mode in {"recommended", "aux"} else "all"
        raw_fac = (qs.get("bucket") or qs.get("faculty") or [""])[0].strip()
        fac_str = raw_fac.lower() if mode_val == "aux" else raw_fac.upper()
        raw_inc = (qs.get("include_ineligible") or [""])[0].strip().lower()
        include_ineligible = raw_inc in {"1", "true", "yes", "on"}
        raw_limit = (qs.get("limit") or [""])[0].strip()
        try:
            limit_val = int(raw_limit) if raw_limit else 40
        except ValueError:
            limit_val = 40
        limit_val = max(1, min(100, limit_val))
        target_state = cur_state_opt if cur_state_opt is not None else ctx.state
        payload = target_state.search_tctd_catalog(
            query=q_str,
            faculty=fac_str,
            mode=mode_val,
            include_ineligible=include_ineligible,
            limit=limit_val,
        )
        handler._send_json(HTTPStatus.OK, payload, sess_headers)
        return True

    if path == "/api/scan/status":
        _sid, cur_state_opt, sess_headers = handler._peek_session()
        if cur_state_opt is not None:
            with cur_state_opt.lock:
                payload = cur_state_opt.scan_status_payload_locked()
        else:
            payload = _idle_scan_status_payload()
        handler._send_json(HTTPStatus.OK, payload, sess_headers)
        return True

    if path == "/api/scan/events":
        _sid, cur_state_opt, sess_headers = handler._peek_session()
        owner_key, owner_cap = handler._sse_owner_key_and_limit(_sid)
        last_seq_box = [0]

        def _initial_step() -> SseStepResult:
            if cur_state_opt is None:
                return [
                    ("status", {"scan": _idle_scan_status_payload(), "has_workspace": False})
                ], False
            with cur_state_opt.lock:
                last_seq_box[0] = cur_state_opt.scan_event_seq
                cur_scan = cur_state_opt.scan_status_payload_locked()
                has_ws_now = cur_state_opt.workspace is not None
            keep_going = cur_scan["status"] not in {"done", "error", "idle"}
            return [("status", {"scan": cur_scan, "has_workspace": has_ws_now})], keep_going

        def _next_step(timeout_s: float) -> SseStepResult:
            assert cur_state_opt is not None
            updated_payload: tuple[dict[str, Any], bool] | None = None
            with cur_state_opt.lock:
                if cur_state_opt._radar_closed:
                    return [], False
                if cur_state_opt.scan_event_seq == last_seq_box[0]:
                    cur_state_opt.scan_event_cond.wait(timeout=timeout_s)
                if cur_state_opt._radar_closed:
                    return [], False
                if cur_state_opt.scan_event_seq != last_seq_box[0]:
                    last_seq_box[0] = cur_state_opt.scan_event_seq
                    updated_payload = (
                        cur_state_opt.scan_status_payload_locked(),
                        cur_state_opt.workspace is not None,
                    )
            if updated_payload is not None:
                scan_snap, has_ws_snap = updated_payload
                keep_going = scan_snap["status"] not in {"done", "error", "idle"}
                return [("status", {"scan": scan_snap, "has_workspace": has_ws_snap})], keep_going
            return [], True

        stream_sse(
            handler,
            sse_limiter=ctx.sse_limiter,
            owner_key=owner_key,
            owner_limit_override=owner_cap,
            initial_step=_initial_step,
            next_step=_next_step,
            keepalive_interval_seconds=10.0,
            max_duration_seconds=300.0,
            extra_headers=sess_headers,
            reject_headers=sess_headers,
            should_continue=(
                (lambda: not cur_state_opt.is_radar_closed()) if cur_state_opt is not None else None
            ),
        )
        return True

    return False


def handle_post(
    handler: Any,
    ctx: ServerContext,
    path: str,
    body: dict[str, Any],
    sid: str | None,
    cur_state: AppState,
    sess_headers: dict[str, str],
) -> bool:
    """Handle CSRF-validated session, scan, catalog, workspace, and local Edge POST routes."""
    if path == "/api/session/clear":
        EmptyRequest.model_validate(body)
        ctx.monitor.remove_user_webhook(sid or "local")
        if ctx.sessions is not None and sid is not None:
            new_sid, new_state = ctx.sessions.rotate_session(sid)
            rot_headers = {
                **sess_headers,
                "Set-Cookie": handler._build_session_cookie_header(new_sid),
            }
            handler._send_json(
                HTTPStatus.OK,
                {"ok": True, "csrf_token": new_state.csrf_token},
                rot_headers,
            )
        else:
            cur_state.clear_workspace()
            handler._send_json(
                HTTPStatus.OK,
                {"ok": True, "csrf_token": cur_state.csrf_token},
                sess_headers,
            )
        return True

    if path == "/api/session/ping":
        EmptyRequest.model_validate(body)
        ping_res = cur_state.ping_mybk_session()
        handler._send_json(HTTPStatus.OK, ping_res, sess_headers)
        return True

    if path == "/api/session/logout_mybk":
        EmptyRequest.model_validate(body)
        cur_state.logout_mybk()
        handler._send_json(
            HTTPStatus.OK,
            {"ok": True, "has_mybk_session": False},
            sess_headers,
        )
        return True

    if path == "/api/scan/start":
        if cur_state.public_demo:
            handler._send_json(
                HTTPStatus.FORBIDDEN,
                {
                    "error": (
                        "Chế độ Demo công khai không nhận tài khoản MyBK. "
                        "Hãy chạy ứng dụng trên máy cá nhân để quét MyBK trực tiếp."
                    )
                },
                sess_headers,
            )
            return True
        req_scan = ScanStartRequest.model_validate(body)
        cur_state.start_scan(
            mode=req_scan.mode,
            username=req_scan.username,
            password=req_scan.password,
            headless=req_scan.headless,
            target_dot_hint=req_scan.target_dot_hint,
            only_codes=tuple(req_scan.only_codes),
            extra_codes=tuple(req_scan.extra_codes),
            tkb_only=req_scan.tkb_only,
            custom_busy_slots=tuple(req_scan.custom_busy_slots),
        )
        with cur_state.lock:
            start_payload = {
                "status": "running",
                "stage": cur_state.scan_progress.stage,
                "queue_position": cur_state.scan_progress.queue_position,
                "queue_total": cur_state.scan_progress.queue_total,
                "queue_eta_seconds": cur_state.scan_progress.queue_eta_seconds,
            }
        handler._send_json(HTTPStatus.ACCEPTED, start_payload, sess_headers)
        return True

    if path == "/api/catalog/check_updates":
        EmptyRequest.model_validate(body)
        now = facade_override("hcmut_planner.webapp", "monotonic", monotonic)()
        with cur_state.lock:
            if (
                cur_state.last_catalog_check_at > 0.0
                and (now - cur_state.last_catalog_check_at) < 15.0
            ):
                wait_s = max(1, int(15.0 - (now - cur_state.last_catalog_check_at)))
                handler._send_error(
                    HTTPStatus.TOO_MANY_REQUESTS,
                    f"Vui lòng chờ {wait_s} giây trước khi kiểm tra CTĐT mới lại.",
                    error_code="RATE_LIMITED",
                    extra_headers=sess_headers,
                    retry_after=wait_s,
                )
                return True
            cur_state.last_catalog_check_at = now
            overlay_snap = cur_state.catalog_overlay
        diff = facade_override(
            "hcmut_planner.webapp", "check_hcmut_page_updates", check_hcmut_page_updates
        )(min_cohort=2020, overlay=overlay_snap)
        handler._send_json(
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
        return True

    if path == "/api/catalog/fetch_updates":
        if cur_state.public_demo:
            handler._send_json(
                HTTPStatus.FORBIDDEN,
                {
                    "error": (
                        "Chế độ Demo công khai chỉ cho phép kiểm tra danh sách, "
                        "hãy chạy cục bộ để tải thêm CTĐT mới."
                    )
                },
                sess_headers,
            )
            return True
        req_fetch = CatalogFetchRequest.model_validate(body)
        now_fetch = facade_override("hcmut_planner.webapp", "monotonic", monotonic)()
        with ctx.catalog_fetch_lock:
            if ctx.catalog_fetch_in_flight[0]:
                handler._send_error(
                    HTTPStatus.TOO_MANY_REQUESTS,
                    "Đang có tiến trình tải CTĐT chạy nền. Vui lòng chờ hoàn tất.",
                    error_code="RATE_LIMITED",
                    extra_headers=sess_headers,
                    retry_after=5,
                )
                return True
            if (
                ctx.catalog_fetch_last_at[0] > 0.0
                and (now_fetch - ctx.catalog_fetch_last_at[0]) < ctx.catalog_fetch_cooldown
            ):
                wait_s = max(
                    1,
                    math.ceil(
                        ctx.catalog_fetch_cooldown - (now_fetch - ctx.catalog_fetch_last_at[0])
                    ),
                )
                handler._send_error(
                    HTTPStatus.TOO_MANY_REQUESTS,
                    f"Vui lòng chờ {wait_s} giây trước khi tải thêm CTĐT mới.",
                    error_code="RATE_LIMITED",
                    extra_headers=sess_headers,
                    retry_after=wait_s,
                )
                return True
            ctx.catalog_fetch_in_flight[0] = True
        try:
            with cur_state.lock:
                overlay_snap = cur_state.catalog_overlay
            raw_cache_dir = (
                None if cur_state.is_ephemeral else (cur_state.root_dir / "data" / "hcmut_pdfs_raw")
            )
            updated_overlay, sync_summary = facade_override(
                "hcmut_planner.webapp",
                "fetch_and_ingest_hcmut_updates",
                fetch_and_ingest_hcmut_updates,
            )(
                req_fetch.keys,
                min_cohort=2020,
                overlay=overlay_snap,
                raw_pdf_cache_dir=raw_cache_dir,
                max_items=8,
            )
            with cur_state.lock:
                cur_state.catalog_overlay = updated_overlay
                cur_state.workspace_version += 1
                cur_state._clear_memos_locked()
            if not cur_state.is_ephemeral:
                save_local_overlay(cur_state.root_dir, updated_overlay)
        finally:
            with ctx.catalog_fetch_lock:
                ctx.catalog_fetch_in_flight[0] = False
                ctx.catalog_fetch_last_at[0] = facade_override(
                    "hcmut_planner.webapp", "monotonic", monotonic
                )()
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
        handler._send_json(
            HTTPStatus.OK,
            {
                "ok": True,
                "ingested": ingested_out,
                "skipped": list(sync_summary.get("skipped", ())),
                "meta": sync_summary.get("meta", {}),
            },
            sess_headers,
        )
        return True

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
                            int(prog_meta["cohort_year"]) if prog_meta.get("cohort_year") else None
                        ),
                    }
                )
        elif req_load.source == "cache":
            if cur_state.is_ephemeral or not cur_state.cache_path.exists():
                raise ValueError("Chưa có bản quét lưu cục bộ (data/cache/latest_workspace.json).")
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
            is_demo_val = cur_state.is_demo_workspace()
        handler._send_json(
            HTTPStatus.OK,
            {
                "ok": True,
                "is_demo": is_demo_val,
                "filter": flt_dump,
                "result": result,
            },
            sess_headers,
        )
        return True

    if path == "/api/workspace/program":
        req_prog = WorkspaceProgramRequest.model_validate(body)
        try:
            payload = cur_state.set_workspace_program(req_prog.program_id or "")
        except LookupError as exc:
            handler._send_json(
                HTTPStatus.NOT_FOUND,
                {"error": str(exc)},
                sess_headers,
            )
            return True
        handler._send_json(HTTPStatus.OK, payload, sess_headers)
        return True

    if path == "/api/workspace/fetch-extra-courses":
        req_extra = FetchExtraCoursesRequest.model_validate(body)
        payload = cur_state.fetch_extra_courses(
            req_extra.codes,
            force_include=bool(req_extra.force_include),
        )
        handler._send_json(HTTPStatus.OK, payload, sess_headers)
        return True

    if path == "/api/local/open-dkmh-highlighter":
        if cur_state.public_demo:
            handler._send_json(
                HTTPStatus.FORBIDDEN,
                {
                    "error": (
                        "Chế độ Demo công khai chỉ đọc không hỗ trợ mở trình duyệt Edge cục bộ."
                    ),
                    "code": "PUBLIC_DEMO",
                },
                sess_headers,
            )
            return True
        if cur_state.cloud_mode:
            handler._send_json(
                HTTPStatus.BAD_REQUEST,
                {
                    "error": (
                        "Tính năng mở Edge với phiên MyBK đã lưu chỉ khả dụng "
                        "khi chạy cục bộ (localhost)."
                    ),
                    "code": "LOCAL_ONLY",
                },
                sess_headers,
            )
            return True
        with cur_state.lock:
            storage_snap = (
                copy.deepcopy(cur_state.mybk_storage_state)
                if cur_state.has_mybk_session() and cur_state.mybk_storage_state
                else None
            )
        if storage_snap is None:
            handler._send_json(
                HTTPStatus.BAD_REQUEST,
                {
                    "error": (
                        "Chưa có phiên đăng nhập MyBK trong bộ nhớ. "
                        "Vui lòng đăng nhập/quét MyBK trước."
                    ),
                    "code": "NO_MYBK_SESSION",
                },
                sess_headers,
            )
            return True

        req_local = LocalOpenDkmhHighlighterRequest.model_validate(body)
        clean_payload = _sanitize_dkmh_highlighter_payload(req_local.payload)
        script_path = (
            facade_override("hcmut_planner.webapp", "_WEB_DIR", _WEB_DIR)
            / "bkplan-dkmh-highlighter.user.js"
        )
        if not script_path.is_file():
            handler._send_json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {"error": "Không tìm thấy tệp script tô sáng MyBK cục bộ."},
                sess_headers,
            )
            return True
        userscript_source = script_path.read_text(encoding="utf-8")
        launch_res = facade_override(
            "hcmut_planner.webapp",
            "open_dkmh_with_cached_session_browser",
            open_dkmh_with_cached_session_browser,
        )(
            storage_snap,
            clean_payload,
            userscript_source,
        )
        handler._send_json(HTTPStatus.OK, launch_res, sess_headers)
        return True

    return False

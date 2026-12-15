"""Solver, roadmap SAT, variant enumeration, CSV, and BKalendar export routes (Layer 5)."""

from __future__ import annotations

from http import HTTPStatus
from typing import Any

from ..planner.calendar_ics import format_ical_calendar, safe_ics_filename
from ..planner.export import export_clusters_csv, export_plan_detail_csv
from ..rules.term_policy import term_policy
from .errors import StaleWorkspaceError, _safe_csv_slug
from .plan_transport import send_plan_json
from .routes_context import ServerContext
from .schemas import (
    CalendarExportRequest,
    EmptyRequest,
    ExamScanRequest,
    ExportPlanRequest,
    PlanRepairRequest,
    PlanVariantsRequest,
    RepairSelectionRequest,
    RoadmapCheckSatRequest,
    SolveRequest,
)
from .state import AppState, _build_calendar_bundle_for_state


def _request_filter(state: AppState, data: dict[str, Any]) -> SolveRequest:
    ws = state.workspace
    if ws is not None and "min_credits" not in data and term_policy(ws.term).is_summer:
        data = {"min_credits": term_policy(ws.term).default_min_credits, **data}
    return SolveRequest.model_validate(
        data, context={"workspace_prefixes": state.get_workspace_section_prefixes()}
    )


def handle_post(
    handler: Any,
    _ctx: ServerContext,
    path: str,
    body: dict[str, Any],
    _sid: str | None,
    cur_state: AppState,
    sess_headers: dict[str, str],
) -> bool:
    """Handle CSRF-validated solver, roadmap SAT, variant, CSV, and BKalendar POST routes."""
    if path == "/api/solve":
        result = cur_state.run_solve(_request_filter(cur_state, body))
        with cur_state.lock:
            if cur_state.last_result is not result:
                raise StaleWorkspaceError()
            flt = cur_state.last_filter
        send_plan_json(
            handler,
            {
                "ok": True,
                "filter": flt.model_dump(),
                "result": result,
                "requirements_audit": result.get("requirements_audit"),
            },
            sess_headers,
        )
        return True

    if path == "/api/roadmap/check-sat":
        req_sat = RoadmapCheckSatRequest.model_validate(body)
        with cur_state.lock:
            version = cur_state.workspace_version
            if req_sat.workspace_version is not None and req_sat.workspace_version != version:
                raise StaleWorkspaceError()
        eff_flt = (
            _request_filter(cur_state, req_sat.filter)
            if isinstance(req_sat.filter, dict) and req_sat.filter
            else None
        )
        sat_payload = cur_state.check_roadmap_sat_candidates(
            req_sat.codes,
            flt=eff_flt,
        )
        with cur_state.lock:
            if version != cur_state.workspace_version:
                raise StaleWorkspaceError()
        handler._send_json(HTTPStatus.OK, sat_payload, sess_headers)
        return True

    if path == "/api/plan/repair":
        preview = PlanRepairRequest.model_validate(body)
        options = cur_state.workspace_store.preview_repairs(
            preview.rank,
            preview.selection_id,
            code=preview.code,
            target_group=preview.target_group,
            protected_codes=preview.protected_codes,
            full_groups=cur_state.radar_manager.full_groups,
        )
        handler._send_json(HTTPStatus.OK, {"options": options}, sess_headers)
        return True

    if path == "/api/plan/repair/apply":
        choice = RepairSelectionRequest.model_validate(body)
        plan = cur_state.workspace_store.apply_repair(
            choice.rank, choice.selection_id, full_groups=cur_state.radar_manager.full_groups
        )
        handler._send_json(HTTPStatus.OK, {"plan": plan}, sess_headers)
        return True

    if path == "/api/plan/variants":
        req_var = PlanVariantsRequest.model_validate(body)
        with cur_state.lock:
            ws = cur_state.workspace
            res_snap = cur_state.last_result
            last_flt = cur_state.last_filter
        if ws is None or not isinstance(res_snap, dict):
            handler._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": "Chưa nạp dữ liệu MyBK."},
                sess_headers,
            )
            return True
        target_cluster = next(
            (
                cl
                for cl in res_snap.get("clusters", ())
                if isinstance(cl, dict) and int(cl.get("rank", 0)) == req_var.rank
            ),
            None,
        )
        if target_cluster is None:
            handler._send_json(
                HTTPStatus.NOT_FOUND,
                {"error": f"Không tìm thấy phương án hạng #{req_var.rank}."},
                sess_headers,
            )
            return True
        eff_flt = (
            _request_filter(cur_state, req_var.filter)
            if isinstance(req_var.filter, dict) and req_var.filter
            else last_flt
        )
        variants = cur_state.get_cluster_variants(
            req_var.rank,
            flt=eff_flt,
            max_variants=req_var.max_variants,
            base_selection_id=req_var.base_selection_id,
        )
        send_plan_json(
            handler,
            {
                "rank": req_var.rank,
                "variant_count": len(variants),
                "variants": variants,
            },
            sess_headers,
        )
        return True

    if path == "/api/export/plan.csv":
        req_exp = ExportPlanRequest.model_validate(body)
        with cur_state.lock:
            ws = cur_state.workspace
            chosen = cur_state.workspace_store.resolve_plan_variant_locked(
                req_exp.rank, req_exp.selection_id
            )
            resolved_var_idx = chosen.get("variant_index", 1)
        if not chosen or not ws:
            raise ValueError("Chưa có kế hoạch để xuất CSV.")
        csv_bytes = export_plan_detail_csv(chosen, ws.term)
        var_suffix = f"_v{resolved_var_idx}" if resolved_var_idx > 1 else ""
        term_slug = _safe_csv_slug(ws.term)
        fname = f"hcmut_{term_slug}_plan_{chosen['rank']}{var_suffix}.csv"
        handler._send_bytes(
            HTTPStatus.OK,
            csv_bytes,
            "text/csv; charset=utf-8",
            {**sess_headers, "Content-Disposition": f'attachment; filename="{fname}"'},
        )
        return True

    if path == "/api/export/clusters.csv":
        EmptyRequest.model_validate(body)
        with cur_state.lock:
            res = cur_state.last_result
            ws = cur_state.workspace
            if cur_state.workspace_store.snapshot.version != cur_state.workspace_version:
                raise StaleWorkspaceError()
        if not res or not res.get("clusters") or not ws:
            raise ValueError("Chưa có dữ liệu cụm môn để xuất CSV.")
        csv_bytes = export_clusters_csv(res)
        term_slug = _safe_csv_slug(ws.term)
        fname = f"hcmut_{term_slug}_clusters.csv"
        handler._send_bytes(
            HTTPStatus.OK,
            csv_bytes,
            "text/csv; charset=utf-8",
            {**sess_headers, "Content-Disposition": f'attachment; filename="{fname}"'},
        )
        return True

    if path == "/api/calendar/exams/scan":
        req_exam = ExamScanRequest.model_validate(body)
        try:
            scan = cur_state.session_runner.scan_exams(req_exam.semester)
        except ValueError as exc:
            if not str(exc).startswith("SESSION_EXPIRED:"):
                raise
            handler._send_error(
                HTTPStatus.UNAUTHORIZED,
                "Hãy đăng nhập lại MyBK để quét lịch thi.",
                error_code="SESSION_EXPIRED",
                extra_headers=sess_headers,
            )
            return True
        handler._send_json(HTTPStatus.OK, scan, sess_headers)
        return True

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
                    "is_custom_block": bool(ev.get("is_custom_block", False)),
                    "custom_block_id": str(ev.get("custom_block_id") or ""),
                    "custom_kind": str(ev.get("custom_kind") or ""),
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
            handler._send_json(
                HTTPStatus.OK,
                {
                    "ok": True,
                    "calendar_name": bundle["calendar_name"],
                    "semester": bundle["semester"],
                    "exam_kind": bundle.get("exam_kind"),
                    "start_monday": bundle["start_monday"],
                    "single_week_current": bundle["single_week_current"],
                    "week_range_label": bundle["week_range_label"],
                    "event_count": bundle["event_count"],
                    "excluded_holiday_weeks": bundle["excluded_holiday_weeks"],
                    "events": clean_events,
                    "dkmh_reminder": bundle["dkmh_reminder"],
                    "selected_rank": bundle.get("selected_rank"),
                    "selected_variant_index": bundle.get("selected_variant_index"),
                },
                sess_headers,
            )
            return True
        ics_bytes = format_ical_calendar(bundle["events"], calendar_name=bundle["calendar_name"])
        fname = safe_ics_filename(bundle["calendar_name"] or bundle["semester"])
        handler._send_bytes(
            HTTPStatus.OK,
            ics_bytes,
            "text/calendar; charset=utf-8",
            {
                **sess_headers,
                "Content-Disposition": f'attachment; filename="{fname}"',
            },
        )
        return True

    return False

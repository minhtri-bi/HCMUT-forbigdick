"""BK Seat Radar HTTP & SSE routes (Layer 5)."""

from __future__ import annotations

from http import HTTPStatus
from typing import Any
from urllib.parse import SplitResult, parse_qs

from ..catalog.matcher import lookup_catalog_course, search_all_catalog_courses
from .errors import PublicDemoForbiddenError
from .routes_context import ServerContext
from .schemas import (
    EmptyRequest,
    RadarCourseGroupsRequest,
    RadarDiscoverRequest,
    RadarExplicitRuleAddRequest,
    RadarPersonalRefreshRequest,
    RadarRuleRemoveRequest,
    RadarSessionWatchRequest,
    RadarSmartConfigRequest,
    RadarWebhookSetRequest,
)
from .sse import SseEvent, SseStepResult, stream_sse
from .state import AppState


def _default_unauthenticated_radar_payload(ctx: ServerContext) -> dict[str, Any]:
    return {
        "explicit_rules": [],
        "max_explicit_rules": 12,
        "smart_config": {
            "enabled": False,
            "min_score_gain": 2.0,
            "focus_pillar": "any",
            "baseline_rank": 1,
            "cooldown_seconds": 180,
            "max_alerts_per_hour": 12,
        },
        "opportunities": [],
        "alerts": [],
        "watched_courses_count": 0,
        "has_live_session": False,
        "public_demo": ctx.state.public_demo,
        "webhook": {"configured": False, "masked": ""},
        "feed": ctx.seat_observer.public_status(),
        "live_seats": {},
        "live_summary": {
            "watched_courses": 0,
            "open_sections_count": 0,
            "full_sections_count": 0,
            "total_seats_left": 0,
            "last_updated_at": "",
            "last_age_seconds": None,
        },
        "quick_pick_courses": [],
        "session_watch": {
            "active": False,
            "max_duration_minutes": 30,
            "interval_seconds": 35,
            "remaining_seconds": 0,
            "started_at": None,
            "expires_at": None,
            "polls_completed": 0,
            "last_poll_at": None,
            "paused_reason": "",
            "cooldown_remaining_s": 0,
            "min_duration_minutes": 5,
            "max_duration_limit_minutes": 240,
            "min_interval_seconds": 30,
        },
    }


def handle_peek_get(
    handler: Any,
    ctx: ServerContext,
    path: str,
    parsed_url: SplitResult,
) -> bool:
    """Handle read-only peek-session ``/api/radar/*`` GET & SSE routes."""
    if path == "/api/radar/state":
        _sid, cur_state_opt, sess_headers = handler._peek_session()
        radar_payload = (
            cur_state_opt.get_radar_snapshot()
            if cur_state_opt is not None
            else _default_unauthenticated_radar_payload(ctx)
        )
        handler._send_json(
            HTTPStatus.OK,
            {"ok": True, "radar": radar_payload},
            sess_headers,
        )
        return True

    if path == "/api/radar/catalog-search":
        _sid, cur_state_opt, sess_headers = handler._peek_session()
        qs = parse_qs(parsed_url.query)
        q_str = (qs.get("q", [""])[0] or "").strip()[:80]
        code_str = (qs.get("code", [""])[0] or "").strip().upper()[:16]
        try:
            lim = max(1, min(30, int(qs.get("limit", ["16"])[0])))
        except (TypeError, ValueError):
            lim = 16
        if cur_state_opt is not None:
            res_payload = cur_state_opt.search_radar_catalog(query=q_str, code=code_str, limit=lim)
        else:
            cat_items = [
                {
                    "exists": True,
                    "code": cm["code"],
                    "name": cm["name"],
                    "credits": cm["credits"],
                    "in_workspace": False,
                    "in_catalog": True,
                    "has_live_groups": False,
                    "not_open_in_term": False,
                    "can_fetch_live": False,
                    "source": "catalog",
                    "age_seconds": None,
                    "groups_count": 0,
                    "open_groups_count": 0,
                    "full_groups_count": 0,
                    "total_seats_left": 0,
                    "groups": [],
                }
                for cm in search_all_catalog_courses(query=q_str, limit=lim)
            ]
            exact_hit = lookup_catalog_course(code_str) if code_str else None
            exact_payload = (
                {
                    "exists": exact_hit is not None,
                    "code": code_str,
                    "name": exact_hit["name"] if exact_hit else code_str,
                    "credits": exact_hit["credits"] if exact_hit else 0,
                    "in_workspace": False,
                    "in_catalog": exact_hit is not None,
                    "has_live_groups": False,
                    "not_open_in_term": False,
                    "can_fetch_live": False,
                    "source": "catalog" if exact_hit else "",
                    "age_seconds": None,
                    "groups_count": 0,
                    "open_groups_count": 0,
                    "full_groups_count": 0,
                    "total_seats_left": 0,
                    "groups": [],
                }
                if code_str
                else None
            )
            res_payload = {
                "ok": True,
                "query": q_str,
                "items": cat_items,
                "total": len(cat_items),
                "exact_course": exact_payload,
                "has_live_session": False,
            }
        handler._send_json(HTTPStatus.OK, res_payload, sess_headers)
        return True

    if path == "/api/radar/events":
        _sid, cur_state_opt, sess_headers = handler._peek_session()
        owner_key, owner_cap = handler._sse_owner_key_and_limit(_sid)
        last_seq_box = [0]
        seen_ids: set[str] = set()

        def _initial_step() -> SseStepResult:
            if cur_state_opt is None:
                return [("snapshot", {"ok": True, "radar": None})], False
            init_snap, last_seq, init_seen = cur_state_opt.get_radar_snapshot_with_seq()
            last_seq_box[0] = last_seq
            seen_ids.update(init_seen)
            return [("snapshot", {"ok": True, "radar": init_snap})], (
                not cur_state_opt.is_radar_closed()
            )

        def _next_step(timeout_s: float) -> SseStepResult:
            assert cur_state_opt is not None
            new_alerts: list[dict[str, Any]] = []
            seq_changed = False
            with cur_state_opt.lock:
                if (
                    cur_state_opt.radar_alert_seq == last_seq_box[0]
                    and not cur_state_opt._radar_closed
                ):
                    cur_state_opt.radar_alert_cond.wait(timeout=timeout_s)
                if cur_state_opt._radar_closed:
                    return [], False
                if cur_state_opt.radar_alert_seq != last_seq_box[0]:
                    last_seq_box[0] = cur_state_opt.radar_alert_seq
                    seq_changed = True
                    for al in list(cur_state_opt.radar_alerts):
                        if al.alert_id not in seen_ids:
                            seen_ids.add(al.alert_id)
                            new_alerts.append(al.model_dump(mode="json"))
            if new_alerts:
                events: list[SseEvent] = [
                    ("seat_alert", al_dict) for al_dict in reversed(new_alerts)
                ]
                events.append(
                    ("snapshot", {"ok": True, "radar": cur_state_opt.get_radar_snapshot()})
                )
                return events, True
            if seq_changed:
                return [
                    ("snapshot", {"ok": True, "radar": cur_state_opt.get_radar_snapshot()})
                ], True
            return [], True

        stream_sse(
            handler,
            sse_limiter=ctx.sse_limiter,
            owner_key=owner_key,
            owner_limit_override=owner_cap,
            initial_step=_initial_step,
            next_step=_next_step,
            keepalive_interval_seconds=15.0,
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
    _sid: str | None,
    cur_state: AppState,
    sess_headers: dict[str, str],
) -> bool:
    """Handle CSRF-validated ``/api/radar/*`` POST routes."""
    if path == "/api/radar/discover":
        req_disc = RadarDiscoverRequest.model_validate(body)
        disc_res = cur_state.discover_radar_opportunities(
            baseline_rank=req_disc.baseline_rank,
            min_score_gain=req_disc.min_score_gain,
            focus_pillar=req_disc.focus_pillar,
            max_opportunities=req_disc.max_opportunities,
        )
        handler._send_json(HTTPStatus.OK, disc_res, sess_headers)
        return True

    if path == "/api/radar/watch/add":
        req_add = RadarExplicitRuleAddRequest.model_validate(body)
        add_res = cur_state.add_radar_rule(
            course_code=req_add.course_code,
            target_group=req_add.target_group,
            allowed_prefixes=req_add.allowed_prefixes,
            min_seats=req_add.min_seats,
            fit_current_schedule=req_add.fit_current_schedule,
            campus_pref=req_add.campus_pref,
            protect_free_weekdays=req_add.protect_free_weekdays,
        )
        handler._send_json(HTTPStatus.OK, add_res, sess_headers)
        return True

    if path == "/api/radar/watch/remove":
        req_rem = RadarRuleRemoveRequest.model_validate(body)
        rem_res = cur_state.remove_radar_rule(req_rem.rule_id)
        handler._send_json(HTTPStatus.OK, rem_res, sess_headers)
        return True

    if path == "/api/radar/smart":
        req_sm = RadarSmartConfigRequest.model_validate(body)
        sm_res = cur_state.update_radar_smart_config(
            enabled=req_sm.enabled,
            min_score_gain=req_sm.min_score_gain,
            focus_pillar=req_sm.focus_pillar,
            baseline_rank=req_sm.baseline_rank,
            cooldown_seconds=req_sm.cooldown_seconds,
            max_alerts_per_hour=req_sm.max_alerts_per_hour,
        )
        handler._send_json(HTTPStatus.OK, sm_res, sess_headers)
        return True

    if path == "/api/radar/alerts/clear":
        EmptyRequest.model_validate(body)
        clr_res = cur_state.clear_radar_alerts()
        handler._send_json(HTTPStatus.OK, clr_res, sess_headers)
        return True

    if path in {"/api/radar/webhook", "/api/radar/webhook/remove"}:
        if cur_state.public_demo:
            raise PublicDemoForbiddenError(
                "Chế độ Demo công khai chỉ đọc không hỗ trợ cấu hình Discord Webhook."
            )
        client_ip = handler._client_ip()
        ip_ok, ip_retry_s = ctx.monitor.check_webhook_ip_rate_limit(client_ip)
        if not ip_ok:
            handler._send_json(
                HTTPStatus.TOO_MANY_REQUESTS,
                {
                    "ok": False,
                    "error": f"Bạn thao tác quá nhanh. Vui lòng chờ {ip_retry_s} giây rồi thử lại.",
                    "code": "RATE_LIMITED",
                    "retry_after_s": ip_retry_s,
                },
                {**sess_headers, "Retry-After": str(ip_retry_s)},
            )
            return True
        if path == "/api/radar/webhook":
            req_rwh = RadarWebhookSetRequest.model_validate(body)
            rwh_res = cur_state.set_radar_webhook(
                req_rwh.webhook_url,
                send_test=req_rwh.send_test,
            )
            handler._send_json(HTTPStatus.OK, rwh_res, sess_headers)
            return True
        EmptyRequest.model_validate(body)
        rm_rwh = cur_state.remove_radar_webhook()
        handler._send_json(HTTPStatus.OK, rm_rwh, sess_headers)
        return True

    if path == "/api/radar/refresh":
        req_ref = RadarPersonalRefreshRequest.model_validate(body)
        ref_res = cur_state.trigger_personal_radar_refresh(req_ref.codes)
        if ref_res.get("rate_limited"):
            retry_s = int(ref_res.get("retry_after_s", 30))
            handler._send_json(
                HTTPStatus.TOO_MANY_REQUESTS,
                ref_res,
                {**sess_headers, "Retry-After": str(retry_s)},
            )
            return True
        handler._send_json(HTTPStatus.OK, ref_res, sess_headers)
        return True

    if path == "/api/radar/session-watch":
        req_sw = RadarSessionWatchRequest.model_validate(body)
        sw_res = cur_state.set_radar_session_watch(
            active=req_sw.active,
            max_duration_minutes=req_sw.max_duration_minutes,
            interval_seconds=req_sw.interval_seconds,
        )
        handler._send_json(HTTPStatus.OK, sw_res, sess_headers)
        return True

    if path == "/api/radar/course-groups":
        req_cg = RadarCourseGroupsRequest.model_validate(body)
        cg_res = cur_state.fetch_radar_course_groups(req_cg.course_code)
        if cg_res.get("rate_limited"):
            retry_s = int(cg_res.get("retry_after_s", 5))
            handler._send_json(
                HTTPStatus.TOO_MANY_REQUESTS,
                cg_res,
                {**sess_headers, "Retry-After": str(retry_s)},
            )
            return True
        handler._send_json(HTTPStatus.OK, cg_res, sess_headers)
        return True

    return False

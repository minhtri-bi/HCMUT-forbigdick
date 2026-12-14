"""Per-session Seat Radar subscriptions, live seat view, personal watcher, and alert stream (Layer 5).

Collaborates with ``WorkspaceStore`` (through its single write gate) and ``MybkSessionRunner``
(for MyBK session cookies & scan-queue concurrency slots) without touching disk or leaking PII.
"""

from __future__ import annotations

import copy
import re
import secrets
import threading
from collections import deque
from collections.abc import Sequence
from datetime import datetime, timedelta, timezone
from time import monotonic
from typing import Any
from urllib.error import HTTPError, URLError

from ..catalog.matcher import lookup_catalog_course, search_all_catalog_courses
from ..domain.models import (
    InteractiveFilter,
    RadarCampusPref,
    RadarFocusPillar,
    RubricUpgradeOpportunity,
    SeatAlertEvent,
    SeatSnapshotEvent,
    SeatWatchRule,
    SmartRubricWatchConfig,
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
)
from ..domain.schedule import (
    find_matching_section_for_group,
    section_has_internal_campus_violation,
    sections_conflict,
)
from ..domain.text import fold_vi, norm_group_key
from ..mybk.monitor import (
    MybkHealthMonitor,
    mask_discord_webhook,
    parse_discord_webhook,
)
from ..mybk.scanner import quick_fetch_extra_courses_via_http
from ..mybk.seat_radar import (
    EphemeralObserverPoller,
    SeatFeedHub,
    dispatch_radar_discord_alert,
    send_radar_discord_alert,
)
from ..planner.rubric import _extract_plan_course_groups
from ..planner.scoring import _section_hits_busy_slots
from ..planner.upgrade_radar import (
    discover_rubric_upgrade_targets,
    evaluate_seat_event_for_session,
)
from ..rules.term_policy import term_policy
from ..rules.tracks import group_matches_prefixes
from .errors import PublicDemoForbiddenError, StaleWorkspaceError
from .queues import QueueFullError
from .session_runner import MybkSessionRunner, _format_scan_worker_error
from .workspace_store import WorkspaceStore, _fn_accepts_kwarg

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


class SessionRadarManager:
    """Manages per-session RAM-only Seat Radar rules, personal watch, snapshots, and alerts."""

    def __init__(
        self,
        *,
        lock: threading.Lock,
        workspace_store: WorkspaceStore,
        session_runner: MybkSessionRunner,
        public_demo: bool = False,
        radar_session_id: str | None = None,
        health_monitor: MybkHealthMonitor | None = None,
        seat_feed_hub: SeatFeedHub | None = None,
        seat_observer: EphemeralObserverPoller | None = None,
    ) -> None:
        self.lock = lock
        self.workspace_store = workspace_store
        self.session_runner = session_runner
        self.public_demo = public_demo
        self.radar_session_id: str = radar_session_id or f"rad_{secrets.token_hex(8)}"
        self.health_monitor = health_monitor
        self.seat_feed_hub = seat_feed_hub
        self.seat_observer = seat_observer

        self.explicit_rules: list[SeatWatchRule] = []
        self.smart_config: SmartRubricWatchConfig = SmartRubricWatchConfig()
        self.opportunities: list[RubricUpgradeOpportunity] = []
        self.alerts: deque[SeatAlertEvent] = deque(maxlen=50)
        self.alert_seq: int = 0
        self.alert_cond: threading.Condition = threading.Condition(self.lock)
        self.discord_webhook: str = ""
        self.last_personal_refresh_at: float = 0.0
        self.last_webhook_test_at: float = 0.0
        self.watch_active: bool = False
        self.watch_max_minutes: int = _RADAR_WATCH_DEFAULT_MINUTES
        self.watch_interval_s: int = _RADAR_WATCH_DEFAULT_INTERVAL_SECONDS
        self.watch_started_at: str = ""
        self.watch_expires_at: str = ""
        self.watch_expires_mono: float = 0.0
        self.watch_polls: int = 0
        self.watch_last_poll_at: str = ""
        self.watch_paused_reason: str = ""
        self.refresh_cursor: int = 0
        self.unavailable_courses: set[str] = set()
        self.last_group_lookup_at: float = 0.0
        self.closed: bool = False

    def clear_locked(self) -> None:
        self.explicit_rules.clear()
        self.smart_config = SmartRubricWatchConfig()
        self.opportunities.clear()
        self.alerts.clear()
        self.discord_webhook = ""
        self.last_personal_refresh_at = 0.0
        self.last_webhook_test_at = 0.0
        self.watch_active = False
        self.watch_started_at = ""
        self.watch_expires_at = ""
        self.watch_expires_mono = 0.0
        self.watch_polls = 0
        self.watch_last_poll_at = ""
        self.watch_paused_reason = ""
        self.refresh_cursor = 0
        self.unavailable_courses.clear()
        self.last_group_lookup_at = 0.0
        self.alert_seq += 1
        self.alert_cond.notify_all()

    def pause_watch_locked(self, reason: str = "") -> None:
        if self.closed:
            return
        self.watch_active = False
        self.watch_expires_mono = 0.0
        self.watch_expires_at = ""
        self.watch_paused_reason = reason
        self.alert_seq += 1
        self.alert_cond.notify_all()

    def close(self) -> None:
        """Mark session streams closed and wake waiting radar + scan SSE clients."""
        with self.lock:
            if self.closed:
                return
            self.closed = True
            self.clear_locked()
            tickets = self.session_runner.close_locked()
            self.workspace_store.clear_locked()
            self.workspace_store.closed = True
        for ticket, queue in tickets.items():
            queue.cancel_waiting(ticket)
        self.unregister_from_hub()

    def is_closed(self) -> bool:
        with self.lock:
            return self.closed

    def unregister_from_hub(self) -> None:
        if self.seat_feed_hub is not None:
            self.seat_feed_hub.unregister_session(self.radar_session_id)

    def watched_codes_locked(self) -> set[str]:
        codes: set[str] = {r.course_code.upper() for r in self.explicit_rules}
        if self.smart_config.enabled:
            for opp in self.opportunities[:10]:
                codes.add(opp.target_code.upper())
        return codes

    def sync_subscription(self) -> None:
        hub = self.seat_feed_hub
        if hub is None:
            return
        with self.lock:
            if self.closed:
                return
            codes = self.watched_codes_locked()
            ws = self.workspace_store.workspace
            dot_id = ws.dot_dk_name if ws is not None else ""
            sid = self.radar_session_id
            # Hub dispatch releases its lock before invoking session callbacks.
            if codes:
                hub.register_session(
                    sid, codes, callback=self.on_seat_snapshot_event, dot_id=dot_id
                )
            else:
                hub.unregister_session(sid)

    @staticmethod
    def build_baseline_sections_map(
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

    def full_groups(self, ws: WorkspaceData, plan: dict[str, Any]) -> frozenset[tuple[str, str]]:
        """Read cached closures only; previews never start polling or subscribe a student."""
        hub = self.seat_feed_hub
        if hub is None:
            return frozenset()
        full = set()
        for code in _extract_plan_course_groups(plan):
            event = hub.cache.get(code, dot_id=ws.dot_dk_name, term=ws.term)
            if event is not None:
                # Public snapshots encode missing capacity as zero, unlike workspace rows.
                full.update((code, s.label) for s in event.sections if s.capacity > 0 and s.is_full)
        return frozenset(full)

    def build_course_live_entry(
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

        summer = term_policy(term).is_summer

        def _fits_current_schedule(sec_obj: WorkspaceSection) -> bool:
            if summer and (not sec_obj.slots or sec_obj.has_tba):
                return False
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
            private = (
                {s.label: s for s in ws_secs_by_code.get(code_u, ())}
                if summer and dot_id and ev.dot_id == dot_id and ev.term == term
                else {}
            )
            for sec in ev.sections:
                ws_sec = private.get(sec.label)
                if ws_sec is None or ws_sec.slots != sec.slots:
                    ws_sec = sec.to_workspace_section()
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
            # The first twelve rows favour open groups; never hide a selected closed lab.
            "full_groups": [r["group"] for r in rows if r["is_full"]],
            "sections": rows if max_sections is None else rows[:max_sections],
        }
        return entry, age_f

    def build_live_view(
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

        base_sections_by_code = self.build_baseline_sections_map(ws, baseline, ws_secs_by_code)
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
            entry, age_f = self.build_course_live_entry(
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

    def get_snapshot_with_seq(self) -> tuple[dict[str, Any], int, set[str]]:
        """Atomically capture radar snapshot, alert sequence, and alert IDs for SSE sync."""
        now = monotonic()
        with self.lock:
            if (
                self.watch_active
                and self.watch_expires_mono > 0.0
                and now >= self.watch_expires_mono
            ):
                self.watch_active = False
                self.watch_expires_mono = 0.0
                self.watch_expires_at = ""
                self.watch_paused_reason = "Đã hết thời gian theo dõi tối đa bạn đặt."
            if self.watch_active and not self.session_runner.has_mybk_session():
                self.watch_active = False
                self.watch_expires_mono = 0.0
                self.watch_expires_at = ""
                self.watch_paused_reason = "Phiên MyBK không còn hiệu lực."

            seq = self.alert_seq
            rules_obj = tuple(self.explicit_rules)
            opps_obj = tuple(self.opportunities)
            rules = [r.model_dump(mode="json") for r in rules_obj]
            smart = self.smart_config.model_dump(mode="json")
            opps = [o.model_dump(mode="json") for o in opps_obj]
            alerts = [a.model_dump(mode="json") for a in self.alerts]
            seen_ids = {a.alert_id for a in self.alerts}
            wh_masked = mask_discord_webhook(self.discord_webhook) if self.discord_webhook else ""
            has_live_session = (not self.public_demo) and self.session_runner.has_mybk_session()
            watched_count = len(self.watched_codes_locked())
            ws = self.workspace_store.workspace
            flt = self.workspace_store.last_filter
            overlay = self.workspace_store.catalog_overlay
            unavailable_snap = set(self.unavailable_courses)
            baseline = self.workspace_store.resolve_baseline_cluster_locked(
                self.smart_config.baseline_rank
            )
            refreshed = self.workspace_store.snapshot.version != self.workspace_store.version
            result = self.workspace_store.last_result if refreshed else None
            rem_watch_s = (
                max(0, int(self.watch_expires_mono - now))
                if (self.watch_active and self.watch_expires_mono > 0.0)
                else 0
            )
            cooldown_rem_s = (
                max(
                    0,
                    int(
                        _RADAR_PERSONAL_REFRESH_COOLDOWN_SECONDS
                        - (now - self.last_personal_refresh_at)
                    ),
                )
                if self.last_personal_refresh_at > 0.0
                else 0
            )
            session_watch = {
                "active": bool(self.watch_active and has_live_session and rem_watch_s > 0),
                "max_duration_minutes": self.watch_max_minutes,
                "interval_seconds": self.watch_interval_s,
                "remaining_seconds": rem_watch_s,
                "started_at": self.watch_started_at or None,
                "expires_at": self.watch_expires_at or None,
                "polls_completed": self.watch_polls,
                "last_poll_at": self.watch_last_poll_at or None,
                "paused_reason": self.watch_paused_reason,
                "cooldown_remaining_s": cooldown_rem_s,
                "min_duration_minutes": _RADAR_WATCH_MIN_MINUTES,
                "max_duration_limit_minutes": _RADAR_WATCH_MAX_MINUTES,
                "min_interval_seconds": _RADAR_WATCH_MIN_INTERVAL_SECONDS,
            }

        live_seats, live_summary, quick_picks = self.build_live_view(
            ws=ws,
            flt=flt,
            baseline=baseline,
            rules=rules_obj,
            opps=opps_obj,
            unavailable_codes=unavailable_snap,
            overlay=overlay,
        )
        # Explicit one-off refreshes need not have a watch rule. Send only closed
        # labels, and an empty list when a previously full group has reopened.
        plan_full_groups: dict[str, list[str]] = {}
        if ws is not None and result:
            for plan in result.get("clusters", ()):
                for code in _extract_plan_course_groups(plan):
                    if code not in live_seats:
                        plan_full_groups.setdefault(code, [])
            for sec in ws.sections:
                if sec.code in plan_full_groups and sec.is_full:
                    plan_full_groups[sec.code].append(sec.label)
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
            "plan_full_groups": plan_full_groups,
            "live_summary": live_summary,
            "quick_pick_courses": quick_picks,
            "session_watch": session_watch,
        }
        return snap, seq, seen_ids

    def get_snapshot(self) -> dict[str, Any]:
        snap, _seq, _seen = self.get_snapshot_with_seq()
        return snap

    def set_session_watch(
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
        now = monotonic()
        if not active:
            with self.lock:
                self.watch_active = False
                self.watch_max_minutes = clamped_min
                self.watch_interval_s = clamped_int
                self.watch_expires_mono = 0.0
                self.watch_expires_at = ""
                self.watch_paused_reason = ""
                self.alert_seq += 1
                self.alert_cond.notify_all()
            return {"ok": True, "radar": self.get_snapshot()}

        needs_login = False
        with self.lock:
            if (
                not self.session_runner.has_mybk_session()
                or not self.session_runner.mybk_storage_state
            ):
                needs_login = True
            else:
                now_dt = datetime.now(_VN_TZ)
                exp_dt = now_dt + timedelta(minutes=clamped_min)
                self.watch_active = True
                self.watch_max_minutes = clamped_min
                self.watch_interval_s = clamped_int
                self.watch_started_at = now_dt.isoformat(timespec="seconds")
                self.watch_expires_at = exp_dt.isoformat(timespec="seconds")
                self.watch_expires_mono = now + clamped_min * 60.0
                self.watch_paused_reason = ""
                self.alert_seq += 1
                self.alert_cond.notify_all()
        if needs_login:
            return {
                "ok": False,
                "needs_login": True,
                "error": "Cần đăng nhập tài khoản MyBK trước khi bật tự quét liên tục.",
                "radar": self.get_snapshot(),
            }
        return {"ok": True, "radar": self.get_snapshot()}

    def discover_opportunities(
        self,
        *,
        baseline_rank: int = 1,
        min_score_gain: float = 1.0,
        focus_pillar: RadarFocusPillar = "any",
        max_opportunities: int = 10,
    ) -> dict[str, Any]:
        with self.lock:
            ws = self.workspace_store.workspace
            flt = self.workspace_store.last_filter
            overlay = self.workspace_store.catalog_overlay
            snapshot = self.workspace_store.snapshot
            baseline = self.workspace_store.resolve_baseline_cluster_locked(baseline_rank)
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
            if (
                self.closed
                or self.workspace_store.workspace is not ws
                or self.workspace_store.snapshot is not snapshot
            ):
                raise StaleWorkspaceError()
            self.opportunities = list(opps)
            self.smart_config = self.smart_config.model_copy(
                update={"baseline_rank": int(baseline.get("rank", baseline_rank))}
            )
        self.sync_subscription()
        return {
            "ok": True,
            "baseline_rank": int(baseline.get("rank", baseline_rank)),
            "baseline_score": float(baseline.get("rubric_score", 0.0)),
            "opportunities": [o.model_dump(mode="json") for o in opps],
            "radar": self.get_snapshot(),
        }

    def add_rule(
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
            ws = self.workspace_store.workspace
            overlay = self.workspace_store.catalog_overlay
            unavailable_snap = set(self.unavailable_courses)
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
            if self.closed:
                raise ValueError("Phiên làm việc đã kết thúc.")
            for existing in self.explicit_rules:
                if existing.course_code == code_up and existing.target_group == grp_up:
                    raise ValueError(
                        f"Môn {code_up}{f' ({grp_up})' if grp_up else ''} đã có trong danh sách theo dõi."
                    )
            if len(self.explicit_rules) >= _MAX_RADAR_EXPLICIT_RULES:
                raise ValueError(
                    f"Chỉ theo dõi tối đa {_MAX_RADAR_EXPLICIT_RULES} quy tắc trong một phiên."
                )
            if not prefs and self.workspace_store.last_filter.allowed_prefixes:
                prefs = tuple(self.workspace_store.last_filter.allowed_prefixes)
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
            self.explicit_rules.append(rule)
            self.alert_seq += 1
            self.alert_cond.notify_all()
        self.sync_subscription()
        return {
            "ok": True,
            "rule": rule.model_dump(mode="json"),
            "radar": self.get_snapshot(),
        }

    def search_catalog(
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
            ws = self.workspace_store.workspace
            flt = self.workspace_store.last_filter
            overlay = self.workspace_store.catalog_overlay
            unavailable_snap = set(self.unavailable_courses)
            baseline = self.workspace_store.resolve_baseline_cluster_locked(
                self.smart_config.baseline_rank
            )
            has_live_session = (not self.public_demo) and self.session_runner.has_mybk_session()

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

        base_sections_by_code = self.build_baseline_sections_map(ws, baseline, ws_secs_by_code)
        active_prefixes = tuple(p.strip().upper() for p in flt.allowed_prefixes if str(p).strip())
        hub = self.seat_feed_hub

        def _course_detail_payload(cu: str) -> dict[str, Any]:
            entry, _age = self.build_course_live_entry(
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

    def fetch_course_groups(self, course_code: str) -> dict[str, Any]:
        """Return live spread-out groups for a course (fetching read-only via MyBK if absent)."""
        code_up = str(course_code or "").strip().upper()
        if not code_up or not _RADAR_COURSE_CODE_RE.fullmatch(code_up):
            raise ValueError("Mã môn không hợp lệ (VD: CO2039, EE2003, MT1003).")

        now = monotonic()
        with self.lock:
            ws = self.workspace_store.workspace
            overlay = self.workspace_store.catalog_overlay
            has_live = (not self.public_demo) and self.session_runner.has_mybk_session()
            storage_snap = (
                copy.deepcopy(self.session_runner.mybk_storage_state) if has_live else None
            )
            auth_gen = self.session_runner._auth_generation
            last_lookup = self.last_group_lookup_at

        dot_id = (ws.dot_dk_name or "") if ws is not None else ""
        ws_term = (ws.term or "") if ws is not None else ""
        hub = self.seat_feed_hub
        hub_ev = hub.cache.get(code_up, dot_id=dot_id, term=ws_term) if hub is not None else None
        ws_secs = (
            [s for s in ws.sections if s.code.strip().upper() == code_up] if ws is not None else []
        )
        cat_hit = lookup_catalog_course(code_up, overlay=overlay)

        if (
            ws is not None
            and term_policy(ws.term).is_summer
            and ws.offering_states.get(code_up) in {"demand", "tba"}
        ):
            return {
                "ok": False,
                "offering_state": ws.offering_states[code_up],
                "error": "Môn chưa có nhóm lớp với lịch học đầy đủ để theo dõi.",
            }
        if hub_ev is not None or ws_secs:
            res = self.search_catalog(code=code_up, limit=1)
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
            res = self.search_catalog(code=code_up, limit=1)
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
            self.last_group_lookup_at = now

        fresh_box: dict[str, Any] = {}
        extra_kw: dict[str, Any] = {
            "storage_state": storage_snap,
            "target_dot_hint": dot_id,
            "session_out": fresh_box,
        }
        fetch_fn = quick_fetch_extra_courses_via_http
        if _fn_accepts_kwarg(fetch_fn, "mybk_health"):
            extra_kw["mybk_health"] = self.session_runner.current_mybk_health_status()
        if hub is not None and _fn_accepts_kwarg(fetch_fn, "on_public_seats"):

            def _emit_lookup(
                d_id: str, term_s: str, c_s: str, secs_t: tuple[WorkspaceSection, ...]
            ) -> None:
                if self.is_closed():
                    return
                hub.publish_public_sections(d_id, term_s, c_s, secs_t, source="personal")

            extra_kw["on_public_seats"] = _emit_lookup

        try:
            updated_ws = self.session_runner.run_with_scan_slot(fetch_fn, ws, [code_up], **extra_kw)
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
                    self.pause_watch_locked(msg)
            return {
                "ok": False,
                "session_expired": is_auth_err,
                "error": msg,
            }

        finished_at = monotonic()
        if code_up in updated_ws.scan_audit.failed_codes:
            return {"ok": False, "error": f"Chưa xác nhận được lớp mở của {code_up}. Hãy thử lại."}
        found_secs = [s for s in updated_ws.sections if s.code.strip().upper() == code_up]
        live_version = None
        with self.lock:
            if self.closed:
                return {"ok": False, "error": "Phiên làm việc đã kết thúc."}
            if (
                self.session_runner._auth_generation != auth_gen
                or self.workspace_store.workspace is not ws
            ):
                raise StaleWorkspaceError()
            if updated_ws.term != ws.term or updated_ws.dot_dk_name != ws.dot_dk_name:
                raise StaleWorkspaceError()
            if fresh_box.get("cookies"):
                self.session_runner.mybk_storage_state = fresh_box
                self.session_runner.mybk_session_updated_at = finished_at
            evidence = updated_ws.offering_states.get(code_up)
            if found_secs or evidence in {"demand", "tba"}:
                self.unavailable_courses.discard(code_up)
            else:
                self.unavailable_courses.add(code_up)
            before = self.workspace_store.version
            after = self.workspace_store.merge_live_sections_locked(updated_ws, {code_up})
            if after is not None and after != before and term_policy(ws.term).is_summer:
                self.opportunities.clear()
                live_version = after

        if live_version is not None:
            self.refresh_after_workspace_change(live_version)
        if evidence in {"demand", "tba"}:
            return {
                "ok": False,
                "offering_state": evidence,
                "error": "Môn chưa có nhóm lớp với lịch học đầy đủ để theo dõi.",
            }

        detail_res = self.search_catalog(code=code_up, limit=1)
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

    def remove_rule(self, rule_id: str) -> dict[str, Any]:
        with self.lock:
            before = len(self.explicit_rules)
            self.explicit_rules = [r for r in self.explicit_rules if r.rule_id != rule_id]
            removed = len(self.explicit_rules) < before
        self.sync_subscription()
        return {"ok": True, "removed": removed, "radar": self.get_snapshot()}

    def update_smart_config(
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
            self.smart_config = cfg
            self.opportunities.clear()
            snapshot = self.workspace_store.snapshot
            ws = self.workspace_store.workspace
            flt = self.workspace_store.last_filter
            overlay = self.workspace_store.catalog_overlay
            baseline = self.workspace_store.resolve_baseline_cluster_locked(baseline_rank)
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
                if (
                    self.closed
                    or self.smart_config is not cfg
                    or self.workspace_store.workspace is not ws
                    or self.workspace_store.snapshot is not snapshot
                ):
                    raise StaleWorkspaceError()
                self.opportunities = list(opps)
        self.sync_subscription()
        return {"ok": True, "radar": self.get_snapshot()}

    def set_webhook(self, webhook_url: str, *, send_test: bool = False) -> dict[str, Any]:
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
        now = monotonic()
        can_send_test = False
        retry_after_s = 0
        with self.lock:
            self.discord_webhook = canonical
            if send_test:
                elapsed = now - self.last_webhook_test_at
                if (
                    self.last_webhook_test_at > 0.0
                    and elapsed < _RADAR_WEBHOOK_TEST_COOLDOWN_SECONDS
                ):
                    retry_after_s = max(1, int(_RADAR_WEBHOOK_TEST_COOLDOWN_SECONDS - elapsed))
                else:
                    self.last_webhook_test_at = now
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
            "radar": self.get_snapshot(),
        }

    def remove_webhook(self) -> dict[str, Any]:
        with self.lock:
            self.discord_webhook = ""
        return {"ok": True, "radar": self.get_snapshot()}

    def clear_alerts(self) -> dict[str, Any]:
        with self.lock:
            self.alerts.clear()
            self.alert_seq += 1
            self.alert_cond.notify_all()
        return {"ok": True, "radar": self.get_snapshot()}

    def on_seat_snapshot_event(self, event: SeatSnapshotEvent) -> list[SeatAlertEvent]:
        """In-RAM seat-event evaluator invoked by SeatFeedHub (zero MyBK I/O)."""
        with self.lock:
            if self.closed:
                return []
            ws = self.workspace_store.workspace
            flt = self.workspace_store.last_filter
            snapshot = self.workspace_store.snapshot
            rules = tuple(self.explicit_rules)
            smart_cfg = self.smart_config
            overlay = self.workspace_store.catalog_overlay
            baseline = self.workspace_store.resolve_baseline_cluster_locked(smart_cfg.baseline_rank)
            wh_url = self.discord_webhook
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

        with self.lock:
            if (
                self.closed
                or self.workspace_store.workspace is not ws
                or self.workspace_store.snapshot is not snapshot
                or self.smart_config is not smart_cfg
            ):
                return []
            for al in accepted:
                self.alerts.appendleft(al)
            self.alert_seq += 1
            self.alert_cond.notify_all()

        if wh_url and accepted:
            for al in accepted:
                if self.is_closed():
                    break
                dispatch_radar_discord_alert(wh_url, al, health_monitor=self.health_monitor)
        return accepted

    def trigger_personal_refresh(self, codes: Sequence[str] = ()) -> dict[str, Any]:
        """Tier 3 personal watcher: refresh watched codes on student's own MyBK session (1x/30s)."""
        if self.public_demo:
            raise PublicDemoForbiddenError(
                "Chế độ Demo công khai chỉ đọc không hỗ trợ kiểm tra trực tiếp trên MyBK."
            )
        now = monotonic()
        explicit_request = bool([c for c in codes if str(c).strip()])
        expired_msg = ""
        with self.lock:
            ws = self.workspace_store.workspace
            if ws is None:
                raise ValueError("Chưa nạp dữ liệu lịch học.")
            if (
                self.watch_active
                and self.watch_expires_mono > 0.0
                and now >= self.watch_expires_mono
            ):
                self.pause_watch_locked("Đã hết thời gian theo dõi tối đa bạn đặt.")
                expired_msg = self.watch_paused_reason
            elif (
                self.last_personal_refresh_at > 0.0
                and (now - self.last_personal_refresh_at) < _RADAR_PERSONAL_REFRESH_COOLDOWN_SECONDS
            ):
                wait_s = max(
                    1,
                    int(
                        _RADAR_PERSONAL_REFRESH_COOLDOWN_SECONDS
                        - (now - self.last_personal_refresh_at)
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
                    all_watched = sorted(self.watched_codes_locked())
                    if len(all_watched) <= 6:
                        target_codes = all_watched
                    else:
                        start = self.refresh_cursor % len(all_watched)
                        target_codes = [
                            all_watched[(start + i) % len(all_watched)] for i in range(6)
                        ]
                        self.refresh_cursor = (start + 6) % len(all_watched)
                if not target_codes:
                    raise ValueError(
                        "Chưa có môn nào trong danh sách theo dõi hoặc cơ hội nâng điểm."
                    )
                if (
                    not self.session_runner.has_mybk_session()
                    or not self.session_runner.mybk_storage_state
                ):
                    self.watch_active = False
                    self.watch_expires_mono = 0.0
                    self.watch_expires_at = ""
                    self.watch_paused_reason = "Phiên MyBK chưa đăng nhập hoặc đã hết hạn."
                    return {
                        "ok": False,
                        "needs_login": True,
                        "error": "Cần đăng nhập phiên MyBK đang hoạt động để tự kiểm tra sĩ số.",
                    }
                storage_snap = copy.deepcopy(self.session_runner.mybk_storage_state)
                auth_gen = self.session_runner._auth_generation
                self.last_personal_refresh_at = now
                dot_hint = ws.dot_dk_name or ""

        if expired_msg:
            return {
                "ok": False,
                "expired": True,
                "error": expired_msg,
                "radar": self.get_snapshot(),
            }

        hub = self.seat_feed_hub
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
            if self.closed:
                return {"ok": False, "error": "Phiên làm việc đã kết thúc."}
            if not codes_to_fetch:
                self.watch_polls += 1
                self.watch_last_poll_at = _now_vn_iso()
                self.alert_seq += 1
                self.alert_cond.notify_all()
        if not codes_to_fetch:
            return {
                "ok": True,
                "refreshed_codes": [],
                "crowd_reused_codes": skipped_crowd,
                "not_open_codes": [],
                "failed_codes": [],
                "cached_codes": [],
                "radar": self.get_snapshot(),
            }

        fresh_box: dict[str, Any] = {}
        observed: dict[str, bool] = {}
        extra_kw: dict[str, Any] = {
            "storage_state": storage_snap,
            "target_dot_hint": dot_hint,
            "session_out": fresh_box,
        }
        fetch_fn = quick_fetch_extra_courses_via_http
        if _fn_accepts_kwarg(fetch_fn, "mybk_health"):
            extra_kw["mybk_health"] = self.session_runner.current_mybk_health_status()
        if _fn_accepts_kwarg(fetch_fn, "on_public_seats"):

            def _emit_personal(
                dot_id: str, term_s: str, code_s: str, secs_t: tuple[WorkspaceSection, ...]
            ) -> None:
                with self.lock:
                    if self.closed or self.session_runner._auth_generation != auth_gen:
                        return
                    observed[code_s.strip().upper()] = bool(secs_t)
                if hub is not None:
                    hub.publish_public_sections(dot_id, term_s, code_s, secs_t, source="personal")

            extra_kw["on_public_seats"] = _emit_personal

        try:
            updated_ws = self.session_runner.run_with_scan_slot(
                fetch_fn, ws, codes_to_fetch, **extra_kw
            )
        except QueueFullError as exc:
            return {
                "ok": False,
                "rate_limited": True,
                "retry_after_s": 10,
                "error": str(exc),
                "radar": self.get_snapshot(),
            }
        except HTTPError as exc:
            http_code = int(getattr(exc, "code", 0) or 0)
            msg = _format_scan_worker_error(exc)
            is_auth_err = http_code in {401, 403}
            is_rate_err = http_code == 429
            if is_auth_err or is_rate_err:
                with self.lock:
                    self.pause_watch_locked(msg)
            return {
                "ok": False,
                "session_expired": is_auth_err,
                "rate_limited": is_rate_err,
                "retry_after_s": 60 if is_rate_err else 0,
                "error": msg,
                "radar": self.get_snapshot(),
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
                    self.pause_watch_locked(msg)
            return {
                "ok": False,
                "session_expired": is_auth_err,
                "rate_limited": is_rate_err,
                "retry_after_s": 60 if is_rate_err else 0,
                "error": msg,
                "radar": self.get_snapshot(),
            }

        finished_at = monotonic()
        # A merged workspace also contains old sections for failed requests.
        # Only network callbacks establish new observations, including empty grids.
        if term_policy(ws.term).is_summer:
            for code in codes_to_fetch:
                state = updated_ws.offering_states.get(code)
                if (
                    code in updated_ws.scan_audit.failed_codes
                    or code in updated_ws.scan_audit.cached_codes
                    or state == "failed"
                ):
                    observed.pop(code, None)
                elif state in {"demand", "tba"}:
                    observed[code] = True
        refreshed = [c for c in codes_to_fetch if observed.get(c)]
        not_open_codes = [c for c in codes_to_fetch if observed.get(c) is False]
        cached = [c for c in codes_to_fetch if c in updated_ws.scan_audit.cached_codes]
        failed = [c for c in codes_to_fetch if c not in observed and c not in cached]
        live_version = None
        with self.lock:
            if self.closed:
                return {"ok": False, "error": "Phiên làm việc đã kết thúc."}
            if (
                self.session_runner._auth_generation != auth_gen
                or self.workspace_store.workspace is not ws
            ):
                raise StaleWorkspaceError()
            if updated_ws.term != ws.term or updated_ws.dot_dk_name != ws.dot_dk_name:
                raise StaleWorkspaceError()
            if fresh_box.get("cookies"):
                self.session_runner.mybk_storage_state = fresh_box
                self.session_runner.mybk_session_updated_at = finished_at
            self.unavailable_courses.difference_update(refreshed)
            self.unavailable_courses.update(not_open_codes)
            before = self.workspace_store.version
            after = self.workspace_store.merge_live_sections_locked(updated_ws, set(observed))
            if after is not None and after != before and term_policy(ws.term).is_summer:
                self.opportunities.clear()
                live_version = after
            self.watch_polls += 1
            self.watch_last_poll_at = _now_vn_iso()
            self.alert_seq += 1
            self.alert_cond.notify_all()

        if live_version is not None:
            self.refresh_after_workspace_change(live_version)
        return {
            "ok": True,
            "refreshed_codes": refreshed,
            "failed_codes": failed,
            "cached_codes": cached,
            "crowd_reused_codes": skipped_crowd,
            "not_open_codes": not_open_codes,
            "radar": self.get_snapshot(),
        }

    def refresh_after_workspace_change(self, live_version: int | None = None) -> None:
        """Refresh summer smart watches after scans, course changes and private live evidence."""
        store = self.workspace_store
        with self.lock:
            ws, version, revision = store.workspace, store.version, store.request_revision
            if self.closed or (live_version is not None and live_version != version):
                return
            flt, overlay = store.last_filter, store.catalog_overlay
            solve_needed = live_version is not None and store.last_result is None
        if ws is not None and term_policy(ws.term).is_summer:
            result = (
                store.solve_with_gate_and_memo(ws, flt, overlay, version) if solve_needed else None
            )
            with self.lock:
                if self.closed or store.version != version or store.request_revision != revision:
                    return
                if result is not None:
                    store.publish_locked(version, revision, flt, result)
                ctx = self.prepare_post_solve_refresh_locked(True)
            self.finish_post_solve_refresh(ws, flt, overlay, version, (True, ctx[1]))
        else:
            self.sync_subscription()

    def prepare_post_solve_refresh_locked(
        self, filter_changed: bool
    ) -> tuple[bool, tuple[SmartRubricWatchConfig, dict[str, Any]] | None]:
        """Inspect whether smart-radar opportunities need recomputation after ``run_solve``."""
        if not filter_changed:
            return False, None
        should_sync_sub = False
        smart_to_refresh: tuple[SmartRubricWatchConfig, dict[str, Any]] | None = None
        if self.opportunities:
            self.opportunities.clear()
            should_sync_sub = True
        if self.smart_config.enabled:
            base_cl = self.workspace_store.resolve_baseline_cluster_locked(
                self.smart_config.baseline_rank
            )
            if base_cl is not None:
                smart_to_refresh = (self.smart_config, base_cl)
            should_sync_sub = True
        return should_sync_sub, smart_to_refresh

    def finish_post_solve_refresh(
        self,
        ws: WorkspaceData,
        eff_flt: InteractiveFilter,
        overlay: dict[str, Any],
        ws_ver: int,
        hook_ctx: tuple[bool, tuple[SmartRubricWatchConfig, dict[str, Any]] | None],
    ) -> None:
        should_sync_sub, smart_to_refresh = hook_ctx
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
                if (
                    self.workspace_store.version == ws_ver
                    and self.workspace_store.last_filter == eff_flt
                    and self.smart_config is scfg
                ):
                    self.opportunities = list(refreshed_opps)
        if should_sync_sub:
            self.sync_subscription()

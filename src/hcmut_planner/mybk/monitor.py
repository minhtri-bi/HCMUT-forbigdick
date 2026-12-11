"""Backwards-compatible facade for Layer 4 MyBK health prober and Discord webhooks.

Re-exports all probing primitives from ``health_prober.py`` and webhook CRUD /
anti-spam / delivery helpers from ``discord_webhooks.py``, and provides
``MybkHealthMonitor`` orchestrating both collaborators behind one lock/condition.
"""

from __future__ import annotations

import logging
import math
import os
import random
import threading
import time
from collections.abc import Callable
from datetime import datetime
from typing import Any
from urllib.request import build_opener

from .discord_webhooks import (
    _ALLOWED_DISCORD_WEBHOOK_HOSTS,
    _DISCORD_MESSAGE_ID_RE,
    _DISCORD_THREAD_ID_RE,
    DISCORD_WEBHOOK_RE,
    INVALID_DISCORD_WEBHOOK_MSG,
    MAX_DISCORD_COOLDOWN_ENTRIES,
    MAX_DISCORD_DELIVERY_QUEUE,
    MAX_DISCORD_WEBHOOK_URL_LEN,
    MAX_USER_WEBHOOK_SUBSCRIBERS,
    MAX_USER_WEBHOOKS_PER_IP,
    USER_WEBHOOK_ALERT_COOLDOWN_SECONDS,
    USER_WEBHOOK_CAP_MSG,
    USER_WEBHOOK_IP_RATE_LIMIT,
    USER_WEBHOOK_IP_RATE_WINDOW_SECONDS,
    USER_WEBHOOK_LIVE_EDIT_WINDOW_SECONDS,
    USER_WEBHOOK_REARM_DOWN_STREAK,
    USER_WEBHOOK_STABLE_UP_STREAK,
    USER_WEBHOOK_TEST_COOLDOWN_SECONDS,
    USER_WEBHOOK_TTL_SECONDS,
    DiscordEditor,
    DiscordSender,
    DiscordWebhookManager,
    NotifyOnMode,
    _build_discord_edit_url,
    _build_discord_embed,
    _build_discord_post_url,
    _build_user_live_edit_discord_embed,
    _build_user_recovery_discord_embed,
    _build_user_test_discord_embed,
    _extract_discord_message_id,
    _format_duration_short,
    _format_vn_hhmm,
    _invoke_discord_editor,
    _invoke_discord_sender,
    _patch_discord_webhook_message,
    _post_discord_webhook,
    _post_discord_webhook_ex,
    _post_discord_webhook_status,
    _shared_discord_worker_loop,
    _should_notify_user_webhook,
    _sub_to_public_dict,
    _unconfigured_webhook_dict,
    _UserWebhookSub,
    canonicalize_discord_webhook,
    enqueue_shared_discord_webhook,
    mask_discord_webhook,
    parse_discord_webhook,
    validate_discord_webhook,
)
from .health_prober import (
    _EXPECTED_DKMH_REDIRECT_FILE_RE,
    _OVERLOAD_WAIT_RE,
    _UNHEALTHY_REDIRECT_RE,
    _USABLE_STATUSES,
    ALLOWED_PROBE_HOSTS,
    CHALLENGE_PATTERNS,
    CHECK_NOW_COOLDOWN_SECONDS,
    DEFAULT_PEAK_END,
    DEFAULT_PEAK_START,
    DEFAULT_SLOW_THRESHOLD_MS,
    DEFAULT_SSO_PROBE_URL,
    DEFAULT_TARGET_OPEN,
    DEFAULT_TIMEOUT_SECONDS,
    DKMH_PROBE_URL,
    MAX_BODY_BYTES,
    MIN_POLL_INTERVAL_SECONDS,
    OVERLOAD_PATTERNS,
    SERVER_ERROR_PATTERNS,
    USER_AGENT,
    VN_TZ,
    HealthEvaluation,
    HealthStateMachine,
    HealthTransitionOutcome,
    MonitorMode,
    MonitorStatus,
    ProbeResult,
    _classify_dkmh_redirect,
    _fold_vn_ascii,
    _is_allowed_probe_url,
    _NoRedirectHandler,
    _portal_dict,
    classify_body,
    compute_next_interval_seconds,
    evaluate_health,
    parse_vn_datetime,
    probe_single,
    run_two_stage_probe,
)

logger = logging.getLogger(__name__)


class MybkHealthMonitor:
    """Thread-safe singleton server-side MyBK health monitor with SSE notification condition."""

    def __init__(
        self,
        *,
        enabled: bool | None = None,
        peak_start: str | None = None,
        peak_end: str | None = None,
        target_open: str | None = None,
        timeout_sec: float = DEFAULT_TIMEOUT_SECONDS,
        slow_threshold_ms: int = DEFAULT_SLOW_THRESHOLD_MS,
        cooldown_seconds: float = CHECK_NOW_COOLDOWN_SECONDS,
        discord_webhook_url: str | None = None,
        discord_mention: str | None = None,
        probe_fn: Callable[[str, float], ProbeResult] = probe_single,
        now_fn: Callable[[], datetime] | None = None,
        monotonic_fn: Callable[[], float] = time.monotonic,
        rng_fn: Callable[[float, float], float] = random.uniform,
        discord_sender: DiscordSender | None = None,
        discord_editor: DiscordEditor | None = None,
        max_user_webhooks: int = MAX_USER_WEBHOOK_SUBSCRIBERS,
        max_user_webhooks_per_ip: int = MAX_USER_WEBHOOKS_PER_IP,
        user_webhook_ttl_seconds: float = USER_WEBHOOK_TTL_SECONDS,
        user_webhook_test_cooldown_seconds: float = USER_WEBHOOK_TEST_COOLDOWN_SECONDS,
        user_webhook_alert_cooldown_seconds: float = USER_WEBHOOK_ALERT_COOLDOWN_SECONDS,
        user_webhook_rearm_down_streak: int = USER_WEBHOOK_REARM_DOWN_STREAK,
        user_webhook_live_edit_window_seconds: float = USER_WEBHOOK_LIVE_EDIT_WINDOW_SECONDS,
        user_webhook_ip_rate_limit: int = USER_WEBHOOK_IP_RATE_LIMIT,
        user_webhook_ip_rate_window_seconds: float = USER_WEBHOOK_IP_RATE_WINDOW_SECONDS,
    ) -> None:
        env_enabled = os.environ.get("HCMUT_MONITOR_ENABLED", "1").strip().lower()
        self.enabled: bool = (
            bool(enabled) if enabled is not None else env_enabled not in {"0", "false", "off", "no"}
        )
        raw_ps = (
            peak_start if peak_start is not None else os.environ.get("HCMUT_MONITOR_PEAK_START", "")
        )
        raw_pe = peak_end if peak_end is not None else os.environ.get("HCMUT_MONITOR_PEAK_END", "")
        raw_to = (
            target_open
            if target_open is not None
            else os.environ.get("HCMUT_MONITOR_TARGET_OPEN", "")
        )
        self.peak_start = parse_vn_datetime(raw_ps, DEFAULT_PEAK_START)
        self.peak_end = parse_vn_datetime(raw_pe, DEFAULT_PEAK_END)
        self.target_open = parse_vn_datetime(raw_to, DEFAULT_TARGET_OPEN)
        self.timeout_sec = max(1.0, float(timeout_sec))
        self.slow_threshold_ms = max(200, int(slow_threshold_ms))
        self.cooldown_seconds = max(1.0, float(cooldown_seconds))

        raw_hook = (
            discord_webhook_url
            if discord_webhook_url is not None
            else os.environ.get("HCMUT_MONITOR_DISCORD_WEBHOOK", "")
        ).strip()
        canonical_env_hook = canonicalize_discord_webhook(raw_hook) if raw_hook else ""
        if canonical_env_hook:
            operator_hook = canonical_env_hook
        else:
            if raw_hook:
                logger.warning("Ignoring invalid HCMUT_MONITOR_DISCORD_WEBHOOK format")
            operator_hook = ""
        operator_mention = (
            discord_mention
            if discord_mention is not None
            else os.environ.get("HCMUT_MONITOR_DISCORD_MENTION", "")
        ).strip()

        self._probe_fn = probe_fn
        self._now_fn = now_fn or (lambda: datetime.now(VN_TZ))
        self._monotonic_fn = monotonic_fn
        self._rng_fn = rng_fn

        self.lock = threading.Lock()
        self.cond = threading.Condition(self.lock)
        self.event_seq = 0
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

        self._health = HealthStateMachine(
            enabled=self.enabled,
            peak_start=self.peak_start,
            peak_end=self.peak_end,
            target_open=self.target_open,
            cooldown_seconds=self.cooldown_seconds,
            initial_mode=self._initial_mode(),
        )
        self._webhooks = DiscordWebhookManager(
            lock=self.lock,
            stop_event=self._stop_event,
            now_fn=self._now_fn,
            monotonic_fn=self._monotonic_fn,
            discord_webhook_url=operator_hook,
            discord_mention=operator_mention,
            discord_sender=discord_sender,
            discord_editor=discord_editor,
            max_user_webhooks=max_user_webhooks,
            max_user_webhooks_per_ip=max_user_webhooks_per_ip,
            user_webhook_ttl_seconds=user_webhook_ttl_seconds,
            user_webhook_test_cooldown_seconds=user_webhook_test_cooldown_seconds,
            user_webhook_alert_cooldown_seconds=user_webhook_alert_cooldown_seconds,
            user_webhook_rearm_down_streak=user_webhook_rearm_down_streak,
            user_webhook_live_edit_window_seconds=user_webhook_live_edit_window_seconds,
            user_webhook_ip_rate_limit=user_webhook_ip_rate_limit,
            user_webhook_ip_rate_window_seconds=user_webhook_ip_rate_window_seconds,
        )
        # Share container references for legacy callers/tests inspecting private attributes.
        self._user_webhooks = self._webhooks._user_webhooks
        self._test_cooldowns = self._webhooks._test_cooldowns
        self._alert_cooldowns = self._webhooks._alert_cooldowns
        self._webhook_ip_hits = self._webhooks._webhook_ip_hits
        self._delivery_queue = self._webhooks._delivery_queue

    @property
    def _status(self) -> MonitorStatus:
        return self._health.status

    @_status.setter
    def _status(self, value: MonitorStatus) -> None:
        self._health.status = value

    @property
    def _running(self) -> bool:
        return self._health.running

    @_running.setter
    def _running(self, value: bool) -> None:
        self._health.running = value

    @property
    def _probe_in_flight(self) -> bool:
        return self._health.probe_in_flight

    @_probe_in_flight.setter
    def _probe_in_flight(self, value: bool) -> None:
        self._health.probe_in_flight = value

    @property
    def _last_probe_mono(self) -> float:
        return self._health.last_probe_mono

    @_last_probe_mono.setter
    def _last_probe_mono(self, value: float) -> None:
        self._health.last_probe_mono = value

    @property
    def _next_check_mono(self) -> float | None:
        return self._health.next_check_mono

    @_next_check_mono.setter
    def _next_check_mono(self, value: float | None) -> None:
        self._health.next_check_mono = value

    @property
    def _summary(self) -> str:
        return self._health.summary

    @_summary.setter
    def _summary(self, value: str) -> None:
        self._health.summary = value

    @property
    def _mode(self) -> MonitorMode:
        return self._health.mode

    @_mode.setter
    def _mode(self, value: MonitorMode) -> None:
        self._health.mode = value

    def _initial_mode(self) -> MonitorMode:
        if not self.enabled:
            return "disabled"
        now_vn = self._now_fn().astimezone(VN_TZ)
        return "peak" if self.peak_start <= now_vn <= self.peak_end else "baseline"

    def is_running(self) -> bool:
        with self.lock:
            return self._health.running

    def is_stopped(self) -> bool:
        return self._stop_event.is_set()

    def start(self) -> None:
        """Start the single background probe thread (idempotent)."""
        if not self.enabled:
            return
        with self.lock:
            if self._health.running and self._thread is not None and self._thread.is_alive():
                return
            self._stop_event.clear()
            self._health.running = True
            self._thread = threading.Thread(
                target=self._run_loop, name="mybk-health-monitor", daemon=True
            )
            self._thread.start()

    def stop(self, *, timeout: float = 2.0) -> None:
        """Stop the background monitor thread cleanly and wake all SSE clients."""
        self._stop_event.set()
        self._webhooks.signal_stop_worker()
        with self.lock:
            self._health.running = False
            self._health.next_check_mono = None
            self.event_seq += 1
            self.cond.notify_all()
            th = self._thread
        if th is not None and th.is_alive() and th is not threading.current_thread():
            th.join(timeout=timeout)
        self._webhooks.join_worker(timeout=min(1.0, timeout))

    def enqueue_discord_webhook(self, webhook_url: str, payload: dict[str, Any]) -> bool:
        """Enqueue an arbitrary validated Discord webhook onto the monitor's delivery worker."""
        return self._webhooks.enqueue_discord_webhook(webhook_url, payload)

    def check_webhook_ip_rate_limit(self, client_ip: str) -> tuple[bool, int]:
        """Enforce a bounded sliding-window rate limit per client IP on ``/api/monitor/webhook*``."""
        return self._webhooks.check_webhook_ip_rate_limit(client_ip)

    def get_user_webhook(self, subscriber_key: str) -> dict[str, Any]:
        """Return safe, masked per-session webhook subscription state (zero secret leakage)."""
        return self._webhooks.get_user_webhook(subscriber_key)

    def set_user_webhook(
        self,
        subscriber_key: str,
        webhook_url: str,
        *,
        notify_on: NotifyOnMode = "green",
        client_ip: str = "",
    ) -> dict[str, Any]:
        """Validate, canonicalize, deduplicate, and store a RAM-only Discord webhook subscription."""
        return self._webhooks.set_user_webhook(
            subscriber_key,
            webhook_url,
            notify_on=notify_on,
            client_ip=client_ip,
        )

    def remove_user_webhook(self, subscriber_key: str) -> dict[str, Any]:
        """Remove a session's Discord webhook subscription from RAM (preserving cooldown history)."""
        return self._webhooks.remove_user_webhook(subscriber_key)

    def send_user_webhook_test(
        self,
        subscriber_key: str,
        *,
        client_ip: str = "",
    ) -> tuple[bool, int, str, dict[str, Any]]:
        """Send a cooldown-protected Vietnamese test ping to the session's Discord webhook."""
        return self._webhooks.send_user_webhook_test(
            subscriber_key,
            status_provider=lambda: (self._health.status, self._health.summary),
            client_ip=client_ip,
        )

    def _run_probe_reserved(self) -> float:
        """Execute one two-stage probe (caller MUST have set ``probe_in_flight = True``)."""
        cleared_in_flight = False
        try:
            try:
                ev = run_two_stage_probe(
                    probe_fn=self._probe_fn,
                    timeout_sec=self.timeout_sec,
                    slow_threshold_ms=self.slow_threshold_ms,
                )
            except Exception:  # pragma: no cover - defensive guard
                logger.warning("Unexpected MyBK health probe error", exc_info=True)
                ev = HealthEvaluation(
                    status="DOWN",
                    summary="Lỗi kiểm tra kết nối MyBK tạm thời",
                    advice="Hệ thống sẽ tự thử lại ở nhịp tiếp theo.",
                    latency_ms=None,
                    dkmh=_portal_dict(
                        ok=False,
                        http_status=None,
                        latency_ms=None,
                        detail="Lỗi kiểm tra tạm thời",
                    ),
                    sso=_portal_dict(ok=None, http_status=None, latency_ms=None, detail="Chưa đo"),
                )

            now_dt = self._now_fn()
            now_vn = (
                now_dt.replace(tzinfo=VN_TZ) if now_dt.tzinfo is None else now_dt.astimezone(VN_TZ)
            )
            now_iso = now_vn.isoformat(timespec="seconds")
            now_mono = self._monotonic_fn()

            with self.lock:
                outcome = self._health.apply_evaluation(
                    ev,
                    now_vn=now_vn,
                    now_iso=now_iso,
                    now_mono=now_mono,
                    rng_fn=self._rng_fn,
                )
                cleared_in_flight = True
                self.event_seq += 1
                self.cond.notify_all()
        finally:
            if not cleared_in_flight:
                with self.lock:
                    self._health.probe_in_flight = False
                    self.event_seq += 1
                    self.cond.notify_all()

        self._webhooks.notify_operator_if_needed(
            prev_status=outcome.prev_status,
            new_status=outcome.new_status,
            summary=ev.summary,
            advice=ev.advice,
            timestamp_iso=now_iso,
        )
        self._webhooks.notify_user_webhooks_if_needed(
            prev_status=outcome.prev_status,
            new_status=outcome.new_status,
            summary=ev.summary,
            advice=ev.advice,
            timestamp_iso=now_iso,
            now_mono=now_mono,
            prev_down_streak=outcome.prev_down_streak,
            up_streak=outcome.up_streak,
        )
        return outcome.next_delay

    def _run_loop(self) -> None:
        try:
            while not self._stop_event.is_set():
                reserved = False
                with self.lock:
                    if self._stop_event.is_set():
                        break
                    now_mono = self._monotonic_fn()
                    if self._health.probe_in_flight:
                        wait_s = 2.0
                    elif (
                        self._health.next_check_mono is not None
                        and now_mono < self._health.next_check_mono
                    ):
                        wait_s = max(0.05, self._health.next_check_mono - now_mono)
                    else:
                        self._health.probe_in_flight = True
                        reserved = True
                        self.event_seq += 1
                        self.cond.notify_all()
                    if not reserved:
                        self.cond.wait(timeout=wait_s)
                        continue
                try:
                    self._run_probe_reserved()
                except Exception:
                    logger.exception("Unexpected error in MyBK monitor probe loop")
                    with self.lock:
                        self._health.probe_in_flight = False
                        if self._health.running:
                            self._health.next_check_mono = self._monotonic_fn() + max(
                                MIN_POLL_INTERVAL_SECONDS, 15.0
                            )
                        self.event_seq += 1
                        self.cond.notify_all()
        finally:
            with self.lock:
                self._health.running = False
                self._health.probe_in_flight = False
                self._health.next_check_mono = None
                self.event_seq += 1
                self.cond.notify_all()

    def _active_challenge_backoff_locked(self, now_mono: float) -> float:
        return self._health.active_challenge_backoff(now_mono)

    def trigger_check_now(self) -> tuple[bool, int, dict[str, Any]]:
        """Run one immediate check if cooldown & CHALLENGE backoff elapsed and no probe is in flight."""
        now_mono = self._monotonic_fn()
        with self.lock:
            if not self.enabled:
                return False, 0, self._snapshot_locked(now_mono)
            if self._health.probe_in_flight:
                return (
                    False,
                    max(1, math.ceil(self.cooldown_seconds)),
                    self._snapshot_locked(now_mono),
                )
            backoff_rem = self._health.active_challenge_backoff(now_mono)
            if backoff_rem > 0.0:
                retry_after = max(1, math.ceil(backoff_rem))
                return False, retry_after, self._snapshot_locked(now_mono)
            if self._health.last_probe_mono > 0.0:
                elapsed = now_mono - self._health.last_probe_mono
                if elapsed < self.cooldown_seconds:
                    retry_after = max(1, math.ceil(self.cooldown_seconds - elapsed))
                    return False, retry_after, self._snapshot_locked(now_mono)
            self._health.probe_in_flight = True
            self.event_seq += 1
            self.cond.notify_all()

        self._run_probe_reserved()
        return True, 0, self.get_snapshot()

    def _snapshot_locked(self, now_mono: float | None = None) -> dict[str, Any]:
        cur_mono = self._monotonic_fn() if now_mono is None else now_mono
        return self._health.build_snapshot(
            now_mono=cur_mono,
            discord_configured=self._webhooks.operator_configured,
        )

    def get_snapshot(self) -> dict[str, Any]:
        """Return a thread-safe, zero-secret JSON-serializable health snapshot."""
        with self.lock:
            return self._snapshot_locked()


__all__ = [
    "ALLOWED_PROBE_HOSTS",
    "CHALLENGE_PATTERNS",
    "CHECK_NOW_COOLDOWN_SECONDS",
    "DEFAULT_PEAK_END",
    "DEFAULT_PEAK_START",
    "DEFAULT_SLOW_THRESHOLD_MS",
    "DEFAULT_SSO_PROBE_URL",
    "DEFAULT_TARGET_OPEN",
    "DEFAULT_TIMEOUT_SECONDS",
    "DISCORD_WEBHOOK_RE",
    "DKMH_PROBE_URL",
    "INVALID_DISCORD_WEBHOOK_MSG",
    "MAX_BODY_BYTES",
    "MAX_DISCORD_COOLDOWN_ENTRIES",
    "MAX_DISCORD_DELIVERY_QUEUE",
    "MAX_DISCORD_WEBHOOK_URL_LEN",
    "MAX_USER_WEBHOOKS_PER_IP",
    "MAX_USER_WEBHOOK_SUBSCRIBERS",
    "MIN_POLL_INTERVAL_SECONDS",
    "OVERLOAD_PATTERNS",
    "SERVER_ERROR_PATTERNS",
    "USER_AGENT",
    "USER_WEBHOOK_ALERT_COOLDOWN_SECONDS",
    "USER_WEBHOOK_CAP_MSG",
    "USER_WEBHOOK_IP_RATE_LIMIT",
    "USER_WEBHOOK_IP_RATE_WINDOW_SECONDS",
    "USER_WEBHOOK_LIVE_EDIT_WINDOW_SECONDS",
    "USER_WEBHOOK_REARM_DOWN_STREAK",
    "USER_WEBHOOK_STABLE_UP_STREAK",
    "USER_WEBHOOK_TEST_COOLDOWN_SECONDS",
    "USER_WEBHOOK_TTL_SECONDS",
    "VN_TZ",
    "_ALLOWED_DISCORD_WEBHOOK_HOSTS",
    "_DISCORD_MESSAGE_ID_RE",
    "_DISCORD_THREAD_ID_RE",
    "_EXPECTED_DKMH_REDIRECT_FILE_RE",
    "_OVERLOAD_WAIT_RE",
    "_UNHEALTHY_REDIRECT_RE",
    "_USABLE_STATUSES",
    "DiscordEditor",
    "DiscordSender",
    "DiscordWebhookManager",
    "HealthEvaluation",
    "HealthStateMachine",
    "HealthTransitionOutcome",
    "MonitorMode",
    "MonitorStatus",
    "MybkHealthMonitor",
    "NotifyOnMode",
    "ProbeResult",
    "_NoRedirectHandler",
    "_UserWebhookSub",
    "_build_discord_edit_url",
    "_build_discord_embed",
    "_build_discord_post_url",
    "_build_user_live_edit_discord_embed",
    "_build_user_recovery_discord_embed",
    "_build_user_test_discord_embed",
    "_classify_dkmh_redirect",
    "_extract_discord_message_id",
    "_fold_vn_ascii",
    "_format_duration_short",
    "_format_vn_hhmm",
    "_invoke_discord_editor",
    "_invoke_discord_sender",
    "_is_allowed_probe_url",
    "_patch_discord_webhook_message",
    "_portal_dict",
    "_post_discord_webhook",
    "_post_discord_webhook_ex",
    "_post_discord_webhook_status",
    "_shared_discord_worker_loop",
    "_should_notify_user_webhook",
    "_sub_to_public_dict",
    "_unconfigured_webhook_dict",
    "build_opener",
    "canonicalize_discord_webhook",
    "classify_body",
    "compute_next_interval_seconds",
    "enqueue_shared_discord_webhook",
    "evaluate_health",
    "mask_discord_webhook",
    "parse_discord_webhook",
    "parse_vn_datetime",
    "probe_single",
    "run_two_stage_probe",
    "validate_discord_webhook",
]

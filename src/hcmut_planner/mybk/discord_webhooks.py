"""Discord webhook validation, anti-spam subscriber CRUD, embed builders, and delivery workers.

Layer 4 module handling:
- Strict Discord HTTPS webhook URL validation, canonicalization, and zero-secret masking.
- Operator & per-session student recovery / live-edit / test embed payloads.
- Bounded async delivery workers (per-monitor worker + process-wide shared fallback worker).
- ``DiscordWebhookManager`` managing RAM-only subscriber CRUD, IP sliding-window rate limits,
  anti-spam cooldowns, live-edit message tracking, and non-blocking transition dispatch.
"""

from __future__ import annotations

import json
import logging
import math
import queue
import re
import ssl
import threading
from collections import OrderedDict, deque
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, urlencode, urlsplit
from urllib.request import HTTPSHandler, Request, build_opener

from .health_prober import (
    _USABLE_STATUSES,
    DKMH_PROBE_URL,
    USER_AGENT,
    VN_TZ,
    _NoRedirectHandler,
    _resolve_monitor_override,
)

logger = logging.getLogger(__name__)

MAX_DISCORD_WEBHOOK_URL_LEN = 300
MAX_USER_WEBHOOK_SUBSCRIBERS = 200
MAX_USER_WEBHOOKS_PER_IP = 4
USER_WEBHOOK_TTL_SECONDS = 12 * 3600
USER_WEBHOOK_TEST_COOLDOWN_SECONDS = 10.0
USER_WEBHOOK_ALERT_COOLDOWN_SECONDS = 300.0
USER_WEBHOOK_REARM_DOWN_STREAK = 2
USER_WEBHOOK_LIVE_EDIT_WINDOW_SECONDS = 900.0
USER_WEBHOOK_STABLE_UP_STREAK = 3
USER_WEBHOOK_IP_RATE_LIMIT = 15
USER_WEBHOOK_IP_RATE_WINDOW_SECONDS = 60.0
MAX_DISCORD_COOLDOWN_ENTRIES = 2048
MAX_DISCORD_DELIVERY_QUEUE = 512

INVALID_DISCORD_WEBHOOK_MSG = (
    "Chỉ hỗ trợ link Discord Webhook hợp lệ (https://discord.com/api/webhooks/...)."
)
USER_WEBHOOK_CAP_MSG = (
    "Hệ thống tạm đạt giới hạn số lượng nhận báo Discord cùng lúc. Vui lòng thử lại sau."
)

NotifyOnMode = Literal["green", "usable"]
DiscordSender = Callable[
    [str, dict[str, Any]],
    bool | tuple[bool, int | None] | tuple[bool, int | None, str | None],
]
DiscordEditor = Callable[[str, str, dict[str, Any]], bool | tuple[bool, int | None]]

_DISCORD_MESSAGE_ID_RE = re.compile(r"^[0-9]{10,25}\Z", re.ASCII)
_DISCORD_THREAD_ID_RE = re.compile(r"^[0-9]{1,25}\Z", re.ASCII)

_ALLOWED_DISCORD_WEBHOOK_HOSTS = frozenset(
    {
        "discord.com",
        "ptb.discord.com",
        "canary.discord.com",
        "discordapp.com",
        "ptb.discordapp.com",
        "canary.discordapp.com",
    }
)
DISCORD_WEBHOOK_RE = re.compile(
    r"^https://(?:ptb\.|canary\.)?discord(?:app)?\.com/api/webhooks/([0-9]+)/([A-Za-z0-9_\-]+)(?:\?[A-Za-z0-9_=&\-]+)?\Z",
    re.ASCII,
)


def parse_discord_webhook(url: str) -> tuple[str, str, str, str | None] | None:
    """Validate and canonicalize a Discord HTTPS webhook URL.

    Returns ``(canonical_url, webhook_id, token, thread_id)`` or ``None`` if invalid.
    Only optional numeric ``thread_id`` (and ``wait=true|false``, stripped during canonicalization)
    are accepted; arbitrary query parameters are strictly rejected.
    """
    if not isinstance(url, str):
        return None
    cleaned = url.strip()
    if not cleaned or len(cleaned) > MAX_DISCORD_WEBHOOK_URL_LEN or not cleaned.isascii():
        return None
    match = DISCORD_WEBHOOK_RE.fullmatch(cleaned)
    if match is None:
        return None
    try:
        parts = urlsplit(cleaned)
    except ValueError:
        return None
    host = (parts.hostname or "").lower()
    if not (
        parts.scheme == "https"
        and host in _ALLOWED_DISCORD_WEBHOOK_HOSTS
        and parts.port in (None, 443)
        and parts.username is None
        and parts.password is None
        and not parts.fragment
    ):
        return None

    thread_id: str | None = None
    seen_wait = False
    if parts.query:
        try:
            q_items = parse_qsl(parts.query, keep_blank_values=True, strict_parsing=True)
        except ValueError:
            return None
        for k, v in q_items:
            if k == "thread_id":
                if thread_id is not None or not _DISCORD_THREAD_ID_RE.fullmatch(v):
                    return None
                thread_id = v
            elif k == "wait":
                if seen_wait or v not in ("true", "false"):
                    return None
                seen_wait = True
            else:
                return None

    wid, token = match.group(1), match.group(2)
    base = f"https://discord.com/api/webhooks/{wid}/{token}"
    canonical = f"{base}?thread_id={thread_id}" if thread_id is not None else base
    return canonical, wid, token, thread_id


def canonicalize_discord_webhook(url: str) -> str:
    """Return canonical ``https://discord.com/api/webhooks/<id>/<token>[?thread_id=...]`` or ``''``."""
    parsed = parse_discord_webhook(url)
    return parsed[0] if parsed is not None else ""


def validate_discord_webhook(url: str) -> bool:
    """Return True iff ``url`` strictly matches Discord's HTTPS webhook URL pattern."""
    return parse_discord_webhook(url) is not None


def mask_discord_webhook(url: str) -> str:
    """Return a safe masked label (``discord/...<last4_of_id>``) with zero token characters."""
    parsed = parse_discord_webhook(url)
    if parsed is None:
        return ""
    webhook_id = parsed[1]
    tail = webhook_id[-4:] if len(webhook_id) >= 4 else webhook_id
    return f"discord/...{tail}"


def _build_discord_embed(
    *,
    prev_status: str,
    new_status: str,
    summary: str,
    advice: str,
    timestamp_iso: str,
    mention: str,
    include_mention: bool,
) -> dict[str, Any]:
    titles = {
        "UP": "MyBK ĐKMH đã ỔN ĐỊNH!",
        "SLOW": "MyBK ĐKMH vào được (Chậm)",
        "DKMH_OK_SSO_DOWN": "ĐKMH phản hồi · SSO CAS lỗi",
        "DOWN": "MyBK ĐKMH đang QUÁ TẢI / DOWN",
        "CHALLENGE": "MyBK Monitor: Rate Limit / Challenge",
    }
    colors = {
        "UP": 3066993,
        "SLOW": 15844367,
        "DKMH_OK_SSO_DOWN": 15844367,
        "DOWN": 15158332,
        "CHALLENGE": 10181046,
    }
    embed: dict[str, Any] = {
        "title": titles.get(new_status, f"MyBK DKMH Status: {new_status}"),
        "description": f"{summary}\n{advice}",
        "url": DKMH_PROBE_URL,
        "color": colors.get(new_status, 3447003),
        "fields": [
            {"name": "Trạng thái", "value": f"{prev_status} → {new_status}", "inline": True},
            {"name": "Giờ VN", "value": timestamp_iso, "inline": True},
        ],
        "timestamp": timestamp_iso,
    }
    payload: dict[str, Any] = {
        "username": "BK Plan · MyBK Monitor",
        "embeds": [embed],
    }
    clean_mention = mention.strip()
    if include_mention and clean_mention:
        payload["content"] = clean_mention
        payload["allowed_mentions"] = {"parse": ["everyone", "users", "roles"]}
    return payload


@dataclass
class _UserWebhookSub:
    url: str
    masked: str
    notify_on: NotifyOnMode
    created_mono: float
    expires_mono: float
    expires_at: str
    webhook_id: str = ""
    token: str = ""
    client_ip: str = ""
    last_test_mono: float | None = None
    last_sent_at: str | None = None
    send_count: int = 0
    armed: bool = True
    down_streak_since_alert: int = 0
    last_alert_mono: float | None = None
    last_message_id: str | None = None
    episode_started_at: str | None = None
    episode_started_mono: float | None = None
    last_edited_state: str | None = None
    delivery_seq: int = 0
    post_in_flight: bool = False


def _unconfigured_webhook_dict() -> dict[str, Any]:
    return {
        "configured": False,
        "masked": "",
        "notify_on": "green",
        "expires_at": None,
        "last_sent_at": None,
        "send_count": 0,
    }


def _sub_to_public_dict(sub: _UserWebhookSub) -> dict[str, Any]:
    return {
        "configured": True,
        "masked": sub.masked,
        "notify_on": sub.notify_on,
        "expires_at": sub.expires_at,
        "last_sent_at": sub.last_sent_at,
        "send_count": sub.send_count,
    }


def _should_notify_user_webhook(
    notify_on: NotifyOnMode,
    prev_status: str,
    new_status: str,
) -> bool:
    if prev_status == new_status:
        return False
    if new_status == "UP":
        return True
    if notify_on == "usable":
        return new_status in _USABLE_STATUSES and prev_status in {"INIT", "DOWN", "CHALLENGE"}
    return False


def _format_vn_hhmm(timestamp_iso: str | None) -> str:
    if not timestamp_iso:
        return "--:--"
    try:
        dt = datetime.fromisoformat(timestamp_iso).astimezone(VN_TZ)
        return dt.strftime("%H:%M")
    except ValueError:
        return timestamp_iso[11:16] if len(timestamp_iso) >= 16 else "--:--"


def _format_duration_short(seconds: float) -> str:
    secs = max(1, round(seconds))
    if secs < 60:
        return f"~{secs}s"
    mins, rem = divmod(secs, 60)
    if rem == 0 or mins >= 10:
        return f"~{mins}p"
    return f"~{mins}p{rem:02d}s"


def _build_user_recovery_discord_embed(
    *,
    prev_status: str,
    new_status: str,
    summary: str,
    advice: str,
    timestamp_iso: str,
    down_streak: int = 0,
    cooldown_seconds: float = USER_WEBHOOK_ALERT_COOLDOWN_SECONDS,
) -> dict[str, Any]:
    titles = {
        "UP": "🟢 MyBK ĐKMH vừa mở Xanh!",
        "SLOW": "🟡 MyBK ĐKMH đã vào được (Hơi chậm)",
        "DKMH_OK_SSO_DOWN": "🟡 Cổng ĐKMH đã mở (SSO đang lỗi)",
    }
    colors = {
        "UP": 3066993,
        "SLOW": 15844367,
        "DKMH_OK_SSO_DOWN": 15844367,
    }
    desc_lines = [summary]
    if new_status == "UP" and down_streak >= 1:
        desc_lines.append(
            f"Vừa hồi phục sau {down_streak} nhịp lỗi — vào ĐKMH ngay! "
            "Tin này sẽ tự cập nhật im lặng theo độ ổn định."
        )
    else:
        desc_lines.append(advice)
    embed: dict[str, Any] = {
        "title": titles.get(new_status, f"MyBK ĐKMH: {new_status}"),
        "description": "\n".join(desc_lines),
        "url": DKMH_PROBE_URL,
        "color": colors.get(new_status, 3447003),
        "fields": [
            {"name": "Trạng thái", "value": f"{prev_status} → {new_status}", "inline": True},
            {"name": "Giờ VN", "value": timestamp_iso, "inline": True},
        ],
        "timestamp": timestamp_iso,
    }
    if cooldown_seconds > 0:
        cd_min = max(1, round(cooldown_seconds / 60.0))
        embed["footer"] = {
            "text": f"Chống spam {cd_min}p · Tự cập nhật im lặng trên tin này khi trạng thái đổi"
        }
    return {
        "username": "BK Plan · MyBK Monitor",
        "embeds": [embed],
    }


def _build_user_live_edit_discord_embed(
    *,
    new_status: str,
    up_streak: int,
    summary: str,
    advice: str,
    timestamp_iso: str,
    episode_started_at: str | None,
    episode_elapsed_s: float | None,
    cooldown_seconds: float = USER_WEBHOOK_ALERT_COOLDOWN_SECONDS,
) -> dict[str, Any]:
    """Build a PATCH-safe Discord payload (embeds only, zero ping) for in-place status updates."""
    opened_hm = _format_vn_hhmm(episode_started_at)
    if new_status == "UP":
        if up_streak >= USER_WEBHOOK_STABLE_UP_STREAK:
            title = f"🟢 MyBK ĐKMH đang XANH ỔN ĐỊNH ({up_streak} nhịp liên tiếp ✓)"
            desc = (
                f"{summary}\n"
                f"Cổng đã giữ xanh ổn định từ {opened_hm} — sẵn sàng đăng nhập & đăng ký môn."
            )
        elif up_streak >= 2:
            title = f"🟢 MyBK ĐKMH đang giữ Xanh ({up_streak} nhịp liên tiếp)"
            desc = f"{summary}\n{advice}"
        else:
            title = "🟢 MyBK ĐKMH bật Xanh lại (đang chập chờn)"
            desc = (
                f"{summary}\n"
                "Cổng vừa mở xanh trở lại trong cửa sổ chống spam — đang cập nhật im lặng tại tin này."
            )
        color = 3066993
    elif new_status == "SLOW":
        title = f"🟡 Đợt mở lúc {opened_hm} đang chậm lại"
        desc = f"{summary}\n{advice}"
        color = 15844367
    elif new_status == "DKMH_OK_SSO_DOWN":
        title = f"🟡 ĐKMH còn mở · SSO CAS lỗi (từ {opened_hm})"
        desc = f"{summary}\n{advice}"
        color = 15844367
    elif new_status == "CHALLENGE":
        title = f"🟣 Đợt mở lúc {opened_hm} tạm bị giới hạn truy cập"
        desc = f"{summary}\nBK Plan tự giãn nhịp đo và đang canh đợt xanh tiếp theo."
        color = 10181046
    else:
        dur_suffix = (
            f" ({_format_duration_short(episode_elapsed_s)})"
            if episode_elapsed_s is not None
            else ""
        )
        title = f"🔴 Đợt mở lúc {opened_hm} vừa đóng lại{dur_suffix}"
        desc = (
            f"{summary}\n"
            "Hệ thống vừa quá tải/chập chờn trở lại — BK Plan đang canh đợt xanh tiếp theo."
        )
        color = 15158332

    embed: dict[str, Any] = {
        "title": title,
        "description": desc,
        "url": DKMH_PROBE_URL,
        "color": color,
        "fields": [
            {"name": "Hiện tại", "value": new_status, "inline": True},
            {"name": "Cập nhật", "value": timestamp_iso, "inline": True},
        ],
        "timestamp": timestamp_iso,
    }
    if cooldown_seconds > 0:
        cd_min = max(1, round(cooldown_seconds / 60.0))
        embed["footer"] = {
            "text": f"Cập nhật trực tiếp (không ping lại) · Đợt mở lúc {opened_hm} · Chống spam {cd_min}p"
        }
    return {"embeds": [embed]}


def _build_user_test_discord_embed(
    *,
    cur_status: str,
    cur_summary: str,
    notify_on: NotifyOnMode,
    timestamp_iso: str,
) -> dict[str, Any]:
    status_labels = {
        "UP": "🟢 Xanh · Ổn định",
        "SLOW": "🟡 Chậm (vào được)",
        "DKMH_OK_SSO_DOWN": "🟡 ĐKMH mở · SSO lỗi",
        "DOWN": "🔴 Quá tải / Bảo trì",
        "CHALLENGE": "🟣 Giới hạn truy cập",
        "INIT": "⚪ Đang khởi động",
    }
    target_desc = (
        "chuyển sang trạng thái **Xanh (Ổn định)**"
        if notify_on == "green"
        else "**vào được hoặc chuyển Xanh (Ổn định)**"
    )
    embed: dict[str, Any] = {
        "title": "🔔 Đã kết nối BK Plan · MyBK Monitor",
        "description": (
            f"Kết nối thành công! BK Plan sẽ ping ngay ở nhịp đầu tiên khi cổng MyBK ĐKMH {target_desc}, "
            "sau đó tự cập nhật im lặng trên cùng tin đó và chống spam trong 5 phút.\n"
            "Đăng ký chỉ lưu tạm trong RAM và tự động hết hạn sau 12 giờ."
        ),
        "url": DKMH_PROBE_URL,
        "color": 3066993 if cur_status == "UP" else 5793266,
        "fields": [
            {
                "name": "Trạng thái hiện tại",
                "value": status_labels.get(cur_status, cur_status),
                "inline": True,
            },
            {"name": "Giờ VN", "value": timestamp_iso, "inline": True},
            {
                "name": "Chi tiết",
                "value": cur_summary or "Đang theo dõi cổng MyBK",
                "inline": False,
            },
        ],
        "timestamp": timestamp_iso,
    }
    return {
        "username": "BK Plan · MyBK Monitor",
        "embeds": [embed],
    }


def _build_discord_post_url(webhook_url: str, *, wait: bool = False) -> str:
    parsed = parse_discord_webhook(webhook_url)
    if parsed is None:
        return ""
    canonical, wid, token, thread_id = parsed
    if not wait:
        return canonical
    base = f"https://discord.com/api/webhooks/{wid}/{token}"
    query_items: list[tuple[str, str]] = []
    if thread_id is not None:
        query_items.append(("thread_id", thread_id))
    query_items.append(("wait", "true"))
    return f"{base}?{urlencode(query_items)}"


def _build_discord_edit_url(webhook_url: str, message_id: str) -> str:
    parsed = parse_discord_webhook(webhook_url)
    msg_id = message_id.strip() if isinstance(message_id, str) else ""
    if parsed is None or not _DISCORD_MESSAGE_ID_RE.fullmatch(msg_id):
        return ""
    _canonical, wid, token, thread_id = parsed
    base = f"https://discord.com/api/webhooks/{wid}/{token}/messages/{msg_id}"
    if thread_id is not None:
        return f"{base}?{urlencode([('thread_id', thread_id)])}"
    return base


def _extract_discord_message_id(raw_bytes: bytes) -> str | None:
    if not raw_bytes:
        return None
    try:
        data = json.loads(raw_bytes.decode("utf-8", errors="replace"))
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    msg_id = str(data.get("id") or "").strip()
    return msg_id if _DISCORD_MESSAGE_ID_RE.fullmatch(msg_id) else None


def _invoke_discord_sender(
    sender: DiscordSender, url: str, payload: dict[str, Any]
) -> tuple[bool, int | None, str | None]:
    try:
        res = sender(url, payload)
    except Exception as exc:  # noqa: BLE001 - isolate injected callback without leaking webhook URL
        logger.debug("Custom discord_sender failed (%s)", type(exc).__name__)
        return False, None, None
    if isinstance(res, tuple):
        if len(res) == 3:
            ok_val, code_val, raw_msg_id = res
            msg_id = (
                raw_msg_id.strip()
                if isinstance(raw_msg_id, str)
                and _DISCORD_MESSAGE_ID_RE.fullmatch(raw_msg_id.strip())
                else None
            )
            return bool(ok_val), (int(code_val) if code_val is not None else None), msg_id
        if len(res) == 2:
            ok_val, code_val = res
            return bool(ok_val), (int(code_val) if code_val is not None else None), None
    return bool(res), None, None


def _invoke_discord_editor(
    editor: DiscordEditor, url: str, message_id: str, payload: dict[str, Any]
) -> tuple[bool, int | None]:
    try:
        res = editor(url, message_id, payload)
    except Exception as exc:  # noqa: BLE001 - isolate injected callback without leaking webhook URL
        logger.debug("Custom discord_editor failed (%s)", type(exc).__name__)
        return False, None
    if isinstance(res, tuple) and len(res) == 2:
        ok_val, code_val = res
        return bool(ok_val), (int(code_val) if code_val is not None else None)
    return bool(res), None


def _post_discord_webhook_ex(
    webhook_url: str,
    payload: dict[str, Any],
    *,
    wait: bool = False,
    timeout_sec: float = 8.0,
) -> tuple[bool, int | None, str | None]:
    target_url = _build_discord_post_url(webhook_url, wait=wait)
    if not target_url:
        return False, None, None
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    opener = _resolve_monitor_override("build_opener", build_opener)(
        _NoRedirectHandler(),
        HTTPSHandler(context=ssl.create_default_context()),
    )
    req = Request(
        target_url,
        data=body,
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "User-Agent": USER_AGENT,
        },
        method="POST",
    )
    try:
        with opener.open(req, timeout=timeout_sec) as resp:
            status = int(getattr(resp, "status", 200) or 200)
            ok = 200 <= status < 300
            read_fn = getattr(resp, "read", None)
            msg_id = (
                _extract_discord_message_id(read_fn(8192))
                if (ok and wait and callable(read_fn))
                else None
            )
            return ok, status, msg_id
    except HTTPError as exc:
        status = int(exc.code)
        with suppress(OSError):
            exc.close()
        logger.debug("Discord monitor webhook returned HTTP %s", status)
        return False, status, None
    except (URLError, TimeoutError, OSError):
        logger.debug("Discord monitor webhook delivery failed")
        return False, None, None


def _post_discord_webhook_status(
    webhook_url: str, payload: dict[str, Any], timeout_sec: float = 8.0
) -> tuple[bool, int | None]:
    ok, status, _msg_id = _resolve_monitor_override(
        "_post_discord_webhook_ex", _post_discord_webhook_ex
    )(webhook_url, payload, wait=False, timeout_sec=timeout_sec)
    return ok, status


def _patch_discord_webhook_message(
    webhook_url: str,
    message_id: str,
    payload: dict[str, Any],
    timeout_sec: float = 8.0,
) -> tuple[bool, int | None]:
    target_url = _build_discord_edit_url(webhook_url, message_id)
    if not target_url:
        return False, None
    patch_body_dict: dict[str, Any] = {}
    if "embeds" in payload:
        patch_body_dict["embeds"] = payload["embeds"]
    if "content" in payload:
        patch_body_dict["content"] = payload["content"]
    body = json.dumps(patch_body_dict, ensure_ascii=False).encode("utf-8")
    opener = _resolve_monitor_override("build_opener", build_opener)(
        _NoRedirectHandler(),
        HTTPSHandler(context=ssl.create_default_context()),
    )
    req = Request(
        target_url,
        data=body,
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "User-Agent": USER_AGENT,
        },
        method="PATCH",
    )
    try:
        with opener.open(req, timeout=timeout_sec) as resp:
            status = int(getattr(resp, "status", 200) or 200)
            return 200 <= status < 300, status
    except HTTPError as exc:
        status = int(exc.code)
        with suppress(OSError):
            exc.close()
        logger.debug("Discord monitor webhook edit returned HTTP %s", status)
        return False, status
    except (URLError, TimeoutError, OSError):
        logger.debug("Discord monitor webhook edit failed")
        return False, None


def _post_discord_webhook(
    webhook_url: str, payload: dict[str, Any], timeout_sec: float = 8.0
) -> bool:
    ok, _status = _resolve_monitor_override(
        "_post_discord_webhook_status", _post_discord_webhook_status
    )(webhook_url, payload, timeout_sec=timeout_sec)
    return ok


_shared_discord_queue: queue.Queue[Callable[[], Any]] = queue.Queue(
    maxsize=MAX_DISCORD_DELIVERY_QUEUE
)
_shared_discord_lock = threading.Lock()
_shared_discord_thread: threading.Thread | None = None


def _shared_discord_worker_loop() -> None:
    while True:
        task = _shared_discord_queue.get()
        try:
            task()
        except Exception as exc:  # noqa: BLE001 - isolate worker failure without URL leak
            logger.debug("Shared Discord delivery worker error (%s)", type(exc).__name__)
        finally:
            _shared_discord_queue.task_done()


def enqueue_shared_discord_webhook(webhook_url: str, payload: dict[str, Any]) -> bool:
    """Enqueue a validated Discord webhook POST onto the single shared bounded daemon worker."""
    global _shared_discord_thread
    parsed = parse_discord_webhook(webhook_url)
    if parsed is None:
        return False
    canonical_url = parsed[0]
    with _shared_discord_lock:
        if _shared_discord_thread is None or not _shared_discord_thread.is_alive():
            _shared_discord_thread = threading.Thread(
                target=_shared_discord_worker_loop,
                name="mybk-shared-discord-worker",
                daemon=True,
            )
            _shared_discord_thread.start()
    try:
        _shared_discord_queue.put_nowait(
            lambda: _resolve_monitor_override(
                "_post_discord_webhook_status", _post_discord_webhook_status
            )(canonical_url, payload)
        )
        return True
    except queue.Full:
        logger.debug("Shared Discord delivery queue full; dropping webhook alert")
        return False


class DiscordWebhookManager:
    """Manages operator & RAM-only per-session Discord webhooks, anti-spam, and delivery queue."""

    def __init__(
        self,
        *,
        lock: threading.Lock,
        stop_event: threading.Event,
        now_fn: Callable[[], datetime],
        monotonic_fn: Callable[[], float],
        discord_webhook_url: str = "",
        discord_mention: str = "",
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
        self.lock = lock
        self._stop_event = stop_event
        self._now_fn = now_fn
        self._monotonic_fn = monotonic_fn

        self._discord_webhook_url = discord_webhook_url
        self._discord_mention = discord_mention
        self._discord_sender = discord_sender
        self._discord_editor = discord_editor

        self._max_user_webhooks = max(1, int(max_user_webhooks))
        self._max_user_webhooks_per_ip = max(1, int(max_user_webhooks_per_ip))
        self._user_webhook_ttl_seconds = max(1.0, float(user_webhook_ttl_seconds))
        self._user_webhook_test_cooldown_seconds = max(
            0.0, float(user_webhook_test_cooldown_seconds)
        )
        self._user_webhook_alert_cooldown_seconds = max(
            0.0, float(user_webhook_alert_cooldown_seconds)
        )
        self._user_webhook_rearm_down_streak = max(0, int(user_webhook_rearm_down_streak))
        self._user_webhook_live_edit_window_seconds = max(
            0.0, float(user_webhook_live_edit_window_seconds)
        )
        self._user_webhook_ip_rate_limit = max(1, int(user_webhook_ip_rate_limit))
        self._user_webhook_ip_rate_window_seconds = max(
            1.0, float(user_webhook_ip_rate_window_seconds)
        )

        self._delivery_queue: queue.Queue[Callable[[], Any] | None] = queue.Queue(
            maxsize=MAX_DISCORD_DELIVERY_QUEUE
        )
        self._delivery_thread: threading.Thread | None = None
        self._user_webhooks: dict[str, _UserWebhookSub] = {}
        self._test_cooldowns: OrderedDict[tuple[str, ...], float] = OrderedDict()
        self._alert_cooldowns: OrderedDict[tuple[str, ...], float] = OrderedDict()
        self._webhook_ip_hits: OrderedDict[str, deque[float]] = OrderedDict()
        self._delivery_seq_counter = 0

    @property
    def operator_configured(self) -> bool:
        return bool(self._discord_webhook_url)

    def signal_stop_worker(self) -> None:
        with suppress(queue.Full):
            self._delivery_queue.put_nowait(None)

    def join_worker(self, *, timeout: float = 1.0) -> None:
        with self.lock:
            dth = self._delivery_thread
        if dth is not None and dth.is_alive() and dth is not threading.current_thread():
            dth.join(timeout=timeout)

    def _delivery_worker_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                task = self._delivery_queue.get(timeout=1.0)
            except queue.Empty:
                continue
            if task is None:
                break
            try:
                task()
            except Exception as exc:  # noqa: BLE001 - isolate worker failure without URL leak
                logger.debug("Discord delivery worker error (%s)", type(exc).__name__)

    def enqueue_delivery(self, task: Callable[[], Any]) -> bool:
        """Submit one async Discord delivery task to the single serialized bounded worker."""
        if self._stop_event.is_set():
            return False
        with self.lock:
            if self._delivery_thread is None or not self._delivery_thread.is_alive():
                self._delivery_thread = threading.Thread(
                    target=self._delivery_worker_loop,
                    name="mybk-monitor-webhook-worker",
                    daemon=True,
                )
                self._delivery_thread.start()
        try:
            self._delivery_queue.put_nowait(task)
        except queue.Full:
            logger.debug("Discord delivery queue full; dropping delivery")
            return False
        return True

    def enqueue_discord_webhook(self, webhook_url: str, payload: dict[str, Any]) -> bool:
        """Enqueue an arbitrary validated Discord webhook onto the delivery worker."""
        parsed = parse_discord_webhook(webhook_url)
        if parsed is None:
            return False
        canonical_url = parsed[0]
        if not self._stop_event.is_set():
            return self.enqueue_delivery(
                lambda: _resolve_monitor_override(
                    "_post_discord_webhook_status", _post_discord_webhook_status
                )(canonical_url, payload)
            )
        return enqueue_shared_discord_webhook(canonical_url, payload)

    def notify_operator_if_needed(
        self,
        *,
        prev_status: str,
        new_status: str,
        summary: str,
        advice: str,
        timestamp_iso: str,
    ) -> None:
        if not self._discord_webhook_url or prev_status == new_status:
            return
        include_mention = new_status in _USABLE_STATUSES and prev_status in {
            "INIT",
            "DOWN",
            "CHALLENGE",
        }
        payload = _build_discord_embed(
            prev_status=prev_status,
            new_status=new_status,
            summary=summary,
            advice=advice,
            timestamp_iso=timestamp_iso,
            mention=self._discord_mention,
            include_mention=include_mention,
        )
        sender = self._discord_sender
        if sender is not None:
            try:
                sender(self._discord_webhook_url, payload)
            except Exception:
                logger.debug("Custom discord_sender failed", exc_info=True)
            return

        hook_url = self._discord_webhook_url
        self.enqueue_delivery(lambda: _post_discord_webhook(hook_url, payload))

    @staticmethod
    def _prune_cooldown_map_locked(
        store: OrderedDict[tuple[str, ...], float], now_mono: float, ttl: float
    ) -> None:
        expired = [k for k, ts in store.items() if (now_mono - ts) > ttl]
        for k in expired:
            store.pop(k, None)
        while len(store) > MAX_DISCORD_COOLDOWN_ENTRIES:
            store.popitem(last=False)

    @staticmethod
    def _max_timestamp(values: list[float | None]) -> float | None:
        found = [v for v in values if v is not None]
        return max(found) if found else None

    @staticmethod
    def _test_cooldown_keys(
        subscriber_key: str, webhook_id: str, client_ip: str
    ) -> list[tuple[str, ...]]:
        keys: list[tuple[str, ...]] = [
            ("sub_wh", subscriber_key, webhook_id),
            ("wh", webhook_id),
        ]
        if client_ip:
            keys.append(("ip_wh", client_ip, webhook_id))
        return keys

    def _lookup_test_cooldown_locked(
        self, subscriber_key: str, webhook_id: str, client_ip: str, now_mono: float
    ) -> float | None:
        ttl = max(3600.0, self._user_webhook_test_cooldown_seconds * 2.0)
        self._prune_cooldown_map_locked(self._test_cooldowns, now_mono, ttl)
        return self._max_timestamp(
            [
                self._test_cooldowns.get(k)
                for k in self._test_cooldown_keys(subscriber_key, webhook_id, client_ip)
            ]
        )

    def _record_test_cooldown_locked(
        self, subscriber_key: str, webhook_id: str, client_ip: str, now_mono: float
    ) -> None:
        ttl = max(3600.0, self._user_webhook_test_cooldown_seconds * 2.0)
        self._prune_cooldown_map_locked(self._test_cooldowns, now_mono, ttl)
        for k in self._test_cooldown_keys(subscriber_key, webhook_id, client_ip):
            self._test_cooldowns[k] = now_mono
            self._test_cooldowns.move_to_end(k)
        while len(self._test_cooldowns) > MAX_DISCORD_COOLDOWN_ENTRIES:
            self._test_cooldowns.popitem(last=False)

    def _lookup_alert_cooldown_locked(
        self, subscriber_key: str, webhook_id: str, client_ip: str, now_mono: float
    ) -> float | None:
        ttl = max(3600.0, self._user_webhook_alert_cooldown_seconds * 2.0)
        self._prune_cooldown_map_locked(self._alert_cooldowns, now_mono, ttl)
        return self._max_timestamp(
            [
                self._alert_cooldowns.get(k)
                for k in self._test_cooldown_keys(subscriber_key, webhook_id, client_ip)
            ]
        )

    def _record_alert_cooldown_locked(
        self, subscriber_key: str, webhook_id: str, client_ip: str, now_mono: float
    ) -> None:
        ttl = max(3600.0, self._user_webhook_alert_cooldown_seconds * 2.0)
        self._prune_cooldown_map_locked(self._alert_cooldowns, now_mono, ttl)
        for k in self._test_cooldown_keys(subscriber_key, webhook_id, client_ip):
            self._alert_cooldowns[k] = now_mono
            self._alert_cooldowns.move_to_end(k)
        while len(self._alert_cooldowns) > MAX_DISCORD_COOLDOWN_ENTRIES:
            self._alert_cooldowns.popitem(last=False)

    def check_webhook_ip_rate_limit(self, client_ip: str) -> tuple[bool, int]:
        """Enforce a bounded sliding-window rate limit per client IP on ``/api/monitor/webhook*``."""
        ip = str(client_ip or "").strip()
        if not ip:
            return True, 0
        now_mono = self._monotonic_fn()
        window = self._user_webhook_ip_rate_window_seconds
        with self.lock:
            hits = self._webhook_ip_hits.get(ip)
            if hits is None:
                hits = deque()
                self._webhook_ip_hits[ip] = hits
            while hits and (now_mono - hits[0]) >= window:
                hits.popleft()
            if len(hits) >= self._user_webhook_ip_rate_limit:
                retry_after = max(1, math.ceil(window - (now_mono - hits[0])))
                self._webhook_ip_hits.move_to_end(ip)
                return False, retry_after
            hits.append(now_mono)
            self._webhook_ip_hits.move_to_end(ip)
            while len(self._webhook_ip_hits) > MAX_DISCORD_COOLDOWN_ENTRIES:
                self._webhook_ip_hits.popitem(last=False)
            return True, 0

    def _prune_expired_user_webhooks_locked(self, now_mono: float) -> None:
        expired_keys = [
            key for key, sub in self._user_webhooks.items() if now_mono >= sub.expires_mono
        ]
        for key in expired_keys:
            self._user_webhooks.pop(key, None)

    def get_user_webhook(self, subscriber_key: str) -> dict[str, Any]:
        """Return safe, masked per-session webhook subscription state (zero secret leakage)."""
        key = str(subscriber_key or "").strip()
        if not key:
            return _unconfigured_webhook_dict()
        now_mono = self._monotonic_fn()
        with self.lock:
            self._prune_expired_user_webhooks_locked(now_mono)
            sub = self._user_webhooks.get(key)
            if sub is None:
                return _unconfigured_webhook_dict()
            return _sub_to_public_dict(sub)

    def set_user_webhook(
        self,
        subscriber_key: str,
        webhook_url: str,
        *,
        notify_on: NotifyOnMode = "green",
        client_ip: str = "",
    ) -> dict[str, Any]:
        """Validate, canonicalize, deduplicate, and store a RAM-only Discord webhook subscription."""
        key = str(subscriber_key or "").strip()
        if not key:
            raise ValueError("Thiếu mã phiên làm việc.")
        if notify_on not in ("green", "usable"):
            raise ValueError("Chế độ thông báo không hợp lệ.")
        parsed = parse_discord_webhook(webhook_url)
        if parsed is None:
            raise ValueError(INVALID_DISCORD_WEBHOOK_MSG)
        canonical_url, wid, token, _thread_id = parsed
        tail = wid[-4:] if len(wid) >= 4 else wid
        masked = f"discord/...{tail}"
        eff_ip = str(client_ip or "").strip()

        now_mono = self._monotonic_fn()
        now_dt = self._now_fn()
        now_vn = now_dt.replace(tzinfo=VN_TZ) if now_dt.tzinfo is None else now_dt.astimezone(VN_TZ)
        expires_mono = now_mono + self._user_webhook_ttl_seconds
        expires_at = (now_vn + timedelta(seconds=self._user_webhook_ttl_seconds)).isoformat(
            timespec="seconds"
        )

        with self.lock:
            self._prune_expired_user_webhooks_locked(now_mono)
            existing = self._user_webhooks.get(key)
            if existing is None and len(self._user_webhooks) >= self._max_user_webhooks:
                raise OverflowError(USER_WEBHOOK_CAP_MSG)

            dup_keys = [
                other_key
                for other_key, other_sub in self._user_webhooks.items()
                if other_key != key and (other_sub.webhook_id, other_sub.token) == (wid, token)
            ]
            prior_same: _UserWebhookSub | None = None
            for other_key in dup_keys:
                popped = self._user_webhooks.pop(other_key, None)
                if popped is not None and prior_same is None:
                    prior_same = popped

            if eff_ip and existing is None and prior_same is None:
                ip_active = sum(1 for s in self._user_webhooks.values() if s.client_ip == eff_ip)
                if ip_active >= self._max_user_webhooks_per_ip:
                    raise OverflowError(USER_WEBHOOK_CAP_MSG)

            base_same: _UserWebhookSub | None = (
                existing
                if existing is not None and (existing.webhook_id, existing.token) == (wid, token)
                else prior_same
            )
            seeded_test = self._max_timestamp(
                [
                    base_same.last_test_mono if base_same is not None else None,
                    self._lookup_test_cooldown_locked(key, wid, eff_ip, now_mono),
                ]
            )
            seeded_alert = self._max_timestamp(
                [
                    base_same.last_alert_mono if base_same is not None else None,
                    self._lookup_alert_cooldown_locked(key, wid, eff_ip, now_mono),
                ]
            )

            if base_same is not None:
                same_url = base_same.url == canonical_url
                same_owner = base_same is existing
                if same_url and same_owner:
                    next_seq = base_same.delivery_seq
                else:
                    self._delivery_seq_counter += 1
                    next_seq = self._delivery_seq_counter
                sub = _UserWebhookSub(
                    url=canonical_url,
                    masked=masked,
                    notify_on=notify_on,
                    created_mono=now_mono,
                    expires_mono=expires_mono,
                    expires_at=expires_at,
                    webhook_id=wid,
                    token=token,
                    client_ip=eff_ip or base_same.client_ip,
                    last_test_mono=seeded_test,
                    last_sent_at=base_same.last_sent_at,
                    send_count=base_same.send_count,
                    armed=base_same.armed,
                    down_streak_since_alert=base_same.down_streak_since_alert,
                    last_alert_mono=seeded_alert,
                    last_message_id=base_same.last_message_id if same_url else None,
                    episode_started_at=base_same.episode_started_at,
                    episode_started_mono=base_same.episode_started_mono,
                    last_edited_state=base_same.last_edited_state if same_url else None,
                    delivery_seq=next_seq,
                    post_in_flight=base_same.post_in_flight if (same_url and same_owner) else False,
                )
            else:
                self._delivery_seq_counter += 1
                next_seq = self._delivery_seq_counter
                sub = _UserWebhookSub(
                    url=canonical_url,
                    masked=masked,
                    notify_on=notify_on,
                    created_mono=now_mono,
                    expires_mono=expires_mono,
                    expires_at=expires_at,
                    webhook_id=wid,
                    token=token,
                    client_ip=eff_ip,
                    last_test_mono=seeded_test,
                    last_alert_mono=seeded_alert,
                    delivery_seq=next_seq,
                )
            self._user_webhooks[key] = sub
            return _sub_to_public_dict(sub)

    def remove_user_webhook(self, subscriber_key: str) -> dict[str, Any]:
        """Remove a session's Discord webhook subscription from RAM (preserving cooldown history)."""
        key = str(subscriber_key or "").strip()
        now_mono = self._monotonic_fn()
        with self.lock:
            self._prune_expired_user_webhooks_locked(now_mono)
            if key:
                self._user_webhooks.pop(key, None)
        return _unconfigured_webhook_dict()

    def send_user_webhook_test(
        self,
        subscriber_key: str,
        *,
        status_provider: Callable[[], tuple[str, str]],
        client_ip: str = "",
    ) -> tuple[bool, int, str, dict[str, Any]]:
        """Send a cooldown-protected Vietnamese test ping to the session's Discord webhook."""
        key = str(subscriber_key or "").strip()
        if not key:
            return (
                False,
                0,
                "Chưa cấu hình Discord Webhook cho phiên này.",
                _unconfigured_webhook_dict(),
            )
        now_mono = self._monotonic_fn()
        with self.lock:
            self._prune_expired_user_webhooks_locked(now_mono)
            sub = self._user_webhooks.get(key)
            if sub is None:
                return (
                    False,
                    0,
                    "Chưa cấu hình Discord Webhook cho phiên này.",
                    _unconfigured_webhook_dict(),
                )
            eff_ip = str(client_ip or sub.client_ip or "").strip()
            last_test = self._max_timestamp(
                [
                    sub.last_test_mono,
                    self._lookup_test_cooldown_locked(key, sub.webhook_id, eff_ip, now_mono),
                ]
            )
            if last_test is not None:
                elapsed = now_mono - last_test
                if elapsed < self._user_webhook_test_cooldown_seconds:
                    retry_after = max(
                        1, math.ceil(self._user_webhook_test_cooldown_seconds - elapsed)
                    )
                    return (
                        False,
                        retry_after,
                        f"Vui lòng chờ {retry_after} giây trước khi gửi thử lại.",
                        _sub_to_public_dict(sub),
                    )
            sub.last_test_mono = now_mono
            self._record_test_cooldown_locked(key, sub.webhook_id, eff_ip, now_mono)
            target_url = sub.url
            notify_on = sub.notify_on
            cur_status, cur_summary = status_provider()

        now_dt = self._now_fn()
        now_vn = now_dt.replace(tzinfo=VN_TZ) if now_dt.tzinfo is None else now_dt.astimezone(VN_TZ)
        now_iso = now_vn.isoformat(timespec="seconds")
        payload = _build_user_test_discord_embed(
            cur_status=cur_status,
            cur_summary=cur_summary,
            notify_on=notify_on,
            timestamp_iso=now_iso,
        )

        sender = self._discord_sender
        if sender is not None:
            sent, _status_code, _msg_id = _invoke_discord_sender(sender, target_url, payload)
        else:
            sent = _post_discord_webhook(target_url, payload)

        with self.lock:
            latest = self._user_webhooks.get(key)
            state_dict = (
                _sub_to_public_dict(latest) if latest is not None else _unconfigured_webhook_dict()
            )
        if sent:
            return True, 0, "Đã gửi tin thử tới Discord thành công!", state_dict
        return (
            False,
            0,
            "Không gửi được tin thử tới Discord — hãy kiểm tra lại link webhook.",
            state_dict,
        )

    def notify_user_webhooks_if_needed(
        self,
        *,
        prev_status: str,
        new_status: str,
        summary: str,
        advice: str,
        timestamp_iso: str,
        now_mono: float,
        prev_down_streak: int,
        up_streak: int,
    ) -> None:
        post_targets: list[tuple[str, str, str, str, int, dict[str, Any]]] = []
        patch_targets: list[tuple[str, str, str, str, int, dict[str, Any]]] = []
        alert_cooldown = self._user_webhook_alert_cooldown_seconds
        rearm_streak = self._user_webhook_rearm_down_streak
        edit_window = self._user_webhook_live_edit_window_seconds

        with self.lock:
            self._prune_expired_user_webhooks_locked(now_mono)
            seen_hooks: set[tuple[str, str]] = set()
            for key, sub in self._user_webhooks.items():
                effective_down_streak = max(prev_down_streak, sub.down_streak_since_alert)
                if not sub.armed:
                    if rearm_streak <= 0:
                        sub.armed = True
                    elif new_status in {"DOWN", "CHALLENGE"}:
                        sub.down_streak_since_alert += 1
                        if sub.down_streak_since_alert >= rearm_streak:
                            sub.armed = True
                elif (
                    rearm_streak > 0
                    and sub.last_alert_mono is not None
                    and new_status == "UP"
                    and up_streak >= USER_WEBHOOK_STABLE_UP_STREAK
                ):
                    sub.armed = False

                if new_status == "UP":
                    sub.down_streak_since_alert = 0

                if sub.post_in_flight:
                    continue

                hook_id = (sub.webhook_id, sub.token)
                recovery_edge = _should_notify_user_webhook(sub.notify_on, prev_status, new_status)
                last_alert = self._max_timestamp(
                    [
                        sub.last_alert_mono,
                        self._lookup_alert_cooldown_locked(
                            key, sub.webhook_id, sub.client_ip, now_mono
                        ),
                    ]
                )
                cooldown_ok = last_alert is None or (now_mono - last_alert) >= alert_cooldown
                if recovery_edge and sub.armed and cooldown_ok:
                    if hook_id in seen_hooks:
                        continue
                    seen_hooks.add(hook_id)
                    sub.post_in_flight = True
                    self._delivery_seq_counter += 1
                    sub.delivery_seq = self._delivery_seq_counter
                    payload = _build_user_recovery_discord_embed(
                        prev_status=prev_status,
                        new_status=new_status,
                        summary=summary,
                        advice=advice,
                        timestamp_iso=timestamp_iso,
                        down_streak=effective_down_streak,
                        cooldown_seconds=alert_cooldown,
                    )
                    post_targets.append(
                        (key, sub.url, sub.webhook_id, sub.client_ip, sub.delivery_seq, payload)
                    )
                    continue

                if (
                    sub.last_message_id
                    and sub.episode_started_mono is not None
                    and edit_window > 0.0
                    and (now_mono - sub.episode_started_mono) <= edit_window
                ):
                    if new_status == "UP":
                        if up_streak >= USER_WEBHOOK_STABLE_UP_STREAK:
                            edit_state_key = "UP:STABLE"
                        elif up_streak >= 2:
                            edit_state_key = f"UP:{up_streak}"
                        else:
                            edit_state_key = "UP:FLAP"
                    else:
                        edit_state_key = new_status
                    if edit_state_key != sub.last_edited_state:
                        if hook_id in seen_hooks:
                            continue
                        seen_hooks.add(hook_id)
                        self._delivery_seq_counter += 1
                        sub.delivery_seq = self._delivery_seq_counter
                        elapsed_s = max(1.0, now_mono - sub.episode_started_mono)
                        edit_payload = _build_user_live_edit_discord_embed(
                            new_status=new_status,
                            up_streak=up_streak,
                            summary=summary,
                            advice=advice,
                            timestamp_iso=timestamp_iso,
                            episode_started_at=sub.episode_started_at,
                            episode_elapsed_s=elapsed_s,
                            cooldown_seconds=alert_cooldown,
                        )
                        patch_targets.append(
                            (
                                key,
                                sub.url,
                                sub.last_message_id,
                                edit_state_key,
                                sub.delivery_seq,
                                edit_payload,
                            )
                        )

        if not post_targets and not patch_targets:
            return

        sender = self._discord_sender
        editor = self._discord_editor
        use_sync = sender is not None or editor is not None

        def _deliver_post(
            key: str,
            url: str,
            wid: str,
            client_ip: str,
            seq: int,
            payload: dict[str, Any],
        ) -> None:
            ok = False
            status_code: int | None = None
            msg_id: str | None = None
            try:
                with self.lock:
                    cur = self._user_webhooks.get(key)
                    if cur is None or cur.url != url or seq != cur.delivery_seq:
                        if cur is not None and cur.url == url and seq == cur.delivery_seq:
                            cur.post_in_flight = False
                        return
                if sender is not None:
                    ok, status_code, msg_id = _invoke_discord_sender(sender, url, payload)
                else:
                    ok, status_code, msg_id = _resolve_monitor_override(
                        "_post_discord_webhook_ex", _post_discord_webhook_ex
                    )(url, payload, wait=True)
            finally:
                with self.lock:
                    cur = self._user_webhooks.get(key)
                    if cur is not None and cur.url == url and seq == cur.delivery_seq:
                        cur.post_in_flight = False
                        if ok:
                            cur.last_sent_at = timestamp_iso
                            cur.send_count += 1
                            cur.armed = rearm_streak <= 0
                            cur.down_streak_since_alert = 0
                            cur.last_alert_mono = now_mono
                            self._record_alert_cooldown_locked(key, wid, client_ip, now_mono)
                            cur.last_message_id = msg_id
                            cur.episode_started_at = timestamp_iso
                            cur.episode_started_mono = now_mono
                            cur.last_edited_state = "UP:1" if new_status == "UP" else new_status
                        elif status_code in (401, 404):
                            self._user_webhooks.pop(key, None)

        def _deliver_patch(
            key: str,
            url: str,
            message_id: str,
            edit_state_key: str,
            seq: int,
            payload: dict[str, Any],
        ) -> None:
            with self.lock:
                cur = self._user_webhooks.get(key)
                if (
                    cur is None
                    or cur.url != url
                    or cur.last_message_id != message_id
                    or seq < cur.delivery_seq
                ):
                    return
            if editor is not None:
                ok, status_code = _invoke_discord_editor(editor, url, message_id, payload)
            elif sender is not None:
                return
            else:
                ok, status_code = _resolve_monitor_override(
                    "_patch_discord_webhook_message", _patch_discord_webhook_message
                )(url, message_id, payload)
            with self.lock:
                cur = self._user_webhooks.get(key)
                if cur is None or cur.url != url or cur.last_message_id != message_id:
                    return
                if ok:
                    if seq >= cur.delivery_seq:
                        cur.last_edited_state = edit_state_key
                elif status_code in (401, 403, 404):
                    cur.last_message_id = None

        if use_sync:
            for item in post_targets:
                _deliver_post(*item)
            for item in patch_targets:
                _deliver_patch(*item)
            return

        for post_item in post_targets:
            enqueued = self.enqueue_delivery(lambda it=post_item: _deliver_post(*it))
            if not enqueued:
                with self.lock:
                    cur = self._user_webhooks.get(post_item[0])
                    if cur is not None and cur.url == post_item[1]:
                        cur.post_in_flight = False
        for patch_item in patch_targets:
            self.enqueue_delivery(lambda it=patch_item: _deliver_patch(*it))

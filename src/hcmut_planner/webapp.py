"""Localhost-only interactive web app server for HCMUT DKMH Planner.

Uses Python's standard library ``ThreadingHTTPServer`` (zero extra dependencies),
binds strictly to ``127.0.0.1``, enforces a random per-session CSRF token on all
POST mutations, never logs or writes MyBK credentials to disk, and serves the
interactive CP-SAT planning workbench.
"""

from __future__ import annotations

import copy
import html
import inspect
import json
import logging
import math
import os
import re
import secrets
import signal
import threading
import unicodedata
import webbrowser
from collections import OrderedDict, deque
from collections.abc import Callable, Generator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta, timezone
from http import HTTPStatus
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path
from time import monotonic
from time import time as wall_time
from typing import Any, Literal, Self
from urllib.error import HTTPError, URLError
from urllib.parse import SplitResult, parse_qs, unquote, urlsplit
from urllib.request import Request, urlopen

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    ValidationError,
    field_validator,
    model_validator,
)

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
    build_demo_extra_course_and_sections,
    build_demo_workspace_for_program,
    build_program_enrichment,
    check_hcmut_page_updates,
    empty_overlay,
    fetch_and_ingest_hcmut_updates,
    get_program_by_id,
    list_faculties_and_programs,
    load_local_overlay,
    match_program_for_workspace,
    save_local_overlay,
    search_aux_catalog_courses,
    search_tctd_catalog_courses,
)
from .hcmut_rules import (
    detect_class_prefix_from_progress,
    get_track_prefix_presets,
    is_non_gpa_category_or_code,
    summarize_workspace_prefixes,
)
from .models import Rule, Snapshot
from .mybk_monitor import MybkHealthMonitor
from .mybk_scanner import (
    ScanProgress,
    _is_playwright_error,
    _normalize_hcmut_username,
    get_shared_dkmh_cache_stats,
    has_valid_mybk_cookies,
    open_dkmh_with_cached_session_browser,
    ping_mybk_session_readonly,
    quick_fetch_extra_courses_via_http,
    scan_mybk_readonly,
)
from .planner_advanced import (
    CustomBusySlot,
    InteractiveFilter,
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
    enumerate_cluster_variants,
    export_clusters_csv,
    export_plan_detail_csv,
    solve_interactive,
    workspace_from_snapshot,
)
from .tables import canonicalize_mybk_grade_letter
from .tctd_engine import TctdStudentContext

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
_VN_TZ = timezone(timedelta(hours=7))


def load_deploy_updates(
    changelog_path: Path | None = None,
    *,
    window_hours: int = 24,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Read ``changelog.json``, sort newest-first, and split entries within ``window_hours``."""
    clamped_hours = max(1, min(168, int(window_hours)))
    now_utc = (now or datetime.now(UTC)).astimezone(UTC)
    server_time = now_utc.astimezone(_VN_TZ).isoformat(timespec="seconds")
    path = changelog_path if changelog_path is not None else (_WEB_DIR / "changelog.json")

    raw_items: list[Any] = []
    if path.is_file():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                raw_items = loaded
            elif isinstance(loaded, dict) and isinstance(loaded.get("entries"), list):
                raw_items = loaded["entries"]
        except (OSError, json.JSONDecodeError, UnicodeDecodeError):
            raw_items = []

    parsed: list[tuple[datetime, float, dict[str, Any]]] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        raw_dt = str(item.get("deployed_at") or "").strip()
        title = str(item.get("title") or "").strip()
        if not raw_dt or not title:
            continue
        try:
            dt = datetime.fromisoformat(raw_dt)
        except ValueError:
            continue
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=_VN_TZ)
        dt_utc = dt.astimezone(UTC)
        age_seconds = (now_utc - dt_utc).total_seconds()
        raw_bullets = item.get("bullets")
        bullets = (
            [str(b).strip() for b in raw_bullets if b is not None and str(b).strip()]
            if isinstance(raw_bullets, list)
            else []
        )
        normalized = dict(item)
        normalized["id"] = str(item.get("id") or "").strip()
        normalized["deployed_at"] = raw_dt
        normalized["title"] = title
        normalized["bullets"] = bullets
        normalized["updates_tm_script"] = bool(item.get("updates_tm_script", False))
        parsed.append((dt_utc, age_seconds, normalized))

    parsed.sort(key=lambda tup: tup[0], reverse=True)
    max_age = float(clamped_hours * 3600)
    recent = [entry for _dt, age, entry in parsed if 0.0 <= age <= max_age]
    all_entries = [entry for _dt, _age, entry in parsed]
    return {
        "window_hours": clamped_hours,
        "server_time": server_time,
        "recent": recent,
        "all": all_entries,
    }


ALLOWED_METHODS = "GET, HEAD, POST"
MAX_JSON_BODY_BYTES = 2_000_000
MAX_CONCURRENT_SSE = 64
REQUEST_SOCKET_TIMEOUT_SECONDS = 15.0
SSE_WRITE_TIMEOUT_SECONDS = 5.0
CLOUD_MAX_SOLVE_TIME_SECONDS = 10.0
CATALOG_FETCH_COOLDOWN_SECONDS = 30.0
INTERNAL_ERROR_MESSAGE = "Máy chủ gặp sự cố nội bộ khi xử lý yêu cầu. Vui lòng thử lại sau."
MAINTENANCE_MESSAGE = "BK Plan đang tạm dừng ngắn hạn để bảo trì. Vui lòng thử lại sau."
_STATIC_BLOCKED_TEMPLATES = frozenset({"error.html", "index.html"})
_ERR_TOKEN_RE = re.compile(
    r"__(?:ERR_STATUS_CODE|ERR_TITLE|ERR_DESC|ERR_BADGE|ERR_TONE|ERR_HINT|"
    r"ERR_CONTEXT_BLOCK|ERR_COUNTDOWN_BLOCK|ERR_ACTIONS_BLOCK)__"
)


class PayloadTooLargeError(ValueError):
    """Raised when an HTTP request body exceeds the 2 MB limit."""


class PublicDemoForbiddenError(PermissionError):
    """Raised when a live MyBK action is attempted in public_demo mode."""


@dataclass(frozen=True)
class ErrorSpec:
    status: int
    code: str
    badge: str
    title: str
    description: str
    hint: str
    tone: Literal["neutral", "amber", "rose"]
    primary_kind: Literal["home", "reload", "back"]
    primary_label: str
    secondary_kind: Literal["home", "back"]
    secondary_label: str
    default_message: str


ERROR_CATALOG: dict[int, ErrorSpec] = {
    400: ErrorSpec(
        status=400,
        code="BAD_REQUEST",
        badge="Yêu cầu không hợp lệ",
        title="Yêu cầu gửi lên chưa hợp lệ",
        description=(
            "Dữ liệu hoặc đường dẫn gửi tới máy chủ bị thiếu hoặc sai định dạng nên chưa thể "
            "xử lý. Hãy kiểm tra lại thao tác trước đó hoặc quay về trang chủ BK Plan để bắt đầu lại."
        ),
        hint="Dữ liệu lịch học lưu trên trình duyệt của bạn không bị ảnh hưởng.",
        tone="rose",
        primary_kind="home",
        primary_label="Về trang chủ BK Plan",
        secondary_kind="back",
        secondary_label="Quay lại trang trước",
        default_message="Yêu cầu không hợp lệ.",
    ),
    403: ErrorSpec(
        status=403,
        code="FORBIDDEN",
        badge="Không có quyền truy cập",
        title="Phiên làm việc đã hết hạn hoặc không được phép",
        description=(
            "Yêu cầu này bị từ chối do mã bảo vệ phiên (CSRF) đã cũ hoặc tài nguyên nằm ngoài "
            "quyền truy cập hiện tại. Tải lại trang để đồng bộ phiên mới mà không mất dữ liệu cục bộ."
        ),
        hint="Nếu đang dùng chế độ Demo công khai, một số thao tác máy cục bộ sẽ bị khóa để bảo vệ hệ thống.",
        tone="rose",
        primary_kind="reload",
        primary_label="Tải lại trang",
        secondary_kind="home",
        secondary_label="Về trang chủ BK Plan",
        default_message="Bạn không có quyền thực hiện thao tác này.",
    ),
    404: ErrorSpec(
        status=404,
        code="NOT_FOUND",
        badge="Không tìm thấy",
        title="Không tìm thấy trang bạn đang mở",
        description=(
            "Đường dẫn này không tồn tại trên BK Plan hoặc đã được thay đổi. Hãy quay lại "
            "trang chủ để tiếp tục xếp lịch, xem lộ trình hoặc tính GPA."
        ),
        hint="Kiểm tra lại địa chỉ trên thanh trình duyệt nếu bạn vừa nhập thủ công.",
        tone="neutral",
        primary_kind="home",
        primary_label="Về trang chủ BK Plan",
        secondary_kind="back",
        secondary_label="Quay lại trang trước",
        default_message="Endpoint không tồn tại.",
    ),
    405: ErrorSpec(
        status=405,
        code="METHOD_NOT_ALLOWED",
        badge="Phương thức không hỗ trợ",
        title="Phương thức truy cập không được hỗ trợ",
        description=(
            "Địa chỉ này không chấp nhận phương thức HTTP vừa gửi lên. Hãy mở lại trang bằng "
            "trình duyệt thông thường hoặc quay về trang chủ BK Plan."
        ),
        hint="BK Plan chỉ hỗ trợ các phương thức chuẩn GET, HEAD và POST.",
        tone="amber",
        primary_kind="home",
        primary_label="Về trang chủ BK Plan",
        secondary_kind="back",
        secondary_label="Quay lại trang trước",
        default_message="Phương thức HTTP không được hỗ trợ.",
    ),
    413: ErrorSpec(
        status=413,
        code="PAYLOAD_TOO_LARGE",
        badge="Dữ liệu quá lớn",
        title="Dữ liệu gửi lên vượt quá giới hạn 2 MB",
        description=(
            "Tệp hoặc nội dung bạn vừa gửi vượt mức máy chủ cho phép xử lý trong một lượt. "
            "Hãy rút gọn dữ liệu đầu vào hoặc tách nhỏ tệp rồi thử lại."
        ),
        hint="Giới hạn hiện tại của máy chủ BK Plan là tối đa 2 MB cho mỗi yêu cầu.",
        tone="rose",
        primary_kind="back",
        primary_label="Quay lại chỉnh dữ liệu",
        secondary_kind="home",
        secondary_label="Về trang chủ BK Plan",
        default_message="Dữ liệu gửi lên vượt quá giới hạn 2 MB.",
    ),
    429: ErrorSpec(
        status=429,
        code="RATE_LIMITED",
        badge="Quá nhiều yêu cầu",
        title="Bạn vừa thao tác quá nhanh",
        description=(
            "Hệ thống tạm giới hạn tần suất để tránh quá tải khi kiểm tra dữ liệu. Chờ hết "
            "thời gian đếm ngược bên dưới rồi thử tải lại trang."
        ),
        hint="Giữ nguyên tab hiện tại để không mất các tùy chỉnh đang chọn.",
        tone="amber",
        primary_kind="reload",
        primary_label="Thử tải lại trang",
        secondary_kind="home",
        secondary_label="Về trang chủ BK Plan",
        default_message="Bạn đang gửi quá nhiều yêu cầu. Vui lòng chờ một lát rồi thử lại.",
    ),
    500: ErrorSpec(
        status=500,
        code="INTERNAL_ERROR",
        badge="Lỗi máy chủ",
        title="Máy chủ BK Plan vừa gặp sự cố",
        description=(
            "Yêu cầu của bạn chưa thể hoàn tất do lỗi phát sinh ở phía máy chủ. Hãy tải lại "
            "trang sau vài giây; nếu vẫn lặp lại, quay về trang chủ để khởi tạo phiên mới."
        ),
        hint="Dữ liệu lưu cục bộ trên trình duyệt của bạn vẫn được giữ nguyên.",
        tone="rose",
        primary_kind="reload",
        primary_label="Tải lại trang",
        secondary_kind="home",
        secondary_label="Về trang chủ BK Plan",
        default_message=INTERNAL_ERROR_MESSAGE,
    ),
    502: ErrorSpec(
        status=502,
        code="BAD_GATEWAY",
        badge="Lỗi cổng kết nối",
        title="Không nhận được phản hồi hợp lệ từ máy chủ",
        description=(
            "Cổng trung gian hoặc kết nối tới dịch vụ nguồn (như cổng MyBK) vừa bị gián đoạn "
            "tạm thời. Hãy chờ vài giây rồi thử kết nối lại."
        ),
        hint="Sự cố này thường tự hết sau khi cổng MyBK hoặc mạng ổn định trở lại.",
        tone="amber",
        primary_kind="reload",
        primary_label="Thử kết nối lại",
        secondary_kind="home",
        secondary_label="Về trang chủ BK Plan",
        default_message="Không nhận được phản hồi hợp lệ từ máy chủ nguồn.",
    ),
    503: ErrorSpec(
        status=503,
        code="SERVICE_UNAVAILABLE",
        badge="Tạm thời gián đoạn",
        title="BK Plan đang tạm bận hoặc bảo trì",
        description=(
            "Máy chủ hiện đang xử lý quá nhiều lượt truy cập cùng lúc hoặc tạm dừng ngắn để "
            "bảo trì. Chờ hết bộ đếm thời gian bên dưới rồi thử tải lại."
        ),
        hint="Bạn không cần đóng trang; hãy thử lại ngay khi nút tải lại sẵn sàng.",
        tone="amber",
        primary_kind="reload",
        primary_label="Thử tải lại trang",
        secondary_kind="home",
        secondary_label="Về trang chủ BK Plan",
        default_message=MAINTENANCE_MESSAGE,
    ),
    504: ErrorSpec(
        status=504,
        code="GATEWAY_TIMEOUT",
        badge="Hết thời gian chờ",
        title="Kết nối tới máy chủ mất quá nhiều thời gian",
        description=(
            "Máy chủ nguồn hoặc cổng MyBK phản hồi chậm hơn bình thường nên phiên kết nối đã "
            "hết hạn. Hãy chờ vài giây rồi thử kết nối lại."
        ),
        hint="Trong giờ cao điểm ĐKMH, cổng MyBK có thể phản hồi chậm hơn thường lệ.",
        tone="amber",
        primary_kind="reload",
        primary_label="Thử kết nối lại",
        secondary_kind="home",
        secondary_label="Về trang chủ BK Plan",
        default_message="Hết thời gian chờ phản hồi từ máy chủ nguồn.",
    ),
}

_FALLBACK_ERROR_HTML = """<!DOCTYPE html>
<html lang="vi" data-theme="pure-black" data-scheme="dark">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <meta name="theme-color" content="#000000">
  <title>__ERR_STATUS_CODE__ — __ERR_TITLE__ | BK Plan</title>
  <style>
    body { margin: 0; font-family: system-ui, sans-serif; background: #000000; color: #f5f5f7; display: flex; min-height: 100vh; align-items: center; justify-content: center; padding: 20px; }
    .err-card { max-width: 520px; width: 100%; background: #121214; border: 1px solid rgba(255, 255, 255, 0.16); border-radius: 16px; padding: 24px; }
    h1 { margin: 0 0 10px; font-size: 1.35rem; }
    p { margin: 0 0 14px; color: #b8b8c0; line-height: 1.5; }
    .err-actions { display: flex; gap: 10px; flex-wrap: wrap; }
    .btn { display: inline-flex; align-items: center; justify-content: center; padding: 9px 14px; border-radius: 10px; font-weight: 600; text-decoration: none; cursor: pointer; border: 1px solid rgba(255, 255, 255, 0.2); }
    .btn-primary { background: #f4f4f5; color: #09090b; }
    .btn-secondary { background: rgba(255, 255, 255, 0.08); color: #f5f5f7; }
    .btn:focus-visible { outline: 2px solid #f4f4f5; outline-offset: 2px; }
  </style>
</head>
<body>
  <main>
    <section class="err-card" role="alert" aria-labelledby="errHeading" aria-describedby="errDesc">
      <p>HTTP __ERR_STATUS_CODE__ · __ERR_BADGE__</p>
      <h1 id="errHeading">__ERR_TITLE__</h1>
      <p id="errDesc">__ERR_DESC__</p>
      __ERR_CONTEXT_BLOCK__
      __ERR_COUNTDOWN_BLOCK__
      <div class="err-actions">__ERR_ACTIONS_BLOCK__</div>
      <p>__ERR_HINT__</p>
    </section>
  </main>
</body>
</html>
"""


def _is_maintenance_mode() -> bool:
    return os.environ.get("HCMUT_MAINTENANCE_MODE", "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


def _maintenance_retry_after() -> int:
    raw = os.environ.get("HCMUT_MAINTENANCE_RETRY_AFTER", "").strip()
    if not raw:
        return 60
    try:
        val = int(raw)
    except ValueError:
        return 60
    return max(5, min(3600, val))


def _get_error_spec(status_code: int) -> ErrorSpec:
    code_int = int(status_code)
    return ERROR_CATALOG.get(
        code_int,
        ERROR_CATALOG[500] if code_int >= 500 else ERROR_CATALOG[400],
    )


def _clamp_retry_after(retry_after: int | None) -> int | None:
    if retry_after is None:
        return None
    parsed = int(retry_after)
    if parsed <= 0:
        return None
    return max(1, min(86400, parsed))


def _accepts_html(accept_header: str, path: str) -> bool:
    """Return True only for non-API/non-health requests whose Accept header prefers HTML."""
    if path == "/health" or path == "/api" or path.startswith("/api/"):
        return False
    if not accept_header or not accept_header.strip():
        return False
    q_html = 0.0
    q_json = 0.0
    for raw_part in accept_header.split(","):
        part = raw_part.strip()
        if not part:
            continue
        segments = [seg.strip() for seg in part.split(";")]
        media = segments[0].lower()
        q_val = 1.0
        for param in segments[1:]:
            if "=" not in param:
                continue
            key, val = param.split("=", 1)
            if key.strip().lower() == "q":
                try:
                    parsed = float(val.strip())
                except ValueError:
                    q_val = 0.0
                else:
                    q_val = max(0.0, min(1.0, parsed)) if math.isfinite(parsed) else 0.0
                break
        if media in {"text/html", "application/xhtml+xml"}:
            q_html = max(q_html, q_val)
        elif media == "application/json":
            q_json = max(q_json, q_val)
    return q_html > 0.0 and q_html >= q_json


def _safe_urlsplit(raw_url: str) -> SplitResult | None:
    """Safely split an untrusted URL/request target, returning ``None`` on ``ValueError``."""
    try:
        return urlsplit(raw_url)
    except ValueError:
        return None


def _safe_csv_slug(term: str, *, fallback: str = "plan") -> str:
    """Return a strict lowercase ASCII slug (``[a-z0-9_-]``) safe for Content-Disposition."""
    raw = str(term or "").strip()
    if not raw:
        return fallback
    folded = raw.replace("đ", "d").replace("Đ", "D")
    decomposed = unicodedata.normalize("NFKD", folded)
    ascii_only = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    slug = re.sub(r"[^A-Za-z0-9_-]+", "_", ascii_only).strip("_-").lower()
    slug = slug[:48].strip("_-")
    return slug or fallback


def _validate_header_pair(key: str, value: str) -> tuple[str, str]:
    """Reject CR/LF/NUL characters in HTTP header names or values to prevent response splitting."""
    k_str = str(key)
    v_str = str(value)
    if any(ch in k_str for ch in ("\r", "\n", "\x00")) or any(
        ch in v_str for ch in ("\r", "\n", "\x00")
    ):
        raise ValueError("Invalid HTTP header containing CR/LF control characters.")
    return k_str, v_str


def _strip_control_chars(value: str) -> str:
    return "".join(ch for ch in value if ord(ch) >= 32 and ord(ch) != 127)


def _sanitize_error_path(raw_path: str) -> str:
    """Strip query/fragment and control chars, drop traversal attempts, and cap length."""
    if not raw_path:
        return ""
    parsed = _safe_urlsplit(raw_path)
    path_only = parsed.path if parsed is not None else raw_path.split("?", 1)[0].split("#", 1)[0]
    cleaned = _strip_control_chars(path_only).strip()
    if not cleaned:
        return ""
    decoded_check = unquote(cleaned)
    if ".." in cleaned or "\\" in cleaned or ".." in decoded_check or "\\" in decoded_check:
        return ""
    if len(cleaned) > 160:
        return cleaned[:159] + "…"
    return cleaned


def _sanitize_error_detail(detail: str) -> str:
    cleaned = _strip_control_chars(detail).strip()
    if len(cleaned) > 300:
        return cleaned[:299] + "…"
    return cleaned


def _render_action_html(
    kind: Literal["home", "reload", "back"],
    label: str,
    *,
    is_primary: bool,
    wait_target: bool = False,
) -> str:
    safe_label = html.escape(label, quote=True)
    btn_cls = "btn btn-primary" if is_primary else "btn btn-secondary"
    id_attr = ' id="errPrimaryAction"' if is_primary else ""
    if kind == "home":
        return f'<a{id_attr} class="{btn_cls}" href="/">{safe_label}</a>'
    wait_attr = ' data-wait-target="true"' if (is_primary and wait_target) else ""
    return (
        f'<button type="button"{id_attr} class="{btn_cls}" '
        f'data-err-action="{kind}"{wait_attr}>{safe_label}</button>'
    )


def render_error_page(
    status_code: int,
    *,
    detail: str = "",
    request_path: str = "",
    retry_after: int | None = None,
    allow_methods: str = "",
) -> bytes:
    """Render a self-contained themed BK Plan HTML error page with XSS-safe escaping."""
    code_int = int(status_code)
    spec = _get_error_spec(code_int)

    context_rows: list[str] = []
    if code_int in {404, 405} and request_path:
        safe_path = _sanitize_error_path(request_path)
        if safe_path:
            context_rows.append(
                '<div class="err-context-row">'
                '<span class="err-context-label">Đường dẫn yêu cầu</span>'
                f'<code class="err-context-value">{html.escape(safe_path, quote=True)}</code>'
                "</div>"
            )
    if code_int == 405 and allow_methods:
        methods = [m.strip().upper() for m in allow_methods.split(",") if m.strip().isalpha()]
        if methods:
            safe_allow = html.escape(", ".join(methods), quote=True)
            context_rows.append(
                '<div class="err-context-row">'
                '<span class="err-context-label">Phương thức được hỗ trợ</span>'
                f'<code class="err-context-value">{safe_allow}</code>'
                "</div>"
            )
    if code_int != 500 and detail:
        safe_detail = _sanitize_error_detail(detail)
        if safe_detail:
            context_rows.append(
                '<div class="err-context-row">'
                '<span class="err-context-label">Chi tiết</span>'
                f'<span class="err-context-text">{html.escape(safe_detail, quote=True)}</span>'
                "</div>"
            )

    context_block = (
        f'<div class="err-context">{"".join(context_rows)}</div>' if context_rows else ""
    )

    retry_secs = _clamp_retry_after(retry_after)

    countdown_block = ""
    if retry_secs is not None:
        countdown_block = (
            f'<div class="err-countdown" id="errCountdown" data-retry-after="{retry_secs}">'
            '<span class="err-countdown-dot" aria-hidden="true"></span>'
            '<span class="err-countdown-visual" id="errCountdownVisual" aria-hidden="true">'
            f'Có thể thử lại sau <strong class="num" id="errCountdownSec">{retry_secs}</strong> giây.'
            "</span>"
            '<span class="sr-only" id="errCountdownLive" role="status" aria-live="polite">'
            f"Vui lòng chờ {retry_secs} giây trước khi thử lại."
            "</span>"
            "</div>"
        )

    actions_block = "\n        ".join(
        [
            _render_action_html(
                spec.primary_kind,
                spec.primary_label,
                is_primary=True,
                wait_target=(spec.primary_kind == "reload" and retry_secs is not None),
            ),
            _render_action_html(
                spec.secondary_kind,
                spec.secondary_label,
                is_primary=False,
            ),
        ]
    )

    try:
        template = (_WEB_DIR / "error.html").read_text(encoding="utf-8")
    except OSError:
        template = _FALLBACK_ERROR_HTML

    replacements = {
        "__ERR_STATUS_CODE__": str(code_int),
        "__ERR_TITLE__": html.escape(spec.title, quote=True),
        "__ERR_DESC__": html.escape(spec.description, quote=True),
        "__ERR_BADGE__": html.escape(spec.badge, quote=True),
        "__ERR_TONE__": spec.tone,
        "__ERR_HINT__": html.escape(spec.hint, quote=True),
        "__ERR_CONTEXT_BLOCK__": context_block,
        "__ERR_COUNTDOWN_BLOCK__": countdown_block,
        "__ERR_ACTIONS_BLOCK__": actions_block,
    }
    rendered = _ERR_TOKEN_RE.sub(lambda m: replacements[m.group(0)], template)
    return rendered.encode("utf-8")


_COURSE_CODE_RE = re.compile(r"^[A-Z]{2}\d{3}[0-9A-Z]$")


def _sanitize_extra_course_codes(raw_codes: Any, *, max_items: int = 20) -> list[str]:
    """Normalize, validate ([A-Z]{2}\\d{3}[0-9A-Z], incl. CNTN D.3), deduplicate, and cap extra course codes."""
    cleaned: list[str] = []
    if not isinstance(raw_codes, (list, tuple)):
        return cleaned
    for raw in raw_codes:
        if not isinstance(raw, str):
            continue
        code = raw.strip().upper()
        if _COURSE_CODE_RE.fullmatch(code) and code not in cleaned:
            cleaned.append(code)
            if len(cleaned) >= max_items:
                break
    return cleaned


class _RequestDto(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ScanStartRequest(_RequestDto):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)

    mode: Literal["credentials", "interactive", "session"] = "credentials"
    username: str = ""
    password: str = ""
    headless: StrictBool = True
    target_dot_hint: str = ""
    only_codes: list[str] = Field(default_factory=list, max_length=20)
    extra_codes: list[str] = Field(default_factory=list)
    tkb_only: StrictBool = False
    custom_busy_slots: list[CustomBusySlot] = Field(default_factory=list, max_length=64)

    @field_validator("mode", "username", "target_dot_hint", mode="before")
    @classmethod
    def _strip_non_password_strings(cls, value: Any) -> Any:
        if isinstance(value, str):
            return value.strip()
        return value

    @field_validator("only_codes", "extra_codes", mode="before")
    @classmethod
    def _strip_only_codes_items(cls, value: Any) -> Any:
        if isinstance(value, list):
            return [item.strip() if isinstance(item, str) else item for item in value]
        return value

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
        self.extra_codes = _sanitize_extra_course_codes(self.extra_codes, max_items=20)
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


class WorkspaceProgramRequest(_RequestDto):
    program_id: str | None = ""

    @field_validator("program_id", mode="before")
    @classmethod
    def _clean_program_id(cls, value: Any) -> str:
        if value is None:
            return ""
        if not isinstance(value, str):
            raise TypeError("Mã chương trình đào tạo (program_id) không hợp lệ.")
        return value.strip()


class FetchExtraCoursesRequest(_RequestDto):
    codes: list[str] = Field(default_factory=list)
    force_include: StrictBool = False

    @field_validator("codes", mode="before")
    @classmethod
    def _strip_codes(cls, value: Any) -> Any:
        if isinstance(value, list):
            return [item.strip() if isinstance(item, str) else item for item in value]
        return value

    @model_validator(mode="after")
    def _validate_codes(self) -> Self:
        self.codes = _sanitize_extra_course_codes(self.codes, max_items=10)
        if not self.codes:
            raise ValueError("Vui lòng chọn ít nhất 1 mã môn hợp lệ (VD: IM1003).")
        return self


class SolveRequest(InteractiveFilter):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class RoadmapCheckSatRequest(_RequestDto):
    codes: list[str] = Field(default_factory=list)
    filter: dict[str, Any] | None = None

    @field_validator("codes", mode="before")
    @classmethod
    def _strip_codes(cls, value: Any) -> Any:
        if isinstance(value, list):
            return [item.strip() if isinstance(item, str) else item for item in value]
        return value

    @model_validator(mode="after")
    def _validate_codes(self) -> Self:
        cleaned: list[str] = []
        seen: set[str] = set()
        for raw in self.codes:
            code = str(raw).strip().upper()
            if not re.fullmatch(r"[A-Z][A-Z0-9]{3,11}", code):
                continue
            if code in seen:
                continue
            seen.add(code)
            cleaned.append(code)
            if len(cleaned) >= 8:
                break
        self.codes = cleaned
        if not self.codes:
            raise ValueError("Cần ít nhất 1 mã môn hợp lệ để kiểm tra SAT.")
        return self


class PlanVariantsRequest(_RequestDto):
    rank: int = Field(default=1, ge=1, le=500)
    filter: dict[str, Any] | None = None
    max_variants: int = Field(default=24)

    @field_validator("max_variants", mode="after")
    @classmethod
    def _clamp_max_variants(cls, value: int) -> int:
        return max(1, min(30, int(value)))


class ExportPlanRequest(_RequestDto):
    rank: int = Field(default=1, ge=1, le=500)
    variant_index: StrictInt = Field(default=1, ge=1, le=30)


class CustomCalendarBlock(_RequestDto):
    id: str = Field(default="", max_length=64)
    title: str = Field(min_length=1, max_length=120)
    code: str = Field(default="", max_length=24)
    day: int = Field(ge=2, le=8)
    start_period: int = Field(ge=1, le=16)
    end_period: int = Field(ge=1, le=16)
    room: str = Field(default="", max_length=80)
    note: str = Field(default="", max_length=300)
    color: str = Field(default="violet", max_length=24)
    kind: Literal["custom", "busy"] = "custom"

    @model_validator(mode="after")
    def _validate_period_order(self) -> Self:
        if self.end_period < self.start_period:
            raise ValueError("Tiết kết thúc phải lớn hơn hoặc bằng tiết bắt đầu.")
        return self


class CalendarExportRequest(_RequestDto):
    source: Literal["current_tkb", "plan", "paste", "dkmh_window"] = "current_tkb"
    rank: int = Field(default=1, ge=1, le=200)
    variant_index: StrictInt = Field(default=1, ge=1, le=30)
    raw_paste: str = Field(default="", max_length=120_000)
    semester: str = Field(default="", max_length=32)
    include_dkmh_window: StrictBool = True
    reminder_minutes: int = Field(default=15, ge=0, le=1440)
    color_mode: Literal["rainbow", "mono"] = "rainbow"
    calendar_name: str = Field(default="", max_length=120)
    custom_dkmh_start: str = Field(default="", max_length=40)
    custom_dkmh_end: str = Field(default="", max_length=40)
    plan_scope: Literal["current_week", "full_semester"] = "current_week"
    custom_blocks: list[CustomCalendarBlock] = Field(default_factory=list, max_length=60)


class EmptyRequest(_RequestDto):
    pass


class MonitorWebhookSetRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    webhook_url: str
    notify_on: Literal["green", "usable"] = "green"
    send_test: StrictBool = False


class LocalOpenDkmhHighlighterRequest(_RequestDto):
    payload: dict[str, Any]


def _sanitize_dkmh_highlighter_payload(raw: dict[str, Any]) -> dict[str, Any]:
    """Validate and sanitize a BK Plan DKMH highlighter v1 payload."""
    if not isinstance(raw, dict):
        raise TypeError("Payload cấu hình tô sáng phải là một JSON object.")
    if raw.get("app") != "bk-plan-dkmh-highlighter":
        raise ValueError("Trường payload.app không hợp lệ.")
    raw_version = raw.get("version")
    if isinstance(raw_version, bool) or raw_version != 1:
        raise ValueError("Trường payload.version phải bằng 1.")

    raw_targets = raw.get("targets")
    if not isinstance(raw_targets, list):
        raise TypeError("Trường payload.targets phải là một danh sách.")

    plan_label = str(raw.get("plan_label") or "").strip()[:200]
    dot_code = str(raw.get("dot_code") or "").strip().upper()[:40]
    dot_label = str(raw.get("dot_label") or "").strip()[:120]
    raw_updated = raw.get("updated_at")
    if (
        isinstance(raw_updated, (int, float))
        and not isinstance(raw_updated, bool)
        and raw_updated > 0
    ):
        updated_at = int(raw_updated)
    else:
        updated_at = int(wall_time() * 1000)

    valid_actions = {"new", "swap_d1", "keep_d1", "drop_d1"}
    clean_targets: list[dict[str, Any]] = []
    for item in raw_targets[:60]:
        if not isinstance(item, dict):
            continue
        code = str(item.get("code") or "").strip().upper()[:24]
        if not code:
            continue
        raw_action = str(item.get("action") or "new").strip().lower()
        action = raw_action if raw_action in valid_actions else "new"
        clean_targets.append(
            {
                "step": str(item.get("step") or "").strip()[:40],
                "action": action,
                "code": code,
                "name": str(item.get("name") or "").strip()[:140],
                "from_group": str(item.get("from_group") or "").strip()[:32],
                "to_group": str(item.get("to_group") or "").strip()[:32],
                "tight": bool(item.get("tight", False)),
                "schedule": str(item.get("schedule") or "").strip()[:180],
            }
        )

    return {
        "app": "bk-plan-dkmh-highlighter",
        "version": 1,
        "plan_label": plan_label,
        "dot_code": dot_code,
        "dot_label": dot_label,
        "updated_at": updated_at,
        "targets": clean_targets,
    }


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


def _env_int(name: str, default: int, *, min_value: int = 1) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return max(min_value, int(raw))
    except ValueError:
        return default


def _env_float(name: str, default: float, *, min_value: float = 1.0) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return max(min_value, float(raw))
    except ValueError:
        return default


class QueueFullError(RuntimeError):
    """Raised when the bounded scan queue or CP-SAT solve gate cannot admit another request."""


@dataclass
class _ScanTicket:
    granted: bool = False
    on_queue_update: Callable[[int, int, int], None] | None = None
    started_at: float = 0.0
    released: bool = False


class FifoScanQueue:
    """Strict FIFO bounded concurrency gate for MyBK scans with live position & rolling EMA ETA."""

    QUEUE_FULL_MSG = (
        "Hệ thống đang phục vụ nhiều lượt quét cùng lúc (hàng đợi đã đầy). "
        "Vui lòng thử lại sau vài giây."
    )

    def __init__(
        self,
        *,
        max_concurrent: int | None = None,
        max_queued: int | None = None,
        initial_ema_seconds: float = 8.0,
    ) -> None:
        self._cond = threading.Condition()
        self._max_concurrent = max(
            1,
            int(
                max_concurrent
                if max_concurrent is not None
                else _env_int("HCMUT_MAX_CONCURRENT_SCANS", 2, min_value=1)
            ),
        )
        self._max_queued = max(
            0,
            int(
                max_queued
                if max_queued is not None
                else _env_int("HCMUT_MAX_SCAN_QUEUE", 24, min_value=0)
            ),
        )
        self._active = 0
        self._waiters: deque[_ScanTicket] = deque()
        self._ema_seconds = max(3.0, min(30.0, float(initial_ema_seconds)))

    def _estimate_eta_locked(self, pos: int) -> int:
        if pos <= 0:
            return 0
        return max(1, round((pos * self._ema_seconds) / self._max_concurrent))

    def _snapshot_notifications_locked(
        self,
    ) -> list[tuple[Callable[[int, int, int], None], int, int, int]]:
        total = len(self._waiters)
        out: list[tuple[Callable[[int, int, int], None], int, int, int]] = []
        for idx, waiter in enumerate(self._waiters, start=1):
            if waiter.on_queue_update is not None:
                out.append((waiter.on_queue_update, idx, total, self._estimate_eta_locked(idx)))
        return out

    @staticmethod
    def _fire_notifications(
        notifications: list[tuple[Callable[[int, int, int], None], int, int, int]],
    ) -> None:
        for cb, pos, total, eta in notifications:
            try:
                cb(pos, total, eta)
            except Exception:
                logger.debug("Queue update callback error ignored", exc_info=True)

    def reserve(
        self,
        *,
        on_queue_update: Callable[[int, int, int], None] | None = None,
    ) -> tuple[_ScanTicket, int, int, int]:
        """Reserve an active slot or FIFO queue position (raises QueueFullError when full)."""
        notifications: list[tuple[Callable[[int, int, int], None], int, int, int]] = []
        with self._cond:
            if self._active < self._max_concurrent and not self._waiters:
                self._active += 1
                ticket = _ScanTicket(granted=True, started_at=monotonic())
                return ticket, 0, 0, 0
            if len(self._waiters) >= self._max_queued:
                raise QueueFullError(self.QUEUE_FULL_MSG)
            ticket = _ScanTicket(granted=False, on_queue_update=on_queue_update)
            self._waiters.append(ticket)
            pos = len(self._waiters)
            total = pos
            eta = self._estimate_eta_locked(pos)
            # Notify waiters whose queue_total changed (excluding the newly reserved ticket,
            # which receives its initial (pos, total, eta) directly from the return tuple).
            for idx, waiter in enumerate(self._waiters, start=1):
                if waiter is not ticket and waiter.on_queue_update is not None:
                    notifications.append(
                        (waiter.on_queue_update, idx, total, self._estimate_eta_locked(idx))
                    )
        self._fire_notifications(notifications)
        return ticket, pos, total, eta

    def wait_for_slot(self, ticket: _ScanTicket) -> None:
        """Block strictly in FIFO order until the reserved ticket is granted."""
        with self._cond:
            while not ticket.granted:
                self._cond.wait()

    def acquire(
        self,
        *,
        on_queue_update: Callable[[int, int, int], None] | None = None,
    ) -> _ScanTicket:
        """Reserve and wait until granted (convenience blocking API)."""
        ticket, pos, total, eta = self.reserve(on_queue_update=on_queue_update)
        if pos > 0 and on_queue_update is not None:
            self._fire_notifications([(on_queue_update, pos, total, eta)])
        if not ticket.granted:
            self.wait_for_slot(ticket)
        return ticket

    def release(self, ticket: _ScanTicket) -> None:
        """Release an active slot (or cancel a queued ticket) and wake the next FIFO waiter."""
        notifications: list[tuple[Callable[[int, int, int], None], int, int, int]] = []
        with self._cond:
            if ticket.released:
                return
            ticket.released = True
            if not ticket.granted:
                try:
                    self._waiters.remove(ticket)
                except ValueError:
                    pass
                notifications = self._snapshot_notifications_locked()
            else:
                dur = max(0.1, monotonic() - ticket.started_at)
                self._ema_seconds = max(3.0, min(30.0, 0.7 * self._ema_seconds + 0.3 * dur))
                if self._waiters:
                    nxt = self._waiters.popleft()
                    nxt.granted = True
                    nxt.started_at = monotonic()
                    self._cond.notify_all()
                    notifications = self._snapshot_notifications_locked()
                else:
                    self._active = max(0, self._active - 1)
        self._fire_notifications(notifications)

    def stats(self) -> dict[str, int]:
        with self._cond:
            return {
                "active_scans": self._active,
                "queued_scans": len(self._waiters),
                "max_concurrent_scans": self._max_concurrent,
                "max_queued_scans": self._max_queued,
            }


@dataclass
class _SolveTicket:
    granted: bool = False
    released: bool = False


class FifoSolveGate:
    """Strict FIFO concurrency gate for CPU-bound CP-SAT solves (protects 0.1 vCPU)."""

    SOLVE_BUSY_MSG = (
        "Hệ thống xếp lịch đang phục vụ nhiều lượt tính toán cùng lúc. "
        "Vui lòng thử lại sau vài giây."
    )

    def __init__(
        self,
        *,
        max_concurrent: int = 1,
        timeout_seconds: float = 30.0,
    ) -> None:
        self._cond = threading.Condition()
        self._max_concurrent = max(1, int(max_concurrent))
        self._timeout_seconds = max(0.05, float(timeout_seconds))
        self._active = 0
        self._waiters: deque[_SolveTicket] = deque()

    def acquire(self, *, timeout: float | None = None) -> _SolveTicket:
        eff_timeout = self._timeout_seconds if timeout is None else max(0.01, float(timeout))
        deadline = monotonic() + eff_timeout
        with self._cond:
            if self._active < self._max_concurrent and not self._waiters:
                self._active += 1
                return _SolveTicket(granted=True)
            ticket = _SolveTicket(granted=False)
            self._waiters.append(ticket)
            while not ticket.granted:
                rem = deadline - monotonic()
                if rem <= 0.0:
                    try:
                        self._waiters.remove(ticket)
                    except ValueError:
                        pass
                    raise QueueFullError(self.SOLVE_BUSY_MSG)
                self._cond.wait(timeout=rem)
            return ticket

    def release(self, ticket: _SolveTicket) -> None:
        with self._cond:
            if ticket.released:
                return
            ticket.released = True
            if not ticket.granted:
                try:
                    self._waiters.remove(ticket)
                except ValueError:
                    pass
                return
            if self._waiters:
                nxt = self._waiters.popleft()
                nxt.granted = True
                self._cond.notify_all()
            else:
                self._active = max(0, self._active - 1)

    @contextmanager
    def slot(self, *, timeout: float | None = None) -> Generator[None]:
        ticket = self.acquire(timeout=timeout)
        try:
            yield
        finally:
            self.release(ticket)

    def stats(self) -> dict[str, int]:
        with self._cond:
            return {
                "active_solves": self._active,
                "queued_solves": len(self._waiters),
                "max_concurrent_solves": self._max_concurrent,
            }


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
    csrf_token: str = field(default_factory=lambda: secrets.token_urlsafe(24))
    lock: threading.Lock = field(default_factory=threading.Lock)
    last_seen: float = field(default_factory=monotonic)
    workspace: WorkspaceData | None = None
    workspace_version: int = field(default=0, repr=False)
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

    def __post_init__(self) -> None:
        self.scan_event_cond = threading.Condition(self.lock)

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
        return max(0, int(monotonic() - self.mybk_session_updated_at))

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
                if _fn_accepts_kwarg(quick_fetch_extra_courses_via_http, "mybk_health"):
                    extra_kwargs["mybk_health"] = self._current_mybk_health_status()
                updated_ws = quick_fetch_extra_courses_via_http(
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
                    self.mybk_session_updated_at = monotonic()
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

        variants = enumerate_cluster_variants(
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
                res = solve_interactive(ws, eff_flt, catalog_overlay=overlay)
        else:
            res = solve_interactive(ws, eff_flt, catalog_overlay=overlay)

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
                    else match_program_for_workspace(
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
                and re.fullmatch(r"[A-Z]{1,4}", det_pref)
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
            flt_snap = InteractiveFilter(
                max_credits=default_max_credits,
                allowed_prefixes=default_pref,
                focus_track="all",
                max_workload=5,
                tier2_mode="prefer_new",
                retake_min_grade="C+",
                max_retakes=None,
                exclude_projects=True,
                custom_busy_slots=tuple(custom_busy_slots[:60]),
            )
            self.last_filter = flt_snap
            if save_cache and not self.is_ephemeral:
                self.cache_path.parent.mkdir(parents=True, exist_ok=True)
                self.cache_path.write_text(ws.model_dump_json(indent=2), encoding="utf-8")

        res = self._solve_with_gate_and_memo(ws, flt_snap, overlay, ws_ver)
        with self.lock:
            if self.workspace_version == ws_ver and (
                expected_auth_gen is None or self._auth_generation == expected_auth_gen
            ):
                self.last_result = res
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
                if old.canonical_category in {"pe", "defense", "grad_condition"}:
                    eff_out_cat = old.canonical_category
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
            auto_prog = match_program_for_workspace(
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
            if not self.is_ephemeral and not is_demo:
                self.cache_path.parent.mkdir(parents=True, exist_ok=True)
                self.cache_path.write_text(updated_ws.model_dump_json(indent=2), encoding="utf-8")

        res = self._solve_with_gate_and_memo(updated_ws, cur_flt, overlay_snap, ws_ver)
        with self.lock:
            if self.workspace_version == ws_ver:
                self.last_result = res
            state_payload = self.get_state_payload_locked()

        return {
            "ok": True,
            "workspace_meta": state_payload["workspace_meta"],
            "result": res,
        }

    def clear_workspace(self) -> None:
        with self.lock:
            self._auth_generation += 1
            self.workspace = None
            self._orig_program_meta = None
            self._orig_courses = None
            self.workspace_version += 1
            self._clear_memos_locked()
            self.last_filter = InteractiveFilter()
            self.last_result = None
            self.mybk_storage_state = None
            self.mybk_session_updated_at = None
            self.student_name = ""
            self.scan_progress.student_name = ""
            self.last_ping_at = 0.0
            self._ctdt_tkb_cache = None
            self._last_username_norm = ""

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

    def run_solve(self, flt: InteractiveFilter) -> dict[str, Any]:
        eff_flt = self._clamp_filter_for_mode(flt)
        with self.lock:
            if self.workspace is None:
                raise ValueError("Chưa nạp dữ liệu MyBK.")
            ws = self.workspace
            overlay = self.catalog_overlay
            ws_ver = self.workspace_version
            self.last_filter = eff_flt
        res = self._solve_with_gate_and_memo(ws, eff_flt, overlay, ws_ver)
        with self.lock:
            if self.workspace_version == ws_ver:
                self.last_result = res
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
                    return solve_interactive(ws, probe_flt, catalog_overlay=overlay)
            return solve_interactive(ws, probe_flt, catalog_overlay=overlay)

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
                and (monotonic() - self._ctdt_tkb_cache[1]) < _CTDT_TKB_SESSION_CACHE_TTL_SECONDS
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
                if _scan_fn_accepts_ctdt_cache(scan_mybk_readonly):
                    scan_kwargs["cached_ctdt_tkb"] = cached_ctdt_tkb
                    scan_kwargs["ctdt_tkb_out"] = ctdt_tkb_box
                if _scan_fn_accepts_extra_codes(scan_mybk_readonly):
                    scan_kwargs["extra_codes"] = extra_codes_snap
                if _fn_accepts_kwarg(scan_mybk_readonly, "mybk_health"):
                    scan_kwargs["mybk_health"] = self._current_mybk_health_status()

                try:
                    ws = scan_mybk_readonly(**scan_kwargs)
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
                            monotonic(),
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
                            self.mybk_session_updated_at = monotonic()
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
                            self.mybk_session_updated_at = monotonic()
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
        self._on_evict: Callable[[str], Any] | None = on_evict
        self.health_monitor: MybkHealthMonitor | None = None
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
            scan_queue=self.scan_queue,
            solve_gate=self.solve_gate,
            health_monitor=self.health_monitor,
        )
        if self.public_demo and self._demo_template is not None:
            tmpl_ws, tmpl_flt, tmpl_res = self._demo_template
            st.workspace = copy.deepcopy(tmpl_ws)
            st.workspace_version = 1
            st.last_filter = copy.deepcopy(tmpl_flt)
            st.last_result = copy.deepcopy(tmpl_res)
        return st

    def _evict_expired_locked(self, now: float) -> list[str]:
        expired = [
            sid
            for sid, st in self.sessions.items()
            if (now - st.last_seen) > self.ttl_seconds and st.scan_status != "running"
        ]
        for sid in expired:
            self.sessions.pop(sid, None)
        return expired

    def _evict_locked(self, now: float) -> list[str]:
        evicted = self._evict_expired_locked(now)
        while len(self.sessions) >= self.max_sessions:
            idle_candidates = [
                (st.last_seen, sid)
                for sid, st in self.sessions.items()
                if st.scan_status != "running"
            ]
            if not idle_candidates:
                break
            _, oldest_sid = min(idle_candidates)
            if self.sessions.pop(oldest_sid, None) is not None:
                evicted.append(oldest_sid)
        return evicted

    def get_existing(self, sid: str | None) -> tuple[str, AppState] | None:
        """Read-only lookup for an existing session; never allocates or capacity-evicts."""
        now = monotonic()
        with self._lock:
            expired = self._evict_expired_locked(now)
            st = self.sessions.get(sid) if sid else None
            if st is not None and sid:
                st.last_seen = now
                found: tuple[str, AppState] | None = (sid, st)
            else:
                found = None
        self._notify_evicted(expired)
        return found

    def get_or_create(self, sid: str | None) -> tuple[str, AppState, bool]:
        now = monotonic()
        with self._lock:
            expired = self._evict_expired_locked(now)
            if sid and sid in self.sessions:
                st = self.sessions[sid]
                st.last_seen = now
                existing_found: tuple[str, AppState, bool] | None = (sid, st, False)
            else:
                existing_found = None
        self._notify_evicted(expired)
        if existing_found is not None:
            return existing_found

        # Construct & deepcopy outside self._lock so public_demo never blocks the global lock.
        new_st = self._new_state()
        new_sid = secrets.token_urlsafe(24)
        now_insert = monotonic()
        with self._lock:
            evicted = self._evict_locked(now_insert)
            new_st.last_seen = now_insert
            new_st.cookie_issued_at = now_insert
            self.sessions[new_sid] = new_st
        self._notify_evicted(evicted)
        return new_sid, new_st, True

    def reset_session(self, sid: str) -> AppState:
        new_st = self._new_state()
        now = monotonic()
        with self._lock:
            new_st.last_seen = now
            new_st.cookie_issued_at = now
            self.sessions[sid] = new_st
            return new_st

    def rotate_session(self, old_sid: str) -> tuple[str, AppState]:
        """Destroy ``old_sid`` and issue a fresh session ID + state outside the global lock."""
        new_st = self._new_state()
        new_sid = secrets.token_urlsafe(24)
        now = monotonic()
        with self._lock:
            self.sessions.pop(old_sid, None)
            evicted = self._evict_locked(now)
            new_st.last_seen = now
            new_st.cookie_issued_at = now
            self.sessions[new_sid] = new_st
        self._notify_evicted(evicted)
        return new_sid, new_st

    def active_count(self) -> int:
        with self._lock:
            expired = self._evict_expired_locked(monotonic())
            count = len(self.sessions)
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


def make_handler(
    state: AppState,
    sessions: SessionManager | None = None,
    monitor: MybkHealthMonitor | None = None,
) -> type[BaseHTTPRequestHandler]:
    eff_monitor = monitor if monitor is not None else MybkHealthMonitor()
    state.health_monitor = eff_monitor
    if sessions is not None:
        sessions.health_monitor = eff_monitor
        sessions.set_evict_callback(eff_monitor.remove_user_webhook)
    sse_semaphore = threading.BoundedSemaphore(
        _env_int("HCMUT_MAX_CONCURRENT_SSE", MAX_CONCURRENT_SSE, min_value=1)
    )
    catalog_fetch_lock = threading.Lock()
    catalog_fetch_in_flight = [False]
    catalog_fetch_last_at = [0.0]
    catalog_fetch_cooldown = _env_float(
        "HCMUT_CATALOG_FETCH_COOLDOWN_SECONDS", CATALOG_FETCH_COOLDOWN_SECONDS, min_value=1.0
    )

    class Handler(BaseHTTPRequestHandler):
        def setup(self) -> None:
            if hasattr(self, "connection") and self.connection is not None:
                with suppress(OSError):
                    self.connection.settimeout(REQUEST_SOCKET_TIMEOUT_SECONDS)
            super().setup()

        def version_string(self) -> str:
            return "BKPlan"

        def parse_request(self) -> bool:
            self._response_started = False
            return super().parse_request()

        def send_response(self, code: int, message: str | None = None) -> None:
            self._response_started = True
            super().send_response(code, message)

        def log_message(self, format: str, *args: Any) -> None:
            # Silence default request logging so sensitive URLs or errors never spam console.
            return

        def _client_ip(self) -> str:
            if state.cloud_mode or state.public_demo:
                xff = self.headers.get("X-Forwarded-For", "")
                if xff:
                    parts = [p.strip() for p in xff.split(",") if p.strip()]
                    if parts:
                        return parts[-1][:64]
            addr = getattr(self, "client_address", None)
            if isinstance(addr, tuple) and addr:
                return str(addr[0])[:64]
            return ""

        def _wants_html(self, path: str) -> bool:
            headers = getattr(self, "headers", None)
            accept = headers.get("Accept", "") if headers is not None else ""
            return _accepts_html(accept, path)

        def _extract_sid_cookie(self) -> str | None:
            raw_cookie = self.headers.get("Cookie", "")
            if not raw_cookie:
                return None
            jar = SimpleCookie()
            try:
                jar.load(raw_cookie)
            except (ValueError, CookieError):
                return None
            morsel = jar.get(SessionManager.COOKIE_NAME)
            return morsel.value if morsel is not None else None

        def _build_session_cookie_header(self, sid: str) -> str:
            assert sessions is not None
            is_https = self.headers.get("X-Forwarded-Proto", "").lower() == "https"
            max_age = max(60, int(sessions.ttl_seconds))
            cookie_val = (
                f"{SessionManager.COOKIE_NAME}={sid}; HttpOnly; SameSite=Lax; Path=/; "
                f"Max-Age={max_age}"
            )
            if is_https:
                cookie_val += "; Secure"
            return cookie_val

        def _slide_cookie_headers(self, sid: str, cur_state: AppState) -> dict[str, str]:
            headers: dict[str, str] = {}
            now = monotonic()
            should_emit = False
            with cur_state.lock:
                if (now - cur_state.cookie_issued_at) >= 300.0:
                    cur_state.cookie_issued_at = now
                    should_emit = True
            if should_emit:
                headers["Set-Cookie"] = self._build_session_cookie_header(sid)
            return headers

        def _peek_session(self) -> tuple[str | None, AppState | None, dict[str, str]]:
            """Read-only session lookup: never allocates or capacity-evicts cloud sessions."""
            if sessions is None:
                return None, state, {}
            sid_in = self._extract_sid_cookie()
            found = sessions.get_existing(sid_in)
            if found is None:
                return None, None, {}
            sid, cur_state = found
            return sid, cur_state, self._slide_cookie_headers(sid, cur_state)

        def _resolve_session(self) -> tuple[str | None, AppState, dict[str, str]]:
            if sessions is None:
                return None, state, {}
            sid_in = self._extract_sid_cookie()
            sid, cur_state, is_new = sessions.get_or_create(sid_in)
            if is_new:
                with cur_state.lock:
                    cur_state.cookie_issued_at = monotonic()
                return sid, cur_state, {"Set-Cookie": self._build_session_cookie_header(sid)}
            return sid, cur_state, self._slide_cookie_headers(sid, cur_state)

        def _send_bytes(
            self,
            status: int,
            body: bytes,
            content_type: str,
            extra_headers: dict[str, str] | None = None,
        ) -> None:
            _validate_header_pair("Content-Type", content_type)
            validated_extra: list[tuple[str, str]] = []
            if extra_headers:
                for k, v in extra_headers.items():
                    validated_extra.append(_validate_header_pair(k, v))
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            has_cache_ctl = any(k.lower() == "cache-control" for k, _ in validated_extra)
            if not has_cache_ctl:
                self.send_header("Cache-Control", "no-store")
            for k, v in validated_extra:
                self.send_header(k, v)
            self.end_headers()
            if getattr(self, "command", "GET") != "HEAD":
                self.wfile.write(body)

        def _send_json(
            self,
            status: int,
            payload: Any,
            extra_headers: dict[str, str] | None = None,
        ) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self._send_bytes(status, raw, "application/json; charset=utf-8", extra_headers)

        def _send_error(
            self,
            status: int,
            message: str | None = None,
            *,
            error_code: str | None = None,
            extra_headers: dict[str, str] | None = None,
            retry_after: int | None = None,
            allow_methods: str = "",
            request_path: str | None = None,
            html_detail: str = "",
        ) -> None:
            code_int = int(status)
            spec = _get_error_spec(code_int)
            raw_path = (
                request_path if request_path is not None else (getattr(self, "path", "/") or "/")
            )
            parsed_err = _safe_urlsplit(raw_path)
            clean_path = (parsed_err.path if parsed_err is not None else "") or "/"
            headers = dict(extra_headers or {})
            retry_secs = _clamp_retry_after(retry_after)
            if retry_secs is not None:
                headers["Retry-After"] = str(retry_secs)
            if allow_methods:
                headers["Allow"] = allow_methods

            if self._wants_html(clean_path):
                headers.setdefault("X-Frame-Options", "DENY")
                headers.setdefault("Referrer-Policy", "no-referrer")
                body = render_error_page(
                    code_int,
                    detail=html_detail,
                    request_path=raw_path,
                    retry_after=retry_secs,
                    allow_methods=allow_methods,
                )
                self._send_bytes(code_int, body, _MIME[".html"], headers)
                return

            payload: dict[str, Any] = {"error": message or spec.default_message}
            if error_code:
                payload["code"] = error_code
            if retry_secs is not None:
                payload["retry_after"] = retry_secs
            self._send_json(code_int, payload, headers)

        def _send_internal_error(self, extra_headers: dict[str, str] | None = None) -> None:
            if getattr(self, "_response_started", False):
                self.close_connection = True
                return
            try:
                self._send_error(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    INTERNAL_ERROR_MESSAGE,
                    error_code="INTERNAL_ERROR",
                    extra_headers=extra_headers,
                )
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                return

        def send_error(
            self,
            code: int,
            message: str | None = None,
            explain: str | None = None,
        ) -> None:
            del message, explain
            code_int = int(code)
            allow_methods = ""
            if code_int == HTTPStatus.NOT_IMPLEMENTED:
                code_int = int(HTTPStatus.METHOD_NOT_ALLOWED)
                allow_methods = ALLOWED_METHODS
            error_code = _get_error_spec(code_int).code
            if getattr(self, "request_version", "HTTP/0.9") == "HTTP/0.9":
                self.request_version = self.protocol_version
            raw_path = getattr(self, "path", "/") or "/"
            self.close_connection = True
            try:
                self._send_error(
                    code_int,
                    error_code=error_code,
                    extra_headers={"Connection": "close"},
                    allow_methods=allow_methods,
                    request_path=raw_path,
                )
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                return

        def _read_json(self) -> dict[str, Any]:
            raw_len = self.headers.get("Content-Length", "0")
            try:
                length = int(raw_len)
            except ValueError as exc:
                raise ValueError("Header Content-Length không hợp lệ.") from exc
            if length < 0:
                raise ValueError("Header Content-Length không hợp lệ.")
            if length > MAX_JSON_BODY_BYTES:
                raise PayloadTooLargeError("Dữ liệu gửi lên vượt quá giới hạn 2 MB.")
            body = self.rfile.read(length) if length > 0 else b"{}"
            try:
                decoded = body.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise ValueError("Dữ liệu gửi lên không đúng bảng mã UTF-8.") from exc
            try:
                data = json.loads(decoded)
            except json.JSONDecodeError as exc:
                raise ValueError("Dữ liệu JSON không hợp lệ.") from exc
            if not isinstance(data, dict):
                raise TypeError("Dữ liệu JSON phải là object.")
            return data

        def _drain_small_body_or_close(self) -> None:
            try:
                raw_len = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                raw_len = 0
            if 0 < raw_len <= 65_536:
                self.rfile.read(raw_len)
            elif raw_len != 0:
                self.close_connection = True

        def _require_csrf(
            self, cur_state: AppState, extra_headers: dict[str, str] | None = None
        ) -> bool:
            token = self.headers.get("X-CSRF-Token", "")
            if not secrets.compare_digest(token, cur_state.csrf_token):
                self._drain_small_body_or_close()
                self._send_error(
                    HTTPStatus.FORBIDDEN,
                    "Phiên làm việc không hợp lệ (thiếu CSRF token). Hãy tải lại trang.",
                    error_code="CSRF_INVALID",
                    extra_headers=extra_headers,
                )
                return False
            return True

        def _run_guarded(self, fn: Callable[[], None]) -> None:
            try:
                fn()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, TimeoutError):
                self.close_connection = True
                return
            except Exception:
                raw_p = getattr(self, "path", "/") or "/"
                parsed_p = _safe_urlsplit(raw_p)
                log_path = parsed_p.path if parsed_p is not None else "<invalid-url>"
                logger.exception(
                    "Unhandled error in %s %s",
                    getattr(self, "command", "UNKNOWN"),
                    log_path,
                )
                self._send_internal_error()

        def do_HEAD(self) -> None:
            self.do_GET()

        def _handle_method_not_allowed(self) -> None:
            self.close_connection = True
            self._run_guarded(
                lambda: self._send_error(
                    HTTPStatus.METHOD_NOT_ALLOWED,
                    error_code="METHOD_NOT_ALLOWED",
                    allow_methods=ALLOWED_METHODS,
                )
            )

        do_PUT = _handle_method_not_allowed
        do_DELETE = _handle_method_not_allowed
        do_PATCH = _handle_method_not_allowed
        do_OPTIONS = _handle_method_not_allowed
        do_TRACE = _handle_method_not_allowed
        do_CONNECT = _handle_method_not_allowed

        def do_GET(self) -> None:
            self._run_guarded(self._dispatch_get)

        def _dispatch_get(self) -> None:
            parsed_url = _safe_urlsplit(self.path)
            if parsed_url is None:
                self._send_error(
                    HTTPStatus.BAD_REQUEST,
                    "Đường dẫn yêu cầu không hợp lệ.",
                    error_code="BAD_REQUEST",
                )
                return
            path = parsed_url.path
            if path == "/health":
                with state.lock:
                    has_ws = state.workspace is not None
                mode_str = (
                    "public_demo"
                    if state.public_demo
                    else ("cloud" if state.cloud_mode else "local")
                )
                q_obj = sessions.scan_queue if sessions is not None else state.scan_queue
                sg_obj = sessions.solve_gate if sessions is not None else state.solve_gate
                q_stats = (
                    q_obj.stats()
                    if q_obj is not None
                    else {
                        "active_scans": 0,
                        "queued_scans": 0,
                        "max_concurrent_scans": _env_int("HCMUT_MAX_CONCURRENT_SCANS", 2),
                    }
                )
                sg_stats = sg_obj.stats() if sg_obj is not None else {"active_solves": 0}
                cache_stats = get_shared_dkmh_cache_stats()
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "status": "ok",
                        "maintenance": _is_maintenance_mode(),
                        "mode": mode_str,
                        "version": "0.1.0",
                        "has_workspace": has_ws,
                        "active_sessions": sessions.active_count() if sessions else 1,
                        "active_scans": q_stats["active_scans"],
                        "queued_scans": q_stats["queued_scans"],
                        "max_concurrent_scans": q_stats["max_concurrent_scans"],
                        "active_solves": sg_stats["active_solves"],
                        "dkmh_cache_entries": cache_stats["entries"],
                    },
                )
                return

            if _is_maintenance_mode():
                self._send_error(
                    HTTPStatus.SERVICE_UNAVAILABLE,
                    MAINTENANCE_MESSAGE,
                    error_code="MAINTENANCE",
                    retry_after=_maintenance_retry_after(),
                )
                return

            if path.startswith("/static/"):
                rel = path.removeprefix("/static/")
                if (
                    "/" in rel
                    or "\\" in rel
                    or ".." in rel
                    or rel.lower() in _STATIC_BLOCKED_TEMPLATES
                ):
                    self._send_error(
                        HTTPStatus.NOT_FOUND, "Không tìm thấy tệp.", error_code="NOT_FOUND"
                    )
                    return
                target = _WEB_DIR / rel
                if not target.is_file():
                    self._send_error(
                        HTTPStatus.NOT_FOUND, "Không tìm thấy tệp.", error_code="NOT_FOUND"
                    )
                    return
                mime = _MIME.get(target.suffix.lower(), "application/octet-stream")
                self._send_bytes(HTTPStatus.OK, target.read_bytes(), mime)
                return

            if path in {"/docs", "/docs/"}:
                docs_path = _WEB_DIR / "docs.html"
                if not docs_path.is_file():
                    self._send_error(
                        HTTPStatus.NOT_FOUND,
                        "Không tìm thấy trang hướng dẫn.",
                        error_code="NOT_FOUND",
                        extra_headers={"Cache-Control": "no-cache"},
                    )
                    return
                self._send_bytes(
                    HTTPStatus.OK,
                    docs_path.read_bytes(),
                    _MIME[".html"],
                    {
                        "Cache-Control": "no-cache",
                        "X-Frame-Options": "DENY",
                        "Referrer-Policy": "no-referrer",
                    },
                )
                return

            if path == "/api/updates":
                qs = parse_qs(parsed_url.query)
                raw_win = (qs.get("window_hours") or [""])[0].strip()
                try:
                    win_hours = int(raw_win) if raw_win else 24
                except ValueError:
                    win_hours = 24
                payload = load_deploy_updates(window_hours=win_hours)
                self._send_json(
                    HTTPStatus.OK,
                    payload,
                    {"Cache-Control": "no-cache"},
                )
                return

            if path == "/api/monitor/status":
                self._send_json(
                    HTTPStatus.OK,
                    {"ok": True, "monitor": eff_monitor.get_snapshot()},
                    {"Cache-Control": "no-cache, no-store"},
                )
                return

            if path == "/api/monitor/events":
                if self.command == "HEAD":
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                    self.send_header("Cache-Control", "no-cache, no-store")
                    self.send_header("Connection", "keep-alive")
                    self.send_header("X-Accel-Buffering", "no")
                    self.send_header("X-Content-Type-Options", "nosniff")
                    self.end_headers()
                    self.close_connection = True
                    return
                if not sse_semaphore.acquire(blocking=False):
                    self._send_error(
                        HTTPStatus.SERVICE_UNAVAILABLE,
                        "Hệ thống đang có quá nhiều kết nối trực tiếp cùng lúc. Vui lòng thử lại sau vài giây.",
                        error_code="SSE_LIMIT",
                        extra_headers={"Cache-Control": "no-cache, no-store"},
                        retry_after=5,
                    )
                    return
                try:
                    if hasattr(self, "connection") and self.connection is not None:
                        with suppress(OSError):
                            self.connection.settimeout(SSE_WRITE_TIMEOUT_SECONDS)
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                    self.send_header("Cache-Control", "no-cache, no-store")
                    self.send_header("Connection", "keep-alive")
                    self.send_header("X-Accel-Buffering", "no")
                    self.send_header("X-Content-Type-Options", "nosniff")
                    self.end_headers()
                    self.close_connection = True

                    def _write_monitor_sse(snap: dict[str, Any]) -> None:
                        ev_json = json.dumps(snap, ensure_ascii=False)
                        self.wfile.write(f"event: monitor\ndata: {ev_json}\n\n".encode())
                        self.wfile.flush()

                    try:
                        with eff_monitor.lock:
                            last_seq = eff_monitor.event_seq
                            initial_snap = eff_monitor._snapshot_locked()
                            running_now = eff_monitor._running
                        _write_monitor_sse(initial_snap)
                        if not running_now or eff_monitor.is_stopped():
                            return

                        deadline = monotonic() + 300.0
                        while monotonic() < deadline and not eff_monitor.is_stopped():
                            updated_snap: dict[str, Any] | None = None
                            with eff_monitor.lock:
                                if (
                                    eff_monitor.event_seq == last_seq
                                    and not eff_monitor.is_stopped()
                                ):
                                    eff_monitor.cond.wait(timeout=15.0)
                                if eff_monitor.is_stopped():
                                    return
                                if eff_monitor.event_seq != last_seq:
                                    last_seq = eff_monitor.event_seq
                                    updated_snap = eff_monitor._snapshot_locked()
                            if updated_snap is not None:
                                _write_monitor_sse(updated_snap)
                                if not updated_snap.get("running"):
                                    return
                            else:
                                self.wfile.write(b": keepalive\n\n")
                                self.wfile.flush()
                    except (
                        BrokenPipeError,
                        ConnectionResetError,
                        ConnectionAbortedError,
                        TimeoutError,
                        OSError,
                    ):
                        return
                finally:
                    sse_semaphore.release()
                return

            # Explicit bootstrap routes: ONLY these allocate a new cloud session.
            if path in {"/", "/index.html"}:
                _sid, cur_state, sess_headers = self._resolve_session()
                html_path = _WEB_DIR / "index.html"
                page_html = html_path.read_text(encoding="utf-8").replace(
                    "__CSRF_TOKEN__", cur_state.csrf_token
                )
                self._send_bytes(
                    HTTPStatus.OK,
                    page_html.encode("utf-8"),
                    _MIME[".html"],
                    {
                        **sess_headers,
                        "X-Frame-Options": "DENY",
                        "Referrer-Policy": "no-referrer",
                    },
                )
                return

            if path == "/api/state":
                _sid, cur_state, sess_headers = self._resolve_session()
                payload = cur_state.get_state_payload()
                self._send_json(HTTPStatus.OK, payload, sess_headers)
                return

            # Read-only session-scoped GET routes: peek only, never allocate/evict cloud sessions.
            if path == "/api/catalog/programs":
                _sid, cur_state_opt, sess_headers = self._peek_session()
                if cur_state_opt is not None:
                    with cur_state_opt.lock:
                        overlay_snap = cur_state_opt.catalog_overlay
                else:
                    overlay_snap = empty_overlay()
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

            if path == "/api/catalog/tctd-search":
                _sid, cur_state_opt, sess_headers = self._peek_session()
                qs = parse_qs(parsed_url.query)
                q_str = (qs.get("q") or [""])[0].strip()
                fac_str = (qs.get("faculty") or [""])[0].strip().upper()
                raw_mode = (qs.get("mode") or ["all"])[0].strip().lower()
                mode_val = "recommended" if raw_mode == "recommended" else "all"
                raw_inc = (qs.get("include_ineligible") or [""])[0].strip().lower()
                include_ineligible = raw_inc in {"1", "true", "yes", "on"}
                raw_limit = (qs.get("limit") or [""])[0].strip()
                try:
                    limit_val = int(raw_limit) if raw_limit else 40
                except ValueError:
                    limit_val = 40
                limit_val = max(1, min(100, limit_val))
                target_state = cur_state_opt if cur_state_opt is not None else state
                payload = target_state.search_tctd_catalog(
                    query=q_str,
                    faculty=fac_str,
                    mode=mode_val,
                    include_ineligible=include_ineligible,
                    limit=limit_val,
                )
                self._send_json(HTTPStatus.OK, payload, sess_headers)
                return

            if path == "/api/scan/status":
                _sid, cur_state_opt, sess_headers = self._peek_session()
                if cur_state_opt is not None:
                    with cur_state_opt.lock:
                        payload = cur_state_opt.scan_status_payload_locked()
                else:
                    payload = {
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
                self._send_json(HTTPStatus.OK, payload, sess_headers)
                return

            if path == "/api/monitor/webhook":
                sid, _cur_state_opt, sess_headers = self._peek_session()
                if sessions is not None and sid is None:
                    wh_payload = eff_monitor.get_user_webhook("")
                else:
                    wh_payload = eff_monitor.get_user_webhook(sid or "local")
                self._send_json(
                    HTTPStatus.OK,
                    {"ok": True, "webhook": wh_payload},
                    sess_headers,
                )
                return

            if path == "/api/scan/events":
                _sid, cur_state_opt, sess_headers = self._peek_session()
                if self.command == "HEAD":
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                    self.send_header("Cache-Control", "no-cache, no-store")
                    self.send_header("Connection", "keep-alive")
                    self.send_header("X-Accel-Buffering", "no")
                    self.send_header("X-Content-Type-Options", "nosniff")
                    for k, v in sess_headers.items():
                        _validate_header_pair(k, v)
                        self.send_header(k, v)
                    self.end_headers()
                    self.close_connection = True
                    return
                if not sse_semaphore.acquire(blocking=False):
                    self._send_error(
                        HTTPStatus.SERVICE_UNAVAILABLE,
                        "Hệ thống đang có quá nhiều kết nối trực tiếp cùng lúc. Vui lòng thử lại sau vài giây.",
                        error_code="SSE_LIMIT",
                        extra_headers=sess_headers,
                        retry_after=5,
                    )
                    return
                try:
                    if hasattr(self, "connection") and self.connection is not None:
                        with suppress(OSError):
                            self.connection.settimeout(SSE_WRITE_TIMEOUT_SECONDS)
                    for k, v in sess_headers.items():
                        _validate_header_pair(k, v)
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                    self.send_header("Cache-Control", "no-cache, no-store")
                    self.send_header("Connection", "keep-alive")
                    self.send_header("X-Accel-Buffering", "no")
                    self.send_header("X-Content-Type-Options", "nosniff")
                    for k, v in sess_headers.items():
                        self.send_header(k, v)
                    self.end_headers()
                    # Ensure BaseHTTPRequestHandler closes the socket once the SSE stream finishes
                    # (send_header("Connection", "keep-alive") flips close_connection=False).
                    self.close_connection = True

                    def _write_sse_status(scan_dict: dict[str, Any], has_ws_flag: bool) -> None:
                        ev_json = json.dumps(
                            {"scan": scan_dict, "has_workspace": has_ws_flag},
                            ensure_ascii=False,
                        )
                        self.wfile.write(f"event: status\ndata: {ev_json}\n\n".encode())
                        self.wfile.flush()

                    try:
                        if cur_state_opt is None:
                            _write_sse_status(
                                {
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
                                },
                                False,
                            )
                            return

                        with cur_state_opt.lock:
                            last_seq = cur_state_opt.scan_event_seq
                            cur_scan = cur_state_opt.scan_status_payload_locked()
                            has_ws_now = cur_state_opt.workspace is not None
                        _write_sse_status(cur_scan, has_ws_now)
                        if cur_scan["status"] in {"done", "error", "idle"}:
                            return

                        deadline = monotonic() + 300.0
                        while monotonic() < deadline:
                            updated_payload: tuple[dict[str, Any], bool] | None = None
                            with cur_state_opt.lock:
                                if cur_state_opt.scan_event_seq == last_seq:
                                    cur_state_opt.scan_event_cond.wait(timeout=10.0)
                                if cur_state_opt.scan_event_seq != last_seq:
                                    last_seq = cur_state_opt.scan_event_seq
                                    updated_payload = (
                                        cur_state_opt.scan_status_payload_locked(),
                                        cur_state_opt.workspace is not None,
                                    )
                            if updated_payload is not None:
                                scan_snap, has_ws_snap = updated_payload
                                _write_sse_status(scan_snap, has_ws_snap)
                                if scan_snap["status"] in {"done", "error", "idle"}:
                                    return
                            else:
                                self.wfile.write(b": keepalive\n\n")
                                self.wfile.flush()
                    except (
                        BrokenPipeError,
                        ConnectionResetError,
                        ConnectionAbortedError,
                        TimeoutError,
                        OSError,
                    ):
                        return
                finally:
                    sse_semaphore.release()
                return

            # Unknown GET routes must NEVER create or evict cloud sessions.
            self._send_error(
                HTTPStatus.NOT_FOUND,
                "Endpoint không tồn tại.",
                error_code="NOT_FOUND",
            )

        def do_POST(self) -> None:
            self._run_guarded(self._dispatch_post)

        def _dispatch_post(self) -> None:
            parsed_url = _safe_urlsplit(self.path)
            if parsed_url is None:
                self._drain_small_body_or_close()
                self._send_error(
                    HTTPStatus.BAD_REQUEST,
                    "Đường dẫn yêu cầu không hợp lệ.",
                    error_code="BAD_REQUEST",
                )
                return
            path = parsed_url.path
            if _is_maintenance_mode():
                self._drain_small_body_or_close()
                self._send_error(
                    HTTPStatus.SERVICE_UNAVAILABLE,
                    MAINTENANCE_MESSAGE,
                    error_code="MAINTENANCE",
                    retry_after=_maintenance_retry_after(),
                )
                return
            sid, cur_state_opt, sess_headers = self._peek_session()
            if cur_state_opt is None:
                self._drain_small_body_or_close()
                self._send_error(
                    HTTPStatus.FORBIDDEN,
                    "Phiên làm việc không hợp lệ (thiếu CSRF token). Hãy tải lại trang.",
                    error_code="CSRF_INVALID",
                )
                return
            cur_state = cur_state_opt
            if not self._require_csrf(cur_state, sess_headers):
                return
            try:
                body = self._read_json()

                if path == "/api/monitor/check-now":
                    EmptyRequest.model_validate(body)
                    accepted, retry_after_s, mon_snap = eff_monitor.trigger_check_now()
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "ok": True,
                            "accepted": accepted,
                            "retry_after_s": retry_after_s,
                            "monitor": mon_snap,
                        },
                        sess_headers,
                    )
                    return

                if path in {
                    "/api/monitor/webhook",
                    "/api/monitor/webhook/test",
                    "/api/monitor/webhook/remove",
                }:
                    if cur_state.public_demo:
                        raise PublicDemoForbiddenError(
                            "Chế độ Demo công khai chỉ đọc không hỗ trợ cấu hình Discord Webhook."
                        )
                    client_ip = self._client_ip()
                    ip_ok, ip_retry_s = eff_monitor.check_webhook_ip_rate_limit(client_ip)
                    if not ip_ok:
                        self._send_json(
                            HTTPStatus.TOO_MANY_REQUESTS,
                            {
                                "ok": False,
                                "error": (
                                    f"Bạn thao tác quá nhanh. Vui lòng chờ {ip_retry_s} giây "
                                    "rồi thử lại."
                                ),
                                "code": "RATE_LIMITED",
                                "retry_after_s": ip_retry_s,
                            },
                            {**sess_headers, "Retry-After": str(ip_retry_s)},
                        )
                        return

                    if path == "/api/monitor/webhook":
                        sub_key = sid or "local"
                        try:
                            req_wh = MonitorWebhookSetRequest.model_validate(body)
                        except ValidationError as exc:
                            self._send_json(
                                HTTPStatus.BAD_REQUEST,
                                {"ok": False, "error": _format_validation_error(exc)},
                                sess_headers,
                            )
                            return
                        try:
                            wh_state = eff_monitor.set_user_webhook(
                                sub_key,
                                req_wh.webhook_url,
                                notify_on=req_wh.notify_on,
                                client_ip=client_ip,
                            )
                        except ValueError as exc:
                            self._send_json(
                                HTTPStatus.BAD_REQUEST,
                                {"ok": False, "error": str(exc)},
                                sess_headers,
                            )
                            return
                        except OverflowError as exc:
                            self._send_json(
                                HTTPStatus.TOO_MANY_REQUESTS,
                                {"ok": False, "error": str(exc), "code": "RATE_LIMITED"},
                                sess_headers,
                            )
                            return
                        if req_wh.send_test:
                            sent, retry_after_s, _test_msg, wh_state = (
                                eff_monitor.send_user_webhook_test(sub_key, client_ip=client_ip)
                            )
                            if sent:
                                msg = "Đã bật & gửi tin thử tới Discord!"
                            elif retry_after_s > 0:
                                msg = f"Đã lưu webhook (chờ {retry_after_s}s để gửi tin thử lại)."
                            else:
                                msg = "Đã lưu webhook nhưng gửi thử tới Discord thất bại — hãy kiểm tra lại link."
                            self._send_json(
                                HTTPStatus.OK,
                                {
                                    "ok": True,
                                    "webhook": wh_state,
                                    "test_sent": sent,
                                    "retry_after_s": retry_after_s,
                                    "message": msg,
                                },
                                sess_headers,
                            )
                            return
                        self._send_json(
                            HTTPStatus.OK,
                            {
                                "ok": True,
                                "webhook": wh_state,
                                "test_sent": False,
                                "retry_after_s": 0,
                                "message": "Đã lưu Discord Webhook.",
                            },
                            sess_headers,
                        )
                        return

                    if path == "/api/monitor/webhook/test":
                        EmptyRequest.model_validate(body)
                        sub_key = sid or "local"
                        sent, retry_after_s, msg, wh_state = eff_monitor.send_user_webhook_test(
                            sub_key, client_ip=client_ip
                        )
                        if not wh_state["configured"]:
                            self._send_json(
                                HTTPStatus.BAD_REQUEST,
                                {"ok": False, "error": msg, "webhook": wh_state},
                                sess_headers,
                            )
                            return
                        if not sent and retry_after_s > 0:
                            self._send_json(
                                HTTPStatus.TOO_MANY_REQUESTS,
                                {
                                    "ok": False,
                                    "error": msg,
                                    "code": "RATE_LIMITED",
                                    "retry_after_s": retry_after_s,
                                    "webhook": wh_state,
                                },
                                {**sess_headers, "Retry-After": str(retry_after_s)},
                            )
                            return
                        self._send_json(
                            HTTPStatus.OK,
                            {
                                "ok": True,
                                "sent": sent,
                                "retry_after_s": 0,
                                "webhook": wh_state,
                                "message": msg,
                            },
                            sess_headers,
                        )
                        return

                    EmptyRequest.model_validate(body)
                    sub_key = sid or "local"
                    wh_state = eff_monitor.remove_user_webhook(sub_key)
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "ok": True,
                            "webhook": wh_state,
                            "message": "Đã tắt báo Discord.",
                        },
                        sess_headers,
                    )
                    return

                if path == "/api/session/clear":
                    EmptyRequest.model_validate(body)
                    eff_monitor.remove_user_webhook(sid or "local")
                    if sessions is not None and sid is not None:
                        new_sid, new_state = sessions.rotate_session(sid)
                        rot_headers = {
                            **sess_headers,
                            "Set-Cookie": self._build_session_cookie_header(new_sid),
                        }
                        self._send_json(
                            HTTPStatus.OK,
                            {"ok": True, "csrf_token": new_state.csrf_token},
                            rot_headers,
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
                    self._send_json(HTTPStatus.ACCEPTED, start_payload, sess_headers)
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
                            self._send_error(
                                HTTPStatus.TOO_MANY_REQUESTS,
                                f"Vui lòng chờ {wait_s} giây trước khi kiểm tra CTĐT mới lại.",
                                error_code="RATE_LIMITED",
                                extra_headers=sess_headers,
                                retry_after=wait_s,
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
                    now_fetch = monotonic()
                    with catalog_fetch_lock:
                        if catalog_fetch_in_flight[0]:
                            self._send_error(
                                HTTPStatus.TOO_MANY_REQUESTS,
                                "Đang có tiến trình tải CTĐT chạy nền. Vui lòng chờ hoàn tất.",
                                error_code="RATE_LIMITED",
                                extra_headers=sess_headers,
                                retry_after=5,
                            )
                            return
                        if (
                            catalog_fetch_last_at[0] > 0.0
                            and (now_fetch - catalog_fetch_last_at[0]) < catalog_fetch_cooldown
                        ):
                            wait_s = max(
                                1,
                                math.ceil(
                                    catalog_fetch_cooldown - (now_fetch - catalog_fetch_last_at[0])
                                ),
                            )
                            self._send_error(
                                HTTPStatus.TOO_MANY_REQUESTS,
                                f"Vui lòng chờ {wait_s} giây trước khi tải thêm CTĐT mới.",
                                error_code="RATE_LIMITED",
                                extra_headers=sess_headers,
                                retry_after=wait_s,
                            )
                            return
                        catalog_fetch_in_flight[0] = True
                    try:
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
                            cur_state.workspace_version += 1
                            cur_state._clear_memos_locked()
                        if not cur_state.is_ephemeral:
                            save_local_overlay(cur_state.root_dir, updated_overlay)
                    finally:
                        with catalog_fetch_lock:
                            catalog_fetch_in_flight[0] = False
                            catalog_fetch_last_at[0] = monotonic()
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
                        is_demo_val = cur_state.is_demo_workspace()
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "ok": True,
                            "is_demo": is_demo_val,
                            "filter": flt_dump,
                            "result": result,
                        },
                        sess_headers,
                    )
                    return

                if path == "/api/workspace/program":
                    req_prog = WorkspaceProgramRequest.model_validate(body)
                    try:
                        payload = cur_state.set_workspace_program(req_prog.program_id or "")
                    except LookupError as exc:
                        self._send_json(
                            HTTPStatus.NOT_FOUND,
                            {"error": str(exc)},
                            sess_headers,
                        )
                        return
                    self._send_json(HTTPStatus.OK, payload, sess_headers)
                    return

                if path == "/api/workspace/fetch-extra-courses":
                    req_extra = FetchExtraCoursesRequest.model_validate(body)
                    payload = cur_state.fetch_extra_courses(
                        req_extra.codes,
                        force_include=bool(req_extra.force_include),
                    )
                    self._send_json(HTTPStatus.OK, payload, sess_headers)
                    return

                if path == "/api/solve":
                    flt = cur_state._clamp_filter_for_mode(SolveRequest.model_validate(body))
                    result = cur_state.run_solve(flt)
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "ok": True,
                            "filter": flt.model_dump(),
                            "result": result,
                            "requirements_audit": result.get("requirements_audit"),
                        },
                        sess_headers,
                    )
                    return

                if path == "/api/roadmap/check-sat":
                    req_sat = RoadmapCheckSatRequest.model_validate(body)
                    eff_flt = (
                        cur_state._clamp_filter_for_mode(
                            SolveRequest.model_validate(req_sat.filter)
                        )
                        if isinstance(req_sat.filter, dict) and req_sat.filter
                        else None
                    )
                    sat_payload = cur_state.check_roadmap_sat_candidates(
                        req_sat.codes,
                        flt=eff_flt,
                    )
                    self._send_json(HTTPStatus.OK, sat_payload, sess_headers)
                    return

                if path == "/api/plan/variants":
                    req_var = PlanVariantsRequest.model_validate(body)
                    with cur_state.lock:
                        ws = cur_state.workspace
                        res_snap = cur_state.last_result
                        last_flt = cur_state.last_filter
                    if ws is None or not isinstance(res_snap, dict):
                        self._send_json(
                            HTTPStatus.BAD_REQUEST,
                            {"error": "Chưa nạp dữ liệu MyBK."},
                            sess_headers,
                        )
                        return
                    target_cluster = next(
                        (
                            cl
                            for cl in res_snap.get("clusters", ())
                            if isinstance(cl, dict) and int(cl.get("rank", 0)) == req_var.rank
                        ),
                        None,
                    )
                    if target_cluster is None:
                        self._send_json(
                            HTTPStatus.NOT_FOUND,
                            {"error": f"Không tìm thấy phương án hạng #{req_var.rank}."},
                            sess_headers,
                        )
                        return
                    eff_flt = cur_state._clamp_filter_for_mode(
                        SolveRequest.model_validate(req_var.filter)
                        if isinstance(req_var.filter, dict) and req_var.filter
                        else last_flt
                    )
                    variants = cur_state.get_cluster_variants(
                        req_var.rank,
                        flt=eff_flt,
                        max_variants=req_var.max_variants,
                    )
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "rank": req_var.rank,
                            "variant_count": len(variants),
                            "variants": variants,
                        },
                        sess_headers,
                    )
                    return

                if path == "/api/export/plan.csv":
                    req_exp = ExportPlanRequest.model_validate(body)
                    with cur_state.lock:
                        ws = cur_state.workspace
                    chosen, resolved_var_idx = cur_state.resolve_plan_variant(
                        req_exp.rank, req_exp.variant_index
                    )
                    if not chosen or not ws:
                        raise ValueError("Chưa có kế hoạch để xuất CSV.")
                    csv_bytes = export_plan_detail_csv(chosen, ws.term)
                    var_suffix = f"_v{resolved_var_idx}" if resolved_var_idx > 1 else ""
                    term_slug = _safe_csv_slug(ws.term)
                    fname = f"hcmut_{term_slug}_plan_{chosen['rank']}{var_suffix}.csv"
                    self._send_bytes(
                        HTTPStatus.OK,
                        csv_bytes,
                        "text/csv; charset=utf-8",
                        {**sess_headers, "Content-Disposition": f'attachment; filename="{fname}"'},
                    )
                    return

                if path == "/api/export/clusters.csv":
                    EmptyRequest.model_validate(body)
                    with cur_state.lock:
                        res = cur_state.last_result
                        ws = cur_state.workspace
                    if not res or not ws:
                        raise ValueError("Chưa có dữ liệu cụm môn để xuất CSV.")
                    csv_bytes = export_clusters_csv(res)
                    term_slug = _safe_csv_slug(ws.term)
                    fname = f"hcmut_{term_slug}_clusters.csv"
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
                                "selected_variant_index": bundle.get("selected_variant_index"),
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

                if path == "/api/local/open-dkmh-highlighter":
                    if cur_state.public_demo:
                        self._send_json(
                            HTTPStatus.FORBIDDEN,
                            {
                                "error": (
                                    "Chế độ Demo công khai chỉ đọc không hỗ trợ mở "
                                    "trình duyệt Edge cục bộ."
                                ),
                                "code": "PUBLIC_DEMO",
                            },
                            sess_headers,
                        )
                        return
                    if cur_state.cloud_mode:
                        self._send_json(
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
                        return
                    with cur_state.lock:
                        storage_snap = (
                            copy.deepcopy(cur_state.mybk_storage_state)
                            if cur_state.has_mybk_session() and cur_state.mybk_storage_state
                            else None
                        )
                    if storage_snap is None:
                        self._send_json(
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
                        return

                    req_local = LocalOpenDkmhHighlighterRequest.model_validate(body)
                    clean_payload = _sanitize_dkmh_highlighter_payload(req_local.payload)
                    script_path = _WEB_DIR / "bkplan-dkmh-highlighter.user.js"
                    if not script_path.is_file():
                        self._send_json(
                            HTTPStatus.INTERNAL_SERVER_ERROR,
                            {"error": "Không tìm thấy tệp script tô sáng MyBK cục bộ."},
                            sess_headers,
                        )
                        return
                    userscript_source = script_path.read_text(encoding="utf-8")
                    launch_res = open_dkmh_with_cached_session_browser(
                        storage_snap,
                        clean_payload,
                        userscript_source,
                    )
                    self._send_json(HTTPStatus.OK, launch_res, sess_headers)
                    return

                self._send_error(
                    HTTPStatus.NOT_FOUND,
                    "Endpoint không tồn tại.",
                    error_code="NOT_FOUND",
                    extra_headers=sess_headers,
                )
            except PayloadTooLargeError as exc:
                self.close_connection = True
                self._send_error(
                    HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                    str(exc),
                    error_code="PAYLOAD_TOO_LARGE",
                    extra_headers=sess_headers,
                )
            except QueueFullError as exc:
                self._send_error(
                    HTTPStatus.SERVICE_UNAVAILABLE,
                    str(exc),
                    error_code="QUEUE_FULL",
                    extra_headers=sess_headers,
                    retry_after=5,
                )
            except PublicDemoForbiddenError as exc:
                self._send_error(
                    HTTPStatus.FORBIDDEN,
                    str(exc),
                    error_code="PUBLIC_DEMO",
                    extra_headers=sess_headers,
                )
            except ValidationError as exc:
                self._send_error(
                    HTTPStatus.BAD_REQUEST,
                    _format_validation_error(exc),
                    error_code="BAD_REQUEST",
                    extra_headers=sess_headers,
                )
            except (ValueError, TypeError) as exc:
                self._send_error(
                    HTTPStatus.BAD_REQUEST,
                    str(exc),
                    error_code="BAD_REQUEST",
                    extra_headers=sess_headers,
                )
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                return
            except Exception:
                logger.exception("Unhandled error in POST %s", path)
                self._send_internal_error(sess_headers)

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
    monitor: MybkHealthMonitor | None = None,
    start_monitor: bool = False,
) -> tuple[ThreadingHTTPServer, AppState]:
    """Create HTTP server + state (127.0.0.1 locally; 0.0.0.0 + per-browser sessions on cloud)."""
    is_public_demo = public_demo or os.environ.get("HCMUT_PUBLIC_DEMO") == "1"
    is_cloud_mode = (not is_public_demo) and (
        cloud_mode or os.environ.get("HCMUT_CLOUD_MODE") == "1"
    )
    if not (is_public_demo or is_cloud_mode) and host not in {"127.0.0.1", "localhost"}:
        raise ValueError("Chỉ cho phép chạy máy chủ cục bộ trên 127.0.0.1 / localhost để bảo mật.")
    root = (root_dir or Path.cwd()).resolve()
    local_scan_queue = FifoScanQueue(
        max_concurrent=_env_int("HCMUT_MAX_CONCURRENT_SCANS", 2, min_value=1),
        max_queued=_env_int("HCMUT_MAX_SCAN_QUEUE", 24, min_value=0),
    )
    local_solve_gate = FifoSolveGate(
        max_concurrent=_env_int(
            "HCMUT_MAX_CONCURRENT_SOLVES", 1 if is_cloud_mode else 2, min_value=1
        ),
        timeout_seconds=30.0,
    )
    state = AppState(
        root_dir=root,
        public_demo=is_public_demo,
        cloud_mode=is_cloud_mode,
        scan_queue=local_scan_queue,
        solve_gate=local_solve_gate,
    )
    if not state.is_ephemeral:
        state.catalog_overlay = load_local_overlay(root)
    sessions: SessionManager | None = None
    if is_public_demo:
        demo_res = state.load_workspace(_load_demo_workspace(), save_cache=False)
        demo_tmpl = (
            (state.workspace, state.last_filter, demo_res) if state.workspace is not None else None
        )
        sessions = SessionManager(
            root_dir=root,
            cloud_mode=False,
            public_demo=True,
            demo_template=demo_tmpl,
        )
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
    eff_monitor = monitor if monitor is not None else MybkHealthMonitor()
    if start_monitor and eff_monitor.enabled:
        eff_monitor.start()
    handler = make_handler(state, sessions=sessions, monitor=eff_monitor)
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

    monitor = MybkHealthMonitor()
    server, _state = create_server(
        host=host,
        port=port,
        root_dir=root_dir,
        preload_workspace=preload_workspace,
        public_demo=public_demo,
        cloud_mode=cloud_mode,
        monitor=monitor,
        start_monitor=True,
    )
    actual_port = server.server_address[1]
    url = f"http://{host}:{actual_port}"
    print(f"HCMUT DKMH Planner Web UI đang chạy tại: {url} (Nhấn Ctrl+C để dừng)", flush=True)
    if open_browser:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    prev_sigterm: Any = None
    installed_sigterm = False
    if threading.current_thread() is threading.main_thread() and hasattr(signal, "SIGTERM"):

        def _handle_sigterm(_signum: int, _frame: Any) -> None:
            monitor.stop()
            threading.Thread(target=server.shutdown, daemon=True).start()

        prev_sigterm = signal.getsignal(signal.SIGTERM)
        signal.signal(signal.SIGTERM, _handle_sigterm)
        installed_sigterm = True
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        monitor.stop()
        if installed_sigterm:
            signal.signal(signal.SIGTERM, prev_sigterm)
        server.server_close()

"""HTTP constants, deploy changelog loader, and custom HTML/JSON error pages (Layer 5)."""

from __future__ import annotations

import html
import json
import logging
import math
import os
import re
import unicodedata
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal
from urllib.parse import SplitResult, unquote, urlsplit

logger = logging.getLogger(__name__)

_WEB_DIR = Path(__file__).resolve().parent.parent / "web"


def get_web_dir() -> Path:
    """Return the active static/template web directory (dynamic lookup for test overrides)."""
    return _WEB_DIR


DEFAULT_GOOGLE_OAUTH_CLIENT_ID = (
    "86874240427-hol3472kru3o8jjr02do37mbmvjbmf63.apps.googleusercontent.com"
)
_MIME: dict[str, str] = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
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


class StaleWorkspaceError(ValueError):
    """The session, workspace or requested solve changed during computation."""

    def __init__(self) -> None:
        super().__init__("Lịch đã thay đổi. Hãy tải lại phương án mới nhất.")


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

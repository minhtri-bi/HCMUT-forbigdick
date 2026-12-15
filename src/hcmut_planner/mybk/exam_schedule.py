"""Read-only MyBK exam schedule acquisition for BKalendar."""

from __future__ import annotations

from json import JSONDecodeError
from typing import Any
from urllib.error import HTTPError
from urllib.parse import urlencode

from ..domain.calendar_math import format_semester_label, parse_semester_number
from ..domain.models import ExamEvent
from .http_client import _extract_hid_token, _is_sso_login_response, _ReadOnlyHttpClient
from .parsers import parse_mybk_exam_schedule_html, parse_mybk_exam_schedule_json
from .security import (
    _SESSION_EXPIRED_MSG,
    URL_API_EXAMS,
    URL_EXAM_SCHEDULE,
    has_valid_mybk_cookies,
)


def scan_exam_schedule_readonly(
    *,
    storage_state: dict[str, Any] | None,
    term_hint: str,
    student_code: str,
) -> tuple[list[ExamEvent], list[str]]:
    """Read the exam page, or its own data feed when the page is an SPA shell."""
    if not has_valid_mybk_cookies(storage_state):
        raise ValueError(_SESSION_EXPIRED_MSG)
    semester = parse_semester_number(term_hint, default=0)
    term = format_semester_label(semester) if semester else ""
    try:
        with _ReadOnlyHttpClient(storage_state) as http:
            status, final_url, body = http.get(URL_EXAM_SCHEDULE)
            if _is_sso_login_response(final_url, body, status):
                raise ValueError(_SESSION_EXPIRED_MSG)
            if status != 200 or final_url.split("?", 1)[0].rstrip("/") != URL_EXAM_SCHEDULE:
                raise ValueError("Không mở được trang Lịch thi MyBK. Hãy đăng nhập lại.")
            events, warnings = parse_mybk_exam_schedule_html(body, term_hint=term)
            if events or warnings:
                return events, warnings
            token = _extract_hid_token(body)
            if not token or not student_code:
                raise ValueError(
                    "Chưa nhận diện được tài khoản trên trang Lịch thi. Hãy đăng nhập lại."
                )
            if not semester:
                raise ValueError("Chưa xác định được học kỳ. Hãy nhập học kỳ cần quét.")
            query = urlencode(
                {"masv": student_code, "namhoc": 2000 + semester // 10, "hocky": semester % 10}
            )
            payload = http.request_json("GET", f"{URL_API_EXAMS}?{query}", bearer_token=token)
            if payload is None and http.last_api_code == "204":
                return [], []
            return parse_mybk_exam_schedule_json(payload, term_hint=term)
    except HTTPError as exc:
        if exc.code in {401, 403}:
            raise ValueError(_SESSION_EXPIRED_MSG) from None
        raise ValueError(f"Không tải được lịch thi MyBK (HTTP {exc.code}).") from None
    except (OSError, JSONDecodeError):
        raise ValueError("Không đọc được lịch thi MyBK. Hãy thử quét lại.") from None

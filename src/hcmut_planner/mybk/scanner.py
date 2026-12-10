"""End-to-end read-only MyBK scanner orchestration and interactive browser login."""

from __future__ import annotations

import copy
import json
import logging
import os
import queue
import re
import sys
import threading
import time
from collections.abc import Callable, Iterable
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit

from ..catalog.store import load_shared_courses
from ..domain.models import (
    Grade,
    ScanAudit,
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
)
from ..domain.text import facade_override
from ..rules.config import load_local_khmt_enrichment
from .enrichment import (
    _build_adaptive_search_prefixes,
    _build_dkmh_workspace_course,
    _compute_truncation_subprefixes,
    _finalize_workspace_from_scan,
    _prepare_course_enrichment,
)
from .http_client import (
    _DKMH_OVERLOAD_HTTP_TIMEOUT_SECONDS,
    _SHARED_DKMH_CACHE,
    _SHARED_MONHOC_ID_CACHE,
    _TRANSIENT_HTTP_CODES,
    ScanProgress,
    _AimdConcurrencyController,
    _cas_login_via_http,
    _dkmh_cache_ttl_seconds,
    _extract_hid_token,
    _format_dkmh_http_error,
    _is_degraded_mybk_health,
    _is_sso_login_response,
    _make_dkmh_http_caller,
    _post_mybk_api_json,
    _ReadOnlyHttpClient,
    _resolve_dkmh_scan_profile,
    _upgrade_safe_mybk_app_http_url,
)
from .parsers import (
    _extract_real_hocky_ids,
    _extract_student_name_from_info,
    _extract_student_profile_from_info,
    _extract_tables_from_html,
    _is_ctdt_sentinel_row,
    _merge_best_grade,
    _normalize_optional_term,
    _parse_dkmh_search_all_ids,
    _parse_dkmh_search_quick_ids,
    _ranked_semesters_from_api,
    _scrub_sections_for_shared_cache,
    parse_dkmh_dot_list_html,
    parse_dkmh_ketqua_html,
    parse_dkmh_schedule_window,
    parse_dkmh_sections_html,
    parse_dkmh_semester_map,
    parse_dkmh_term_courses_html,
    parse_mybk_ctdt_api_json,
    parse_mybk_ctdt_tables,
    parse_mybk_schedule_api_json,
    parse_mybk_tkb_tables,
    select_latest_dkmh_dot,
)
from .security import (
    _COURSE_CODE_RE,
    _SESSION_EXPIRED_MSG,
    MYBK_HOST,
    SSO_HOST,
    URL_API_CTDT_COURSES,
    URL_API_CTDT_GRADES,
    URL_API_CTDT_GRADES_TERMS,
    URL_API_CTDT_INFO,
    URL_API_SCHEDULE,
    URL_API_SEMESTERS,
    URL_API_STUDENT_INFO,
    URL_APP_CAS_DIRECT,
    URL_APP_CAS_LOGIN,
    URL_APP_HOME,
    URL_CTDT,
    URL_DKMH,
    URL_DKMH_HOME,
    URL_TKB,
    has_valid_mybk_cookies,
    is_request_allowed_readonly,
    sanitize_playwright_storage_state,
)

logger = logging.getLogger(__name__)


def sync_playwright() -> Any:
    """Lazily import Playwright only when interactive Edge browser login is requested."""
    from playwright.sync_api import sync_playwright as _sync_playwright

    return _sync_playwright()


def _is_playwright_error(exc: BaseException) -> bool:
    """Return True if ``exc`` originated from Playwright without importing playwright."""
    return any(cls.__module__.startswith("playwright") for cls in type(exc).__mro__)


def _fetch_ctdt_and_tkb_via_http(
    http: _ReadOnlyHttpClient,
    *,
    mode: str,
    need_ctdt: bool,
    need_tkb: bool,
    emit: Callable[[str, int, str], None],
    username: str = "",
    password: str = "",
    initial_app_response: tuple[int, str, str] | None = None,
    prog: ScanProgress | None = None,
    degraded: bool = False,
) -> tuple[dict[str, Any], dict[str, Any], str]:
    """Fetch MyBK CTĐT and TKB via pure HTTP (Layer A: JSON API; Layer B: HTML fallback)."""
    ctdt_data: dict[str, Any] = {
        "program_name": "",
        "program_code": "",
        "faculty_name": "",
        "cohort_year": None,
        "student_class": "",
        "earned_credits": None,
        "total_credits_required": 0,
        "gpa_4": None,
        "gpa_10": None,
        "courses": {},
        "grades": {},
    }
    tkb_data: dict[str, Any] = {
        "active_term": "",
        "student_class": "",
        "active": [],
        "active_courses": {},
        "detected_prefix": "",
        "tkb_rows": [],
    }
    if not need_ctdt and not need_tkb:
        username = ""
        password = ""
        return ctdt_data, tkb_data, ""

    emit("ctdt" if need_ctdt else "tkb", 30, "Đang đồng bộ phiên SSO sang cổng sinh viên MyBK...")
    hid_token = ""
    app_landing_path = "none"
    fetched_app_home = False
    cached_ctdt_html: str | None = None
    cached_tkb_html: str | None = None
    info_status = "skip"
    terms_count = 0
    ctdt_rows_ready = False

    try:
        try:
            if initial_app_response is not None:
                st_app, url_app, html_app = initial_app_response
            else:
                st_app, url_app, html_app = http.get(URL_APP_CAS_LOGIN)
            if _is_sso_login_response(url_app, html_app, st_app):
                if mode == "session":
                    raise ValueError(_SESSION_EXPIRED_MSG)
                if mode == "credentials" and username.strip() and password:
                    st_app, url_app, html_app = facade_override(
                        "hcmut_planner.mybk_scanner", "_cas_login_via_http", _cas_login_via_http
                    )(
                        http,
                        username=username,
                        password=password,
                        service_url=URL_APP_CAS_LOGIN,
                    )

            if not _is_sso_login_response(url_app, html_app, st_app):
                cur_path = urlsplit(url_app).path.split(";", 1)[0] or "/"
                app_landing_path = cur_path
                hid_token = _extract_hid_token(html_app)
                # Real HCMUT MyBK can land on /app/login, /app/401, or /my/... without hid_Token
                # before SESSION cookie primes — bounce once to URL_APP_CAS_LOGIN then URL_APP_HOME.
                if not hid_token and (
                    cur_path in {"/app/login", "/app/401"} or cur_path.startswith("/my/")
                ):
                    try:
                        st_b, url_b, html_b = http.get(URL_APP_CAS_LOGIN)
                        if _is_sso_login_response(url_b, html_b, st_b):
                            if mode == "session":
                                raise ValueError(_SESSION_EXPIRED_MSG)
                            if mode == "credentials" and username.strip() and password:
                                st_d, url_d, html_d = facade_override(
                                    "hcmut_planner.mybk_scanner",
                                    "_cas_login_via_http",
                                    _cas_login_via_http,
                                )(
                                    http,
                                    username=username,
                                    password=password,
                                    service_url=URL_APP_CAS_DIRECT,
                                )
                                username = ""
                                password = ""
                                if not _is_sso_login_response(url_d, html_d, st_d):
                                    url_app, html_app = url_d, html_d
                                    cur_path = urlsplit(url_app).path.split(";", 1)[0] or "/"
                                    app_landing_path = cur_path
                                    hid_token = _extract_hid_token(html_app)
                        else:
                            url_app, html_app = url_b, html_b
                            cur_path = urlsplit(url_app).path.split(";", 1)[0] or "/"
                            app_landing_path = cur_path
                            hid_token = _extract_hid_token(html_app)
                            if (
                                not hid_token
                                and cur_path in {"/app/login", "/app/401"}
                                and mode == "credentials"
                                and username.strip()
                                and password
                            ):
                                st_d, url_d, html_d = facade_override(
                                    "hcmut_planner.mybk_scanner",
                                    "_cas_login_via_http",
                                    _cas_login_via_http,
                                )(
                                    http,
                                    username=username,
                                    password=password,
                                    service_url=URL_APP_CAS_DIRECT,
                                )
                                username = ""
                                password = ""
                                if not _is_sso_login_response(url_d, html_d, st_d):
                                    url_app, html_app = url_d, html_d
                                    cur_path = urlsplit(url_app).path.split(";", 1)[0] or "/"
                                    app_landing_path = cur_path
                                    hid_token = _extract_hid_token(html_app)
                            if not hid_token and (
                                cur_path in {"/app/login", "/app/401"}
                                or cur_path.startswith("/my/")
                            ):
                                st_h, url_h, html_h = http.get(URL_APP_HOME)
                                fetched_app_home = True
                                if not _is_sso_login_response(url_h, html_h, st_h):
                                    url_app, html_app = url_h, html_h
                                    app_landing_path = (
                                        urlsplit(url_app).path.split(";", 1)[0] or "/"
                                    )
                                    hid_token = _extract_hid_token(html_app)
                    except (HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
                        if "SESSION_EXPIRED" in str(exc):
                            raise

                # Scrub transient credentials immediately before subsequent page/API calls.
                username = ""
                password = ""

                if not hid_token and not fetched_app_home:
                    try:
                        st_h, url_h, html_h = http.get(URL_APP_HOME)
                        fetched_app_home = True
                        if not _is_sso_login_response(url_h, html_h, st_h):
                            app_landing_path = (
                                urlsplit(url_h).path.split(";", 1)[0] or app_landing_path
                            )
                            hid_token = _extract_hid_token(html_h)
                    except (HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
                        if "SESSION_EXPIRED" in str(exc):
                            raise

                if not hid_token and need_ctdt:
                    try:
                        st_c0, url_c0, html_c0 = http.get(URL_CTDT)
                        if not _is_sso_login_response(url_c0, html_c0, st_c0):
                            cached_ctdt_html = html_c0
                            hid_token = _extract_hid_token(html_c0)
                    except (HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
                        if "SESSION_EXPIRED" in str(exc):
                            raise

                if not hid_token and need_tkb:
                    try:
                        st_t0, url_t0, html_t0 = http.get(URL_TKB)
                        if not _is_sso_login_response(url_t0, html_t0, st_t0):
                            cached_tkb_html = html_t0
                            hid_token = _extract_hid_token(html_t0)
                    except (HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
                        if "SESSION_EXPIRED" in str(exc):
                            raise
        except (HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
            if "SESSION_EXPIRED" in str(exc):
                raise
            logger.warning("Skipping /app/ CAS handshake after HTTP read error: %s", exc)
    finally:
        username = ""
        password = ""

    # Layer A: Isolated structured JSON API calls with Bearer hid_Token
    student_info: Any = None
    student_id = ""
    student_code = ""
    student_class = ""
    fallback_prog_name = ""
    ctdt_info_status = "skip"
    ctdt_rows_status = "skip"
    grades_status = "skip"
    terms_status = "skip"
    if hid_token:
        for _info_attempt in range(2):
            try:
                raw_student_info = http.request_json(
                    "GET", URL_API_STUDENT_INFO, bearer_token=hid_token
                )
                if (
                    isinstance(raw_student_info, list)
                    and raw_student_info
                    and isinstance(raw_student_info[0], dict)
                ):
                    student_info = raw_student_info[0]
                else:
                    student_info = raw_student_info
                if isinstance(student_info, dict):
                    info_status = "ok"
                    student_id, student_code, student_class, fallback_prog_name = (
                        _extract_student_profile_from_info(student_info)
                    )
                    student_name = _extract_student_name_from_info(student_info)
                    if student_name and prog is not None:
                        prog.student_name = student_name
                    emit(
                        "profile", 30, "Đã nhận diện tài khoản MyBK — đang tải CTĐT & bảng điểm..."
                    )
                    if student_class:
                        ctdt_data["student_class"] = student_class
                        tkb_data["student_class"] = student_class
                    if fallback_prog_name:
                        ctdt_data["program_name"] = fallback_prog_name
                else:
                    info_status = f"code={http.last_api_code}" if http.last_api_code else "err"
                break
            except HTTPError as exc:
                if "SESSION_EXPIRED" in str(exc):
                    raise
                if _info_attempt == 0 and exc.code in _TRANSIENT_HTTP_CODES:
                    if not http.is_custom_opener:
                        time.sleep(0.45)
                    continue
                info_status = f"http={exc.code}"
                logger.warning("MyBK student-info API HTTP %s; continuing isolated calls", exc.code)
                break
            except (
                URLError,
                TimeoutError,
                OSError,
                ValueError,
                json.JSONDecodeError,
            ) as exc:
                if "SESSION_EXPIRED" in str(exc):
                    raise
                if _info_attempt == 0 and isinstance(exc, (URLError, TimeoutError, OSError)):
                    if not http.is_custom_opener:
                        time.sleep(0.45)
                    continue
                info_status = "err"
                logger.warning(
                    "MyBK student-info API read error; continuing isolated calls: %s", exc
                )
                break

        if need_ctdt or need_tkb:
            if need_ctdt and need_tkb:
                emit("ctdt", 36, "Đang tải song song CTĐT, bảng điểm & TKB (HTTP API)...")
            elif need_ctdt:
                emit("ctdt", 36, "Đang quét Chương trình đào tạo & điểm tích lũy (HTTP API)...")
            else:
                emit("tkb", 48, "Đang quét Thời khóa biểu học kỳ hiện tại (HTTP API)...")

            def _isolated_post(url: str, label: str) -> tuple[Any, str]:
                data_val: Any = None
                for _api_attempt in range(2):
                    try:
                        data_val = _post_mybk_api_json(
                            http,
                            url,
                            bearer_token=hid_token,
                            student_code=student_code,
                        )
                        break
                    except HTTPError as exc:
                        if "SESSION_EXPIRED" in str(exc):
                            raise
                        if _api_attempt == 0 and exc.code in _TRANSIENT_HTTP_CODES:
                            if not http.is_custom_opener:
                                time.sleep(0.45)
                            continue
                        logger.warning("MyBK %s API HTTP %s", label, exc.code)
                        return None, f"http={exc.code}"
                    except (
                        URLError,
                        TimeoutError,
                        OSError,
                        ValueError,
                        json.JSONDecodeError,
                    ) as exc:
                        if "SESSION_EXPIRED" in str(exc):
                            raise
                        if _api_attempt == 0 and isinstance(exc, (URLError, TimeoutError, OSError)):
                            if not http.is_custom_opener:
                                time.sleep(0.45)
                            continue
                        logger.warning("MyBK %s API read error: %s", label, exc)
                        return None, "err"
                if (
                    data_val is None
                    and http.last_api_code
                    and http.last_api_code not in {"200", "204"}
                ):
                    return None, f"code={http.last_api_code}"
                if data_val is None:
                    return None, "empty"
                return data_val, "ok"

            def _fetch_tkb_api_chain() -> dict[str, Any] | None:
                try:
                    semesters_raw = http.request_json(
                        "GET", URL_API_SEMESTERS, bearer_token=hid_token
                    )
                    cand_sems = _ranked_semesters_from_api(semesters_raw)[:3] or [""]
                    latest_parsed: dict[str, Any] | None = None
                    for cand_sem in cand_sems:
                        query_parts: list[str] = []
                        if student_id:
                            query_parts.append(f"studentId={quote(student_id, safe='')}")
                        if cand_sem:
                            query_parts.append(f"semesterYear={quote(cand_sem, safe='')}")
                        sched_url = (
                            f"{URL_API_SCHEDULE}?{'&'.join(query_parts)}"
                            if query_parts
                            else URL_API_SCHEDULE
                        )
                        sched_rows = http.request_json("GET", sched_url, bearer_token=hid_token)
                        parsed_tkb = parse_mybk_schedule_api_json(
                            sched_rows, active_term=cand_sem, student_class=student_class
                        )
                        latest_parsed = parsed_tkb
                        if parsed_tkb["tkb_rows"] or parsed_tkb["active"]:
                            break
                    return latest_parsed
                except (
                    HTTPError,
                    URLError,
                    TimeoutError,
                    OSError,
                    ValueError,
                    json.JSONDecodeError,
                ) as exc:
                    if "SESSION_EXPIRED" in str(exc):
                        raise
                    logger.warning("MyBK TKB JSON API fallback to HTML after error: %s", exc)
                    return None

            ctdt_info: Any = None
            ctdt_rows: Any = None
            grade_rows: Any = None
            grade_terms: Any = None
            parsed_tkb_result: dict[str, Any] | None = None

            dag_tasks: dict[str, Callable[[], Any]] = {}
            if need_ctdt:
                dag_tasks["ctdt_info"] = lambda: _isolated_post(URL_API_CTDT_INFO, "CTĐT info")
                dag_tasks["ctdt_rows"] = lambda: _isolated_post(
                    URL_API_CTDT_COURSES, "CTĐT courses"
                )
                dag_tasks["grade_rows"] = lambda: _isolated_post(URL_API_CTDT_GRADES, "CTĐT grades")
                dag_tasks["grade_terms"] = lambda: _isolated_post(
                    URL_API_CTDT_GRADES_TERMS, "CTĐT term summary"
                )
            if need_tkb:
                dag_tasks["tkb"] = _fetch_tkb_api_chain

            dag_results: dict[str, Any] = {}
            api_max_workers = min(2 if degraded else 5, len(dag_tasks))
            if len(dag_tasks) > 1 and not http.is_custom_opener:
                with ThreadPoolExecutor(max_workers=api_max_workers) as api_pool:
                    fut_by_name = {name: api_pool.submit(fn) for name, fn in dag_tasks.items()}
                    session_exc: ValueError | None = None
                    for name, fut in fut_by_name.items():
                        try:
                            dag_results[name] = fut.result()
                        except ValueError as exc:
                            if "SESSION_EXPIRED" in str(exc):
                                session_exc = exc
                            else:
                                raise
                    if session_exc is not None:
                        raise session_exc
            else:
                for name, fn in dag_tasks.items():
                    dag_results[name] = fn()

            if need_ctdt:
                ctdt_info, ctdt_info_status = dag_results["ctdt_info"]
                ctdt_rows, ctdt_rows_status = dag_results["ctdt_rows"]
                grade_rows, grades_status = dag_results["grade_rows"]
                grade_terms, terms_status = dag_results["grade_terms"]

                if isinstance(grade_terms, list):
                    terms_count = len(grade_terms)
                elif isinstance(grade_terms, dict):
                    terms_count = 1

                if isinstance(ctdt_rows, list) and ctdt_rows:
                    real_course_rows = [
                        r for r in ctdt_rows if isinstance(r, dict) and not _is_ctdt_sentinel_row(r)
                    ]
                    ctdt_rows_ready = bool(real_course_rows)
                    if not real_course_rows and ctdt_rows_status == "ok":
                        ctdt_rows_status = "pending"

                ctdt_data = parse_mybk_ctdt_api_json(
                    student_info, ctdt_info, ctdt_rows, grade_rows, grade_terms
                )
                if student_class and not ctdt_data["student_class"]:
                    ctdt_data["student_class"] = student_class
                if fallback_prog_name and not ctdt_data["program_name"]:
                    ctdt_data["program_name"] = fallback_prog_name

            if need_tkb:
                parsed_tkb_result = dag_results.get("tkb")
                if parsed_tkb_result is not None:
                    tkb_data = parsed_tkb_result
                if student_class and not tkb_data["student_class"]:
                    tkb_data["student_class"] = student_class

    grades_api_failed = bool(
        need_ctdt
        and hid_token
        and grades_status not in {"ok", "skip", "empty"}
        and not ctdt_data["grades"]
    )
    # Layer B: Server-rendered HTML fallback (merges WITHOUT wiping Layer A data!)
    if need_ctdt and (not ctdt_data["courses"] or not ctdt_rows_ready or grades_api_failed):
        emit("ctdt", 40, "Đang đọc Chương trình đào tạo từ HTML MyBK...")
        try:
            html_c: str | None = cached_ctdt_html
            if html_c is None:
                st_c, url_c, raw_html_c = http.get(URL_CTDT)
                if _is_sso_login_response(url_c, raw_html_c, st_c):
                    if mode == "session":
                        raise ValueError(_SESSION_EXPIRED_MSG)
                else:
                    html_c = raw_html_c
            if html_c is not None:
                c_text, c_tables = _extract_tables_from_html(html_c)
                parsed_html_ctdt = parse_mybk_ctdt_tables(c_text, c_tables)
                if parsed_html_ctdt["courses"] or parsed_html_ctdt["grades"]:
                    merged_courses: dict[str, WorkspaceCourse] = dict(ctdt_data["courses"])
                    for code_h, course_h in parsed_html_ctdt["courses"].items():
                        prev_c = merged_courses.get(code_h)
                        if prev_c is None:
                            merged_courses[code_h] = course_h
                        else:
                            merged_courses[code_h] = prev_c.model_copy(
                                update={
                                    "name": prev_c.name
                                    if len(prev_c.name) >= len(course_h.name)
                                    else course_h.name,
                                    "credits": prev_c.credits
                                    if prev_c.credits > 0
                                    else course_h.credits,
                                    "catalog": prev_c.catalog or course_h.catalog,
                                }
                            )
                    merged_grades: dict[str, Grade] = dict(ctdt_data["grades"])
                    for code_g, grade_g in parsed_html_ctdt["grades"].items():
                        prev_mg = merged_grades.get(code_g)
                        if prev_mg is None:
                            merged_grades[code_g] = grade_g
                        else:
                            merged_grades[code_g] = _merge_best_grade(
                                prev_mg,
                                code_g,
                                grade_g.letter,
                                grade_g.score,
                                attempts=max(prev_mg.attempts, grade_g.attempts),
                            )
                    ctdt_data = {
                        "program_name": ctdt_data["program_name"]
                        or parsed_html_ctdt["program_name"],
                        "program_code": ctdt_data.get("program_code")
                        or parsed_html_ctdt.get("program_code")
                        or "",
                        "faculty_name": ctdt_data.get("faculty_name")
                        or parsed_html_ctdt.get("faculty_name")
                        or "",
                        "cohort_year": (
                            ctdt_data.get("cohort_year")
                            if ctdt_data.get("cohort_year") is not None
                            else parsed_html_ctdt.get("cohort_year")
                        ),
                        "student_class": ctdt_data["student_class"]
                        or parsed_html_ctdt["student_class"]
                        or student_class,
                        "earned_credits": (
                            ctdt_data["earned_credits"]
                            if ctdt_data["earned_credits"] is not None
                            else parsed_html_ctdt["earned_credits"]
                        ),
                        "total_credits_required": (
                            int(ctdt_data.get("total_credits_required") or 0)
                            or int(parsed_html_ctdt.get("total_credits_required") or 0)
                        ),
                        "gpa_4": (
                            ctdt_data["gpa_4"]
                            if ctdt_data["gpa_4"] is not None
                            else parsed_html_ctdt["gpa_4"]
                        ),
                        "gpa_10": (
                            ctdt_data["gpa_10"]
                            if ctdt_data["gpa_10"] is not None
                            else parsed_html_ctdt["gpa_10"]
                        ),
                        "courses": merged_courses,
                        "grades": merged_grades,
                    }
        except (HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
            if "SESSION_EXPIRED" in str(exc):
                raise
            logger.warning("Skipping CTĐT HTML fallback after HTTP read error: %s", exc)
    if need_ctdt and (
        grades_api_failed and not ctdt_data["grades"] and ctdt_data["earned_credits"] is None
    ):
        ctdt_data["grades_unavailable"] = True

    if need_tkb and not tkb_data["tkb_rows"] and not tkb_data["active"]:
        emit("tkb", 52, "Đang đọc Thời khóa biểu từ HTML MyBK...")
        try:
            html_t: str | None = cached_tkb_html
            if html_t is None:
                st_t, url_t, raw_html_t = http.get(URL_TKB)
                if _is_sso_login_response(url_t, raw_html_t, st_t):
                    if mode == "session":
                        raise ValueError(_SESSION_EXPIRED_MSG)
                else:
                    html_t = raw_html_t
            if html_t is not None:
                t_text, t_tables = _extract_tables_from_html(html_t)
                parsed_html_tkb = parse_mybk_tkb_tables(t_text, t_tables)
                if parsed_html_tkb["tkb_rows"] or parsed_html_tkb["active"]:
                    tkb_data = {
                        "active_term": tkb_data["active_term"] or parsed_html_tkb["active_term"],
                        "student_class": tkb_data["student_class"]
                        or parsed_html_tkb["student_class"]
                        or student_class,
                        "active": parsed_html_tkb["active"],
                        "active_courses": parsed_html_tkb["active_courses"],
                        "detected_prefix": tkb_data["detected_prefix"]
                        or parsed_html_tkb["detected_prefix"],
                        "tkb_rows": parsed_html_tkb["tkb_rows"],
                    }
        except (HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
            if "SESSION_EXPIRED" in str(exc):
                raise
            logger.warning("Skipping TKB HTML fallback after HTTP read error: %s", exc)

    diag_note = (
        f"MyBK /app/: path={app_landing_path}, token={'ok' if hid_token else 'none'}, "
        f"info={info_status}, mssv={'ok' if student_code else 'none'}, "
        f"ctdt_info={ctdt_info_status}, ctdt={len(ctdt_data['courses'])}({ctdt_rows_status}), "
        f"grades={len(ctdt_data['grades'])}({grades_status}), "
        f"terms={terms_count}({terms_status}), tkb={len(tkb_data['tkb_rows'])}"
    )
    return ctdt_data, tkb_data, diag_note


_LOW_MEM_CHROMIUM_ARGS: tuple[str, ...] = (
    "--no-sandbox",
    "--disable-setuid-sandbox",
    "--disable-dev-shm-usage",
    "--disable-gpu",
    "--disable-extensions",
    "--disable-background-networking",
    "--renderer-process-limit=1",
)


def _launch_browser(pw: Any, *, headless: bool) -> Any:
    """Launch Edge on Windows desktop (with bundled Chromium fallback) for interactive login."""
    use_bundled = os.environ.get("HCMUT_USE_BUNDLED_CHROMIUM") == "1"
    if sys.platform == "win32" and not use_bundled:
        try:
            return pw.chromium.launch(channel="msedge", headless=headless)
        except Exception as exc:
            if not _is_playwright_error(exc):
                raise
            logger.warning("Microsoft Edge unavailable; falling back to bundled Chromium.")
    return pw.chromium.launch(headless=headless, args=list(_LOW_MEM_CHROMIUM_ARGS))


def _interactive_login_via_edge(
    *,
    storage_state: dict[str, Any] | None,
    session_out: dict[str, Any] | None,
    prog: ScanProgress,
    emit: Callable[[str, int, str], None],
    timeout_seconds: int = 180,
    tkb_only: bool = False,
) -> dict[str, Any]:
    """Open visible Edge strictly for interactive SSO/2FA login, capture cookies, and close."""
    emit("launching", 5, "Đang mở trình duyệt Edge để bạn tự đăng nhập MyBK (100% Chỉ đọc)...")
    with facade_override("hcmut_planner.mybk_scanner", "sync_playwright", sync_playwright)() as pw:
        browser = _launch_browser(pw, headless=False)
        try:
            ctx_kwargs: dict[str, Any] = {
                "service_workers": "block",
                "accept_downloads": False,
            }
            if storage_state:
                ctx_kwargs["storage_state"] = storage_state
            context = browser.new_context(**ctx_kwargs)

            def _on_route(route: Any) -> None:
                req = route.request
                upgraded = _upgrade_safe_mybk_app_http_url(req.method, req.url)
                if upgraded is not None:
                    route.continue_(url=upgraded)
                    return
                if not is_request_allowed_readonly(req.method, req.url):
                    prog.blocked_requests += 1
                    if len(prog.blocked_urls) < 25:
                        prog.blocked_urls.append(f"{req.method} {urlsplit(req.url).path}")
                    route.abort()
                    return
                if req.resource_type in {"image", "media", "font"}:
                    route.abort()
                    return
                if urlsplit(req.url).path.endswith(".action"):
                    prog.allowed_requests += 1
                route.continue_()

            context.route("**/*", _on_route)
            context.route_web_socket("**/*", lambda ws: ws.close())
            page = context.new_page()

            emit("login", 12, "Đang mở cổng đăng nhập SSO HCMUT trên Edge...")
            entry_url = URL_APP_CAS_LOGIN if tkb_only else URL_DKMH
            page.goto(entry_url, wait_until="domcontentloaded", timeout=30000)
            emit("login", 18, "Đang chờ bạn tự đăng nhập trong cửa sổ Edge vừa mở...")
            deadline = time.monotonic() + timeout_seconds
            while time.monotonic() < deadline and not page.is_closed():
                if MYBK_HOST in page.url and SSO_HOST not in page.url:
                    break
                page.wait_for_timeout(400)
            if SSO_HOST in page.url or page.is_closed():
                raise ValueError("Hết thời gian chờ đăng nhập MyBK hoặc trình duyệt đã đóng.")

            captured = context.storage_state()
        finally:
            browser.close()

    if not has_valid_mybk_cookies(captured):
        raise ValueError(_SESSION_EXPIRED_MSG)
    if session_out is not None:
        session_out.clear()
        session_out.update(captured)
    return captured


_LOCAL_DKMH_LOCK = threading.Lock()
_LOCAL_DKMH_SESSION: dict[str, Any] | None = None


def open_dkmh_with_cached_session_browser(
    storage_state: dict[str, Any],
    payload: dict[str, Any],
    userscript_source: str,
    target_url: str = URL_DKMH,
) -> dict[str, Any]:
    """Localhost-only helper: open visible Edge with cached MyBK cookies & read-only highlighter."""
    global _LOCAL_DKMH_SESSION

    parsed_target = urlsplit(target_url)
    if (
        parsed_target.scheme != "https"
        or parsed_target.netloc.lower() != MYBK_HOST
        or not parsed_target.path.startswith("/dkmh/")
    ):
        raise ValueError("Chỉ cho phép mở trang ĐKMH hợp lệ trên mybk.hcmut.edu.vn/dkmh/.")

    sanitized_state = sanitize_playwright_storage_state(storage_state)
    if not has_valid_mybk_cookies(sanitized_state):
        raise ValueError(_SESSION_EXPIRED_MSG)

    payload_copy = copy.deepcopy(payload) if isinstance(payload, dict) else {}
    raw_targets = payload_copy.get("targets")
    targets_count = len(raw_targets) if isinstance(raw_targets, list) else 0

    with _LOCAL_DKMH_LOCK:
        existing = _LOCAL_DKMH_SESSION
        if existing is not None and existing["alive"].is_set():
            existing["queue"].put(payload_copy)
            return {
                "ok": True,
                "reused": True,
                "url": target_url,
                "targets_count": targets_count,
            }

        update_q: queue.Queue[dict[str, Any]] = queue.Queue()
        alive_ev = threading.Event()
        ready_ev = threading.Event()
        err_box: list[str] = []
        session_entry: dict[str, Any] = {
            "queue": update_q,
            "alive": alive_ev,
            "ready": ready_ev,
        }
        _LOCAL_DKMH_SESSION = session_entry

    serialized_initial = json.dumps(payload_copy, ensure_ascii=False)
    seeder_js = (
        "(() => {\n"
        "  try {\n"
        '    if (location.hostname === "mybk.hcmut.edu.vn" && location.pathname.startsWith("/dkmh/")) {\n'
        f'      localStorage.setItem("bkplan_dkmh_targets_v1", {json.dumps(serialized_initial)});\n'
        "    }\n"
        "  } catch (_) {}\n"
        "})();\n"
    )
    script_text = str(userscript_source or "")

    def _browser_worker() -> None:
        global _LOCAL_DKMH_SESSION
        try:
            with facade_override(
                "hcmut_planner.mybk_scanner", "sync_playwright", sync_playwright
            )() as pw:
                browser = _launch_browser(pw, headless=False)
                try:
                    context = browser.new_context(
                        storage_state=sanitized_state,
                        viewport=None,
                    )
                    context.add_init_script(seeder_js)
                    if script_text.strip():
                        context.add_init_script(script_text)

                    page = context.new_page()
                    page.goto(target_url, wait_until="domcontentloaded", timeout=11000)
                    alive_ev.set()
                    ready_ev.set()

                    while browser.is_connected():
                        active_pages = [p for p in context.pages if not p.is_closed()]
                        if not active_pages:
                            break
                        active_page = page if not page.is_closed() else active_pages[-1]

                        latest_payload: dict[str, Any] | None = None
                        while True:
                            try:
                                latest_payload = update_q.get_nowait()
                            except queue.Empty:
                                break

                        if latest_payload is not None:
                            raw_json = json.dumps(latest_payload, ensure_ascii=False)
                            for pg in active_pages:
                                try:
                                    if urlsplit(pg.url).netloc.lower() == MYBK_HOST:
                                        pg.evaluate(
                                            "([raw, obj]) => {"
                                            " try {"
                                            "   localStorage.setItem('bkplan_dkmh_targets_v1', raw);"
                                            "   window.postMessage("
                                            "     { type: 'bkplan-local-sync', payload: obj },"
                                            "     window.location.origin"
                                            "   );"
                                            " } catch (_) {}"
                                            "}",
                                            [raw_json, latest_payload],
                                        )
                                except Exception:
                                    logger.debug(
                                        "Could not live-sync highlighter payload to local Edge tab.",
                                        exc_info=True,
                                    )
                            try:
                                active_page.bring_to_front()
                            except Exception:
                                logger.debug(
                                    "Could not bring local Edge DKMH window to front.",
                                    exc_info=True,
                                )

                        try:
                            active_page.wait_for_timeout(200)
                        except Exception as exc:
                            if not isinstance(
                                exc, (OSError, RuntimeError, ValueError)
                            ) and not _is_playwright_error(exc):
                                raise
                            logger.debug("Local Edge DKMH poll stopped: %s", exc)
                            break
                finally:
                    try:
                        browser.close()
                    except Exception as exc:
                        if not isinstance(
                            exc, (OSError, RuntimeError)
                        ) and not _is_playwright_error(exc):
                            raise
                        logger.debug("Local Edge DKMH close cleanup ignored: %s", exc)
        except Exception as exc:
            if not ready_ev.is_set():
                err_box.append(str(exc))
                logger.warning("Local cached Edge DKMH launch failed", exc_info=True)
            else:
                logger.debug("Local cached Edge DKMH session ended", exc_info=True)
        finally:
            alive_ev.clear()
            ready_ev.set()
            with _LOCAL_DKMH_LOCK:
                if _LOCAL_DKMH_SESSION is session_entry:
                    _LOCAL_DKMH_SESSION = None

    worker = threading.Thread(
        target=_browser_worker,
        name="hcmut-local-dkmh-browser",
        daemon=True,
    )
    worker.start()

    if not ready_ev.wait(timeout=12.0):
        raise RuntimeError(
            "Quá thời gian khởi chạy trình duyệt Edge cục bộ (12 giây). "
            "Vui lòng kiểm tra trình duyệt Microsoft Edge và thử lại."
        )
    if err_box or not alive_ev.is_set():
        detail = err_box[0] if err_box else "Không thể mở cửa sổ Edge cục bộ."
        raise RuntimeError(f"Không thể mở Edge với phiên MyBK đã lưu: {detail}")

    return {
        "ok": True,
        "reused": False,
        "url": target_url,
        "targets_count": targets_count,
    }


def ping_mybk_session_readonly(
    storage_state: dict[str, Any] | None,
    *,
    timeout: float = 10.0,
    client: _ReadOnlyHttpClient | None = None,
) -> tuple[Literal["alive", "expired", "transient_error"], dict[str, Any] | None]:
    """Check and warm a RAM MyBK session via a single guarded GET URL_DKMH (0 Playwright)."""
    if not has_valid_mybk_cookies(storage_state):
        return "expired", None
    owns_client = client is None
    http = client or facade_override(
        "hcmut_planner.mybk_scanner", "_ReadOnlyHttpClient", _ReadOnlyHttpClient
    )(storage_state, timeout=timeout)
    try:
        try:
            status, final_url, html = http.get(URL_DKMH)
        except HTTPError as exc:
            if exc.code in {401, 403}:
                return "expired", None
            return "transient_error", storage_state
        except (URLError, TimeoutError, OSError, ValueError):
            return "transient_error", storage_state

        if _is_sso_login_response(final_url, html, status):
            return "expired", None
        merged = http.export_storage_state()
        if not has_valid_mybk_cookies(merged):
            return "expired", None
        return "alive", merged
    finally:
        if owns_client:
            http.close()


def _quick_refresh_dkmh_via_http(
    *,
    quick_codes: tuple[str, ...],
    existing_workspace: WorkspaceData,
    storage_state: dict[str, Any] | None,
    target_dot_hint: str = "",
    session_out: dict[str, Any] | None = None,
    prog: ScanProgress | None = None,
    emit: Callable[[str, int, str], None] | None = None,
    client: _ReadOnlyHttpClient | None = None,
    audit_mode: str = "session",
    initial_form_html: str | None = None,
    mybk_health: str = "",
    on_public_seats: Callable[[str, str, str, tuple[WorkspaceSection, ...]], None] | None = None,
) -> WorkspaceData:
    """Fast 0-Playwright read-only DKMH quick seat refresh using guarded stdlib HTTP + CAS TGC."""
    if client is None and not has_valid_mybk_cookies(storage_state):
        raise ValueError(_SESSION_EXPIRED_MSG)

    quick_codes = tuple(
        dict.fromkeys(c.strip().upper() for c in quick_codes if isinstance(c, str) and c.strip())
    )
    eff_prog = prog if prog is not None else ScanProgress()
    emit_lock = threading.Lock()

    def _emit_local(stage: str, pct: int, msg: str) -> None:
        with emit_lock:
            if emit is not None:
                emit(stage, pct, msg)
            else:
                eff_prog.stage = stage
                eff_prog.percent = pct
                eff_prog.message = msg

    init_degraded = _is_degraded_mybk_health(mybk_health)
    _emit_local(
        "dkmh",
        15,
        (
            f"MyBK đang chậm/quá tải — đang kiểm tra tuần tự sĩ số {len(quick_codes)} môn..."
            if init_degraded
            else f"Đang kiểm tra nhanh sĩ số {len(quick_codes)} môn qua HTTP chỉ đọc..."
        ),
    )
    owns_client = client is None
    http = client or facade_override(
        "hcmut_planner.mybk_scanner", "_ReadOnlyHttpClient", _ReadOnlyHttpClient
    )(
        storage_state,
        prog=eff_prog,
        timeout=_DKMH_OVERLOAD_HTTP_TIMEOUT_SECONDS if init_degraded else 15.0,
    )
    profile = _resolve_dkmh_scan_profile(http, mybk_health=mybk_health)
    workers = profile.workers
    aimd = _AimdConcurrencyController(initial_limit=workers, min_limit=1, max_limit=workers)
    reauth_ctx: dict[str, str] = {"hk_id": "", "dot_id": ""}
    _ensure_dkmh_form, _post_with_retry = _make_dkmh_http_caller(
        http,
        reauth_ctx,
        aimd=aimd,
        max_transient_retries=profile.max_transient_retries,
        backoff_base=profile.backoff_base,
        backoff_cap=profile.backoff_cap,
        reprime_wait_timeout=profile.reprime_wait_timeout,
    )

    try:
        form_page_html = initial_form_html if initial_form_html is not None else _ensure_dkmh_form()
        explicit_dot_hint = (target_dot_hint or "").strip()
        fallback_dot_hint = (existing_workspace.dot_dk_name or "").strip()
        semester_map = parse_dkmh_semester_map(form_page_html)
        real_hocky_ids = _extract_real_hocky_ids(form_page_html)
        if not real_hocky_ids:
            try:
                st_home, url_home, home_html = http.get(URL_DKMH_HOME)
                if not _is_sso_login_response(url_home, home_html, st_home):
                    home_hk_ids = _extract_real_hocky_ids(home_html)
                    if home_hk_ids:
                        real_hocky_ids = home_hk_ids
                    for k_sem, v_hk in parse_dkmh_semester_map(home_html).items():
                        semester_map.setdefault(k_sem, v_hk)
            except (HTTPError, URLError, TimeoutError, OSError, ValueError):
                pass
        if not real_hocky_ids:
            logger.warning(
                "Quick Refresh found no numeric hocKyId in DKMH HTML; falling back to default hocKyId=710."
            )
            hocky_ids = ["710"]
        else:
            hocky_ids = real_hocky_ids

        hint_term = _normalize_optional_term(
            explicit_dot_hint or fallback_dot_hint
        ) or _normalize_optional_term(existing_workspace.term)
        preferred_hk_id = semester_map.get(hint_term, "") if hint_term else ""

        def _fetch_q_dots(hk_id: str) -> list[dict[str, Any]]:
            # Always fetch per user session: dot list carries student-specific dotDKHocVienId & is_open.
            try:
                dot_html = _post_with_retry("getDanhSachDotDK.action", {"hocKyId": hk_id})
            except HTTPError as exc:
                raise RuntimeError(_format_dkmh_http_error("getDanhSachDotDK.action", exc)) from exc
            return parse_dkmh_dot_list_html(hk_id, dot_html)

        cache_hits_lock = threading.Lock()
        shared_cache_hits = [0]

        all_dots: list[dict[str, Any]] = []
        probed_hk_ids: list[str] = []
        chosen_dot: dict[str, Any] | None = None
        if preferred_hk_id:
            probed_hk_ids.append(preferred_hk_id)
            all_dots.extend(_fetch_q_dots(preferred_hk_id))
            if explicit_dot_hint:
                chosen_dot = select_latest_dkmh_dot(all_dots, explicit_dot_hint, prefer_open=False)
            elif any(d.get("is_open") for d in all_dots):
                chosen_dot = select_latest_dkmh_dot(all_dots, "", prefer_open=True)

        if chosen_dot is None:
            fallback_hk_ids = [hk for hk in hocky_ids[:8] if hk != preferred_hk_id]
            for hk_id in fallback_hk_ids:
                probed_hk_ids.append(hk_id)
                all_dots.extend(_fetch_q_dots(hk_id))
                if (
                    explicit_dot_hint
                    and select_latest_dkmh_dot(all_dots, explicit_dot_hint, prefer_open=False)
                    is not None
                ):
                    break
                if (not explicit_dot_hint) and any(d.get("is_open") for d in all_dots):
                    break
            if explicit_dot_hint:
                chosen_dot = select_latest_dkmh_dot(all_dots, explicit_dot_hint, prefer_open=False)
            elif any(d.get("is_open") for d in all_dots):
                chosen_dot = select_latest_dkmh_dot(all_dots, "", prefer_open=True)
            else:
                chosen_dot = (
                    select_latest_dkmh_dot(all_dots, fallback_dot_hint, prefer_open=False)
                    if fallback_dot_hint
                    else None
                )
                if chosen_dot is None and all_dots:
                    chosen_dot = select_latest_dkmh_dot(all_dots, "", prefer_open=True)

        if chosen_dot is None:
            if explicit_dot_hint and all_dots:
                avail_str = ", ".join(
                    dict.fromkeys(
                        d["dot_code"]
                        for d in sorted(all_dots, key=lambda x: x["sort_key"], reverse=True)
                    )
                )
                raise ValueError(
                    f"Không tìm thấy đợt '{explicit_dot_hint}'. Các đợt hiện có trên MyBK: {avail_str}."
                )
            diag_parts = [f"Đã kiểm tra {len(probed_hk_ids)} học kỳ trên MyBK DKMH"]
            if eff_prog.blocked_urls:
                diag_parts.append(f"URL bị chặn: {', '.join(eff_prog.blocked_urls[:4])}")
            diag_suffix = f" ({'; '.join(diag_parts)})"
            raise ValueError(
                f"Không tìm thấy đợt đăng ký môn học đang mở trên MyBK DKMH (đã giữ nguyên 0 lệnh ghi){diag_suffix}."
            )

        discovered_dots = tuple(
            dict.fromkeys(
                d["dot_code"] for d in sorted(all_dots, key=lambda x: x["sort_key"], reverse=True)
            )
        )
        available_dots = tuple(
            dict.fromkeys((*discovered_dots, *existing_workspace.available_dots))
        )
        selected_hk_id = str(chosen_dot["hoc_ky_id"])
        selected_dot_id = str(chosen_dot["dot_id"])
        selected_hv_id = str(chosen_dot["hv_id"])
        dot_dk_name = str(chosen_dot["dot_code"])
        term_code = str(chosen_dot["term_code"])

        _emit_local("dkmh", 35, f"Đang đọc dữ liệu đợt {dot_dk_name} (chỉ đọc)...")
        try:
            _post_with_retry("ketQuaDangKyView.action", {"hocKyId": selected_hk_id})
        except HTTPError as exc:
            raise RuntimeError(_format_dkmh_http_error("ketQuaDangKyView.action", exc)) from exc
        reauth_ctx["hk_id"] = selected_hk_id

        try:
            lich_dk_html = _post_with_retry(
                "getLichDangKy.action",
                {"dotDKId": selected_dot_id, "dotDKHocVienId": selected_hv_id},
            )
        except (HTTPError, URLError, TimeoutError, OSError) as exc:
            logger.warning("MyBK getLichDangKy.action degraded to dot label fallback: %s", exc)
            lich_dk_html = ""
        dot_start, dot_end = parse_dkmh_schedule_window(lich_dk_html)
        if not dot_start and not dot_end:
            dot_start, dot_end = parse_dkmh_schedule_window(str(chosen_dot.get("label", "")))
        dot_is_open = bool(chosen_dot.get("is_open", False))
        dot_status_note = str(chosen_dot.get("reason") or "").strip()

        try:
            _post_with_retry("getDanhSachMonHocDangKy.action", {"dotDKId": selected_dot_id})
        except HTTPError as exc:
            raise RuntimeError(
                _format_dkmh_http_error("getDanhSachMonHocDangKy.action", exc)
            ) from exc
        reauth_ctx["dot_id"] = selected_dot_id

        ketqua_ok = False
        try:
            ketqua_html = _post_with_retry("getKetQuaDangKy.action", {})
            registered_d1 = parse_dkmh_ketqua_html(ketqua_html)
            ketqua_ok = True
        except HTTPError as exc:
            if not dot_is_open:
                logger.warning(
                    "MyBK getKetQuaDangKy.action HTTP %s on closed dot %s; degrading gracefully",
                    exc.code,
                    dot_dk_name,
                )
                registered_d1 = {}
            else:
                raise RuntimeError(_format_dkmh_http_error("getKetQuaDangKy.action", exc)) from exc

        quick_set = {c.upper() for c in quick_codes}
        q_cache_ttl = _dkmh_cache_ttl_seconds(quick=True)

        q_found: dict[str, str] = {}
        q_found_meta: dict[str, tuple[str, str, int]] = {}
        for qc in quick_codes:
            hit_mh, cached_mh = _SHARED_MONHOC_ID_CACHE.get(("monhoc_id", str(selected_dot_id), qc))
            if hit_mh and isinstance(cached_mh, tuple) and cached_mh:
                q_found[qc] = str(cached_mh[0])
                if len(cached_mh) >= 3:
                    q_found_meta[qc] = (str(cached_mh[0]), str(cached_mh[1]), int(cached_mh[2]))
                else:
                    q_found_meta[qc] = (str(cached_mh[0]), qc, 3)
                with cache_hits_lock:
                    shared_cache_hits[0] += 1

        unknown_quick = sorted(c for c in quick_set if c not in q_found)
        q_prefixes, q_prefix_expected = _build_adaptive_search_prefixes(unknown_quick)
        q_prefixes = q_prefixes[:40]

        def _fetch_q_prefix(pref: str, *, bypass: bool = False) -> dict[str, tuple[str, str, int]]:
            def _load() -> dict[str, tuple[str, str, int]]:
                s_html = _post_with_retry(
                    "searchMonHocDangKy.action",
                    {"msmh": pref},
                    timeout=profile.section_timeout,
                )
                parsed_all = _parse_dkmh_search_all_ids(s_html)
                for q_code, q_mhid in _parse_dkmh_search_quick_ids(s_html, quick_codes).items():
                    parsed_all.setdefault(q_code, (q_mhid, q_code, 3))
                return parsed_all

            parsed_map, from_cache = _SHARED_DKMH_CACHE.get_or_fetch(
                ("prefix", str(selected_dot_id), pref.upper()),
                _load,
                ttl_seconds=q_cache_ttl,
                bypass_cache=bypass,
                sync_revalidate=True,
            )
            if from_cache:
                with cache_hits_lock:
                    shared_cache_hits[0] += 1
            for c_code, triple in parsed_map.items():
                _SHARED_MONHOC_ID_CACHE.put(
                    ("monhoc_id", str(selected_dot_id), c_code.upper()),
                    triple,
                    ttl_seconds=1800.0,
                )
            return parsed_map

        def _fetch_q_sections(
            code: str, mh_id: str, *, bypass: bool = False
        ) -> list[WorkspaceSection]:
            secs, from_cache = _SHARED_DKMH_CACHE.get_or_fetch(
                ("course", str(selected_dot_id), code.upper()),
                lambda: _scrub_sections_for_shared_cache(
                    parse_dkmh_sections_html(
                        code,
                        _post_with_retry(
                            "getThongTinNhomLopMonHoc.action",
                            {"monHocId": mh_id},
                            timeout=profile.section_timeout,
                        ),
                    )
                ),
                ttl_seconds=q_cache_ttl,
                negative_ttl_seconds=0.0,
                bypass_cache=bypass,
                sync_revalidate=True,
            )
            if from_cache:
                with cache_hits_lock:
                    shared_cache_hits[0] += 1
            elif on_public_seats is not None and secs:
                try:
                    on_public_seats(
                        str(selected_dot_id),
                        term_code or existing_workspace.term,
                        code.upper(),
                        tuple(secs),
                    )
                except Exception:
                    logger.debug("Passive on_public_seats hook failed for %s", code, exc_info=True)
            return secs

        _emit_local(
            "dkmh_search",
            55,
            f"Đang quét nhanh sĩ số {len(quick_codes)} môn trong {dot_dk_name}...",
        )

        sections_by_code: dict[str, list[WorkspaceSection]] = {}
        failed_codes: set[str] = set()
        attempted_ops = 0
        failed_ops = 0
        searched_q_prefixes: set[str] = set(q_prefixes)
        scheduled_q: set[str] = set()
        completed_q = 0
        est_total_q = max(1, len(quick_codes))

        if workers > 1 and (len(q_prefixes) + len(q_found)) > 1:
            q_prefix_hits_count = 0
            q_prefix_failed_ops = 0
            pass1_q_failed_prefixes: list[str] = []
            pass1_q_failed_courses: list[str] = []
            with ThreadPoolExecutor(max_workers=workers) as pool:
                pending: dict[Future[Any], tuple[str, str]] = {}
                for code, mh_id in sorted(q_found.items()):
                    scheduled_q.add(code)
                    attempted_ops += 1
                    pending[pool.submit(_fetch_q_sections, code, mh_id)] = ("course", code)
                for pref in q_prefixes:
                    attempted_ops += 1
                    pending[pool.submit(_fetch_q_prefix, pref)] = ("prefix", pref)

                while pending:
                    done_futs, _ = wait(pending, return_when=FIRST_COMPLETED)
                    for fut in done_futs:
                        kind, key_str = pending.pop(fut)
                        if kind in {"prefix", "fallback_prefix"}:
                            try:
                                parsed_map = fut.result()
                            except ValueError as exc:
                                if "SESSION_EXPIRED" in str(exc):
                                    for rem_f in pending:
                                        rem_f.cancel()
                                    raise
                                failed_ops += 1
                                q_prefix_failed_ops += 1
                                pass1_q_failed_prefixes.append(key_str)
                                for exp_c in q_prefix_expected.get(key_str, ()):
                                    if exp_c not in scheduled_q:
                                        failed_codes.add(exp_c)
                                continue
                            except (HTTPError, URLError, TimeoutError, OSError):
                                failed_ops += 1
                                q_prefix_failed_ops += 1
                                pass1_q_failed_prefixes.append(key_str)
                                for exp_c in q_prefix_expected.get(key_str, ()):
                                    if exp_c not in scheduled_q:
                                        failed_codes.add(exp_c)
                                continue

                            q_prefix_hits_count += len(parsed_map)
                            for c_code, triple in parsed_map.items():
                                if c_code in quick_set:
                                    q_found[c_code] = triple[0]
                                    q_found_meta[c_code] = triple
                                    if c_code not in scheduled_q:
                                        scheduled_q.add(c_code)
                                        attempted_ops += 1
                                        pending[
                                            pool.submit(_fetch_q_sections, c_code, triple[0])
                                        ] = ("course", c_code)

                            for sub_p, sub_expected in _compute_truncation_subprefixes(
                                key_str,
                                parsed_map,
                                q_prefix_expected.get(key_str, ()),
                                q_found,
                                searched_q_prefixes,
                            ):
                                searched_q_prefixes.add(sub_p)
                                q_prefix_expected[sub_p] = sub_expected
                                attempted_ops += 1
                                pending[pool.submit(_fetch_q_prefix, sub_p)] = (
                                    "fallback_prefix",
                                    sub_p,
                                )
                        else:
                            try:
                                sections_by_code[key_str] = fut.result()
                            except ValueError as exc:
                                if "SESSION_EXPIRED" in str(exc):
                                    for rem_f in pending:
                                        rem_f.cancel()
                                    raise
                                failed_ops += 1
                                failed_codes.add(key_str)
                                pass1_q_failed_courses.append(key_str)
                                continue
                            except (HTTPError, URLError, TimeoutError, OSError):
                                failed_ops += 1
                                failed_codes.add(key_str)
                                pass1_q_failed_courses.append(key_str)
                                continue
                            completed_q += 1
                            _emit_local(
                                "dkmh_sections",
                                65 + int(30 * min(completed_q, est_total_q) / est_total_q),
                                f"Đang cập nhật sĩ số {key_str} ({completed_q}/{max(len(scheduled_q), 1)})...",
                            )

            if q_prefixes and q_prefix_hits_count == 0 and q_prefix_failed_ops < len(q_prefixes):
                # Contention fallback: re-establish Struts2 DKMH state and retry sequentially.
                pass1_q_prefix_failed = q_prefix_failed_ops
                reprime_ok = True
                try:
                    _ensure_dkmh_form()
                    _post_with_retry("ketQuaDangKyView.action", {"hocKyId": selected_hk_id})
                    _post_with_retry("getDanhSachMonHocDangKy.action", {"dotDKId": selected_dot_id})
                except ValueError as exc:
                    if "SESSION_EXPIRED" in str(exc):
                        raise
                    reprime_ok = False
                except (HTTPError, URLError, TimeoutError, OSError):
                    reprime_ok = False
                if reprime_ok:
                    q_retry_queue = list(q_prefixes)
                    q_retry_searched = set(q_prefixes)
                    q_retry_hits = 0
                    while q_retry_queue:
                        pref = q_retry_queue.pop(0)
                        attempted_ops += 1
                        try:
                            parsed_map = _fetch_q_prefix(pref, bypass=True)
                        except ValueError as exc:
                            if "SESSION_EXPIRED" in str(exc):
                                raise
                            failed_ops += 1
                            for exp_c in q_prefix_expected.get(pref, ()):
                                if exp_c not in scheduled_q:
                                    failed_codes.add(exp_c)
                            continue
                        except (HTTPError, URLError, TimeoutError, OSError):
                            failed_ops += 1
                            for exp_c in q_prefix_expected.get(pref, ()):
                                if exp_c not in scheduled_q:
                                    failed_codes.add(exp_c)
                            continue
                        q_retry_hits += len(parsed_map)
                        for exp_c in q_prefix_expected.get(pref, ()):
                            failed_codes.discard(exp_c)
                        for c_code, triple in parsed_map.items():
                            if c_code in quick_set:
                                q_found[c_code] = triple[0]
                                q_found_meta[c_code] = triple
                        for sub_p, sub_expected in _compute_truncation_subprefixes(
                            pref,
                            parsed_map,
                            q_prefix_expected.get(pref, ()),
                            q_found,
                            q_retry_searched,
                        ):
                            q_retry_searched.add(sub_p)
                            searched_q_prefixes.add(sub_p)
                            q_prefix_expected[sub_p] = sub_expected
                            q_retry_queue.append(sub_p)
                    if q_retry_hits > 0 and pass1_q_prefix_failed > 0:
                        failed_ops = max(0, failed_ops - pass1_q_prefix_failed)
                        attempted_ops = max(1, attempted_ops - len(q_prefixes))
                    retry_q_codes = sorted(c for c in q_found if c not in sections_by_code)
                    for idx_q, code in enumerate(retry_q_codes, 1):
                        _emit_local(
                            "dkmh_sections",
                            65 + int(30 * idx_q / max(1, len(retry_q_codes))),
                            f"Đang cập nhật sĩ số {code} ({idx_q}/{len(retry_q_codes)})...",
                        )
                        scheduled_q.add(code)
                        attempted_ops += 1
                        try:
                            sections_by_code[code] = _fetch_q_sections(code, q_found[code])
                            failed_codes.discard(code)
                        except ValueError as exc:
                            if "SESSION_EXPIRED" in str(exc):
                                raise
                            failed_ops += 1
                            failed_codes.add(code)
                        except (HTTPError, URLError, TimeoutError, OSError):
                            failed_ops += 1
                            failed_codes.add(code)
            elif (
                (pass1_q_failed_prefixes or pass1_q_failed_courses)
                and attempted_ops > 0
                and (failed_ops / attempted_ops) < 0.5
            ):
                reprime_ok = True
                try:
                    _ensure_dkmh_form()
                    _post_with_retry("ketQuaDangKyView.action", {"hocKyId": selected_hk_id})
                    _post_with_retry("getDanhSachMonHocDangKy.action", {"dotDKId": selected_dot_id})
                except ValueError as exc:
                    if "SESSION_EXPIRED" in str(exc):
                        raise
                    reprime_ok = False
                except (HTTPError, URLError, TimeoutError, OSError):
                    reprime_ok = False
                if reprime_ok:
                    recovered_q_courses: list[str] = []
                    partial_q_queue = list(dict.fromkeys(pass1_q_failed_prefixes))[:6]
                    while partial_q_queue:
                        pref = partial_q_queue.pop(0)
                        try:
                            parsed_map = _fetch_q_prefix(pref, bypass=True)
                        except ValueError as exc:
                            if "SESSION_EXPIRED" in str(exc):
                                raise
                            continue
                        except (HTTPError, URLError, TimeoutError, OSError):
                            continue
                        failed_ops = max(0, failed_ops - 1)
                        is_trunc_q = len(parsed_map) >= 35
                        for exp_c in q_prefix_expected.get(pref, ()):
                            if (not is_trunc_q) or (exp_c in parsed_map):
                                failed_codes.discard(exp_c)
                        for c_code, triple in parsed_map.items():
                            if c_code in quick_set:
                                q_found[c_code] = triple[0]
                                q_found_meta[c_code] = triple
                                if c_code not in sections_by_code:
                                    recovered_q_courses.append(c_code)
                        for sub_p, sub_expected in _compute_truncation_subprefixes(
                            pref,
                            parsed_map,
                            q_prefix_expected.get(pref, ()),
                            q_found,
                            searched_q_prefixes,
                        ):
                            searched_q_prefixes.add(sub_p)
                            q_prefix_expected[sub_p] = sub_expected
                            if len(partial_q_queue) < 6:
                                partial_q_queue.append(sub_p)
                    partial_qc_queue = list(
                        dict.fromkeys([*pass1_q_failed_courses, *recovered_q_courses])
                    )[:10]
                    for code in partial_qc_queue:
                        if code in sections_by_code or code not in q_found:
                            continue
                        was_failed_before = code in failed_codes
                        scheduled_q.add(code)
                        try:
                            sections_by_code[code] = _fetch_q_sections(
                                code, q_found[code], bypass=True
                            )
                            failed_codes.discard(code)
                            if was_failed_before:
                                failed_ops = max(0, failed_ops - 1)
                        except ValueError as exc:
                            if "SESSION_EXPIRED" in str(exc):
                                raise
                            if not was_failed_before:
                                failed_codes.add(code)
                        except (HTTPError, URLError, TimeoutError, OSError):
                            if not was_failed_before:
                                failed_codes.add(code)
        else:
            q_queue = list(q_prefixes)
            while q_queue:
                pref = q_queue.pop(0)
                attempted_ops += 1
                try:
                    parsed_map = _fetch_q_prefix(pref)
                except ValueError as exc:
                    if "SESSION_EXPIRED" in str(exc):
                        raise
                    failed_ops += 1
                    failed_codes.update(q_prefix_expected.get(pref, ()))
                    continue
                except (HTTPError, URLError, TimeoutError, OSError):
                    failed_ops += 1
                    failed_codes.update(q_prefix_expected.get(pref, ()))
                    continue
                for c_code, triple in parsed_map.items():
                    if c_code in quick_set:
                        q_found[c_code] = triple[0]
                        q_found_meta[c_code] = triple
                for sub_p, sub_expected in _compute_truncation_subprefixes(
                    pref,
                    parsed_map,
                    q_prefix_expected.get(pref, ()),
                    q_found,
                    searched_q_prefixes,
                ):
                    searched_q_prefixes.add(sub_p)
                    q_prefix_expected[sub_p] = sub_expected
                    q_queue.append(sub_p)

            q_to_fetch = sorted(q_found)
            total_q = max(1, len(q_to_fetch))
            for idx_q, code in enumerate(q_to_fetch, 1):
                _emit_local(
                    "dkmh_sections",
                    65 + int(30 * idx_q / total_q),
                    f"Đang cập nhật sĩ số {code} ({idx_q}/{len(q_to_fetch)})...",
                )
                attempted_ops += 1
                try:
                    sections_by_code[code] = _fetch_q_sections(code, q_found[code])
                except ValueError as exc:
                    if "SESSION_EXPIRED" in str(exc):
                        raise
                    failed_ops += 1
                    failed_codes.add(code)
                except (HTTPError, URLError, TimeoutError, OSError):
                    failed_ops += 1
                    failed_codes.add(code)

        # Guarded exact-code rescue (only when prior hits exist and small batch <=15 preserves prefix cap)
        if (
            q_found
            and len(quick_set) <= 15
            and (attempted_ops <= 0 or (failed_ops / attempted_ops) < 0.5)
        ):
            missing_q_rescue = [
                c for c in sorted(quick_set) if c not in q_found and c not in searched_q_prefixes
            ][:10]
            for code in missing_q_rescue:
                searched_q_prefixes.add(code)
                try:
                    parsed_map = _fetch_q_prefix(code, bypass=True)
                except ValueError as exc:
                    if "SESSION_EXPIRED" in str(exc):
                        raise
                    continue
                except (HTTPError, URLError, TimeoutError, OSError):
                    continue
                for c_code, triple in parsed_map.items():
                    if c_code in quick_set:
                        q_found[c_code] = triple[0]
                        q_found_meta[c_code] = triple
                if code in q_found and code not in sections_by_code:
                    failed_codes.discard(code)
                    scheduled_q.add(code)
                    try:
                        sections_by_code[code] = _fetch_q_sections(code, q_found[code], bypass=True)
                    except ValueError as exc:
                        if "SESSION_EXPIRED" in str(exc):
                            raise
                        failed_codes.add(code)
                    except (HTTPError, URLError, TimeoutError, OSError):
                        failed_codes.add(code)

        if attempted_ops > 0 and (failed_ops / attempted_ops) >= 0.5:
            raise RuntimeError(
                f"MyBK DKMH phản hồi lỗi quá nhiều ({failed_ops}/{attempted_ops} truy vấn thất bại). Vui lòng thử lại."
            )

        if failed_codes:
            eff_prog.partial_failed_codes = sorted(failed_codes)

        refreshed_sections: list[WorkspaceSection] = []
        refreshed_codes: set[str] = set()
        for code in sorted(sections_by_code):
            refreshed_sections.extend(sections_by_code[code])
            refreshed_codes.add(code)

        same_term = (
            not term_code
            or not existing_workspace.term
            or (term_code.strip().upper() == existing_workspace.term.strip().upper())
        )
        same_dot = same_term and (
            not dot_dk_name
            or not existing_workspace.dot_dk_name
            or (dot_dk_name.strip().upper() == existing_workspace.dot_dk_name.strip().upper())
        )
        merged_sections = (
            [s for s in existing_workspace.sections if s.code.upper() not in refreshed_codes]
            if same_term
            else []
        )
        merged_sections.extend(refreshed_sections)

        existing_course_codes = {c.code.upper() for c in existing_workspace.courses}
        missing_refreshed_codes = [
            c
            for c in sorted(refreshed_codes)
            if c not in existing_course_codes and sections_by_code.get(c)
        ]
        merged_courses = list(existing_workspace.courses)
        if missing_refreshed_codes:
            shared_courses = load_shared_courses()
            for code in missing_refreshed_codes:
                meta_triple = q_found_meta.get(code)
                name_c = meta_triple[1] if meta_triple else code
                tc_c = meta_triple[2] if meta_triple else 3
                merged_courses.append(
                    _build_dkmh_workspace_course(
                        code, name_c, tc_c, shared_courses, outside_ctdt=True
                    )
                )

        q_notes_list = [
            (
                f"Quét nhanh sĩ số chỉ đọc 100% — HTTP trực tiếp (0 Chromium): "
                f"{eff_prog.allowed_requests} yêu cầu .action, {eff_prog.blocked_requests} bị chặn."
            ),
            (
                f"Đã cập nhật mới sĩ số cho {len(refreshed_codes)}/{len(quick_codes)} môn "
                f"({len(refreshed_sections)} nhóm lớp) trong {dot_dk_name}."
            ),
        ]
        if profile.degraded:
            q_notes_list.append(
                f"Chế độ chống nghẽn MyBK: tự chuyển sang 1 luồng tuần tự (chờ tối đa {int(profile.section_timeout)}s/truy vấn)."
            )
        if shared_cache_hits[0] > 0:
            q_notes_list.append(
                f"Tối ưu dùng chung dữ liệu lớp mở ĐKMH: {shared_cache_hits[0]} lượt đọc từ cache RAM (giảm tải MyBK)."
            )
        if failed_codes:
            q_notes_list.append(
                f"Bỏ qua an toàn {len(failed_codes)} môn phản hồi chậm từ MyBK: {', '.join(sorted(failed_codes)[:8])}."
            )
        if not same_term:
            q_notes_list.append(
                f"Đã chuyển sang học kỳ mới ({term_code} ≠ {existing_workspace.term}): "
                "hãy chạy Quét đầy đủ (Full Scan) để đồng bộ lại TCTL, bảng điểm và danh sách môn đang học."
            )
        q_notes = tuple(q_notes_list)

        if session_out is not None:
            fresh_state = http.export_storage_state()
            session_out.clear()
            session_out.update(fresh_state)

        _emit_local(
            "done",
            100,
            f"Đã cập nhật nhanh sĩ số {len(refreshed_codes)} môn trong {dot_dk_name}.",
        )
        return existing_workspace.model_copy(
            update={
                "term": term_code,
                "dot_dk_name": dot_dk_name,
                "available_dots": available_dots or existing_workspace.available_dots,
                "dot_start": dot_start or (existing_workspace.dot_start if same_dot else ""),
                "dot_end": dot_end or (existing_workspace.dot_end if same_dot else ""),
                "dot_is_open": dot_is_open,
                "dot_status_note": dot_status_note,
                "courses": tuple(merged_courses),
                "registered_d1": (
                    registered_d1
                    if ketqua_ok
                    else (existing_workspace.registered_d1 if same_term else {})
                ),
                "sections": tuple(merged_sections),
                "scan_audit": ScanAudit(
                    source_mode=f"mybk_quick_{audit_mode}",
                    read_only_verified=True,
                    allowed_requests=eff_prog.allowed_requests,
                    blocked_requests=eff_prog.blocked_requests,
                    scanned_at=datetime.now(UTC).isoformat(timespec="seconds"),
                    notes=q_notes,
                ),
            }
        )
    finally:
        if owns_client:
            http.close()


def _scan_mybk_via_http(
    *,
    mode: Literal["credentials", "session"],
    audit_mode: str,
    username: str = "",
    password: str = "",
    root_dir: Path | None = None,
    target_dot_hint: str = "",
    quick_codes: tuple[str, ...] = (),
    extra_codes: tuple[str, ...] = (),
    is_quick_refresh: bool = False,
    existing_workspace: WorkspaceData | None = None,
    storage_state: dict[str, Any] | None = None,
    session_out: dict[str, Any] | None = None,
    prog: ScanProgress,
    emit: Callable[[str, int, str], None],
    tkb_only: bool = False,
    client: _ReadOnlyHttpClient | None = None,
    cached_ctdt_tkb: tuple[dict[str, Any], dict[str, Any], str] | None = None,
    ctdt_tkb_out: dict[str, Any] | None = None,
    mybk_health: str = "",
    on_public_seats: Callable[[str, str, str, tuple[WorkspaceSection, ...]], None] | None = None,
) -> WorkspaceData:
    """Full / TKB-only / quick-refresh MyBK scanner over pure stdlib HTTP (0 Playwright)."""
    emit_lock = threading.Lock()

    def _emit_safe(stage: str, pct: int, msg: str) -> None:
        with emit_lock:
            emit(stage, pct, msg)

    init_degraded = _is_degraded_mybk_health(mybk_health)
    owns_client = client is None
    http = client or facade_override(
        "hcmut_planner.mybk_scanner", "_ReadOnlyHttpClient", _ReadOnlyHttpClient
    )(
        storage_state,
        prog=prog,
        timeout=_DKMH_OVERLOAD_HTTP_TIMEOUT_SECONDS if init_degraded else 15.0,
    )
    profile = _resolve_dkmh_scan_profile(http, mybk_health=mybk_health)
    workers = profile.workers
    aimd = _AimdConcurrencyController(initial_limit=workers, min_limit=1, max_limit=workers)
    reauth_ctx: dict[str, str] = {"hk_id": "", "dot_id": ""}
    _ensure_dkmh_form, _post_with_retry = _make_dkmh_http_caller(
        http,
        reauth_ctx,
        aimd=aimd,
        max_transient_retries=profile.max_transient_retries,
        backoff_base=profile.backoff_base,
        backoff_cap=profile.backoff_cap,
        reprime_wait_timeout=profile.reprime_wait_timeout,
    )

    def _snapshot_cookies() -> None:
        if session_out is None:
            return
        fresh = http.export_storage_state()
        if has_valid_mybk_cookies(fresh):
            session_out.clear()
            session_out.update(fresh)

    try:
        # Stage 1: Authenticate via pure-HTTP CAS SSO or verify existing RAM cookies
        initial_form_html: str | None = None
        initial_app_response: tuple[int, str, str] | None = None
        if mode == "credentials":
            _emit_safe(
                "login",
                14,
                "Đang xác thực tài khoản SSO qua HTTP chỉ đọc (chỉ giữ trong RAM)...",
            )
            login_service = URL_APP_CAS_LOGIN if tkb_only else URL_DKMH
            st_login, post_final_url, post_html = facade_override(
                "hcmut_planner.mybk_scanner", "_cas_login_via_http", _cas_login_via_http
            )(
                http,
                username=username,
                password=password,
                service_url=login_service,
            )
            _snapshot_cookies()
            if tkb_only:
                initial_app_response = (st_login, post_final_url, post_html)
            elif urlsplit(post_final_url).path.split(";", 1)[0] == "/dkmh/dangKyMonHocForm.action":
                initial_form_html = post_html
        else:
            if client is None and not has_valid_mybk_cookies(storage_state):
                raise ValueError(_SESSION_EXPIRED_MSG)
            _emit_safe("login", 14, "Đang dùng lại phiên MyBK trong RAM (HTTP chỉ đọc)...")

        if is_quick_refresh and existing_workspace is not None:
            username = ""
            password = ""
            merged_quick_codes = tuple(dict.fromkeys((*quick_codes, *extra_codes)))
            return _quick_refresh_dkmh_via_http(
                quick_codes=merged_quick_codes,
                existing_workspace=existing_workspace,
                storage_state=storage_state,
                target_dot_hint=target_dot_hint,
                session_out=session_out,
                prog=prog,
                emit=_emit_safe,
                client=http,
                audit_mode=audit_mode,
                initial_form_html=initial_form_html,
                mybk_health=mybk_health,
                on_public_seats=on_public_seats,
            )

        # Stage 2 & 3: Reuse per-session RAM CTĐT and TKB caches independently on warm rescan
        cached_ctdt_raw = cached_ctdt_tkb[0] if cached_ctdt_tkb is not None else None
        cached_tkb_raw = cached_ctdt_tkb[1] if cached_ctdt_tkb is not None else None
        cached_diag_raw = cached_ctdt_tkb[2] if cached_ctdt_tkb is not None else ""
        reuse_ctdt = bool(
            (not tkb_only) and isinstance(cached_ctdt_raw, dict) and cached_ctdt_raw.get("courses")
        )
        reuse_tkb = bool(
            (not tkb_only)
            and isinstance(cached_tkb_raw, dict)
            and (cached_tkb_raw.get("tkb_rows") or cached_tkb_raw.get("active"))
        )

        if (
            reuse_ctdt
            and reuse_tkb
            and isinstance(cached_ctdt_raw, dict)
            and isinstance(cached_tkb_raw, dict)
        ):
            ctdt_data = copy.deepcopy(cached_ctdt_raw)
            tkb_data = copy.deepcopy(cached_tkb_raw)
            app_diag_note = f"{cached_diag_raw} [ctdt_tkb=ram_cache]".strip()
            _emit_safe("ctdt", 48, "Đang dùng lại CTĐT & TKB trong phiên RAM (bỏ qua 7 API)...")
        else:
            ctdt_data, tkb_data, app_diag_note = facade_override(
                "hcmut_planner.mybk_scanner",
                "_fetch_ctdt_and_tkb_via_http",
                _fetch_ctdt_and_tkb_via_http,
            )(
                http,
                mode=mode,
                need_ctdt=(not tkb_only) and (not reuse_ctdt),
                need_tkb=tkb_only or (not reuse_tkb),
                emit=_emit_safe,
                username=username,
                password=password,
                initial_app_response=initial_app_response,
                prog=prog,
                degraded=profile.degraded,
            )
            if reuse_ctdt and isinstance(cached_ctdt_raw, dict):
                ctdt_data = copy.deepcopy(cached_ctdt_raw)
                app_diag_note = f"{app_diag_note} [ctdt=ram_cache]".strip()
            if reuse_tkb and isinstance(cached_tkb_raw, dict):
                tkb_data = copy.deepcopy(cached_tkb_raw)
                app_diag_note = f"{app_diag_note} [tkb=ram_cache]".strip()
            if ctdt_tkb_out is not None and not tkb_only:
                ctdt_tkb_out.clear()
                has_ctdt = bool(ctdt_data.get("courses")) and not bool(
                    ctdt_data.get("grades_unavailable")
                )
                has_tkb = bool(tkb_data.get("tkb_rows") or tkb_data.get("active"))
                if has_ctdt:
                    ctdt_tkb_out["ctdt_data"] = copy.deepcopy(ctdt_data)
                if has_tkb:
                    ctdt_tkb_out["tkb_data"] = copy.deepcopy(tkb_data)
                if has_ctdt or has_tkb:
                    ctdt_tkb_out["diag_note"] = app_diag_note
        # Immediately scrub credentials once Stage 1 + Stage 2 /app/ CAS handshake complete.
        username = ""
        password = ""
        _snapshot_cookies()

        if tkb_only:
            _snapshot_cookies()
            tkb_rows_out = tuple(tkb_data.get("tkb_rows") or ())
            if not tkb_rows_out:
                raise ValueError("Không tìm thấy buổi học nào trên trang Thời khóa biểu MyBK.")
            _emit_safe(
                "done",
                100,
                f"Đã quét {len(tkb_rows_out)} buổi học từ TKB MyBK ({tkb_data['active_term'] or 'kỳ hiện tại'}).",
            )
            if existing_workspace is not None:
                merged_courses_tkb: dict[str, WorkspaceCourse] = {
                    c.code.upper(): c for c in existing_workspace.courses
                }
                for act_code, (act_name, act_tc) in tkb_data.get("active_courses", {}).items():
                    cu = act_code.strip().upper()
                    if cu and cu not in merged_courses_tkb:
                        merged_courses_tkb[cu] = WorkspaceCourse(
                            code=cu, name=act_name or cu, credits=max(0, int(act_tc or 0))
                        )
                for row_t in tkb_rows_out:
                    cu = row_t.code.strip().upper()
                    if cu and cu not in merged_courses_tkb:
                        merged_courses_tkb[cu] = WorkspaceCourse(
                            code=cu, name=row_t.name or cu, credits=max(0, int(row_t.credits or 0))
                        )
                return existing_workspace.model_copy(
                    update={
                        "current_tkb_rows": tkb_rows_out,
                        "active_term": tkb_data["active_term"] or existing_workspace.active_term,
                        "active": (
                            tuple(tkb_data["active"])
                            if tkb_data["active"]
                            else existing_workspace.active
                        ),
                        "courses": tuple(merged_courses_tkb.values()),
                    }
                )
            eff_term = tkb_data["active_term"] or "HK261"
            tkb_courses_map: dict[str, WorkspaceCourse] = {}
            for act_code, (act_name, act_tc) in tkb_data.get("active_courses", {}).items():
                cu = act_code.strip().upper()
                if cu:
                    tkb_courses_map[cu] = WorkspaceCourse(
                        code=cu, name=act_name or cu, credits=max(0, int(act_tc or 0))
                    )
            for row_t in tkb_rows_out:
                cu = row_t.code.strip().upper()
                if not cu:
                    continue
                prev_c = tkb_courses_map.get(cu)
                if prev_c is None:
                    tkb_courses_map[cu] = WorkspaceCourse(
                        code=cu, name=row_t.name or cu, credits=max(0, int(row_t.credits or 0))
                    )
                elif prev_c.credits == 0 and row_t.credits > 0:
                    tkb_courses_map[cu] = prev_c.model_copy(update={"credits": int(row_t.credits)})
            tkb_student_class = str(
                tkb_data.get("student_class") or ctdt_data.get("student_class") or ""
            ).strip()
            tkb_prog_name = str(ctdt_data.get("program_name") or "").strip()
            tkb_notes = [
                (
                    f"Quét TKB chỉ đọc 100% — HTTP trực tiếp (0 Chromium): "
                    f"{len(tkb_rows_out)} buổi học."
                )
            ]
            if app_diag_note:
                tkb_notes.append(app_diag_note)
            return WorkspaceData(
                term=eff_term,
                active_term=eff_term,
                program_name=tkb_prog_name,
                student_class=tkb_student_class,
                detected_prefix=str(tkb_data.get("detected_prefix") or "L"),
                courses=tuple(tkb_courses_map.values()),
                active=tuple(tkb_data["active"]),
                current_tkb_rows=tkb_rows_out,
                scan_audit=ScanAudit(
                    source_mode=f"mybk_tkb_{audit_mode}",
                    read_only_verified=True,
                    allowed_requests=prog.allowed_requests,
                    blocked_requests=prog.blocked_requests,
                    scanned_at=datetime.now(UTC).isoformat(timespec="seconds"),
                    notes=tuple(tkb_notes),
                ),
            )

        # Stage 4: Scan DKMH (strictly read-only 8-endpoint allowlist)
        _emit_safe(
            "dkmh",
            56,
            "Đang kiểm tra các đợt đăng ký môn học gần nhất (HTTP chỉ đọc)...",
        )
        # Always refresh GET URL_DKMH after Stage 2/3 touched /app/ so Struts2 session is active.
        try:
            form_page_html = _ensure_dkmh_form()
        except HTTPError as exc:
            raise RuntimeError(_format_dkmh_http_error(URL_DKMH, exc)) from exc
        if (
            not _extract_real_hocky_ids(form_page_html)
            and initial_form_html
            and _extract_real_hocky_ids(initial_form_html)
        ):
            form_page_html = initial_form_html
        real_hocky_ids = _extract_real_hocky_ids(form_page_html)
        semester_map = parse_dkmh_semester_map(form_page_html)
        if not real_hocky_ids:
            try:
                st_home, url_home, home_html = http.get(URL_DKMH_HOME)
                if not _is_sso_login_response(url_home, home_html, st_home):
                    home_hk_ids = _extract_real_hocky_ids(home_html)
                    if home_hk_ids:
                        real_hocky_ids = home_hk_ids
                    for k_sem, v_hk in parse_dkmh_semester_map(home_html).items():
                        semester_map.setdefault(k_sem, v_hk)
            except (HTTPError, URLError, TimeoutError, OSError, ValueError):
                pass
        if not real_hocky_ids:
            logger.warning(
                "Full MyBK scan found no numeric hocKyId in DKMH HTML; falling back to default hocKyId=710."
            )
            hocky_ids = ["710"]
        else:
            hocky_ids = real_hocky_ids

        cache_hits_lock = threading.Lock()
        shared_cache_hits = [0]

        def _fetch_dots_for_hk(hk_id: str) -> list[dict[str, Any]]:
            # Always fetch per user session: dot list carries student-specific dotDKHocVienId & is_open.
            try:
                dot_html = _post_with_retry("getDanhSachDotDK.action", {"hocKyId": hk_id})
            except HTTPError as exc:
                raise RuntimeError(_format_dkmh_http_error("getDanhSachDotDK.action", exc)) from exc
            return parse_dkmh_dot_list_html(hk_id, dot_html)

        # Probe getDanhSachDotDK.action sequentially, breaking immediately once the newest open dot is found.
        probe_hk_ids = hocky_ids[:8]
        probed_hk_ids: list[str] = []
        all_dots: list[dict[str, Any]] = []
        for hk_id in probe_hk_ids:
            probed_hk_ids.append(hk_id)
            all_dots.extend(_fetch_dots_for_hk(hk_id))
            if target_dot_hint:
                if select_latest_dkmh_dot(all_dots, target_dot_hint) is not None:
                    break
            elif any(d.get("is_open") for d in all_dots) or (len(probed_hk_ids) >= 3 and all_dots):
                break

        chosen_dot = select_latest_dkmh_dot(
            all_dots, target_dot_hint, prefer_open=not bool(target_dot_hint)
        )
        if chosen_dot is None:
            if target_dot_hint and all_dots:
                avail_str = ", ".join(
                    dict.fromkeys(
                        d["dot_code"]
                        for d in sorted(all_dots, key=lambda x: x["sort_key"], reverse=True)
                    )
                )
                raise ValueError(
                    f"Không tìm thấy đợt '{target_dot_hint}'. Các đợt hiện có trên MyBK: {avail_str}."
                )
            diag_parts = [f"Đã kiểm tra {len(probed_hk_ids)} học kỳ trên MyBK DKMH"]
            if prog.blocked_urls:
                diag_parts.append(f"URL bị chặn: {', '.join(prog.blocked_urls[:4])}")
            diag_suffix = f" ({'; '.join(diag_parts)})"
            raise ValueError(
                f"Không tìm thấy đợt đăng ký môn học đang mở trên MyBK DKMH (đã giữ nguyên 0 lệnh ghi){diag_suffix}."
            )

        available_dots = tuple(
            dict.fromkeys(
                d["dot_code"] for d in sorted(all_dots, key=lambda x: x["sort_key"], reverse=True)
            )
        )
        selected_hk_id = str(chosen_dot["hoc_ky_id"])
        selected_dot_id = str(chosen_dot["dot_id"])
        selected_hv_id = str(chosen_dot["hv_id"])
        dot_dk_name = str(chosen_dot["dot_code"])
        term_code = str(chosen_dot["term_code"])

        _emit_safe(
            "dkmh",
            62,
            f"Phát hiện {len(available_dots)} đợt ĐK — đang đọc đợt mới nhất: {dot_dk_name}...",
        )
        # Layer 3 active-course cross-check: read complete registration list for active_term
        active_term_canon = _normalize_optional_term(tkb_data.get("active_term"))
        active_hk_id = semester_map.get(active_term_canon, "")
        if (
            active_term_canon
            and active_term_canon != term_code
            and active_hk_id
            and active_hk_id != selected_hk_id
        ):
            try:
                act_html = _post_with_retry("ketQuaDangKyView.action", {"hocKyId": active_hk_id})
                act_codes, act_courses = parse_dkmh_term_courses_html(act_html)
                for ac in act_codes:
                    if ac not in tkb_data["active"]:
                        tkb_data["active"].append(ac)
                for ac, (aname, atc) in act_courses.items():
                    prev_p = tkb_data["active_courses"].get(ac)
                    if prev_p is None or (prev_p[1] == 0 and atc > 0):
                        tkb_data["active_courses"][ac] = (aname or ac, atc)
            except (HTTPError, URLError, TimeoutError, OSError):
                pass

        # Stateful DKMH session setup (strictly sequential)
        try:
            _post_with_retry("ketQuaDangKyView.action", {"hocKyId": selected_hk_id})
        except HTTPError as exc:
            raise RuntimeError(_format_dkmh_http_error("ketQuaDangKyView.action", exc)) from exc
        reauth_ctx["hk_id"] = selected_hk_id
        try:
            lich_dk_html = _post_with_retry(
                "getLichDangKy.action",
                {"dotDKId": selected_dot_id, "dotDKHocVienId": selected_hv_id},
            )
        except (HTTPError, URLError, TimeoutError, OSError) as exc:
            logger.warning("MyBK getLichDangKy.action degraded to dot label fallback: %s", exc)
            lich_dk_html = ""
        dot_start, dot_end = parse_dkmh_schedule_window(lich_dk_html)
        if not dot_start and not dot_end:
            dot_start, dot_end = parse_dkmh_schedule_window(str(chosen_dot.get("label", "")))
        dot_is_open = bool(chosen_dot.get("is_open", False))
        dot_status_note = str(chosen_dot.get("reason") or "").strip()

        try:
            _post_with_retry("getDanhSachMonHocDangKy.action", {"dotDKId": selected_dot_id})
        except HTTPError as exc:
            raise RuntimeError(
                _format_dkmh_http_error("getDanhSachMonHocDangKy.action", exc)
            ) from exc
        reauth_ctx["dot_id"] = selected_dot_id
        try:
            ketqua_html = _post_with_retry("getKetQuaDangKy.action", {})
            registered_d1 = parse_dkmh_ketqua_html(ketqua_html)
        except HTTPError as exc:
            if not dot_is_open:
                logger.warning(
                    "MyBK getKetQuaDangKy.action HTTP %s on closed dot %s; degrading gracefully",
                    exc.code,
                    dot_dk_name,
                )
                registered_d1 = {}
            else:
                raise RuntimeError(_format_dkmh_http_error("getKetQuaDangKy.action", exc)) from exc

        repo_root = root_dir or Path.cwd()
        enrichment = facade_override(
            "hcmut_planner.mybk_scanner", "load_local_khmt_enrichment", load_local_khmt_enrichment
        )(repo_root)
        merged_protected_codes = tuple(dict.fromkeys((*quick_codes, *extra_codes)))
        enriched = _prepare_course_enrichment(
            ctdt_data=ctdt_data,
            tkb_data=tkb_data,
            registered_d1=registered_d1,
            enrichment=enrichment,
            protected_codes=merged_protected_codes,
            target_term=term_code,
        )
        courses_map: dict[str, WorkspaceCourse] = enriched["courses_map"]
        grades_map: dict[str, Grade] = enriched["grades_map"]
        active_set: set[str] = enriched["active_set"]
        standing = enriched["standing"]
        wanted_codes: set[str] = enriched["wanted_codes"]
        is_sparse_ctdt = bool(enriched["is_sparse_ctdt"])
        raw_auto_tctd = tuple(enriched.get("auto_tctd_codes") or ())
        active_auto_tctd: tuple[str, ...] = (
            (raw_auto_tctd[:3] if profile.degraded else raw_auto_tctd[:8])
            if (not is_quick_refresh and not quick_codes)
            else ()
        )
        target_codes = (
            wanted_codes | set(registered_d1) | set(merged_protected_codes) | set(active_auto_tctd)
        )

        # Resolve any wanted courses already indexed in shared public monHocId cache (0 prefix POST!)
        found_ids: dict[str, tuple[str, str, int]] = {}
        pre_resolved_codes: set[str] = set()
        for code in sorted(target_codes):
            hit_mh, cached_mh = _SHARED_MONHOC_ID_CACHE.get(
                ("monhoc_id", str(selected_dot_id), code.upper())
            )
            if hit_mh and isinstance(cached_mh, tuple) and len(cached_mh) == 3:
                found_ids[code] = (str(cached_mh[0]), str(cached_mh[1]), int(cached_mh[2]))
                pre_resolved_codes.add(code)
                with cache_hits_lock:
                    shared_cache_hits[0] += 1

        unknown_wanted = sorted(target_codes - pre_resolved_codes)
        adaptive_prefixes, prefix_expected = _build_adaptive_search_prefixes(unknown_wanted)
        protected_unknown = sorted(
            (set(registered_d1) | set(merged_protected_codes)) - pre_resolved_codes
        )
        protected_prefixes = [
            p for p in adaptive_prefixes if any(c.startswith(p) for c in protected_unknown)
        ]
        wanted_unknown = sorted(
            (wanted_codes - set(registered_d1) - set(merged_protected_codes)) - pre_resolved_codes
        )
        wanted_prefixes = [
            p for p in adaptive_prefixes if any(c.startswith(p) for c in wanted_unknown)
        ]
        if is_sparse_ctdt:
            raw_prefixes = list(enriched["search_prefixes"])
            search_prefixes: list[str] = list(
                dict.fromkeys(
                    [*protected_prefixes, *wanted_prefixes, *adaptive_prefixes, *raw_prefixes]
                )
            )[:60]
        else:
            search_prefixes = list(
                dict.fromkeys([*protected_prefixes, *wanted_prefixes, *adaptive_prefixes])
            )[:60]

        dkmh_cache_ttl = _dkmh_cache_ttl_seconds(quick=False)
        swr_stale_ttl = 300.0 if dkmh_cache_ttl > 0.0 else 0.0

        def _fetch_prefix(pref: str, *, bypass: bool = False) -> dict[str, tuple[str, str, int]]:
            parsed_map, from_cache = _SHARED_DKMH_CACHE.get_or_fetch(
                ("prefix", str(selected_dot_id), pref.upper()),
                lambda: _parse_dkmh_search_all_ids(
                    _post_with_retry(
                        "searchMonHocDangKy.action",
                        {"msmh": pref},
                        timeout=profile.section_timeout,
                    )
                ),
                ttl_seconds=dkmh_cache_ttl,
                stale_ttl_seconds=swr_stale_ttl,
                bypass_cache=bypass,
                sync_revalidate=True,
            )
            if from_cache:
                with cache_hits_lock:
                    shared_cache_hits[0] += 1
            for c_code, triple in parsed_map.items():
                _SHARED_MONHOC_ID_CACHE.put(
                    ("monhoc_id", str(selected_dot_id), c_code.upper()),
                    triple,
                    ttl_seconds=1800.0,
                )
            return parsed_map

        def _fetch_sections(
            code: str, mh_id: str, *, bypass: bool = False
        ) -> list[WorkspaceSection]:
            secs, from_cache = _SHARED_DKMH_CACHE.get_or_fetch(
                ("course", str(selected_dot_id), code.upper()),
                lambda: _scrub_sections_for_shared_cache(
                    parse_dkmh_sections_html(
                        code,
                        _post_with_retry(
                            "getThongTinNhomLopMonHoc.action",
                            {"monHocId": mh_id},
                            timeout=profile.section_timeout,
                        ),
                    )
                ),
                ttl_seconds=dkmh_cache_ttl,
                stale_ttl_seconds=swr_stale_ttl,
                negative_ttl_seconds=0.0,
                bypass_cache=bypass,
                sync_revalidate=True,
            )
            if from_cache:
                with cache_hits_lock:
                    shared_cache_hits[0] += 1
            elif on_public_seats is not None and secs:
                pub_term = str(dot_dk_name or "").split("_", 1)[0] or (
                    existing_workspace.term if existing_workspace is not None else ""
                )
                try:
                    on_public_seats(
                        str(selected_dot_id),
                        pub_term,
                        code.upper(),
                        tuple(secs),
                    )
                except Exception:
                    logger.debug("Passive on_public_seats hook failed for %s", code, exc_info=True)
            return secs

        _emit_safe(
            "dkmh_search",
            68,
            (
                f"MyBK đang chậm/quá tải — quét tuần tự {dot_dk_name} ({len(search_prefixes)} nhóm mã)..."
                if profile.degraded
                else f"Đang tìm danh sách môn mở lớp trong {dot_dk_name} ({len(search_prefixes)} nhóm mã)..."
            ),
        )

        # Stage 5: Single persistent warm-TLS producer–consumer pipeline
        sections_by_code: dict[str, list[WorkspaceSection]] = {}
        scheduled_courses: set[str] = set()
        failed_codes: set[str] = set()
        searched_prefixes: set[str] = set(search_prefixes)
        attempted_ops = 0
        failed_ops = 0
        completed_courses = 0
        est_total_courses = max(1, len(target_codes))

        if workers > 1 and (len(search_prefixes) + len(pre_resolved_codes)) > 1:
            prefix_hits_count = 0
            pass1_prefix_failed_ops = 0
            pass1_failed_prefixes: list[str] = []
            pass1_failed_courses: list[str] = []
            with ThreadPoolExecutor(max_workers=workers) as pool:
                pending: dict[Future[Any], tuple[str, str]] = {}
                prefix_inflight = 0
                sparse_submitted = False

                # Immediately launch section fetches for courses already resolved in monHocId cache!
                for code in sorted(pre_resolved_codes):
                    scheduled_courses.add(code)
                    attempted_ops += 1
                    pending[pool.submit(_fetch_sections, code, found_ids[code][0])] = (
                        "course",
                        code,
                    )

                for pref in search_prefixes:
                    attempted_ops += 1
                    prefix_inflight += 1
                    pending[pool.submit(_fetch_prefix, pref)] = ("prefix", pref)

                while pending:
                    done_futs, _ = wait(pending, return_when=FIRST_COMPLETED)
                    for fut in done_futs:
                        kind, key_str = pending.pop(fut)
                        if kind in {"prefix", "fallback_prefix"}:
                            prefix_inflight -= 1
                            try:
                                parsed_map = fut.result()
                            except ValueError as exc:
                                if "SESSION_EXPIRED" in str(exc):
                                    for rem_f in pending:
                                        rem_f.cancel()
                                    raise
                                failed_ops += 1
                                pass1_prefix_failed_ops += 1
                                pass1_failed_prefixes.append(key_str)
                                for exp_c in prefix_expected.get(key_str, ()):
                                    if exp_c not in scheduled_courses:
                                        failed_codes.add(exp_c)
                                continue
                            except (HTTPError, URLError, TimeoutError, OSError):
                                failed_ops += 1
                                pass1_prefix_failed_ops += 1
                                pass1_failed_prefixes.append(key_str)
                                for exp_c in prefix_expected.get(key_str, ()):
                                    if exp_c not in scheduled_courses:
                                        failed_codes.add(exp_c)
                                continue

                            prefix_hits_count += len(parsed_map)
                            found_ids.update(parsed_map)

                            # Stream newly discovered target courses into the SAME warm pool immediately!
                            for c_code, triple in parsed_map.items():
                                if c_code in target_codes and c_code not in scheduled_courses:
                                    scheduled_courses.add(c_code)
                                    attempted_ops += 1
                                    pending[pool.submit(_fetch_sections, c_code, triple[0])] = (
                                        "course",
                                        c_code,
                                    )

                            # Adaptive 3->4 and 4->5/exact-6 fallback when MyBK search truncates rows
                            for sub_p, sub_expected in _compute_truncation_subprefixes(
                                key_str,
                                parsed_map,
                                prefix_expected.get(key_str, ()),
                                found_ids,
                                searched_prefixes,
                            ):
                                searched_prefixes.add(sub_p)
                                prefix_expected[sub_p] = sub_expected
                                attempted_ops += 1
                                prefix_inflight += 1
                                pending[pool.submit(_fetch_prefix, sub_p)] = (
                                    "fallback_prefix",
                                    sub_p,
                                )
                        else:
                            try:
                                sections_by_code[key_str] = fut.result()
                            except ValueError as exc:
                                if "SESSION_EXPIRED" in str(exc):
                                    for rem_f in pending:
                                        rem_f.cancel()
                                    raise
                                failed_ops += 1
                                failed_codes.add(key_str)
                                pass1_failed_courses.append(key_str)
                                continue
                            except (HTTPError, URLError, TimeoutError, OSError):
                                failed_ops += 1
                                failed_codes.add(key_str)
                                pass1_failed_courses.append(key_str)
                                continue
                            completed_courses += 1
                            denom = max(est_total_courses, len(scheduled_courses))
                            pct = 74 + int(20 * min(completed_courses, denom) / denom)
                            _emit_safe(
                                "dkmh_sections",
                                pct,
                                f"Đang quét lịch lớp {key_str} ({completed_courses}/{len(scheduled_courses)})...",
                            )

                    # Once all prefixes complete on sparse CTĐT, stream extra_open[:45] on the SAME pool
                    if is_sparse_ctdt and prefix_inflight == 0 and not sparse_submitted:
                        sparse_submitted = True
                        extra_open = [
                            c
                            for c in sorted(found_ids)
                            if c not in wanted_codes
                            and c not in registered_d1
                            and c not in active_set
                            and c not in grades_map
                            and not (
                                re.fullmatch(r"[A-Z]{2}4\d{3}", c) and standing.projected_tctl < 80
                            )
                        ]
                        for c_extra in extra_open[:45]:
                            if c_extra not in scheduled_courses:
                                scheduled_courses.add(c_extra)
                                attempted_ops += 1
                                pending[
                                    pool.submit(_fetch_sections, c_extra, found_ids[c_extra][0])
                                ] = ("course", c_extra)

            if (
                search_prefixes
                and prefix_hits_count == 0
                and pass1_prefix_failed_ops < len(search_prefixes)
            ):
                # Contention fallback: re-establish Struts2 DKMH state and retry sequentially.
                pass1_prefix_failed = pass1_prefix_failed_ops
                reprime_ok = True
                try:
                    _ensure_dkmh_form()
                    _post_with_retry("ketQuaDangKyView.action", {"hocKyId": selected_hk_id})
                    _post_with_retry("getDanhSachMonHocDangKy.action", {"dotDKId": selected_dot_id})
                except ValueError as exc:
                    if "SESSION_EXPIRED" in str(exc):
                        raise
                    reprime_ok = False
                except (HTTPError, URLError, TimeoutError, OSError):
                    reprime_ok = False
                if reprime_ok:
                    retry_p_queue = list(search_prefixes)
                    retry_searched = set(search_prefixes)
                    retry_hits_count = 0
                    while retry_p_queue:
                        pref = retry_p_queue.pop(0)
                        attempted_ops += 1
                        try:
                            parsed_map = _fetch_prefix(pref, bypass=True)
                        except ValueError as exc:
                            if "SESSION_EXPIRED" in str(exc):
                                raise
                            failed_ops += 1
                            for exp_c in prefix_expected.get(pref, ()):
                                if exp_c not in scheduled_courses:
                                    failed_codes.add(exp_c)
                            continue
                        except (HTTPError, URLError, TimeoutError, OSError):
                            failed_ops += 1
                            for exp_c in prefix_expected.get(pref, ()):
                                if exp_c not in scheduled_courses:
                                    failed_codes.add(exp_c)
                            continue
                        retry_hits_count += len(parsed_map)
                        for exp_c in prefix_expected.get(pref, ()):
                            failed_codes.discard(exp_c)
                        found_ids.update(parsed_map)
                        for sub_p, sub_expected in _compute_truncation_subprefixes(
                            pref,
                            parsed_map,
                            prefix_expected.get(pref, ()),
                            found_ids,
                            retry_searched,
                        ):
                            retry_searched.add(sub_p)
                            searched_prefixes.add(sub_p)
                            prefix_expected[sub_p] = sub_expected
                            retry_p_queue.append(sub_p)
                    if retry_hits_count > 0 and pass1_prefix_failed > 0:
                        failed_ops = max(0, failed_ops - pass1_prefix_failed)
                        attempted_ops = max(1, attempted_ops - len(search_prefixes))
                    retry_targets = {c for c in found_ids if c in target_codes}
                    if is_sparse_ctdt:
                        extra_open_retry = [
                            c
                            for c in sorted(found_ids)
                            if c not in wanted_codes
                            and c not in registered_d1
                            and c not in active_set
                            and c not in grades_map
                            and not (
                                re.fullmatch(r"[A-Z]{2}4\d{3}", c) and standing.projected_tctl < 80
                            )
                        ]
                        retry_targets.update(extra_open_retry[:45])
                    retry_codes = sorted(c for c in retry_targets if c not in sections_by_code)
                    for idx_r, code in enumerate(retry_codes, 1):
                        _emit_safe(
                            "dkmh_sections",
                            74 + int(20 * idx_r / max(1, len(retry_codes))),
                            f"Đang quét lịch lớp {code} ({idx_r}/{len(retry_codes)})...",
                        )
                        scheduled_courses.add(code)
                        attempted_ops += 1
                        try:
                            sections_by_code[code] = _fetch_sections(code, found_ids[code][0])
                            failed_codes.discard(code)
                        except ValueError as exc:
                            if "SESSION_EXPIRED" in str(exc):
                                raise
                            failed_ops += 1
                            failed_codes.add(code)
                        except (HTTPError, URLError, TimeoutError, OSError):
                            failed_ops += 1
                            failed_codes.add(code)
            elif (
                (pass1_failed_prefixes or pass1_failed_courses)
                and attempted_ops > 0
                and (failed_ops / attempted_ops) < 0.5
            ):
                # Bounded sequential recovery pass for partial Pass-1 prefix/section failures
                reprime_ok = True
                try:
                    _ensure_dkmh_form()
                    _post_with_retry("ketQuaDangKyView.action", {"hocKyId": selected_hk_id})
                    _post_with_retry("getDanhSachMonHocDangKy.action", {"dotDKId": selected_dot_id})
                except ValueError as exc:
                    if "SESSION_EXPIRED" in str(exc):
                        raise
                    reprime_ok = False
                except (HTTPError, URLError, TimeoutError, OSError):
                    reprime_ok = False
                if reprime_ok:
                    recovered_courses: list[str] = []
                    partial_p_queue = list(dict.fromkeys(pass1_failed_prefixes))[:6]
                    while partial_p_queue:
                        pref = partial_p_queue.pop(0)
                        try:
                            parsed_map = _fetch_prefix(pref, bypass=True)
                        except ValueError as exc:
                            if "SESSION_EXPIRED" in str(exc):
                                raise
                            continue
                        except (HTTPError, URLError, TimeoutError, OSError):
                            continue
                        failed_ops = max(0, failed_ops - 1)
                        is_trunc_p = len(parsed_map) >= 35
                        for exp_c in prefix_expected.get(pref, ()):
                            if (not is_trunc_p) or (exp_c in parsed_map):
                                failed_codes.discard(exp_c)
                        found_ids.update(parsed_map)
                        for c_code in parsed_map:
                            if c_code in target_codes and c_code not in sections_by_code:
                                recovered_courses.append(c_code)
                        for sub_p, sub_expected in _compute_truncation_subprefixes(
                            pref,
                            parsed_map,
                            prefix_expected.get(pref, ()),
                            found_ids,
                            searched_prefixes,
                        ):
                            searched_prefixes.add(sub_p)
                            prefix_expected[sub_p] = sub_expected
                            if len(partial_p_queue) < 6:
                                partial_p_queue.append(sub_p)
                    partial_c_queue = list(
                        dict.fromkeys([*pass1_failed_courses, *recovered_courses])
                    )[:10]
                    for code in partial_c_queue:
                        if code in sections_by_code or code not in found_ids:
                            continue
                        was_failed_before = code in failed_codes
                        scheduled_courses.add(code)
                        try:
                            sections_by_code[code] = _fetch_sections(
                                code, found_ids[code][0], bypass=True
                            )
                            failed_codes.discard(code)
                            if was_failed_before:
                                failed_ops = max(0, failed_ops - 1)
                        except ValueError as exc:
                            if "SESSION_EXPIRED" in str(exc):
                                raise
                            if not was_failed_before:
                                failed_codes.add(code)
                        except (HTTPError, URLError, TimeoutError, OSError):
                            if not was_failed_before:
                                failed_codes.add(code)
        else:
            p_queue = list(search_prefixes)
            while p_queue:
                pref = p_queue.pop(0)
                attempted_ops += 1
                try:
                    parsed_map = _fetch_prefix(pref)
                except ValueError as exc:
                    if "SESSION_EXPIRED" in str(exc):
                        raise
                    failed_ops += 1
                    failed_codes.update(prefix_expected.get(pref, ()))
                    continue
                except (HTTPError, URLError, TimeoutError, OSError):
                    failed_ops += 1
                    failed_codes.update(prefix_expected.get(pref, ()))
                    continue
                found_ids.update(parsed_map)
                for sub_p, sub_expected in _compute_truncation_subprefixes(
                    pref,
                    parsed_map,
                    prefix_expected.get(pref, ()),
                    found_ids,
                    searched_prefixes,
                ):
                    searched_prefixes.add(sub_p)
                    prefix_expected[sub_p] = sub_expected
                    p_queue.append(sub_p)

            if is_sparse_ctdt:
                extra_open = [
                    c
                    for c in sorted(found_ids)
                    if c not in wanted_codes
                    and c not in registered_d1
                    and c not in active_set
                    and c not in grades_map
                    and not (re.fullmatch(r"[A-Z]{2}4\d{3}", c) and standing.projected_tctl < 80)
                ]
                seq_to_fetch = sorted(
                    {
                        *(c for c in found_ids if c in target_codes),
                        *extra_open[:45],
                    }
                )
            else:
                seq_to_fetch = sorted(c for c in found_ids if c in target_codes)

            total_fetch = max(1, len(seq_to_fetch))
            for idx_f, code in enumerate(seq_to_fetch, 1):
                pct = 74 + int(20 * idx_f / total_fetch)
                _emit_safe(
                    "dkmh_sections",
                    pct,
                    f"Đang quét lịch lớp {code} ({idx_f}/{len(seq_to_fetch)})...",
                )
                scheduled_courses.add(code)
                attempted_ops += 1
                mh_id, _, _ = found_ids[code]
                try:
                    sections_by_code[code] = _fetch_sections(code, mh_id)
                except ValueError as exc:
                    if "SESSION_EXPIRED" in str(exc):
                        raise
                    failed_ops += 1
                    failed_codes.add(code)
                except (HTTPError, URLError, TimeoutError, OSError):
                    failed_ops += 1
                    failed_codes.add(code)

        # Exact-code rescue for critical D1 or manually added extra courses missed by prefix search
        if attempted_ops <= 0 or (failed_ops / attempted_ops) < 0.5:
            critical_d1_missing = sorted(
                c for c in registered_d1 if c not in found_ids and c not in searched_prefixes
            )
            critical_extra_missing = (
                sorted(
                    c
                    for c in merged_protected_codes
                    if c not in found_ids
                    and c not in searched_prefixes
                    and c not in critical_d1_missing
                )
                if found_ids
                else []
            )
            rescue_codes = [*critical_d1_missing, *critical_extra_missing][:12]
            if rescue_codes:
                if critical_d1_missing:
                    try:
                        _ensure_dkmh_form()
                        _post_with_retry("ketQuaDangKyView.action", {"hocKyId": selected_hk_id})
                        _post_with_retry(
                            "getDanhSachMonHocDangKy.action", {"dotDKId": selected_dot_id}
                        )
                    except ValueError as exc:
                        if "SESSION_EXPIRED" in str(exc):
                            raise
                    except (HTTPError, URLError, TimeoutError, OSError):
                        pass
                for code in rescue_codes:
                    searched_prefixes.add(code)
                    try:
                        parsed_map = _fetch_prefix(code, bypass=True)
                    except ValueError as exc:
                        if "SESSION_EXPIRED" in str(exc):
                            raise
                        continue
                    except (HTTPError, URLError, TimeoutError, OSError):
                        continue
                    found_ids.update(parsed_map)
                    if code in found_ids and code not in sections_by_code:
                        failed_codes.discard(code)
                        scheduled_courses.add(code)
                        try:
                            sections_by_code[code] = _fetch_sections(
                                code, found_ids[code][0], bypass=True
                            )
                        except ValueError as exc:
                            if "SESSION_EXPIRED" in str(exc):
                                raise
                            failed_codes.add(code)
                        except (HTTPError, URLError, TimeoutError, OSError):
                            failed_codes.add(code)

        if attempted_ops > 0 and (failed_ops / attempted_ops) >= 0.5:
            raise RuntimeError(
                f"MyBK DKMH phản hồi lỗi quá nhiều ({failed_ops}/{attempted_ops} truy vấn thất bại). Vui lòng thử lại."
            )

        if failed_codes:
            prog.partial_failed_codes = sorted(failed_codes)

        to_fetch = sorted(scheduled_courses)
        raw_auto_sk = tuple(enriched.get("auto_sk_codes") or ())
        active_auto_discovered_only = (
            (set(active_auto_tctd) | set(raw_auto_sk))
            - set(registered_d1)
            - set(merged_protected_codes)
        )
        missing_fetched_codes = [
            code
            for code in to_fetch
            if code in found_ids
            and code not in courses_map
            and (code not in active_auto_discovered_only or bool(sections_by_code.get(code)))
        ]
        if missing_fetched_codes:
            shared_courses = load_shared_courses()
            for code in missing_fetched_codes:
                _, name_c, tc_c = found_ids[code]
                courses_map[code] = _build_dkmh_workspace_course(
                    code, name_c, tc_c, shared_courses, outside_ctdt=True
                )

        all_sections: list[WorkspaceSection] = []
        for code in sorted(sections_by_code):
            all_sections.extend(sections_by_code[code])

        if (
            dot_is_open
            and not all_sections
            and attempted_ops > 0
            and (failed_ops > 0 or (len(target_codes) >= 3 and not found_ids))
        ):
            raise RuntimeError(
                f"MyBK DKMH không trả về nhóm lớp nào trong đợt {dot_dk_name} "
                "(máy chủ có thể đang quá tải hoặc phiên tạm nghẽn). "
                "Dữ liệu cũ vẫn được giữ nguyên — hãy thử quét lại sau vài giây."
            )

        lag_mode_note = (
            f"Chế độ chống nghẽn MyBK: tự chuyển sang 1 luồng tuần tự (chờ tối đa {int(profile.section_timeout)}s/truy vấn)."
            if profile.degraded
            else ""
        )

        _snapshot_cookies()
        ws = _finalize_workspace_from_scan(
            ctdt_data=ctdt_data,
            tkb_data=tkb_data,
            enriched=enriched,
            registered_d1=registered_d1,
            all_sections=all_sections,
            to_fetch_count=len(to_fetch),
            term_code=term_code,
            dot_dk_name=dot_dk_name,
            available_dots=available_dots,
            dot_start=dot_start,
            dot_end=dot_end,
            dot_is_open=dot_is_open,
            dot_status_note=dot_status_note,
            prog=prog,
            audit_mode=audit_mode,
            app_diag_note=app_diag_note,
            shared_cache_hits=shared_cache_hits[0],
            lag_mode_note=lag_mode_note,
        )
        _emit_safe("done", 100, f"Quét hoàn tất {dot_dk_name}: {len(all_sections)} nhóm lớp.")
        return ws
    finally:
        username = ""
        password = ""
        if owns_client:
            http.close()


def scan_mybk_readonly(
    *,
    mode: Literal["credentials", "interactive", "session"],
    username: str = "",
    password: str = "",
    headless: bool = True,
    root_dir: Path | None = None,
    target_dot_hint: str = "",
    only_codes: tuple[str, ...] = (),
    extra_codes: tuple[str, ...] = (),
    existing_workspace: WorkspaceData | None = None,
    storage_state: dict[str, Any] | None = None,
    session_out: dict[str, Any] | None = None,
    progress_cb: Callable[[ScanProgress], None] | None = None,
    timeout_seconds: int = 180,
    tkb_only: bool = False,
    cached_ctdt_tkb: tuple[dict[str, Any], dict[str, Any], str] | None = None,
    ctdt_tkb_out: dict[str, Any] | None = None,
    mybk_health: str = "",
    on_public_seats: Callable[[str, str, str, tuple[WorkspaceSection, ...]], None] | None = None,
) -> WorkspaceData:
    """Log into MyBK (pure-HTTP RAM creds/session, or interactive Edge login + pure-HTTP scan)."""
    _ = headless  # Kept for backwards-compatible signature; credentials/session use 0 Chromium.
    prog = ScanProgress()
    quick_codes = tuple(
        dict.fromkeys(
            c.strip().upper()
            for c in only_codes
            if isinstance(c, str) and _COURSE_CODE_RE.fullmatch(c.strip().upper())
        )
    )
    extra_codes_norm = tuple(
        dict.fromkeys(
            c.strip().upper()
            for c in extra_codes
            if isinstance(c, str) and _COURSE_CODE_RE.fullmatch(c.strip().upper())
        )
    )
    is_quick_refresh = bool((not tkb_only) and quick_codes and existing_workspace is not None)

    def _emit(stage: str, pct: int, msg: str) -> None:
        prog.stage = stage
        prog.percent = pct
        prog.message = msg
        if progress_cb is not None:
            progress_cb(prog)

    if mode == "credentials" and (not username.strip() or not password):
        raise ValueError("Vui lòng nhập đầy đủ tài khoản và mật khẩu MyBK.")

    try:
        if (
            not tkb_only
            and mode == "session"
            and is_quick_refresh
            and storage_state
            and existing_workspace is not None
        ):
            merged_quick_codes = tuple(dict.fromkeys((*quick_codes, *extra_codes_norm)))
            return _quick_refresh_dkmh_via_http(
                quick_codes=merged_quick_codes,
                existing_workspace=existing_workspace,
                storage_state=storage_state,
                target_dot_hint=target_dot_hint,
                session_out=session_out,
                prog=prog,
                emit=_emit,
                mybk_health=mybk_health,
                on_public_seats=on_public_seats,
            )

        if mode == "interactive":
            captured_state = _interactive_login_via_edge(
                storage_state=storage_state,
                session_out=session_out,
                prog=prog,
                emit=_emit,
                timeout_seconds=timeout_seconds,
                tkb_only=tkb_only,
            )
            return _scan_mybk_via_http(
                mode="session",
                audit_mode="interactive",
                root_dir=root_dir,
                target_dot_hint=target_dot_hint,
                quick_codes=quick_codes,
                extra_codes=extra_codes_norm,
                is_quick_refresh=is_quick_refresh,
                existing_workspace=existing_workspace,
                storage_state=captured_state,
                session_out=session_out,
                prog=prog,
                emit=_emit,
                tkb_only=tkb_only,
                cached_ctdt_tkb=cached_ctdt_tkb,
                ctdt_tkb_out=ctdt_tkb_out,
                mybk_health=mybk_health,
                on_public_seats=on_public_seats,
            )

        return _scan_mybk_via_http(
            mode=mode,
            audit_mode=mode,
            username=username,
            password=password,
            root_dir=root_dir,
            target_dot_hint=target_dot_hint,
            quick_codes=quick_codes,
            extra_codes=extra_codes_norm,
            is_quick_refresh=is_quick_refresh,
            existing_workspace=existing_workspace,
            storage_state=storage_state,
            session_out=session_out,
            prog=prog,
            emit=_emit,
            tkb_only=tkb_only,
            cached_ctdt_tkb=cached_ctdt_tkb,
            ctdt_tkb_out=ctdt_tkb_out,
            mybk_health=mybk_health,
            on_public_seats=on_public_seats,
        )
    except Exception:
        if progress_cb is not None:
            progress_cb(prog)
        raise
    finally:
        # Ensure credentials are never retained even if an exception occurs.
        username = ""
        password = ""


def quick_fetch_extra_courses_via_http(
    existing_workspace: WorkspaceData,
    extra_codes: Iterable[str],
    *,
    storage_state: dict[str, Any] | None = None,
    session: dict[str, Any] | None = None,
    username: str = "",
    password: str = "",
    target_dot_hint: str = "",
    dot_dk_id: str = "",
    session_out: dict[str, Any] | None = None,
    progress_cb: Callable[[ScanProgress], None] | None = None,
    client: _ReadOnlyHttpClient | None = None,
    mybk_health: str = "",
    on_public_seats: Callable[[str, str, str, tuple[WorkspaceSection, ...]], None] | None = None,
) -> WorkspaceData:
    """Fetch 1-10 extra DKMH courses over pure-HTTP read-only endpoints without rescanning CTĐT/TKB/grades.

    Preserves all existing courses and all sections for courses outside ``extra_codes``,
    and tags newly discovered non-CTĐT courses with ``outside_ctdt=True`` and
    ``canonical_category="free_elective"`` (or ``"foreign_lang"`` for ``LA*``).
    """
    cleaned_codes = tuple(
        dict.fromkeys(
            c.strip().upper()
            for c in extra_codes
            if isinstance(c, str) and _COURSE_CODE_RE.fullmatch(c.strip().upper())
        )
    )[:10]
    if not cleaned_codes:
        raise ValueError("Vui lòng chọn ít nhất 1 mã học phần hợp lệ (VD: IM1003).")

    eff_storage = storage_state if storage_state is not None else session
    eff_dot_hint = (target_dot_hint or dot_dk_id or "").strip()
    prog = ScanProgress()

    def _emit(stage: str, pct: int, msg: str) -> None:
        prog.stage = stage
        prog.percent = pct
        prog.message = msg
        if progress_cb is not None:
            progress_cb(prog)

    try:
        if client is not None or has_valid_mybk_cookies(eff_storage):
            return _quick_refresh_dkmh_via_http(
                quick_codes=cleaned_codes,
                existing_workspace=existing_workspace,
                storage_state=eff_storage,
                target_dot_hint=eff_dot_hint,
                session_out=session_out,
                prog=prog,
                emit=_emit,
                client=client,
                audit_mode="session",
                mybk_health=mybk_health,
                on_public_seats=on_public_seats,
            )
        if username.strip() and password:
            return _scan_mybk_via_http(
                mode="credentials",
                audit_mode="credentials",
                username=username,
                password=password,
                target_dot_hint=eff_dot_hint,
                quick_codes=cleaned_codes,
                is_quick_refresh=True,
                existing_workspace=existing_workspace,
                storage_state=eff_storage,
                session_out=session_out,
                prog=prog,
                emit=_emit,
                mybk_health=mybk_health,
                on_public_seats=on_public_seats,
            )
        raise ValueError(_SESSION_EXPIRED_MSG)
    except Exception:
        if progress_cb is not None:
            progress_cb(prog)
        raise
    finally:
        username = ""
        password = ""

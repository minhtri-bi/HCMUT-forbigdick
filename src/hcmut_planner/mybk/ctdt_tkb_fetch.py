"""CTĐT and TKB read-only HTTP acquisition."""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any, Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit

from ..domain.models import Grade, WorkspaceCourse
from .http_client import (
    _TRANSIENT_HTTP_CODES,
    ScanProgress,
    _cas_login_via_http,
    _extract_hid_token,
    _is_sso_login_response,
    _post_mybk_api_json,
    _ReadOnlyHttpClient,
)
from .parsers import (
    _extract_student_name_from_info,
    _extract_student_profile_from_info,
    _extract_tables_from_html,
    _is_ctdt_sentinel_row,
    _merge_best_grade,
    _ranked_semesters_from_api,
    parse_mybk_ctdt_api_json,
    parse_mybk_ctdt_tables,
    parse_mybk_schedule_api_json,
    parse_mybk_tkb_tables,
)
from .security import (
    _SESSION_EXPIRED_MSG,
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
    URL_TKB,
)

logger = logging.getLogger(__name__)


class CasLoginFn(Protocol):
    def __call__(
        self, http: _ReadOnlyHttpClient, *, username: str, password: str, service_url: str
    ) -> tuple[int, str, str]: ...


@dataclass(frozen=True, slots=True)
class CtdtTkbFetchDeps:
    cas_login: CasLoginFn


def fetch_ctdt_and_tkb_via_http(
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
    deps: CtdtTkbFetchDeps | None = None,
) -> tuple[dict[str, Any], dict[str, Any], str]:
    """Fetch MyBK CTĐT and TKB via pure HTTP (Layer A: JSON API; Layer B: HTML fallback)."""
    deps = deps or CtdtTkbFetchDeps(cas_login=_cas_login_via_http)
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
                    st_app, url_app, html_app = deps.cas_login(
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
                                st_d, url_d, html_d = deps.cas_login(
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
                                st_d, url_d, html_d = deps.cas_login(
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
                        "billing_program": ctdt_data.get("billing_program")
                        or parsed_html_ctdt.get("billing_program", ""),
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

    # Only the session runner may reuse this identity for the student's exam feed.
    if student_code:
        tkb_data["_exam_student_code"] = student_code
    diag_note = (
        f"MyBK /app/: path={app_landing_path}, token={'ok' if hid_token else 'none'}, "
        f"info={info_status}, mssv={'ok' if student_code else 'none'}, "
        f"ctdt_info={ctdt_info_status}, ctdt={len(ctdt_data['courses'])}({ctdt_rows_status}), "
        f"grades={len(ctdt_data['grades'])}({grades_status}), "
        f"terms={terms_count}({terms_status}), tkb={len(tkb_data['tkb_rows'])}"
    )
    return ctdt_data, tkb_data, diag_note

"""RFC 5545 .ics calendar formatter, Google Calendar URL/payload builder & export bundle (Layer 3).

MIT License Attribution:
    RRULE/EXDATE/VTIMEZONE formatting and calendar event assembly are adapted from
    ``bkalendar/core`` (Copyright (c) 2022 BKalendar, MIT License).

No third-party Google API keys or OAuth client IDs are embedded in this module.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal
from urllib.parse import urlencode

from ..domain.calendar_math import (
    _HCM_TZ,
    ASIA_HO_CHI_MINH,
    _find_index0_and_week1,
    _find_monday_of_index0,
    _is_row_unresolvable,
    _is_synthetic_relative_row,
    _weeks_list_to_indexed_tuple,
    date_of_index,
    format_hcm_ical,
    format_hcm_iso,
    format_semester_label,
    format_utc_ical,
    parse_vn_datetime,
    parse_week_pipe_string,
    period_to_hm,
    resolve_start_monday_utc,
)
from ..domain.models import ExamEvent, TkbCalendarRow
from ..domain.schedule import busy_slot_week_set

URL_DKMH_FORM = "https://mybk.hcmut.edu.vn/dkmh/dangKyMonHocForm.action"

# Google Calendar 11-color event palette ("1".."11") used by BKalendar rainbow mode.
BKALENDAR_COLOR_IDS: tuple[str, ...] = (
    "1",
    "2",
    "3",
    "4",
    "5",
    "6",
    "7",
    "8",
    "9",
    "10",
    "11",
)
_MONO_COLOR_ID = "9"  # Blueberry (BK Blue)
_DKMH_REMINDER_COLOR_ID = "11"  # Tomato (high-priority deadline)
_CUSTOM_COLOR_TO_GCAL_ID: dict[str, str] = {
    "violet": "3",
    "emerald": "10",
    "amber": "5",
    "rose": "11",
    "cobalt": "9",
    "slate": "8",
}

_ICAL_CONTROL_AND_UNICODE_LB_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\x85\u2028\u2029]+")
_ICAL_RECURRENCE_LINE_RE = re.compile(
    r"^(?:RRULE|EXDATE)(?:;[A-Za-z0-9_-]+=[^:;\r\n]+)*:[^\r\n]+\Z"
)


def rows_from_selected_plan(plan: dict[str, Any], term: str = "") -> list[TkbCalendarRow]:
    """Convert a solved plan's ``day_schedule`` slots into ``TkbCalendarRow`` items."""
    day_schedule = plan.get("day_schedule")
    if not isinstance(day_schedule, dict):
        return []
    rows: list[TkbCalendarRow] = []
    seen_keys: set[tuple[Any, ...]] = set()
    for day_key in sorted(day_schedule.keys(), key=lambda x: int(x) if str(x).isdigit() else 99):
        items = day_schedule.get(day_key)
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            code = str(item.get("code") or "").strip().upper()
            if not code:
                continue
            day_val = int(item.get("day") or (int(day_key) if str(day_key).isdigit() else 2))
            if not (2 <= day_val <= 8):
                continue
            st_p = int(item.get("start") or 2)
            en_p = int(item.get("end") or st_p)
            start_hm, end_hm = period_to_hm(st_p, en_p)

            weeks_raw = str(item.get("weeks") or "").strip()
            weeks_tuple: tuple[int | None, ...] = ()
            if "|" in weeks_raw:
                weeks_tuple = parse_week_pipe_string(weeks_raw, semester=term or None)
            if not weeks_tuple or all(w is None for w in weeks_tuple):
                wl = item.get("week_list")
                if isinstance(wl, list) and wl:
                    weeks_tuple = _weeks_list_to_indexed_tuple(
                        [int(w) for w in wl if isinstance(w, int)],
                        semester=term or None,
                    )
            if (not weeks_tuple or all(w is None for w in weeks_tuple)) and weeks_raw:
                weeks_tuple = parse_week_pipe_string(weeks_raw, semester=term or None)
            if not weeks_tuple or all(w is None for w in weeks_tuple):
                weeks_tuple = tuple(range(1, 16))

            row = TkbCalendarRow(
                semester=term,
                code=code,
                name=str(item.get("name") or code),
                credits=max(0, min(30, int(item.get("credits") or 0))),
                group=str(item.get("group") or ""),
                weekday=day_val,
                start_hm=start_hm,
                end_hm=end_hm,
                periods=f"{st_p}-{en_p}",
                room=str(item.get("room") or ""),
                campus=str(item.get("campus") or ""),
                weeks=weeks_tuple,
            )
            key = (row.code, row.group, row.weekday, row.start_hm, row.end_hm, row.room, row.weeks)
            if key not in seen_keys:
                seen_keys.add(key)
                rows.append(row)
    return rows


def _build_recurrence_lines(
    row: TkbCalendarRow,
    start_monday_utc: datetime,
) -> tuple[int, list[str], int]:
    """Build RFC 5545 RRULE + EXDATE lines (port of BKalendar ``icalRrule``).

    Returns ``(first_active_idx, recurrence_lines, excluded_holiday_weeks_count)``.
    """
    active_indices = [i for i, w in enumerate(row.weeks) if w is not None]
    if not active_indices:
        return 0, [], 0
    first_idx = active_indices[0]
    last_idx = active_indices[-1]
    if first_idx == last_idx:
        return first_idx, [], 0

    until_utc = format_utc_ical(
        date_of_index(last_idx, row.start_hm, start_monday_utc, row.weekday)
    )
    recurrence: list[str] = [f"RRULE:FREQ=WEEKLY;UNTIL={until_utc}"]

    excluded_indices = [i for i in range(first_idx, last_idx + 1) if row.weeks[i] is None]
    if excluded_indices:
        exdates = ",".join(
            format_hcm_ical(date_of_index(ex_i, row.start_hm, start_monday_utc, row.weekday))
            for ex_i in excluded_indices
        )
        recurrence.append(f"EXDATE;TZID={ASIA_HO_CHI_MINH}:{exdates}")
    return first_idx, recurrence, len(excluded_indices)


def build_google_calendar_template_url(
    *,
    summary: str,
    start_dt: datetime,
    end_dt: datetime,
    location: str = "",
    description: str = "",
    rrule: str = "",
) -> str:
    """Build a 1-click Google Calendar web TEMPLATE URL (requires zero OAuth)."""
    params: dict[str, str] = {
        "action": "TEMPLATE",
        "text": summary,
        "dates": f"{format_utc_ical(start_dt)}/{format_utc_ical(end_dt)}",
        "ctz": ASIA_HO_CHI_MINH,
    }
    if details := description.strip():
        params["details"] = details
    if loc := location.strip():
        params["location"] = loc
    if rrule.strip():
        params["recur"] = rrule.strip()
    return f"https://calendar.google.com/calendar/render?{urlencode(params)}"


def build_dkmh_window_event(
    dot_dk_name: str,
    dot_start: str,
    dot_end: str = "",
    *,
    plan: dict[str, Any] | None = None,
    term: str = "",
) -> dict[str, Any] | None:
    """Build a 3-stage reminder event (1 day, 1 hour, 15 min) for an HCMUT DKMH registration window."""
    start_hcm = parse_vn_datetime(dot_start, default_hour=8, default_minute=0)
    if start_hcm is None:
        return None
    window_end_hcm = (
        parse_vn_datetime(dot_end, default_hour=17, default_minute=0) if dot_end else None
    )

    round_label = (dot_dk_name or term or "HCMUT").strip()
    title = f"Mở ĐKMH {round_label} — BK Plan"
    start_label = start_hcm.strftime("%d/%m/%Y %H:%M")
    end_label = (
        window_end_hcm.strftime("%d/%m/%Y %H:%M")
        if window_end_hcm is not None and window_end_hcm > start_hcm
        else ""
    )

    if (
        window_end_hcm is not None
        and window_end_hcm.date() == start_hcm.date()
        and timedelta(0) < (window_end_hcm - start_hcm) <= timedelta(hours=6)
    ):
        event_end_hcm = window_end_hcm
    else:
        event_end_hcm = start_hcm + timedelta(hours=1)

    desc_lines = [
        f"Đợt đăng ký: {round_label}",
        f"Thời gian mở: {start_label} → {end_label}"
        if end_label
        else f"Thời gian mở: {start_label}",
        f"Cổng ĐKMH: {URL_DKMH_FORM}",
        "Nhắc tự động: Trước 1 ngày · 1 tiếng · 15 phút.",
    ]
    if isinstance(plan, dict):
        steps = plan.get("steps")
        rank_val = plan.get("rank")
        tc_val = plan.get("total_credits")
        raw_var_idx = plan.get("variant_index")
        raw_var_total = plan.get("variant_total") or plan.get("variant_count")
        var_idx = (
            int(raw_var_idx)
            if isinstance(raw_var_idx, int) and not isinstance(raw_var_idx, bool)
            else 1
        )
        var_total = (
            int(raw_var_total)
            if isinstance(raw_var_total, int) and not isinstance(raw_var_total, bool)
            else 1
        )
        var_suffix = f" · Cách {var_idx}/{var_total}" if var_idx > 1 and var_total > 1 else ""
        has_steps = isinstance(steps, list) and bool(steps)
        if rank_val is not None or has_steps:
            desc_lines.append("")
        if rank_val is not None:
            if tc_val is not None:
                desc_lines.append(
                    f"Phương án đang chọn: Phương án #{rank_val}{var_suffix} ({tc_val} TC)"
                )
            else:
                desc_lines.append(f"Phương án đang chọn: Phương án #{rank_val}{var_suffix}")
        if has_steps:
            desc_lines.append("Danh sách thao tác dự kiến:")
            for idx, st in enumerate(steps[:12], 1):
                if not isinstance(st, dict):
                    continue
                code = str(st.get("code") or "")
                grp = str(st.get("group") or st.get("to_group") or "")
                act = str(st.get("action_label") or st.get("action") or "Đăng ký")
                if code:
                    desc_lines.append(
                        f"{idx}. {act}: {code} ({grp})" if grp else f"{idx}. {act}: {code}"
                    )

    description = "\n".join(desc_lines)
    alarm_minutes = [1440, 60, 15]
    google_url = build_google_calendar_template_url(
        summary=title,
        start_dt=start_hcm,
        end_dt=event_end_hcm,
        location=URL_DKMH_FORM,
        description=description,
    )
    gapi_event: dict[str, Any] = {
        "summary": title,
        "location": URL_DKMH_FORM,
        "description": description,
        "start": {"dateTime": format_hcm_iso(start_hcm), "timeZone": ASIA_HO_CHI_MINH},
        "end": {"dateTime": format_hcm_iso(event_end_hcm), "timeZone": ASIA_HO_CHI_MINH},
        "colorId": _DKMH_REMINDER_COLOR_ID,
        "recurrence": [],
        "reminders": {
            "useDefault": False,
            "overrides": [{"method": "popup", "minutes": m} for m in alarm_minutes],
        },
    }
    return {
        "summary": title,
        "location": URL_DKMH_FORM,
        "description": description,
        "start_iso": format_hcm_iso(start_hcm),
        "end_iso": format_hcm_iso(event_end_hcm),
        "recurrence": [],
        "colorId": _DKMH_REMINDER_COLOR_ID,
        "is_dkmh_reminder": True,
        "is_custom_block": False,
        "custom_block_id": "",
        "custom_kind": "",
        "alarm_minutes": alarm_minutes,
        "start_label": start_label,
        "end_label": end_label,
        "google_url": google_url,
        "gapi_event": gapi_event,
        "code": "",
        "name": title,
        "group": "",
        "room": "",
        "campus": "",
        "weekday": None,
        "start_period": None,
        "end_period": None,
        "periods": "",
        "weeks_count": 1,
    }


def _escape_ical_text(text: str) -> str:
    cleaned = text.replace("\r\n", "\n").replace("\r", "\n").replace("\t", " ")
    cleaned = _ICAL_CONTROL_AND_UNICODE_LB_RE.sub("", cleaned)
    cleaned = cleaned.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
    return cleaned.replace("\n", "\\n")


def _fold_ical_line(line: str, max_octets: int = 75) -> list[str]:
    """Fold a single iCalendar content line per RFC 5545 Section 3.1 (<=75 UTF-8 octets)."""
    raw = line.encode("utf-8")
    if len(raw) <= max_octets:
        return [line]
    out: list[str] = []
    cur: list[str] = []
    cur_bytes = 0
    limit = max_octets
    for ch in line:
        ch_b = len(ch.encode("utf-8"))
        if cur_bytes + ch_b > limit and cur:
            out.append("".join(cur))
            cur = [" ", ch]
            cur_bytes = 1 + ch_b
            limit = max_octets
        else:
            cur.append(ch)
            cur_bytes += ch_b
    if cur:
        out.append("".join(cur))
    return out


def _iso_to_hcm_ical(iso_str: str) -> str:
    dt = datetime.fromisoformat(iso_str)
    return format_hcm_ical(dt)


def _format_ical_trigger(minutes: int) -> str:
    if minutes % 1440 == 0:
        return f"-P{minutes // 1440}D"
    if minutes % 60 == 0:
        return f"-PT{minutes // 60}H"
    return f"-PT{minutes}M"


def format_ical_calendar(
    events_payload: Sequence[dict[str, Any]],
    *,
    calendar_name: str = "BK Plan",
) -> bytes:
    """Format preview event dicts into a valid RFC 5545 UTF-8 ``\\r\\n`` iCalendar byte string."""
    cal_title = (calendar_name or "BK Plan").strip()
    dtstamp = format_utc_ical(datetime.now(UTC))
    lines: list[str] = [
        "BEGIN:VCALENDAR",
        "PRODID:-//BK Plan//HCMUT DKMH Planner (BKalendar MIT)//VI",
        "VERSION:2.0",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{_escape_ical_text(cal_title)}",
        f"X-WR-TIMEZONE:{ASIA_HO_CHI_MINH}",
        "BEGIN:VTIMEZONE",
        f"TZID:{ASIA_HO_CHI_MINH}",
        "X-LIC-LOCATION:Asia/Ho_Chi_Minh",
        "BEGIN:STANDARD",
        "TZOFFSETFROM:+0700",
        "TZOFFSETTO:+0700",
        "TZNAME:+07",
        "DTSTART:19700101T000000",
        "END:STANDARD",
        "END:VTIMEZONE",
    ]

    for ev in events_payload:
        summary = str(ev.get("summary") or "Lịch học HCMUT")
        location = str(ev.get("location") or "")
        description = str(ev.get("description") or "")
        start_iso = str(ev.get("start_iso") or "")
        end_iso = str(ev.get("end_iso") or "")
        if not start_iso or not end_iso:
            continue
        recurrence = [
            r_str
            for r_raw in (ev.get("recurrence") or ())
            if (r_str := str(r_raw).strip())
            and _ICAL_RECURRENCE_LINE_RE.fullmatch(r_str)
            and not _ICAL_CONTROL_AND_UNICODE_LB_RE.search(r_str)
            and "\t" not in r_str
        ]
        uid_seed = f"{summary}|{start_iso}|{end_iso}|{location}|{','.join(recurrence)}"
        uid_hash = hashlib.sha256(uid_seed.encode("utf-8")).hexdigest()[:24]

        lines.extend(
            [
                "BEGIN:VEVENT",
                f"UID:{uid_hash}@bkplan.hcmut",
                f"DTSTAMP:{dtstamp}",
                f"SUMMARY:{_escape_ical_text(summary)}",
                f"DESCRIPTION:{_escape_ical_text(description)}",
                f"LOCATION:{_escape_ical_text(location)}",
                f"DTSTART;TZID={ASIA_HO_CHI_MINH}:{_iso_to_hcm_ical(start_iso)}",
                f"DTEND;TZID={ASIA_HO_CHI_MINH}:{_iso_to_hcm_ical(end_iso)}",
            ]
        )
        lines.extend(recurrence)

        alarms_raw = ev.get("alarm_minutes")
        alarms: list[int] = []
        if isinstance(alarms_raw, (list, tuple)):
            for m in alarms_raw:
                if isinstance(m, int) and m > 0 and m not in alarms:
                    alarms.append(m)
        for mins in alarms:
            lines.extend(
                [
                    "BEGIN:VALARM",
                    "ACTION:DISPLAY",
                    f"DESCRIPTION:{_escape_ical_text(summary)}",
                    f"TRIGGER:{_format_ical_trigger(mins)}",
                    "END:VALARM",
                ]
            )
        lines.append("END:VEVENT")

    lines.append("END:VCALENDAR")
    folded: list[str] = []
    for ln in lines:
        folded.extend(_fold_ical_line(ln))
    return ("\r\n".join(folded) + "\r\n").encode("utf-8")


def _course_color_id(
    code: str, color_map: dict[str, str], color_mode: Literal["rainbow", "mono"]
) -> str:
    if color_mode == "mono":
        return _MONO_COLOR_ID
    if code not in color_map:
        color_map[code] = BKALENDAR_COLOR_IDS[len(color_map) % len(BKALENDAR_COLOR_IDS)]
    return color_map[code]


def build_exam_calendar_bundle(
    exams: Sequence[ExamEvent], *, reminder_minutes: int
) -> dict[str, Any]:
    """One managed calendar per semester and exam kind. Never apply timetable recurrence."""
    if not exams:
        raise ValueError("Chưa có lịch thi để xuất.")
    term, kind = exams[0].term, exams[0].kind
    label, color = ("GK", "5") if kind == "midterm" else ("CK", "11")
    events = []
    for exam in exams:
        if exam.term != term or exam.kind != kind:
            raise ValueError("Chỉ xuất một loại thi của một học kỳ.")
        title = exam.name if exam.name == exam.course_code else f"{exam.name} ({exam.course_code})"
        summary = f"[{label}] {title}"
        location = " · ".join(part for part in (exam.room, exam.campus) if part and part != "--")
        description = f"Lịch thi MyBK · {term} · {exam.course_code}"
        start, end = format_hcm_iso(exam.start_at), format_hcm_iso(exam.end_at)
        reminders = [reminder_minutes] if reminder_minutes else []
        body = {
            "summary": summary,
            "location": location,
            "description": description,
            "colorId": color,
        }
        events.append(
            {
                **body,
                "code": exam.course_code,
                "name": exam.name,
                "room": exam.room,
                "campus": exam.campus,
                "start_iso": start,
                "end_iso": end,
                "is_dkmh_reminder": False,
                "recurrence": [],
                "alarm_minutes": reminders,
                "google_url": build_google_calendar_template_url(
                    summary=summary,
                    start_dt=exam.start_at,
                    end_dt=exam.end_at,
                    location=location,
                    description=description,
                ),
                "gapi_event": {
                    **body,
                    "start": {"dateTime": start, "timeZone": ASIA_HO_CHI_MINH},
                    "end": {"dateTime": end, "timeZone": ASIA_HO_CHI_MINH},
                    "reminders": {
                        "useDefault": False,
                        "overrides": [{"method": "popup", "minutes": m} for m in reminders],
                    },
                },
            }
        )
    return {
        "calendar_name": f"Lịch thi {label} {term} — BK Plan",
        "semester": term,
        "exam_kind": kind,
        "start_monday": "",
        "single_week_current": False,
        "week_range_label": "",
        "event_count": len(events),
        "excluded_holiday_weeks": 0,
        "events": events,
        "dkmh_reminder": {"available": False},
    }


def build_calendar_export_bundle(
    *,
    rows: Sequence[TkbCalendarRow],
    semester: int,
    calendar_name: str = "",
    reminder_minutes: int = 15,
    color_mode: Literal["rainbow", "mono"] = "rainbow",
    include_dkmh_window: bool = True,
    dot_dk_name: str = "",
    dot_start: str = "",
    dot_end: str = "",
    plan: dict[str, Any] | None = None,
    dkmh_only: bool = False,
    single_week_current: bool = False,
    reference_date: date | None = None,
    custom_blocks: Sequence[dict[str, Any]] = (),
) -> dict[str, Any]:
    """Assemble full calendar preview payload (events, Google URLs, GAPI payloads, DKMH reminder)."""
    sem_label = format_semester_label(semester)
    cal_name = calendar_name.strip() or (
        f"Nhắc ĐKMH {dot_dk_name or sem_label} — BK Plan"
        if dkmh_only
        else f"TKB {sem_label} — BK Plan"
    )
    use_single_week = bool(single_week_current and not dkmh_only)
    if use_single_week:
        ref_hcm = reference_date or datetime.now(_HCM_TZ).date()
        current_monday = ref_hcm - timedelta(days=ref_hcm.weekday())
        start_monday_utc = datetime(
            current_monday.year, current_monday.month, current_monday.day, tzinfo=UTC
        )
        start_monday_str = current_monday.strftime("%Y-%m-%d")
        week_range_label = (
            f"{current_monday.strftime('%d/%m')}–"
            f"{(current_monday + timedelta(days=6)).strftime('%d/%m/%Y')}"
        )
    else:
        start_monday_utc = resolve_start_monday_utc(semester, rows)
        start_monday_str = start_monday_utc.strftime("%Y-%m-%d")
        week_range_label = ""

    events: list[dict[str, Any]] = []
    excluded_holiday_weeks = 0
    all_active_mondays: set[date] = set()
    all_skipped_mondays: set[date] = set()
    color_map: dict[str, str] = {}

    if not dkmh_only:
        has_iso_weeks_in_bundle = any(
            w is not None and w >= 30
            for row in rows
            if not _is_row_unresolvable(row)
            for w in row.weeks
        )
        relative_week0s: list[int] = []
        if not use_single_week:
            for row in rows:
                if _is_row_unresolvable(row):
                    continue
                w0_scan, i1_scan = _find_index0_and_week1(row.weeks)
                if (
                    _is_synthetic_relative_row(
                        row,
                        semester,
                        w0_scan,
                        i1_scan,
                        has_iso_weeks_in_bundle=has_iso_weeks_in_bundle,
                    )
                    and w0_scan is not None
                ):
                    relative_week0s.append(w0_scan)
        min_relative_week0 = min(relative_week0s) if relative_week0s else 1
        resolved_min_monday: datetime | None = None
        resolved_max_monday: datetime | None = None

        for row in rows:
            if _is_row_unresolvable(row):
                continue
            if use_single_week:
                row_start_monday_utc = start_monday_utc
                first_idx, recurrence, ex_count = 0, [], 0
            else:
                week_of_index0, index_of_week1 = _find_index0_and_week1(row.weeks)
                if _is_synthetic_relative_row(
                    row,
                    semester,
                    week_of_index0,
                    index_of_week1,
                    has_iso_weeks_in_bundle=has_iso_weeks_in_bundle,
                ):
                    eff_w0 = week_of_index0 if week_of_index0 is not None else min_relative_week0
                    row_start_monday_utc = start_monday_utc + timedelta(
                        weeks=(eff_w0 - min_relative_week0)
                    )
                else:
                    row_start_monday_utc = _find_monday_of_index0(
                        index_of_week1, week_of_index0, semester
                    )
                first_idx, recurrence, ex_count = _build_recurrence_lines(row, row_start_monday_utc)
                active_indices = [i for i, w in enumerate(row.weeks) if w is not None]
                if active_indices:
                    for ai in active_indices:
                        all_active_mondays.add((row_start_monday_utc + timedelta(weeks=ai)).date())
                    for sk_i in range(active_indices[0], active_indices[-1] + 1):
                        if row.weeks[sk_i] is None:
                            all_skipped_mondays.add(
                                (row_start_monday_utc + timedelta(weeks=sk_i)).date()
                            )
                    row_first_mon = row_start_monday_utc + timedelta(weeks=active_indices[0])
                    row_last_mon = row_start_monday_utc + timedelta(weeks=active_indices[-1])
                    if resolved_min_monday is None or row_first_mon < resolved_min_monday:
                        resolved_min_monday = row_first_mon
                    if resolved_max_monday is None or row_last_mon > resolved_max_monday:
                        resolved_max_monday = row_last_mon

            start_utc = date_of_index(first_idx, row.start_hm, row_start_monday_utc, row.weekday)
            end_utc = date_of_index(first_idx, row.end_hm, row_start_monday_utc, row.weekday)
            summary = f"{row.name} ({row.code})" if row.code not in row.name else row.name
            loc_parts = [p for p in (row.room, row.campus) if p and p not in {"--", "UNKNOWN"}]
            location = " · ".join(loc_parts)

            desc_lines = [f"Mã môn học: {row.code}"]
            if row.group:
                desc_lines.append(f"Nhóm - Tổ: {row.group}")
            if row.credits > 0:
                desc_lines.append(f"Tín chỉ: {row.credits}")
            if row.periods:
                desc_lines.append(f"Tiết: {row.periods}")
            if row.campus and row.campus != "UNKNOWN":
                desc_lines.append(f"Cơ sở: {row.campus}")
            active_w = [str(w) for w in row.weeks if w is not None]
            if use_single_week:
                desc_lines.append(f"Xem thử 1 tuần (Tuần hiện tại: {week_range_label})")
            elif active_w:
                desc_lines.append(f"Tuần học ({len(active_w)} buổi): {', '.join(active_w)}")
            description = "\n".join(desc_lines)

            color_id = _course_color_id(row.code, color_map, color_mode)
            rrule_only = next((r for r in recurrence if r.startswith("RRULE:")), "")
            google_url = build_google_calendar_template_url(
                summary=summary,
                start_dt=start_utc,
                end_dt=end_utc,
                location=location,
                description=description,
                rrule=rrule_only,
            )

            alarm_list = [reminder_minutes] if reminder_minutes > 0 else []
            gapi_event: dict[str, Any] = {
                "summary": summary,
                "location": location,
                "description": description,
                "start": {"dateTime": format_hcm_iso(start_utc), "timeZone": ASIA_HO_CHI_MINH},
                "end": {"dateTime": format_hcm_iso(end_utc), "timeZone": ASIA_HO_CHI_MINH},
                "colorId": color_id,
                "recurrence": list(recurrence),
            }
            if reminder_minutes > 0:
                gapi_event["reminders"] = {
                    "useDefault": False,
                    "overrides": [{"method": "popup", "minutes": reminder_minutes}],
                }

            period_nums = [int(n) for n in re.findall(r"\d+", row.periods) if 1 <= int(n) <= 16]
            if period_nums:
                start_p, end_p = min(period_nums), max(period_nums)
            else:
                start_p = max(1, min(16, row.start_hm[0] - 5))
                end_p = max(start_p, min(16, row.end_hm[0] - 5))

            events.append(
                {
                    "summary": summary,
                    "location": location,
                    "description": description,
                    "start_iso": format_hcm_iso(start_utc),
                    "end_iso": format_hcm_iso(end_utc),
                    "recurrence": recurrence,
                    "has_exdate": bool(ex_count > 0),
                    "exdate_count": int(ex_count),
                    "colorId": color_id,
                    "is_dkmh_reminder": False,
                    "is_custom_block": False,
                    "custom_block_id": "",
                    "custom_kind": "",
                    "alarm_minutes": alarm_list,
                    "google_url": google_url,
                    "gapi_event": gapi_event,
                    "code": row.code,
                    "name": row.name,
                    "group": row.group,
                    "room": row.room,
                    "campus": row.campus,
                    "weekday": row.weekday,
                    "start_period": start_p,
                    "end_period": end_p,
                    "periods": row.periods or f"{start_p}-{end_p}",
                    "weeks_count": 1 if use_single_week else len(active_w),
                }
            )

        excluded_holiday_weeks = len(all_skipped_mondays - all_active_mondays)

        if custom_blocks:
            for blk in custom_blocks:
                if not isinstance(blk, dict):
                    continue
                try:
                    day_val = int(blk.get("day", 0))
                    sp_val = int(blk.get("start_period", 0))
                    ep_val = int(blk.get("end_period", 0))
                except (TypeError, ValueError):
                    continue
                if not (2 <= day_val <= 8 and 1 <= sp_val <= ep_val <= 16):
                    continue
                title_val = str(blk.get("title") or "").strip()[:120]
                if not title_val:
                    continue
                code_val = str(blk.get("code") or "").strip().upper()[:24]
                room_val = str(blk.get("room") or "").strip()[:80]
                note_val = str(blk.get("note") or "").strip()[:300]
                blk_id = str(blk.get("id") or "").strip()[:64]
                kind_raw = str(blk.get("kind") or "custom").strip().lower()
                kind_val = "busy" if kind_raw == "busy" else "custom"
                color_key = str(blk.get("color") or "violet").strip().lower()
                blk_color_id = _CUSTOM_COLOR_TO_GCAL_ID.get(color_key, "3")

                start_hm, end_hm = period_to_hm(sp_val, ep_val)
                summary = f"[{code_val}] {title_val}" if code_val else title_val
                periods_str = f"{sp_val}-{ep_val}" if ep_val > sp_val else str(sp_val)

                blk_desc_lines = [
                    "Khối giờ bận — BK Plan" if kind_val == "busy" else "Khối lịch tự tạo — BK Plan"
                ]
                if code_val:
                    blk_desc_lines.append(f"Mã: {code_val}")
                blk_desc_lines.append(
                    f"Tiết: {periods_str} ({start_hm[0]:02d}:{start_hm[1]:02d}–{end_hm[0]:02d}:{end_hm[1]:02d})"
                )
                if room_val:
                    blk_desc_lines.append(f"Địa điểm: {room_val}")
                if note_val:
                    blk_desc_lines.append(f"Ghi chú: {note_val}")

                blk_weeks_list = sorted(busy_slot_week_set(blk))

                if blk_weeks_list:
                    blk_desc_lines.append(
                        f"Tuần áp dụng ({len(blk_weeks_list)} tuần): {', '.join(str(w) for w in blk_weeks_list)}"
                    )

                blk_ex_count = 0
                if use_single_week:
                    blk_anchor_monday = start_monday_utc
                    blk_weeks_count = 1
                    blk_recurrence: list[str] = []
                    blk_first_idx = 0
                    blk_desc_lines.append(f"Xem thử 1 tuần (Tuần hiện tại: {week_range_label})")
                elif blk_weeks_list:
                    blk_indexed = _weeks_list_to_indexed_tuple(blk_weeks_list, semester=semester)
                    blk_row = TkbCalendarRow(
                        code=code_val or "CUSTOM",
                        name=title_val,
                        group="Giờ bận" if kind_val == "busy" else "Tự tạo",
                        credits=0,
                        weekday=day_val,
                        periods=periods_str,
                        start_hm=start_hm,
                        end_hm=end_hm,
                        room=room_val,
                        campus="",
                        weeks=blk_indexed,
                    )
                    w0_blk, i1_blk = _find_index0_and_week1(blk_indexed)
                    if _is_synthetic_relative_row(blk_row, semester, w0_blk, i1_blk):
                        eff_w0 = w0_blk if w0_blk is not None else min_relative_week0
                        blk_anchor_monday = start_monday_utc + timedelta(
                            weeks=(eff_w0 - min_relative_week0)
                        )
                    else:
                        blk_anchor_monday = _find_monday_of_index0(i1_blk, w0_blk, semester)
                    blk_first_idx, blk_recurrence, blk_ex_count = _build_recurrence_lines(
                        blk_row, blk_anchor_monday
                    )
                    blk_weeks_count = len(blk_weeks_list)
                else:
                    blk_first_idx = 0
                    if resolved_min_monday is not None and resolved_max_monday is not None:
                        blk_anchor_monday = resolved_min_monday
                        blk_weeks_count = max(
                            1, ((resolved_max_monday - resolved_min_monday).days // 7) + 1
                        )
                    else:
                        blk_anchor_monday = start_monday_utc
                        blk_weeks_count = 15
                    blk_recurrence = (
                        [f"RRULE:FREQ=WEEKLY;COUNT={blk_weeks_count}"]
                        if blk_weeks_count > 1
                        else []
                    )

                blk_start_utc = date_of_index(blk_first_idx, start_hm, blk_anchor_monday, day_val)
                blk_end_utc = date_of_index(blk_first_idx, end_hm, blk_anchor_monday, day_val)
                blk_description = "\n".join(blk_desc_lines)
                blk_rrule = next((r for r in blk_recurrence if r.startswith("RRULE:")), "")
                blk_google_url = build_google_calendar_template_url(
                    summary=summary,
                    start_dt=blk_start_utc,
                    end_dt=blk_end_utc,
                    location=room_val,
                    description=blk_description,
                    rrule=blk_rrule,
                )
                blk_alarm_list = [reminder_minutes] if reminder_minutes > 0 else []
                blk_gapi_event: dict[str, Any] = {
                    "summary": summary,
                    "location": room_val,
                    "description": blk_description,
                    "start": {
                        "dateTime": format_hcm_iso(blk_start_utc),
                        "timeZone": ASIA_HO_CHI_MINH,
                    },
                    "end": {
                        "dateTime": format_hcm_iso(blk_end_utc),
                        "timeZone": ASIA_HO_CHI_MINH,
                    },
                    "colorId": blk_color_id,
                    "recurrence": list(blk_recurrence),
                }
                if reminder_minutes > 0:
                    blk_gapi_event["reminders"] = {
                        "useDefault": False,
                        "overrides": [{"method": "popup", "minutes": reminder_minutes}],
                    }

                events.append(
                    {
                        "summary": summary,
                        "location": room_val,
                        "description": blk_description,
                        "start_iso": format_hcm_iso(blk_start_utc),
                        "end_iso": format_hcm_iso(blk_end_utc),
                        "recurrence": blk_recurrence,
                        "has_exdate": bool(blk_ex_count > 0),
                        "exdate_count": int(blk_ex_count),
                        "colorId": blk_color_id,
                        "is_dkmh_reminder": False,
                        "is_custom_block": True,
                        "custom_block_id": blk_id,
                        "custom_kind": kind_val,
                        "alarm_minutes": blk_alarm_list,
                        "google_url": blk_google_url,
                        "gapi_event": blk_gapi_event,
                        "code": code_val,
                        "name": title_val,
                        "group": "Giờ bận" if kind_val == "busy" else "Tự tạo",
                        "room": room_val,
                        "campus": "",
                        "weekday": day_val,
                        "start_period": sp_val,
                        "end_period": ep_val,
                        "periods": periods_str,
                        "weeks_count": blk_weeks_count,
                    }
                )

    dkmh_ev = build_dkmh_window_event(
        dot_dk_name,
        dot_start,
        dot_end,
        plan=plan,
        term=sem_label,
    )
    if dkmh_ev is not None:
        dkmh_reminder: dict[str, Any] = {
            "available": True,
            "title": dkmh_ev["summary"],
            "start_label": dkmh_ev["start_label"],
            "end_label": dkmh_ev["end_label"],
            "google_url": dkmh_ev["google_url"],
            "gapi_event": dkmh_ev["gapi_event"],
        }
        if include_dkmh_window or dkmh_only:
            events.append(dkmh_ev)
    else:
        dkmh_reminder = {
            "available": False,
            "title": "",
            "start_label": "",
            "end_label": "",
            "google_url": "",
            "gapi_event": None,
        }

    return {
        "ok": True,
        "calendar_name": cal_name,
        "semester": sem_label,
        "start_monday": start_monday_str,
        "single_week_current": use_single_week,
        "week_range_label": week_range_label,
        "event_count": len(events),
        "excluded_holiday_weeks": excluded_holiday_weeks,
        "events": events,
        "dkmh_reminder": dkmh_reminder,
    }


def safe_ics_filename(label: str) -> str:
    """Sanitize a calendar label into a safe ASCII ``BKPlan_<safe>.ics`` download filename."""
    pre = label.replace("Đ", "D").replace("đ", "d")
    ascii_only = unicodedata.normalize("NFKD", pre).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^A-Za-z0-9_-]+", "_", ascii_only).strip("_")
    slug = slug[:48] or "schedule"
    return f"BKPlan_{slug}.ics"


__all__ = [
    "BKALENDAR_COLOR_IDS",
    "URL_DKMH_FORM",
    "_build_recurrence_lines",
    "_escape_ical_text",
    "_fold_ical_line",
    "build_calendar_export_bundle",
    "build_dkmh_window_event",
    "build_exam_calendar_bundle",
    "build_google_calendar_template_url",
    "format_ical_calendar",
    "rows_from_selected_plan",
    "safe_ics_filename",
]

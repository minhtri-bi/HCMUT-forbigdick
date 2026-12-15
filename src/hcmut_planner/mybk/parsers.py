"""Pure HTML/JSON/table parsers for MyBK CTDT, TKB, and DKMH pages (zero I/O)."""

from __future__ import annotations

import logging
import math
import re
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Iterable
from datetime import datetime, timedelta
from typing import Any

from bs4 import BeautifulSoup

from ..domain.calendar_math import format_semester_label, parse_semester_number, parse_vn_datetime
from ..domain.models import (
    Campus,
    ExamEvent,
    Grade,
    WorkspaceCourse,
    WorkspaceSection,
    WorkspaceSlot,
)
from ..domain.schedule import (
    campus as detect_campus,
)
from ..domain.schedule import (
    canonicalize_mybk_grade_letter,
    normalize_mybk_grade,
    parse_week_mask,
)
from ..domain.text import fold_vi, norm_alnum
from .offering_evidence import (
    BILLABLE_HEADERS,
    BILLABLE_KEYS,
    BILLING_PROGRAM_KEYS,
    BILLING_TERM_KEYS,
    SUMMER_DEMAND_GROUPS,
    DkmhOffering,
    billable_count,
    demand_notice,
    first_field,
)
from .security import (
    _COURSE_CODE_RE,
    _CTDT_OR_GRADE_CODE_RE,
)
from .tkb_paste_parser import extract_tkb_rows_from_json, parse_tkb_rows_from_tables

logger = logging.getLogger(__name__)


# MyBK uses compact column names in the exam feed and Vietnamese labels in HTML.
_EXAM_FIELDS = {
    "term": ("hocky", "mahocky", "hockytkb", "hockynamhoc", "hknh", "semester", "semesteryear"),
    "code": ("mamonhoc", "mamh", "mamon", "mahocphan", "coursecode", "monhoc"),
    "name": ("tenmonhoc", "tenmon", "tenhocphan", "coursename", "monhoc"),
    "kind": ("loaithi", "kythi", "examtype"),
    "date": ("ngaythi", "ngay", "examdate"),
    "time": ("giobd", "giobatdau", "giothi", "gio", "thoigian", "examtime"),
    "end": ("giokt", "gioketthuc", "endtime"),
    "minutes": (
        "tongsophut",
        "tongsophutthi",
        "thoigianthiphut",
        "thoiluongphut",
        "sophut",
        "sophutthi",
        "phutthi",
        "thoigianthi",
        "thoiluong",
        "duration",
    ),
    "room": ("maphong", "phongthi", "phong", "room"),
    "campus": ("macoso", "coso", "cosothi", "campus"),
}
_EXAM_CLOCK = re.compile(r"(\d{1,2})\s*[:gh]\s*(\d{2})(?::00)?", re.IGNORECASE)


def _exam_interval(row: dict[str, str]) -> tuple[datetime, datetime] | None:
    day = parse_vn_datetime(row["date"])
    times = re.split(r"\s*(?:[-–—]|đến|to)\s*", row["time"], maxsplit=1, flags=re.IGNORECASE)
    first = _EXAM_CLOCK.fullmatch(times[0])
    if day is None or not first:
        return None
    try:
        start = day.replace(hour=int(first[1]), minute=int(first[2]))
        finish = times[1] if len(times) == 2 else row["end"]
        if finish:
            last = _EXAM_CLOCK.fullmatch(finish)
            if not last:
                return None
            end = day.replace(hour=int(last[1]), minute=int(last[2]))
        else:
            minutes = re.fullmatch(r"(\d{1,3})(?:\s*phút)?", row["minutes"], re.IGNORECASE)
            if not minutes:
                return None
            end = start + timedelta(minutes=int(minutes[1]))
    except ValueError:
        return None
    return (start, end) if start < end and start.date() == end.date() else None


def _exam_rows(rows: Iterable[dict[str, Any]], term_hint: str) -> tuple[list[ExamEvent], list[str]]:
    events: dict[tuple[str, str, str, datetime, datetime, str, str], ExamEvent] = {}
    warnings: list[str] = []
    for raw in rows:
        values = {
            norm_alnum(k).replace(" ", ""): str(v).strip()
            for k, v in raw.items()
            if isinstance(v, (str, int)) and not isinstance(v, bool)
        }
        row = {
            field: next((values[key] for key in keys if values.get(key)), "")
            for field, keys in _EXAM_FIELDS.items()
        }
        course = row["code"] or row["name"]
        match = _CTDT_OR_GRADE_CODE_RE.search(course.upper())
        if not match:
            warnings.append("Không đọc được mã môn thi.")
            continue
        code = match[1]
        kind = fold_vi(row["kind"])
        mid = bool(re.search(r"\b(gk|midterm|giua (?:hoc )?k[yi])\b", kind))
        final = bool(re.search(r"\b(ck|final|cuoi (?:hoc )?k[yi])\b", kind))
        if mid == final:
            warnings.append(f"{code}: chưa rõ giữa kỳ hay cuối kỳ.")
            continue
        term = row["term"]
        if term in {"1", "2", "3"}:
            year = values.get("namhoc", "")
            if re.fullmatch(r"20\d{2}", year):
                term = year + term
            elif term_hint.endswith(term):
                term = term_hint
        semester = parse_semester_number(term or term_hint, default=0)
        interval = _exam_interval(row)
        if not semester or interval is None:
            warnings.append(f"{code}: kiểm tra lại học kỳ, ngày, giờ hoặc thời lượng thi.")
            continue
        start, end = interval
        name = row["name"] or course
        if name.upper().startswith(code):
            name = name[len(code) :].lstrip(" -–—:")
        event = ExamEvent(
            term=format_semester_label(semester),
            kind="midterm" if mid else "final",
            course_code=code,
            name=name or code,
            start_at=start,
            end_at=end,
            room=row["room"],
            campus=row["campus"],
        )
        events[event.term, event.kind, code, start, end, event.room, event.campus] = event
    return sorted(events.values(), key=lambda e: (e.start_at, e.course_code)), warnings


def parse_mybk_exam_schedule_html(
    html: str, *, term_hint: str = ""
) -> tuple[list[ExamEvent], list[str]]:
    """Use only exam tables, never dates in navigation, notes or update timestamps."""
    soup = BeautifulSoup(html, "html.parser")
    records = []
    for table in soup.find_all("table"):
        heading = table.caption or table.find_previous(["h1", "h2", "h3", "h4"])
        label = heading.get_text(" ", strip=True) if heading else ""
        term = parse_semester_number(
            re.sub(r"\bHK\s+", "HK", label, flags=re.IGNORECASE), default=0
        )
        headers: list[str] = []
        for tr in table.find_all("tr"):
            cells = [cell.get_text(" ", strip=True) for cell in tr.find_all(["td", "th"])]
            if not headers:
                keys = [norm_alnum(cell).replace(" ", "") for cell in cells]
                if all(set(keys).intersection(_EXAM_FIELDS[k]) for k in ("date", "time")):
                    headers = keys
                continue
            if len(cells) < 2 or tr.find("th"):
                continue
            record = dict(zip(headers, cells, strict=False))
            if not any(key in headers for key in _EXAM_FIELDS["kind"]):
                record["loaithi"] = label
            if term and not any(key in headers for key in _EXAM_FIELDS["term"]):
                record["hocky"] = format_semester_label(term)
            records.append(record)
    return _exam_rows(records, term_hint)


def parse_mybk_exam_schedule_json(
    payload: Any, *, term_hint: str
) -> tuple[list[ExamEvent], list[str]]:
    rows = payload.get("data") if isinstance(payload, dict) else payload
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        raise ValueError("MyBK chưa trả về bảng lịch thi hợp lệ.")
    return _exam_rows(rows, term_hint)


def _scrub_sections_for_shared_cache(secs: list[WorkspaceSection]) -> list[WorkspaceSection]:
    """Strip student-specific ``action`` text before caching sections across shared users."""
    return [s.model_copy(update={"action": ""}) if s.action else s for s in secs]


_RESTRICTION_HEADER_CUES = (
    "ghi chú",
    "ghi chu",
    "đối tượng",
    "doi tuong",
    "hạn chế",
    "han che",
    "lưu ý",
    "luu y",
    "khoa/ngành",
    "khoa / nganh",
)
_RESTRICTION_CELL_RE = re.compile(
    r"(?:chỉ\s+dành|dành\s+cho|hạn\s+chế|không\s+đăng\s+ký|khoa\s+|ngành\s+|"
    r"\b(?:cttt|ctta|ctqt|dhnb|đhnb|pfiev|cntn|kstn|oisp|clc|k2[0-9])\b)",
    re.IGNORECASE,
)


def parse_dkmh_sections_html(
    code: str, html: str, *, require_grid: bool = False
) -> list[WorkspaceSection]:
    """Parse live HTML returned by ``getThongTinNhomLopMonHoc.action`` into sections."""
    return _parse_dkmh_offering(code, html, require_grid=require_grid).sections


def _parse_dkmh_offering(
    code: str,
    html: str,
    *,
    summer: bool = False,
    demand_round: bool = False,
    require_grid: bool = True,
) -> DkmhOffering:
    soup = BeautifulSoup(html, "html.parser")
    sections: list[WorkspaceSection] = []
    upper_code = code.upper()
    demand_labels: dict[str, None] = {}
    saw_demand = False

    grids = soup.find_all("table", class_="gridTable")
    for grid_tbl in grids:
        outer_rows = [tr for tr in grid_tbl.find_all("tr") if tr.find_parent("table") is grid_tbl]
        note_col_idx: int | None = None
        headers: dict[str, int] = {}
        for hdr_tr in outer_rows[:2]:
            ths = hdr_tr.find_all("th", recursive=False)
            if ths:
                for col_idx, th in enumerate(ths):
                    th_txt = th.get_text(" ", strip=True).lower()
                    headers[fold_vi(th_txt)] = col_idx
                    if any(cue in th_txt for cue in _RESTRICTION_HEADER_CUES):
                        note_col_idx = col_idx
                break
        i = 0
        while i < len(outer_rows):
            tr = outer_rows[i]
            tds = [td for td in tr.find_all("td", recursive=False)]
            if not tds:
                i += 1
                continue
            group = tds[0].get_text(" ", strip=True)
            valid_group = _looks_like_group_token(group)
            row_demand = summer and demand_notice(tr.get_text(" ", strip=True))
            if summer and (group.upper() in SUMMER_DEMAND_GROUPS or row_demand):
                saw_demand = True
                if valid_group:
                    demand_labels[group] = None
                i += 1
                continue
            if not valid_group or (len(tds) < 8 and not (summer and "nhom" in headers)):
                i += 1
                continue
            dk_raw = tds[1].get_text(" ", strip=True) if len(tds) > 1 else ""
            reg: int | None = None
            cap: int | None = None
            m_cap = re.search(r"(\d+)\s*/\s*(\d+)", dk_raw)
            if m_cap:
                reg, cap = int(m_cap.group(1)), int(m_cap.group(2))
            action_txt = tds[-1].get_text(" ", strip=True)
            restriction_note = ""
            if note_col_idx is not None and 2 <= note_col_idx < len(tds) - 1:
                raw_note = tds[note_col_idx].get_text(" ", strip=True)
                if raw_note and raw_note not in {"-", "--", "N/A"}:
                    restriction_note = raw_note[:160]
            elif len(tds) >= 9:
                for mid_td in tds[2:-1]:
                    cand_txt = mid_td.get_text(" ", strip=True)
                    if cand_txt and len(cand_txt) >= 4 and _RESTRICTION_CELL_RE.search(cand_txt):
                        restriction_note = cand_txt[:160]
                        break
            fields = {
                key: tds[idx].get_text(" ", strip=True)
                for key, idx in headers.items()
                if idx < len(tds)
            }
            offering_type = next(
                (
                    fields[k]
                    for k in (
                        "loai hinh lop",
                        "hinh thuc hoc",
                        "loai lop",
                        "hinh thuc giang day",
                        "offering type",
                    )
                    if fields.get(k)
                ),
                "",
            )
            meeting_types: set[str] = set()

            slots: list[WorkspaceSlot] = []
            has_tba_meeting = False
            if i + 1 < len(outer_rows):
                inner_tbl = outer_rows[i + 1].find("table")
                if inner_tbl is not None:
                    for itr in inner_tbl.find_all("tr"):
                        itds = [td.get_text(" ", strip=True) for td in itr.find_all("td")]
                        if len(itds) >= 6 and fold_vi(itds[4]) in {
                            "lt",
                            "tn",
                            "th",
                            "lab",
                            "online",
                            "ly thuyet",
                            "thi nghiem",
                            "thuc hanh",
                            "thuc tap",
                            "do an",
                            "luan van",
                            "truc tuyen",
                            "xuong",
                        }:
                            meeting_types.add(itds[4])
                        if len(itds) < 4:
                            continue
                        day_txt = itds[0].lower().strip()
                        if any(
                            k in day_txt
                            for k in ("chưa biết", "chua biet", "chưa xếp", "chua xep", "tba")
                        ):
                            has_tba_meeting = True
                            continue
                        day_num: int | None = None
                        if (
                            "chủ nhật" in day_txt
                            or "chu nhat" in day_txt
                            or bool(re.search(r"\bcn\b", day_txt))
                        ):
                            day_num = 8
                        else:
                            m_day = re.search(r"(\d)", day_txt)
                            if m_day:
                                day_num = int(m_day.group(1))
                        if day_num is None or not (2 <= day_num <= 8):
                            if any(
                                k in itds[1].lower()
                                for k in ("chưa biết", "chua biet", "chưa xếp", "chua xep", "tba")
                            ):
                                has_tba_meeting = True
                            continue
                        periods = [int(x) for x in re.findall(r"\d+", itds[1])]
                        if not periods:
                            has_tba_meeting = True
                            continue
                        st_p, en_p = min(periods), max(periods)
                        if not (1 <= st_p <= en_p <= 16):
                            continue
                        room = itds[2].strip()
                        cs_txt = itds[3].strip() if len(itds) > 3 else ""
                        wk_raw = (
                            itds[5].strip()
                            if len(itds) > 5
                            else (itds[4].strip() if len(itds) > 4 else "")
                        )
                        camp: Campus = detect_campus(cs_txt, room)
                        try:
                            wk_tuple = parse_week_mask(wk_raw) if wk_raw else ()
                        except ValueError:
                            wk_tuple = ()
                        slots.append(
                            WorkspaceSlot(
                                day=day_num,
                                start=st_p,
                                end=en_p,
                                room=room,
                                campus=camp,
                                weeks=wk_tuple,
                                weeks_raw=wk_raw,
                            )
                        )
                    i += 1  # consume meeting row

            if summer and demand_round and not slots and not has_tba_meeting:
                saw_demand = True
                demand_labels[group] = None
                i += 1
                continue
            if has_tba_meeting:
                tba_tag = "Có buổi Lab/TN chưa xếp lịch (TBA)"
                restriction_note = (
                    f"{restriction_note} · {tba_tag}"[:160]
                    if restriction_note and tba_tag not in restriction_note
                    else (restriction_note or tba_tag)
                )

            if slots or summer:
                sections.append(
                    WorkspaceSection(
                        code=upper_code,
                        group=group,
                        registered=reg,
                        capacity=cap,
                        action=action_txt,
                        restriction_note=restriction_note,
                        has_tba=has_tba_meeting or not slots,
                        billable_credits=billable_count(
                            next((v for k, v in fields.items() if k in BILLABLE_HEADERS), "")
                        ),
                        billing_term=next(
                            (
                                fields[k]
                                for k in ("hoc ky tinh phi", "hoc ky hoc phi", "billing term")
                                if fields.get(k)
                            ),
                            "",
                        ),
                        billing_program=next(
                            (
                                fields[k]
                                for k in (
                                    "chuong trinh hoc phi",
                                    "chuong trinh tinh phi",
                                    "billing program",
                                )
                                if fields.get(k)
                            ),
                            "",
                        ),
                        offering_type=offering_type
                        or (next(iter(meeting_types)) if len(meeting_types) == 1 else ""),
                        slots=tuple(slots),
                    )
                )
            i += 1
    if not sections and not saw_demand:
        text = fold_vi(soup.get_text(" ", strip=True)).strip(" .!")
        confirmed_empty = bool(
            re.fullmatch(
                r"(?:khong co (?:du lieu|lop|nhom(?: lop)?)|chua (?:mo lop|co nhom)|khong mo lop|0 nhom)(?: nao)?",
                text,
            )
        )
        if summer and not confirmed_empty and not grids and demand_notice(text):
            saw_demand = True
        elif (
            require_grid
            and not confirmed_empty
            and (not grids or any(grid.find("td") for grid in grids))
        ):
            raise ValueError(f"Chưa xác nhận được danh sách lớp của {upper_code}.")
    return DkmhOffering(sections, tuple(demand_labels) if saw_demand else None)


_NON_GROUP_CELL_TOKENS: frozenset[str] = frozenset(
    {"CN", "T2", "T3", "T4", "T5", "T6", "T7", "T8", "CS1", "CS2", "LT", "BT", "TN", "TH"}
)
_ROOM_OR_PERIOD_TOKEN_RE = re.compile(
    r"^(?:[A-Z]\d{1,2}[-.]\d{2,4}[A-Z]?|P\d{1,2}(?:-\d{1,2})?|HK\d*)$"
)


def _looks_like_group_token(raw: str) -> bool:
    tok = (raw or "").strip()
    if not tok or not re.match(r"^[A-Za-z][A-Za-z0-9_/-]{1,15}$", tok):
        return False
    up = tok.upper()
    if up in _NON_GROUP_CELL_TOKENS or _ROOM_OR_PERIOD_TOKEN_RE.fullmatch(up):
        return False
    return bool(re.search(r"\d", up))


def parse_dkmh_ketqua_html(html: str) -> dict[str, str]:
    """Parse already-registered courses and groups from ``getKetQuaDangKy.action`` HTML."""
    return _parse_registration_evidence(html)[0]


def _parse_registration_evidence(
    html: str,
    *,
    summer: bool = False,
    demand_round: bool = False,
) -> tuple[dict[str, str], dict[str, tuple[str, ...]]]:
    soup = BeautifulSoup(html, "html.parser")
    registered: dict[str, str] = {}
    demand: dict[str, tuple[str, ...]] = {}
    for panel in soup.find_all("div", class_="panel"):
        title = panel.find(class_="panel-title")
        if title is None:
            continue
        m_code = _COURSE_CODE_RE.search(title.get_text(" ", strip=True).upper())
        if not m_code:
            continue
        code = m_code.group(1)
        tbl = panel.find("table")
        panel_demand = summer and demand_notice(panel.get_text(" ", strip=True))
        labels: dict[str, None] = {}
        for tr in tbl.find_all("tr") if tbl else ():
            tds = [td.get_text(" ", strip=True) for td in tr.find_all("td", recursive=False)]
            group_index = 1 if tds and tds[0].isdigit() else 0
            if len(tds) <= group_index or not _looks_like_group_token(tds[group_index]):
                continue
            group = tds[group_index]
            registered.setdefault(code, group)
            if summer and (group.upper() in SUMMER_DEMAND_GROUPS or demand_round or panel_demand):
                labels[group] = None
        if labels or panel_demand:
            demand[code] = tuple(labels)
            registered.setdefault(code, "")
    return registered, demand


_DOT_CODE_WITH_ROUND_RE = re.compile(
    r"\b((?:HK)?(?:\d{4}|\d{2})[123])\s*[_-]\s*([A-Za-zÀ-Ỹà-ỹ]{0,6}\d*|[A-Za-zÀ-Ỹà-ỹ]{1,6})\b",
    re.IGNORECASE,
)
_DOT_VI_ROUND_RE = re.compile(
    r"\b((?:HK)?(?:\d{4}|\d{2})[123])\s*[-–:]\s*(?:đợt\s*(?:đăng\s*ký\s*)?(\d+)|hiệu\s*chỉnh|bổ\s*sung)",
    re.IGNORECASE,
)
_DOT_TERM_ONLY_RE = re.compile(r"\b((?:HK)?(?:\d{4}|\d{2})[123])\b", re.IGNORECASE)
_DOT_ONCLICK_RE = re.compile(
    r"getLichDangKyByDotDKId\s*\(\s*this\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*([^,]+)\s*,\s*'([^']*)'"
)


def _normalize_term_code(raw_term: str) -> str:
    """Normalize '262', 'HK262', '20262', 'HK20262' into canonical 'HK262'."""
    cleaned = raw_term.strip().upper().removeprefix("HK")
    if len(cleaned) == 5 and cleaned.startswith("20"):
        cleaned = cleaned[2:]
    return f"HK{cleaned}"


def extract_dot_dk_code(text: str, fallback_hk_id: str = "") -> tuple[str, str]:
    """Extract normalized (dot_code, term_code) such as ('HK262_D2', 'HK262') from row text."""
    m_vi = _DOT_VI_ROUND_RE.search(text)
    if m_vi:
        term_code = _normalize_term_code(m_vi.group(1))
        matched_low = m_vi.group(0).lower()
        if m_vi.group(2):
            return f"{term_code}_D{m_vi.group(2)}", term_code
        if "hiệu" in matched_low or "hieu" in matched_low:
            return f"{term_code}_HC", term_code
        if "bổ" in matched_low or "bo" in matched_low:
            return f"{term_code}_BS", term_code
    m_full = _DOT_CODE_WITH_ROUND_RE.search(text)
    if m_full:
        term_code = _normalize_term_code(m_full.group(1))
        suffix = m_full.group(2).strip().upper()
        if suffix:
            return f"{term_code}_{suffix}", term_code
        return term_code, term_code
    m_term = _DOT_TERM_ONLY_RE.search(text)
    if m_term:
        term_code = _normalize_term_code(m_term.group(1))
        return term_code, term_code
    fb = f"HK_{fallback_hk_id}" if fallback_hk_id else "HK_UNKNOWN"
    return fb, fb


def parse_dot_dk_key(label: str) -> tuple[int, int, int, int]:
    """Return chronological sort key (year, semester, round_phase, round_num) for <term>_<round>."""
    upper = label.strip().upper()
    m = _DOT_CODE_WITH_ROUND_RE.search(upper)
    suffix = ""
    if m:
        raw_term = m.group(1).removeprefix("HK")
        suffix = m.group(2).strip().upper()
    else:
        m_t = _DOT_TERM_ONLY_RE.search(upper)
        if not m_t:
            return (0, 0, 0, 0)
        raw_term = m_t.group(1).removeprefix("HK")

    sem = int(raw_term[-1])
    year_raw = int(raw_term[:-1])
    year = year_raw if year_raw >= 2000 else 2000 + year_raw

    if not suffix:
        return (year, sem, 0, 0)
    m_num = re.search(r"(\d+)", suffix)
    r_num = int(m_num.group(1)) if m_num else 1
    if "BS" in suffix:
        phase = 3
    elif "HC" in suffix:
        phase = 2
    elif suffix.startswith(("D", "DOT", "DK")) or suffix.isdigit():
        phase = 1
    else:
        phase = 1
    return (year, sem, phase, r_num)


def parse_dkmh_dot_list_html(hoc_ky_id: str, html: str) -> list[dict[str, Any]]:
    """Parse every registration round row from MyBK getDanhSachDotDK.action HTML."""
    soup = BeautifulSoup(html, "html.parser")
    page_text = soup.get_text(" ", strip=True)
    dots: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()

    for elem in soup.find_all(onclick=True):
        onclick = str(elem.get("onclick") or "")
        m = _DOT_ONCLICK_RE.search(onclick)
        if not m:
            continue
        hv_id, dot_id, khong_dk_raw, ly_do = m.groups()
        key_pair = (dot_id, hv_id)
        if key_pair in seen:
            continue
        seen.add(key_pair)
        row_node = elem if elem.name == "tr" else (elem.find_parent("tr") or elem)
        row_text = row_node.get_text(" ", strip=True)
        dot_code, term_code = extract_dot_dk_code(row_text, hoc_ky_id)
        if dot_code.startswith("HK_"):
            dot_code, term_code = extract_dot_dk_code(page_text, hoc_ky_id)
        is_open = khong_dk_raw.strip().lower() in {"false", "0", ""}
        dots.append(
            {
                "hoc_ky_id": hoc_ky_id,
                "hv_id": hv_id,
                "dot_id": dot_id,
                "dot_code": dot_code,
                "term_code": term_code,
                "is_open": is_open,
                "reason": ly_do.strip(),
                "label": row_text or dot_code,
                "sort_key": (*parse_dot_dk_key(dot_code), int(is_open), int(dot_id)),
            }
        )

    # Regex fallback if onclick handlers appeared outside standard parsed HTML elements.
    if not dots:
        for m in _DOT_ONCLICK_RE.finditer(html):
            hv_id, dot_id, khong_dk_raw, ly_do = m.groups()
            key_pair = (dot_id, hv_id)
            if key_pair in seen:
                continue
            seen.add(key_pair)
            snippet = html[max(0, m.start() - 120) : min(len(html), m.end() + 220)]
            snippet_text = BeautifulSoup(snippet, "html.parser").get_text(" ", strip=True)
            dot_code, term_code = extract_dot_dk_code(snippet_text, hoc_ky_id)
            if dot_code.startswith("HK_"):
                dot_code, term_code = extract_dot_dk_code(page_text, hoc_ky_id)
            is_open = khong_dk_raw.strip().lower() in {"false", "0", ""}
            dots.append(
                {
                    "hoc_ky_id": hoc_ky_id,
                    "hv_id": hv_id,
                    "dot_id": dot_id,
                    "dot_code": dot_code,
                    "term_code": term_code,
                    "is_open": is_open,
                    "reason": ly_do.strip(),
                    "label": snippet_text or dot_code,
                    "sort_key": (*parse_dot_dk_key(dot_code), int(is_open), int(dot_id)),
                }
            )
    return dots


_DKMH_DT_RE = re.compile(
    r"(?P<dmy1>\d{1,2}/\d{1,2}/\d{4})\s+(?P<hm1>\d{1,2}:\d{2})(?::\d{2})?"
    r"|(?P<hm2>\d{1,2}:\d{2})(?::\d{2})?\s+(?P<dmy2>\d{1,2}/\d{1,2}/\d{4})"
    r"|(?P<y3>\d{4})-(?P<m3>\d{2})-(?P<d3>\d{2})[ T](?P<hm3>\d{1,2}:\d{2})(?::\d{2})?"
)


def parse_dkmh_schedule_window(html_or_text: str) -> tuple[str, str]:
    """Extract (start, end) Vietnamese MyBK registration timestamps from getLichDangKy or dot row."""
    if not html_or_text:
        return "", ""
    text = (
        BeautifulSoup(html_or_text, "html.parser").get_text(" ", strip=True)
        if "<" in html_or_text
        else html_or_text
    )
    ordered: list[str] = []
    for m in _DKMH_DT_RE.finditer(text):
        if m.group("dmy1"):
            val = f"{m.group('dmy1')} {m.group('hm1')}"
        elif m.group("dmy2"):
            val = f"{m.group('dmy2')} {m.group('hm2')}"
        else:
            val = f"{m.group('d3')}/{m.group('m3')}/{m.group('y3')} {m.group('hm3')}"
        if val not in ordered:
            ordered.append(val)

    if not ordered:
        for m in re.finditer(r"\b(\d{1,2}/\d{1,2}/\d{4})\b", text):
            val = m.group(1)
            if val not in ordered:
                ordered.append(val)

    if len(ordered) >= 2:
        return ordered[0], ordered[1]
    if len(ordered) == 1:
        return ordered[0], ""
    return "", ""


def select_latest_dkmh_dot(
    dots: list[dict[str, Any]],
    target_hint: str = "",
    *,
    prefer_open: bool = False,
) -> dict[str, Any] | None:
    """Select the newest <semester>_<round> registration dot (or match target_hint if given).

    When ``prefer_open=True``, prefers the newest currently-open registration round over
    future pre-listed closed rounds (falling back to newest closed round only if none are open).
    """
    if not dots:
        return None
    deduped: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for d in dots:
        pair = (str(d["dot_id"]), str(d["hv_id"]))
        if pair not in seen:
            seen.add(pair)
            deduped.append(d)

    hint = target_hint.strip().upper()
    pool = deduped
    if hint:
        hint_norm = hint.replace("-", "_").replace(" ", "_")
        pool = [
            d
            for d in deduped
            if hint in str(d["dot_code"]).upper()
            or hint_norm in str(d["dot_code"]).upper()
            or hint in str(d["term_code"]).upper()
            or hint in str(d.get("label", "")).upper()
            or hint == str(d["dot_id"])
        ]
        if not pool:
            return None
    if prefer_open:
        open_pool = [d for d in pool if d.get("is_open")]
        if open_pool:
            return max(open_pool, key=lambda d: d["sort_key"])
    return max(pool, key=lambda d: d["sort_key"])


_STUDENT_CLASS_LABEL_RE = re.compile(
    r"(?:Lớp\s*(?:sinh\s*viên|SV|hành\s*chính)?|Mã\s*lớp)\s*[:\-]\s*([A-Z]{2,4}\d{2}[A-Z0-9_-]{0,10})",
    re.IGNORECASE,
)


_PASS_LETTER_GPA4_ORDER: dict[str, tuple[float, int]] = {
    "A+": (4.0, 9),
    "A": (4.0, 8),
    "B+": (3.5, 7),
    "B": (3.0, 6),
    "C+": (2.5, 5),
    "C": (2.0, 4),
    "D+": (1.5, 3),
    "D": (1.0, 2),
}
_NON_GPA_FAIL_SET: frozenset[str] = frozenset({"KD", "KĐ", "RT", "CT", "V", "VT"})


def _score10_to_letter_gpa4_order(score: float) -> tuple[float, int] | None:
    """Convert a 10-point numeric score (half-up 1 decimal) to (gpa4, letter_order) if >= 4.0."""
    rounded = math.floor(max(0.0, min(10.0, float(score))) * 10.0 + 0.5 + 1e-9) / 10.0
    if rounded >= 9.5 - 1e-9:
        return (4.0, 9)
    if rounded >= 8.5 - 1e-9:
        return (4.0, 8)
    if rounded >= 8.0 - 1e-9:
        return (3.5, 7)
    if rounded >= 7.0 - 1e-9:
        return (3.0, 6)
    if rounded >= 6.5 - 1e-9:
        return (2.5, 5)
    if rounded >= 5.5 - 1e-9:
        return (2.0, 4)
    if rounded >= 5.0 - 1e-9:
        return (1.5, 3)
    if rounded >= 4.0 - 1e-9:
        return (1.0, 2)
    return None


def _grade_rank_key(
    letter: str | None,
    score: float | None,
    *,
    synthesized_dt: bool = False,
) -> tuple[int, float, int, float, int]:
    """Compare grades under HCMUT keep-highest-grade policy: passing > exempt > F > non-GPA fail > empty."""
    canon = canonicalize_mybk_grade_letter(letter) or ""
    sc_val = float(score) if score is not None else -1.0
    if canon in _PASS_LETTER_GPA4_ORDER:
        g4, order = _PASS_LETTER_GPA4_ORDER[canon]
        return (4, g4, order, sc_val, 1)
    if not canon and score is not None:
        inferred = _score10_to_letter_gpa4_order(score)
        if inferred is not None:
            return (4, inferred[0], inferred[1], sc_val, 0)
        return (2, 0.0, 1, sc_val, 0)
    if canon == "MT":
        return (3, 3.0, 0, -1.0, 1)
    if canon == "DT":
        return (3, 1.0 if synthesized_dt else 2.0, 0, -1.0, 0 if synthesized_dt else 1)
    if canon == "F":
        return (2, 0.0, 1, sc_val, 1)
    if canon in _NON_GPA_FAIL_SET:
        return (1, 0.0, 0, sc_val, 1)
    if canon:
        return (0, 0.0, 0, sc_val, 1)
    return (0, -1.0, 0, -1.0, 0)


def _merge_best_grade(
    prev: Grade | None,
    code: str,
    letter: str | None,
    score: float | None,
    *,
    synthesized_dt: bool = False,
    attempts: int | None = None,
) -> Grade:
    """Return the higher-ranked Grade under HCMUT rules while carrying forward attempt count."""
    cand_attempts = max(
        1, int(attempts if attempts is not None else (prev.attempts if prev else 1))
    )
    cand_canon = canonicalize_mybk_grade_letter(letter) or ""
    cand_attempted = cand_canon not in {"RT", "CH"}
    if prev is None:
        return Grade(
            code=code, letter=letter, score=score, attempted=cand_attempted, attempts=cand_attempts
        )
    prev_key = _grade_rank_key(prev.letter, prev.score)
    cand_key = _grade_rank_key(letter, score, synthesized_dt=synthesized_dt)
    if cand_key > prev_key:
        return Grade(
            code=code,
            letter=letter,
            score=score,
            attempted=cand_attempted or prev.attempted,
            attempts=cand_attempts,
        )
    if cand_attempts != prev.attempts or (cand_attempted and not prev.attempted):
        return prev.model_copy(
            update={"attempts": cand_attempts, "attempted": prev.attempted or cand_attempted}
        )
    return prev


def _parse_credit_pair(val: Any) -> tuple[int | None, int | None]:
    """Parse MyBK 'earned/required' credit strings (e.g. '50/132') -> (50, 132) or (50, None)."""
    if val is None or isinstance(val, bool):
        return None, None
    if isinstance(val, (int, float)):
        return int(val), None
    s = str(val).strip()
    if not s:
        return None, None
    m = re.match(r"(\d+)(?:\.\d+)?(?:\s*/\s*(\d+)(?:\.\d+)?)?", s)
    if not m:
        return None, None
    num = int(m.group(1))
    den = int(m.group(2)) if m.group(2) else None
    return num, den


def _parse_cohort_year_opt(val: Any) -> int | None:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        yr = int(val)
        return yr if 2000 <= yr <= 2099 else None
    s = str(val).strip()
    if not s:
        return None
    m = re.search(r"\b(20\d{2})\b", s)
    if m:
        return int(m.group(1))
    mk = re.search(r"\bK(1\d|2\d|3\d)\b", s, re.IGNORECASE)
    if mk:
        return 2000 + int(mk.group(1))
    return None


def _extract_program_code_from_text(text: str) -> str:
    if not text:
        return ""
    m = re.search(r"\b(DH_[A-Z0-9_]+_20\d{2})\b", text.upper())
    return m.group(1) if m else ""


def _extract_student_class(page_text: str) -> str:
    """Extract HCMUT student class code (e.g. MT25KH01, DD24TD1, CK23CD1) from MyBK page text."""
    if not page_text:
        return ""
    m = _STUDENT_CLASS_LABEL_RE.search(page_text)
    return m.group(1).strip().upper() if m else ""


def parse_mybk_ctdt_tables(page_text: str, tables: list[list[list[str]]]) -> dict[str, Any]:
    """Extract courses, grades, earned/required credits, GPA, and program metadata from MyBK CTĐT DOM."""
    program_name = ""
    m_prog = re.search(r"(?:Ngành|Chương trình đào tạo)\s*:\s*([^\n]+)", page_text)
    if m_prog:
        program_name = m_prog.group(1).strip()
    program_code = ""
    m_pcode = re.search(r"(?:Mã\s*CTĐT|Mã\s*chương trình)\s*:\s*([^\n]+)", page_text, re.IGNORECASE)
    if m_pcode:
        program_code = m_pcode.group(1).strip()
    if not program_code:
        program_code = _extract_program_code_from_text(program_name or page_text)
    faculty_name = ""
    m_fac = re.search(r"(?:Khoa|Đơn vị quản lý)\s*:\s*([^\n]+)", page_text)
    if m_fac:
        faculty_name = m_fac.group(1).strip()
    cohort_year: int | None = None
    m_coh = re.search(r"(?:Năm áp dụng|Khóa)\s*:\s*([^\n]+)", page_text, re.IGNORECASE)
    if m_coh:
        cohort_year = _parse_cohort_year_opt(m_coh.group(1))
    student_class = _extract_student_class(page_text)

    earned_credits: int | None = None
    total_credits_required = 0
    m_tc = re.search(
        r"(?:Số tín chỉ tích lũy|Tín chỉ tích lũy)\s*[:\-]?\s*(\d+)(?:\s*/\s*(\d+))?",
        page_text,
        re.IGNORECASE,
    )
    if m_tc:
        earned_credits = int(m_tc.group(1))
        if m_tc.group(2):
            total_credits_required = int(m_tc.group(2))
    if total_credits_required <= 0:
        m_tot = re.search(
            r"(?:Tổng số tín chỉ|Số tín chỉ yêu cầu|Tổng TC)\s*[:\-]?\s*(\d{2,3})",
            page_text,
            re.IGNORECASE,
        )
        if m_tot:
            total_credits_required = int(m_tot.group(1))

    gpa_4: float | None = None
    gpa_10: float | None = None
    m_gpa4 = re.search(
        r"(?:Điểm TBTL hệ 4|Điểm TB tích lũy \(hệ 4\)|GPA)\s*[:\-]?\s*(\d+(?:[.,]\d+)?)",
        page_text,
        re.IGNORECASE,
    )
    if m_gpa4:
        gpa_4 = float(m_gpa4.group(1).replace(",", "."))
    m_gpa10 = re.search(
        r"(?:Điểm TBTL hệ 10|Điểm TB tích lũy \(hệ 10\)|ĐTB tích lũy)\s*[:\-]?\s*(\d+(?:[.,]\d+)?)",
        page_text,
        re.IGNORECASE,
    )
    if m_gpa10:
        gpa_10 = float(m_gpa10.group(1).replace(",", "."))

    courses: dict[str, WorkspaceCourse] = {}
    grades: dict[str, Grade] = {}

    header_noise = {"stt", "mã môn học", "mã mh", "tên môn học", "điểm số", "điểm chữ", "tín chỉ"}
    for table in tables:
        current_catalog = ""
        for row in table:
            non_empty = [c.strip() for c in row if c.strip()]
            if not non_empty:
                continue
            code_idx = -1
            code = ""
            if len(row) >= 3:
                for idx, cell in enumerate(row[:4]):
                    m = _CTDT_OR_GRADE_CODE_RE.fullmatch(cell.strip().upper())
                    if m:
                        code_idx = idx
                        code = m.group(1)
                        break
                if code_idx < 0:
                    for idx, cell in enumerate(row[:4]):
                        m = _CTDT_OR_GRADE_CODE_RE.search(cell.strip().upper())
                        if m:
                            code_idx = idx
                            code = m.group(1)
                            break
            if code_idx < 0:
                first_cell = non_empty[0]
                first_low = first_cell.lower()
                row_low = " ".join(non_empty).lower()
                is_col_header = first_low in header_noise or (
                    "mã môn học" in row_low and "tên môn học" in row_low
                )
                if (
                    not is_col_header
                    and len(first_cell) >= 2
                    and not re.fullmatch(r"[\d\s./\-–]+", first_cell)
                    and (
                        "khối kiến thức" in row_low
                        or any(re.fullmatch(r"\d+\s*/\s*\d+", c) for c in non_empty[1:])
                        or len(non_empty) <= 4
                    )
                ):
                    current_catalog = first_cell
                continue
            name = row[code_idx + 1].strip() if code_idx + 1 < len(row) else code
            # Inspect remaining cells for score, letter grade, credits
            tail = [c.strip() for c in row[code_idx + 2 :]]
            score_raw: str | None = None
            letter_raw: str | None = None
            credits_val = 0

            # Standard MyBK CTĐT row order after (Mã MH, Tên MH): [Điểm số, Điểm chữ, Số TC, ...]
            # Handle both 3-col and 4+ col tables gracefully.
            for cell in tail:
                up = unicodedata.normalize("NFC", cell).upper()
                if up in {
                    "A+",
                    "A",
                    "B+",
                    "B",
                    "C+",
                    "C",
                    "D+",
                    "D",
                    "F",
                    "MT",
                    "DT",
                    "M",
                    "MIỄN",
                    "MIEN",
                    "Đ",
                    "ĐẠT",
                    "DAT",
                    "KD",
                    "KĐ",
                    "RT",
                    "CH",
                    "CT",
                    "V",
                    "VT",
                }:
                    if letter_raw is None:
                        letter_raw = up
                elif re.fullmatch(r"\d+(?:[.,]\d+)?", cell):
                    num = float(cell.replace(",", "."))
                    # Credits are small integers (0..12), usually the last numeric column;
                    # special codes 12/21 or decimal scores are grades.
                    if score_raw is None and (
                        "." in cell or "," in cell or num in {12.0, 21.0, 13.0, 15.0, 17.0}
                    ):
                        score_raw = cell
                    elif cell.isdigit() and 0 <= int(cell) <= 12:
                        credits_val = int(cell)
                    elif score_raw is None:
                        score_raw = cell

            # If exact MyBK format: [score, letter, credits] where score is integer e.g. '6' and credits '4'
            if len(tail) >= 3 and tail[2].isdigit() and 0 <= int(tail[2]) <= 12:
                credits_val = int(tail[2])
                if tail[0] not in {"", "--", "-"}:
                    score_raw = tail[0]
                if tail[1] not in {"", "--", "-"}:
                    letter_raw = tail[1].upper()

            prev = courses.get(code)
            if prev is not None:
                merged_name = prev.name if len(prev.name) >= len(name or "") else (name or code)
                merged_credits = credits_val if credits_val > 0 else prev.credits
                merged_catalog = prev.catalog or current_catalog
                courses[code] = WorkspaceCourse(
                    code=code,
                    name=merged_name or code,
                    credits=merged_credits,
                    catalog=merged_catalog,
                )
            else:
                courses[code] = WorkspaceCourse(
                    code=code,
                    name=name or code,
                    credits=credits_val,
                    catalog=current_catalog,
                )
            if score_raw is not None or letter_raw is not None:
                try:
                    lt_n, sc_n = normalize_mybk_grade(letter_raw, score_raw)
                    if lt_n is not None or sc_n is not None:
                        prev_g = grades.get(code)
                        if prev_g is None:
                            lt_canon = canonicalize_mybk_grade_letter(lt_n) or ""
                            grades[code] = Grade(
                                code=code,
                                letter=lt_n,
                                score=sc_n,
                                attempted=lt_canon not in {"RT", "CH"},
                                attempts=1,
                            )
                        else:
                            is_distinct_attempt = (prev_g.letter or "") != (
                                lt_n or ""
                            ) or prev_g.score != sc_n
                            next_attempts = prev_g.attempts + (1 if is_distinct_attempt else 0)
                            grades[code] = _merge_best_grade(
                                prev_g, code, lt_n, sc_n, attempts=next_attempts
                            )
                except ValueError:
                    pass

    return {
        "program_name": program_name,
        "program_code": program_code,
        "faculty_name": faculty_name,
        "cohort_year": cohort_year,
        "student_class": student_class,
        "earned_credits": earned_credits,
        "total_credits_required": total_credits_required,
        "gpa_4": gpa_4,
        "gpa_10": gpa_10,
        "courses": courses,
        "grades": grades,
    }


def parse_mybk_tkb_tables(page_text: str, tables: list[list[list[str]]]) -> dict[str, Any]:
    """Extract active-term courses, credits, active term code, and primary prefix from MyBK TKB."""
    student_class = _extract_student_class(page_text)
    active_term = ""
    m_cur = re.search(r"(20\d{2}[123])\s*-[^\n]*\(Hiện hành\)", page_text, re.IGNORECASE)
    if m_cur:
        active_term = m_cur.group(1)
    else:
        m_term = re.search(r"\b(20\d{2}[123]|HK\d{3})\b", page_text)
        if m_term:
            active_term = m_term.group(1)

    active_codes: list[str] = []
    active_courses: dict[str, tuple[str, int]] = {}
    prefixes: list[str] = []
    seen: set[str] = set()
    for table in tables:
        tc_col: int | None = None
        if table:
            for col_i, hdr in enumerate(table[0]):
                h_low = hdr.strip().lower()
                if h_low in {
                    "tc",
                    "số tc",
                    "so tc",
                    "tín chỉ",
                    "tin chi",
                    "số tín chỉ",
                    "so tin chi",
                } or ("tín chỉ" in h_low or "tin chi" in h_low or "số tc" in h_low):
                    tc_col = col_i
                    break
        for row in table:
            code_idx = -1
            code = ""
            for idx, cell in enumerate(row):
                m_code = _COURSE_CODE_RE.search(cell.upper())
                if m_code:
                    code_idx = idx
                    code = m_code.group(1)
                    break
            if not code:
                continue
            if code not in seen:
                seen.add(code)
                active_codes.append(code)
            name = (
                row[code_idx + 1].strip()
                if code_idx + 1 < len(row) and not row[code_idx + 1].strip().isdigit()
                else code
            )
            tc_val = 0
            if tc_col is not None and tc_col < len(row):
                raw_tc = row[tc_col].strip()
                if re.fullmatch(r"\d+(?:\.0+)?", raw_tc):
                    parsed_tc = int(float(raw_tc))
                    if 0 <= parsed_tc <= 12:
                        tc_val = parsed_tc
            elif code_idx + 2 < len(row):
                cand = row[code_idx + 2].strip()
                if cand.isdigit() and 0 <= int(cand) <= 10:
                    tc_val = int(cand)
            prev_pair = active_courses.get(code)
            if prev_pair is None or (prev_pair[1] == 0 and tc_val > 0):
                active_courses[code] = (name or code, tc_val)

            for cell in row:
                cell_u = cell.strip().upper()
                m_grp = re.fullmatch(r"([A-Z]{1,4})\d{2}(?:[_/-][A-Z]{1,4}\d{2})?", cell_u)
                if m_grp and cell_u not in _NON_GROUP_CELL_TOKENS:
                    prefixes.append(m_grp.group(1))

    detected_prefix = Counter(prefixes).most_common(1)[0][0] if prefixes else ""
    tkb_rows = parse_tkb_rows_from_tables(page_text, tables, semester_hint=active_term)
    return {
        "active_term": active_term,
        "student_class": student_class,
        "active": active_codes,
        "active_courses": active_courses,
        "detected_prefix": detected_prefix,
        "tkb_rows": tkb_rows,
    }


def _extract_tables_from_html(html: str) -> tuple[str, list[list[list[str]]]]:
    """Extract normalized body text and all HTML tables from raw HTML via BeautifulSoup."""
    soup = BeautifulSoup(html, "html.parser")
    text = soup.get_text("\n", strip=True)
    tables: list[list[list[str]]] = []
    for tbl in soup.find_all("table"):
        rows: list[list[str]] = []
        for tr in tbl.find_all("tr"):
            cells = [
                re.sub(r"\s+", " ", cell.get_text(" ", strip=True)).strip()
                for cell in tr.find_all(["td", "th"])
            ]
            if cells:
                rows.append(cells)
        if rows:
            tables.append(rows)
    return text, tables


def _parse_int_opt(val: Any) -> int | None:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return int(val)
    s = str(val).strip()
    if not s:
        return None
    m = re.match(r"(\d+)(?:\.\d+)?(?:\s*/\s*\d+)?", s)
    return int(m.group(1)) if m else None


def _parse_float_opt(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).strip().replace(",", ".")
    if not s or s in {"--", "-", "N/A", "n/a"}:
        return None
    m = re.match(r"(\d+(?:\.\d+)?)(?:\s*/\s*\d+(?:\.\d+)?)?", s)
    if not m:
        return None
    try:
        return float(m.group(1))
    except ValueError:
        return None


def _extract_student_profile_from_info(
    student_info: Any,
) -> tuple[str, str, str, str]:
    """Extract ``(student_id, student_code, student_class, major_name)`` from MyBK student info."""
    if not isinstance(student_info, dict):
        return "", "", "", ""
    raw_sid = student_info.get("id") or student_info.get("studentId") or student_info.get("svId")
    student_id = str(raw_sid).strip() if raw_sid is not None else ""
    student_code = str(
        student_info.get("code")
        or student_info.get("mssv")
        or student_info.get("maSv")
        or student_info.get("maSV")
        or student_info.get("studentCode")
        or ""
    ).strip()

    raw_class = (
        student_info.get("classCode") or student_info.get("maLop") or student_info.get("lop") or ""
    )
    if not str(raw_class).strip():
        nested_class = student_info.get("class")
        if isinstance(nested_class, dict):
            raw_class = nested_class.get("code") or nested_class.get("name") or ""
    if not str(raw_class).strip():
        nested_lop = student_info.get("lopHoc")
        if isinstance(nested_lop, dict):
            raw_class = nested_lop.get("maLop") or nested_lop.get("code") or ""
    student_class = str(raw_class).strip().upper()

    raw_major = student_info.get("majorName") or student_info.get("tenNganh") or ""
    if not str(raw_major).strip():
        nested_major = student_info.get("major")
        if isinstance(nested_major, dict):
            raw_major = nested_major.get("nameVi") or nested_major.get("name") or ""
    if not str(raw_major).strip():
        nested_nganh = student_info.get("nganh")
        if isinstance(nested_nganh, dict):
            raw_major = nested_nganh.get("tenNganh") or nested_nganh.get("name") or ""
    major_name = str(raw_major).strip()
    return student_id, student_code, student_class, major_name


def _extract_student_name_from_info(student_info: dict[str, Any]) -> str:
    """Extract sanitized display name from MyBK ``get-student-info`` (RAM-only, never MSSV)."""
    if not isinstance(student_info, dict):
        return ""

    def _clean(raw: Any) -> str:
        if raw is None or isinstance(raw, (bool, dict, list)):
            return ""
        text = str(raw)
        text = re.sub(r"<[^>]*>", " ", text)
        text = re.sub(r"[\x00-\x1f\x7f]+", " ", text)
        text = re.sub(r"\s+", " ", text).strip()
        return text

    last_name = _clean(student_info.get("lastName"))
    first_name = _clean(student_info.get("firstName"))
    if last_name or first_name:
        candidate = f"{last_name} {first_name}".strip()
    else:
        candidate = ""
        for key in ("fullName", "hoVaTen", "hoTen", "studentName", "name"):
            val = _clean(student_info.get(key))
            if val:
                candidate = val
                break

    if not candidate or re.fullmatch(r"\d+", candidate):
        return ""
    id_tokens = {
        _clean(student_info.get(k)).lower()
        for k in ("code", "mssv", "maSv", "maSV", "studentCode", "username", "userName")
        if _clean(student_info.get(k))
    }
    if candidate.lower() in id_tokens:
        return ""
    return candidate[:80].rstrip()


def _is_diem_dat_passed(val: Any) -> bool:
    """Return True strictly when MyBK ``diemdat`` / ``diemDat`` indicates passed (``1`` / ``"1"`` / True)."""
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return val == 1
    return str(val or "").strip().lower() in {"1", "true", "dat", "đạt"}


_HCMUT_SPECIAL_SCORE_CODES: dict[float, str] = {
    12.0: "MT",
    13.0: "VT",
    17.0: "RT",
    21.0: "DT",
}


def _normalize_ctdt_api_grade(
    letter_val: Any,
    score_val: Any,
) -> tuple[str | None, float | None]:
    """Normalize MyBK CTĐT/grades JSON letter & score, guarding special codes > 10 (12/13/17/21)."""
    letter_str = str(letter_val).strip() if letter_val is not None else ""
    score_str = str(score_val).strip() if score_val is not None else ""
    if letter_str in {"", "--", "-", "N/A", "n/a"}:
        letter_str = ""
    if score_str in {"", "--", "-", "N/A", "n/a"}:
        score_str = ""
    if not letter_str and not score_str:
        return None, None

    canon_letter = canonicalize_mybk_grade_letter(letter_str)
    if score_str:
        try:
            num_score = float(score_str.replace(",", "."))
        except ValueError:
            num_score = None
        if num_score is not None and num_score > 10.0:
            mapped_letter = _HCMUT_SPECIAL_SCORE_CODES.get(num_score)
            clean_lt = (canon_letter or mapped_letter) if (canon_letter or mapped_letter) else None
            return clean_lt, None

    lt_n, sc_n = normalize_mybk_grade(letter_str or None, score_str or None)
    if sc_n is not None and sc_n > 10.0:
        sc_n = None
    return lt_n or None, sc_n


def _is_ctdt_sentinel_row(row: dict[str, Any]) -> bool:
    """Return True if a curriculum row is a MyBK status sentinel (``msg != 'done'`` with no course code)."""
    msg = str(row.get("msg") or "").strip().lower()
    if not msg or msg == "done":
        return False
    has_code = any(str(row.get(k) or "").strip() for k in ("mamonhoc", "maMonHoc", "ma_mh", "code"))
    return not has_code


def _flatten_grade_items(raw: Any) -> list[dict[str, Any]]:
    """Collect flat grade dicts from either a flat list or semester-nested MyBK grade JSON."""
    out: list[dict[str, Any]] = []

    def _walk(node: Any, inherited_hk: str) -> None:
        if isinstance(node, list):
            for item in node:
                _walk(item, inherited_hk)
            return
        if not isinstance(node, dict):
            return
        cur_hk = str(
            node.get("maHocKy") or node.get("mahocky") or node.get("hocKy") or inherited_hk
        ).strip()
        if any(k in node for k in ("maMonHoc", "mamonhoc", "ma_mh", "courseCode")):
            item_copy = dict(node)
            if cur_hk and "maHocKy" not in item_copy:
                item_copy["maHocKy"] = cur_hk
            out.append(item_copy)
            return
        for v in node.values():
            if isinstance(v, (dict, list)):
                _walk(v, cur_hk)

    _walk(raw, "")
    return out


def parse_mybk_ctdt_api_json(
    student_info: Any,
    ctdt_info: Any,
    ctdt_rows: Any,
    grade_rows: Any,
    grade_terms: Any = None,
) -> dict[str, Any]:
    """Parse MyBK ``/api/`` CTĐT & grades JSON into the same schema as ``parse_mybk_ctdt_tables``."""
    s_info = student_info if isinstance(student_info, dict) else {}
    c_info: dict[str, Any] = {}
    if isinstance(ctdt_info, dict):
        c_info = ctdt_info
    elif isinstance(ctdt_info, list) and ctdt_info and isinstance(ctdt_info[0], dict):
        c_info = ctdt_info[0]

    _, _, student_class, fallback_major = _extract_student_profile_from_info(s_info)
    program_code = str(
        c_info.get("mactdt") or c_info.get("maCtdt") or c_info.get("programCode") or ""
    ).strip()
    program_name = str(
        c_info.get("tenctdt")
        or c_info.get("tenCtdt")
        or c_info.get("programName")
        or program_code
        or fallback_major
        or ""
    ).strip()
    if not program_code:
        program_code = _extract_program_code_from_text(program_name)

    raw_fac = (
        c_info.get("tenkhoa")
        or c_info.get("tenKhoa")
        or c_info.get("facultyName")
        or s_info.get("facultyName")
        or s_info.get("tenKhoa")
        or ""
    )
    if not str(raw_fac).strip():
        nested_fac = s_info.get("faculty") or s_info.get("khoa")
        if isinstance(nested_fac, dict):
            raw_fac = (
                nested_fac.get("nameVi")
                or nested_fac.get("tenKhoa")
                or nested_fac.get("name")
                or ""
            )
    faculty_name = str(raw_fac).strip()

    cohort_year = _parse_cohort_year_opt(
        c_info.get("namapdung")
        if c_info.get("namapdung") is not None
        else (
            c_info.get("namApDung")
            or c_info.get("cohortYear")
            or s_info.get("cohortYear")
            or s_info.get("khoaHoc")
        )
    )

    raw_sotctl = (
        c_info.get("sotctl")
        if c_info.get("sotctl") is not None
        else (c_info.get("soTcTl") or c_info.get("earnedCredits"))
    )
    earned_credits, parsed_total_req = _parse_credit_pair(raw_sotctl)
    if parsed_total_req is None:
        for tot_key in (
            "tongtc",
            "tongTc",
            "tongSoTc",
            "tongSoTinChi",
            "soTcYeuCau",
            "soTinChiYeuCau",
            "totalCredits",
        ):
            if c_info.get(tot_key) is not None:
                parsed_total_req = _parse_int_opt(c_info.get(tot_key))
                if parsed_total_req is not None:
                    break
    total_credits_required = (
        parsed_total_req if (parsed_total_req is not None and parsed_total_req > 0) else 0
    )
    gpa_4 = _parse_float_opt(
        c_info.get("tbtlhe4")
        if c_info.get("tbtlhe4") is not None
        else (c_info.get("tbtlHe4") or c_info.get("gpa4"))
    )
    gpa_10 = _parse_float_opt(
        c_info.get("tbtlhe10")
        if c_info.get("tbtlhe10") is not None
        else (c_info.get("tbtlHe10") or c_info.get("gpa10"))
    )

    courses: dict[str, WorkspaceCourse] = {}
    grades: dict[str, Grade] = {}

    if isinstance(ctdt_rows, list):
        for row in ctdt_rows:
            if not isinstance(row, dict) or _is_ctdt_sentinel_row(row):
                continue
            raw_code = str(
                row.get("mamonhoc")
                or row.get("maMonHoc")
                or row.get("ma_mh")
                or row.get("code")
                or ""
            ).strip()
            m_code = _CTDT_OR_GRADE_CODE_RE.search(raw_code.upper())
            if not m_code:
                continue
            code = m_code.group(1)
            name = str(
                row.get("tenmonhoc")
                or row.get("tenMonHoc")
                or row.get("ten_mh")
                or row.get("name")
                or code
            ).strip()
            tc_parsed = _parse_int_opt(
                row.get("sotc")
                if row.get("sotc") is not None
                else (row.get("soTc") or row.get("soTinChi") or row.get("credits"))
            )
            credits_val = tc_parsed if (tc_parsed is not None and 0 <= tc_parsed <= 12) else 0
            catalog = str(
                row.get("tenkhoikienthuc")
                or row.get("tenKhoiKienThuc")
                or row.get("khoikienthuc")
                or row.get("catalog")
                or ""
            ).strip()
            mand_raw = row.get("khoikienthucbatbuoc")
            is_mand = bool(
                mand_raw is True
                or str(mand_raw or "").strip().lower() in {"1", "true", "bắt buộc", "bat buoc"}
            )

            fee_tc = billable_count(first_field(row, BILLABLE_KEYS))
            fee_term = first_field(row, BILLING_TERM_KEYS)
            prev = courses.get(code)
            if prev is not None:
                courses[code] = WorkspaceCourse(
                    code=code,
                    name=prev.name if len(prev.name) >= len(name) else (name or code),
                    credits=credits_val if credits_val > 0 else prev.credits,
                    billable_credits=fee_tc if fee_tc is not None else prev.billable_credits,
                    billing_term=fee_term or prev.billing_term,
                    catalog=prev.catalog or catalog,
                    is_mandatory=prev.is_mandatory or is_mand,
                )
            else:
                courses[code] = WorkspaceCourse(
                    code=code,
                    name=name or code,
                    credits=credits_val,
                    billable_credits=fee_tc,
                    billing_term=fee_term,
                    catalog=catalog,
                    is_mandatory=is_mand,
                )

            letter_val = (
                row.get("diemchu") if row.get("diemchu") is not None else row.get("diemChu")
            )
            score_val = row.get("diemso") if row.get("diemso") is not None else row.get("diemSo")
            ctdt_diem_dat_raw = (
                row.get("diemdat") if row.get("diemdat") is not None else row.get("diemDat")
            )
            try:
                lt_n, sc_n = _normalize_ctdt_api_grade(letter_val, score_val)
                ctdt_synthesized_dt = (
                    lt_n is None and sc_n is None and _is_diem_dat_passed(ctdt_diem_dat_raw)
                )
                if ctdt_synthesized_dt:
                    lt_n = "DT"
                if lt_n is not None or sc_n is not None:
                    grades[code] = _merge_best_grade(
                        grades.get(code),
                        code,
                        lt_n,
                        sc_n,
                        synthesized_dt=ctdt_synthesized_dt,
                    )
            except ValueError:
                pass

    flat_grades = _flatten_grade_items(grade_rows)
    flat_grades.sort(key=lambda item: str(item.get("maHocKy") or item.get("mahocky") or ""))
    grade_row_attempt_keys: dict[str, set[tuple[str, str, float | None]]] = defaultdict(set)
    for row_idx, row in enumerate(flat_grades):
        raw_code = str(
            row.get("maMonHoc")
            or row.get("mamonhoc")
            or row.get("ma_mh")
            or row.get("courseCode")
            or ""
        ).strip()
        m_code = _CTDT_OR_GRADE_CODE_RE.search(raw_code.upper())
        if not m_code:
            continue
        code = m_code.group(1)
        name = str(
            row.get("tenMonHoc") or row.get("tenmonhoc") or row.get("ten_mh") or code
        ).strip()
        tc_parsed = _parse_int_opt(
            row.get("soTinChi") if row.get("soTinChi") is not None else row.get("sotc")
        )
        credits_val = tc_parsed if (tc_parsed is not None and 0 <= tc_parsed <= 12) else 0
        if code not in courses:
            courses[code] = WorkspaceCourse(
                code=code, name=name or code, credits=credits_val, outside_ctdt=True
            )
        elif courses[code].credits == 0 and credits_val > 0:
            courses[code] = courses[code].model_copy(update={"credits": credits_val})

        letter_val = row.get("diemChu") if row.get("diemChu") is not None else row.get("diemchu")
        score_val = row.get("diemSo") if row.get("diemSo") is not None else row.get("diemso")
        diem_dat_raw = row.get("diemDat") if row.get("diemDat") is not None else row.get("diemdat")
        diem_dat = _is_diem_dat_passed(diem_dat_raw)
        row_hk = str(row.get("maHocKy") or row.get("mahocky") or row.get("hocKy") or "").strip()
        try:
            lt_n, sc_n = _normalize_ctdt_api_grade(letter_val, score_val)
            synthesized_dt = lt_n is None and sc_n is None and diem_dat
            if synthesized_dt:
                lt_n = "DT"
            if lt_n is not None or sc_n is not None:
                attempt_key = (row_hk if row_hk else f"row:{row_idx}", lt_n or "", sc_n)
                grade_row_attempt_keys[code].add(attempt_key)
                next_attempts = max(1, len(grade_row_attempt_keys[code]))
                grades[code] = _merge_best_grade(
                    grades.get(code),
                    code,
                    lt_n,
                    sc_n,
                    synthesized_dt=synthesized_dt,
                    attempts=next_attempts,
                )
        except ValueError:
            pass

    # Fallback earned_credits / GPA from BANGDIEM_HOCKY term summaries (latest non-null term)
    term_items: list[dict[str, Any]] = []
    if isinstance(grade_terms, list):
        term_items = [x for x in grade_terms if isinstance(x, dict)]
    elif isinstance(grade_terms, dict):
        if any(
            k in grade_terms
            for k in (
                "soTCTLChung",
                "diemTBTLChung",
                "diemTBTLChungHe4",
                "maNamHocHocKy",
                "maHocKy",
            )
        ):
            term_items = [grade_terms]
        else:
            for v in grade_terms.values():
                if isinstance(v, list):
                    term_items.extend(x for x in v if isinstance(x, dict))
    term_items.sort(
        key=lambda item: str(
            item.get("maNamHocHocKy")
            or item.get("maHocKy")
            or item.get("mahocky")
            or item.get("hocKy")
            or ""
        ),
        reverse=True,
    )
    # Fallback earned_credits / GPA from BANGDIEM_HOCKY term summaries:
    # Skip ungraded in-progress term rows with 0 / 0.0 when an earlier completed term has > 0!
    fallback_zero_tctl: int | None = None
    fallback_zero_gpa4: float | None = None
    fallback_zero_gpa10: float | None = None
    for term_row in term_items:
        if earned_credits is None:
            tctl_val = _parse_int_opt(
                term_row.get("soTCTLChung")
                if term_row.get("soTCTLChung") is not None
                else (term_row.get("sotctlchung") or term_row.get("soTcTlChung"))
            )
            if tctl_val is not None:
                if tctl_val > 0:
                    earned_credits = tctl_val
                elif fallback_zero_tctl is None:
                    fallback_zero_tctl = tctl_val
        has_explicit_gpa4 = any(
            term_row.get(k) is not None
            for k in ("diemTBTLChungHe4", "diemTbtlChungHe4", "tbtlHe4", "tbtlhe4")
        )
        if gpa_4 is None and has_explicit_gpa4:
            for k4 in ("diemTBTLChungHe4", "diemTbtlChungHe4", "tbtlHe4", "tbtlhe4"):
                v4 = _parse_float_opt(term_row.get(k4))
                if v4 is not None:
                    if v4 > 0.0:
                        gpa_4 = v4
                    elif fallback_zero_gpa4 is None:
                        fallback_zero_gpa4 = v4
                    break
        tbtl_chung = _parse_float_opt(
            term_row.get("diemTBTLChung")
            if term_row.get("diemTBTLChung") is not None
            else term_row.get("diemTbtlChung")
        )
        if tbtl_chung is not None and gpa_10 is None:
            if tbtl_chung > 0.0:
                gpa_10 = tbtl_chung
            elif fallback_zero_gpa10 is None:
                fallback_zero_gpa10 = tbtl_chung

    if earned_credits is None and fallback_zero_tctl is not None:
        earned_credits = fallback_zero_tctl
    if gpa_4 is None and fallback_zero_gpa4 is not None:
        gpa_4 = fallback_zero_gpa4
    if gpa_10 is None and fallback_zero_gpa10 is not None:
        gpa_10 = fallback_zero_gpa10

    return {
        "program_name": program_name,
        "program_code": program_code,
        "billing_program": first_field(c_info, BILLING_PROGRAM_KEYS)
        or first_field(s_info, BILLING_PROGRAM_KEYS),
        "faculty_name": faculty_name,
        "cohort_year": cohort_year,
        "student_class": student_class,
        "earned_credits": earned_credits,
        "total_credits_required": total_credits_required,
        "gpa_4": gpa_4,
        "gpa_10": gpa_10,
        "courses": courses,
        "grades": grades,
    }


def parse_mybk_schedule_api_json(
    schedule_rows: Any,
    *,
    active_term: str = "",
    student_class: str = "",
) -> dict[str, Any]:
    """Parse MyBK ``/api/v1/student/schedule`` JSON into the same schema as ``parse_mybk_tkb_tables``."""
    raw_items: list[dict[str, Any]] = []
    if isinstance(schedule_rows, list):
        raw_items = [x for x in schedule_rows if isinstance(x, dict)]
    elif isinstance(schedule_rows, dict):
        for v in schedule_rows.values():
            if isinstance(v, list):
                raw_items.extend(x for x in v if isinstance(x, dict))

    normalized: list[dict[str, Any]] = []
    prefixes: list[str] = []
    for item in raw_items:
        raw_subj = item.get("subject")
        subj: dict[str, Any] = raw_subj if isinstance(raw_subj, dict) else {}
        code = str(
            subj.get("code")
            or item.get("maMonHoc")
            or item.get("subjectCode")
            or item.get("code")
            or ""
        ).strip()
        name = str(
            subj.get("nameVi")
            or subj.get("name")
            or item.get("tenMonHoc")
            or item.get("subjectName")
            or code
        ).strip()
        credits_raw = (
            subj.get("numOfCredits")
            if subj.get("numOfCredits") is not None
            else (item.get("soTinChi") if item.get("soTinChi") is not None else item.get("credits"))
        )
        group = str(
            item.get("classGroup")
            or item.get("group")
            or item.get("nhomTo")
            or item.get("nhom")
            or ""
        ).strip()
        m_grp = re.fullmatch(r"([A-Z]{1,2})\d{2}(?:_[A-Z]{1,2}\d{2})?", group.upper())
        if m_grp:
            prefixes.append(m_grp.group(1))

        day_val = (
            item.get("dayOfWeek")
            if item.get("dayOfWeek") is not None
            else (item.get("thu") if item.get("thu") is not None else item.get("weekday"))
        )
        start_time = str(item.get("startTime") or "").strip()
        end_time = str(item.get("endTime") or "").strip()
        gio_hoc = (
            f"{start_time} - {end_time}"
            if (start_time and end_time)
            else str(item.get("gioHoc") or item.get("time") or "").strip()
        )
        start_lesson = _parse_int_opt(item.get("startLesson"))
        num_lesson = _parse_int_opt(item.get("numOfLesson"))
        if start_lesson is not None and num_lesson is not None and num_lesson > 0:
            tiet = f"{start_lesson}-{start_lesson + num_lesson - 1}"
        else:
            tiet = str(item.get("tiet") or item.get("periods") or "").strip()

        room_obj = item.get("room")
        if isinstance(room_obj, dict):
            room_code = str(room_obj.get("code") or room_obj.get("name") or "").strip()
            raw_bldg = room_obj.get("building")
            bldg: dict[str, Any] = raw_bldg if isinstance(raw_bldg, dict) else {}
            raw_campus = bldg.get("campus")
            campus_obj: dict[str, Any] = raw_campus if isinstance(raw_campus, dict) else {}
            campus_code = str(campus_obj.get("code") or campus_obj.get("name") or "").strip()
        else:
            room_code = str(room_obj or item.get("phong") or "").strip()
            campus_code = str(item.get("coSo") or item.get("campus") or "").strip()

        weeks_val = (
            item.get("weekSeriesDisplay")
            if item.get("weekSeriesDisplay") is not None
            else (item.get("tuanHoc") if item.get("tuanHoc") is not None else item.get("weeks"))
        )
        normalized.append(
            {
                "hocKy": str(item.get("semesterYear") or item.get("hocKy") or active_term),
                "maMonHoc": code,
                "tenMonHoc": name,
                "soTinChi": credits_raw if credits_raw is not None else 0,
                "billable_credits": first_field(item, BILLABLE_KEYS)
                or first_field(subj, BILLABLE_KEYS),
                "nhomTo": group,
                "thu": day_val if day_val is not None else "",
                "gioHoc": gio_hoc,
                "tiet": tiet,
                "phong": room_code,
                "coSo": campus_code,
                "tuanHoc": weeks_val if weeks_val is not None else "",
            }
        )

    payloads: list[Any] = [normalized]
    if raw_items:
        payloads.append(raw_items)
    active_codes, active_courses = extract_active_from_tkb_json(payloads, active_term)
    tkb_rows = extract_tkb_rows_from_json(payloads, active_term)
    for row in tkb_rows:
        if row.code not in active_codes:
            active_codes.append(row.code)
        prev_pair = active_courses.get(row.code)
        if prev_pair is None or (prev_pair[1] == 0 and row.credits > 0):
            active_courses[row.code] = (row.name or row.code, row.credits)
        m_grp = re.fullmatch(r"([A-Z]{1,2})\d{2}(?:_[A-Z]{1,2}\d{2})?", row.group.upper())
        if m_grp:
            prefixes.append(m_grp.group(1))

    detected_prefix = Counter(prefixes).most_common(1)[0][0] if prefixes else ""
    return {
        "active_term": active_term,
        "student_class": student_class,
        "active": active_codes,
        "active_courses": active_courses,
        "detected_prefix": detected_prefix,
        "tkb_rows": tkb_rows,
    }


def _ranked_semesters_from_api(semesters_raw: Any) -> list[str]:
    """Return candidate semester codes: current term first, then descending codes."""
    items: list[dict[str, Any]] = []
    if isinstance(semesters_raw, list):
        items = [x for x in semesters_raw if isinstance(x, dict)]
    elif isinstance(semesters_raw, dict):
        for v in semesters_raw.values():
            if isinstance(v, list):
                items.extend(x for x in v if isinstance(x, dict))
    if not items:
        return []

    def _code_of(it: dict[str, Any]) -> str:
        for k in ("semesterYear", "code", "maHocKy", "hocKy", "value", "id"):
            v = it.get(k)
            if v is not None and str(v).strip():
                return str(v).strip()
        return ""

    current_codes: list[str] = []
    other_codes: list[str] = []
    for it in items:
        code = _code_of(it)
        if not code:
            continue
        is_cur = any(
            bool(it.get(flag))
            for flag in ("isCurrent", "current", "hienHanh", "isActive", "active")
        )
        label = str(it.get("name") or it.get("label") or it.get("tenHocKy") or "")
        if is_cur or re.search(r"hi[eệ]n\s*h[aà]nh", label, re.IGNORECASE):
            current_codes.append(code)
        else:
            other_codes.append(code)

    current_codes.sort(key=lambda c: int(c) if c.isdigit() else 0, reverse=True)
    other_codes.sort(key=lambda c: int(c) if c.isdigit() else 0, reverse=True)
    return list(dict.fromkeys([*current_codes, *other_codes]))


def _select_active_semester_from_api(semesters_raw: Any) -> str:
    """Pick the current/latest semester code (e.g. '20261') from ``/api/v1/semester-year/short``."""
    ranked = _ranked_semesters_from_api(semesters_raw)
    return ranked[0] if ranked else ""


def _extract_real_hocky_ids(form_page_html: str) -> list[str]:
    """Extract sorted descending numeric hocKyId values actually present in DKMH HTML."""
    if not form_page_html:
        return []
    hocky_matches = re.findall(
        r"ketQuaDangKyView\s*\(\s*this\s*,\s*(\d+)\s*\)"
        r"|getDanhSachDotDK\s*\(\s*this\s*,\s*(\d+)\s*\)"
        r"|hocKyId['\"]?\s*[:=]\s*['\"]?(\d+)"
        r"|data-hocky-id=['\"]?(\d+)",
        form_page_html,
    )
    hocky_ids = list(
        dict.fromkeys(next((g for g in groups if g), "") for groups in hocky_matches if any(groups))
    )
    soup = BeautifulSoup(form_page_html, "html.parser")
    for sel in soup.find_all("select"):
        sel_meta = f"{sel.get('id') or ''} {sel.get('name') or ''}".lower()
        sel_text = sel.get_text(" ", strip=True).lower()
        if any(tok in sel_meta for tok in ("hocky", "hoc_ky", "semester")) or any(
            tok in sel_text for tok in ("học kỳ", "hoc ky", "hk2", "202")
        ):
            for opt in sel.find_all("option"):
                val = str(opt.get("value") or "").strip()
                if re.fullmatch(r"\d{3,4}", val) and val not in hocky_ids:
                    hocky_ids.append(val)
    hocky_ids.sort(key=lambda x: int(x) if x.isdigit() else 0, reverse=True)
    return hocky_ids


def _extract_hocky_ids(form_page_html: str) -> list[str]:
    """Extract sorted descending numeric hocKyId candidates from DKMH form HTML."""
    real_ids = _extract_real_hocky_ids(form_page_html)
    if real_ids:
        return real_ids
    logger.warning("DKMH HTML contained no numeric hocKyId; falling back to default hocKyId=710.")
    return ["710"]


_DKMH_MHID_ONCLICK_RE = re.compile(
    r"getThongTinNhomLopMonHoc\s*\(\s*this\s*,\s*['\"]?(\d+)['\"]?\s*(?:,|\))"
)


def _extract_dkmh_row_mhid(tr: Any) -> str:
    """Extract numeric monHocId from a search row's onclick or any clickable descendant."""
    onclick = str(tr.get("onclick") or "")
    m = _DKMH_MHID_ONCLICK_RE.search(onclick)
    if m:
        return m.group(1)
    for child in tr.find_all(onclick=True):
        m_ch = _DKMH_MHID_ONCLICK_RE.search(str(child.get("onclick") or ""))
        if m_ch:
            return m_ch.group(1)
    return ""


def _parse_dkmh_search_quick_ids(search_html: str, quick_codes: tuple[str, ...]) -> dict[str, str]:
    """Extract {course_code: monHocId} for requested quick_codes from searchMonHocDangKy HTML."""
    found: dict[str, str] = {}
    soup = BeautifulSoup(search_html, "html.parser")
    for tr in soup.find_all("tr"):
        mh_id = _extract_dkmh_row_mhid(tr)
        if not mh_id:
            continue
        for td in tr.find_all("td"):
            cell = td.get_text(" ", strip=True).upper()
            if cell in quick_codes:
                found[cell] = mh_id
                break
            m_c = _COURSE_CODE_RE.search(cell)
            if m_c and m_c.group(1) in quick_codes:
                found[m_c.group(1)] = mh_id
                break
    return found


def _parse_dkmh_search_all_ids(search_html: str) -> dict[str, tuple[str, str, int]]:
    """Extract {course_code: (monHocId, name, credits)} from searchMonHocDangKy HTML."""
    found: dict[str, tuple[str, str, int]] = {}
    soup = BeautifulSoup(search_html, "html.parser")
    for tr in soup.find_all("tr"):
        mh_id = _extract_dkmh_row_mhid(tr)
        if not mh_id:
            continue
        cells = [td.get_text(" ", strip=True) for td in tr.find_all("td")]
        code_idx = -1
        code = ""
        for idx_c, cell in enumerate(cells):
            if re.fullmatch(r"[A-Z]{2}\d{3}[0-9A-Z]", cell.strip().upper()):
                code_idx = idx_c
                code = cell.strip().upper()
                break
        if code_idx < 0:
            for idx_c, cell in enumerate(cells):
                m_c = _COURSE_CODE_RE.search(cell.strip().upper())
                if m_c:
                    code_idx = idx_c
                    code = m_c.group(1)
                    break
        if code_idx >= 0 and code:
            name_c = cells[code_idx + 1] if code_idx + 1 < len(cells) else ""
            tc_c = -1
            if code_idx + 2 < len(cells):
                raw_tc = billable_count(cells[code_idx + 2])
                if raw_tc is not None and raw_tc <= 30:
                    tc_c = raw_tc
            found[code] = (mh_id, name_c, tc_c)
    return found


def _expand_sparse_search_prefixes(
    wanted_codes: set[str],
    registered_d1: dict[str, str],
    active_set: set[str],
) -> list[str]:
    """Build resilient 4-char DKMH search prefixes when CTĐT returns few or zero courses."""
    prefixes: set[str] = {c[:4] for c in wanted_codes if len(c) >= 4}
    faculties: set[str] = set()
    for code in wanted_codes | set(registered_d1) | active_set:
        if len(code) >= 2 and code[:2].isalpha():
            fac = code[:2].upper()
            if fac not in {"LA", "PE", "MI", "SA", "SK"}:
                faculties.add(fac)
    if not faculties:
        faculties.add("CO")
    for fac in sorted(faculties):
        prefixes.update({f"{fac}10", f"{fac}20", f"{fac}30"})
        if fac == "CO":
            prefixes.add("CO31")
    prefixes.update({"SP10", "IM10", "MT10", "MT20", "LA10", "LA20"})
    return sorted(prefixes)


def _normalize_optional_term(raw: Any) -> str:
    """Normalize a term-like value ('20261', '261', 'HK261') into 'HK261', or '' if unrecognized."""
    if raw is None:
        return ""
    s = str(raw).strip()
    m = _DOT_TERM_ONLY_RE.search(s)
    return _normalize_term_code(m.group(1)) if m else ""


def extract_active_from_tkb_json(
    payloads: list[Any], active_term_hint: str = ""
) -> tuple[list[str], dict[str, tuple[str, int]]]:
    """Extract active-term course codes and (name, credits) from passive MyBK TKB JSON responses."""
    target_term = _normalize_optional_term(active_term_hint)
    codes: list[str] = []
    seen: set[str] = set()
    courses: dict[str, tuple[str, int]] = {}

    code_keys = ("maMonHoc", "ma_mh", "maMH", "msmh", "courseCode", "course_code", "code")
    name_keys = ("tenMonHoc", "ten_mh", "tenMH", "courseName", "course_name", "name")
    tc_keys = ("soTinChi", "so_tc", "soTC", "tinChi", "credits", "tc")
    term_keys = ("hocKy", "maHocKy", "hk", "hoc_ky", "term", "namHocHocKy", "semester")

    def _walk(node: Any, inherited_term: str) -> None:
        if isinstance(node, list):
            for item in node:
                _walk(item, inherited_term)
            return
        if not isinstance(node, dict):
            return

        cur_term = inherited_term
        for tk in term_keys:
            if tk in node:
                parsed_t = _normalize_optional_term(node.get(tk))
                if parsed_t:
                    cur_term = parsed_t
                    break

        found_code = ""
        for ck in code_keys:
            val = node.get(ck)
            if isinstance(val, str):
                m = _COURSE_CODE_RE.fullmatch(val.strip().upper())
                if m:
                    found_code = m.group(1)
                    break

        if found_code and (not target_term or not cur_term or cur_term == target_term):
            name_val = ""
            for nk in name_keys:
                v = node.get(nk)
                if isinstance(v, str) and v.strip():
                    name_val = v.strip()
                    break
            tc_val = 0
            for tck in tc_keys:
                v = node.get(tck)
                if isinstance(v, (int, float)) and 0 <= int(v) <= 12:
                    tc_val = int(v)
                    break
                if isinstance(v, str) and re.fullmatch(r"\d+(?:\.0+)?", v.strip()):
                    parsed_tc = int(float(v.strip()))
                    if 0 <= parsed_tc <= 12:
                        tc_val = parsed_tc
                        break
            if found_code not in seen:
                seen.add(found_code)
                codes.append(found_code)
            prev = courses.get(found_code)
            if prev is None or (prev[1] == 0 and tc_val > 0):
                courses[found_code] = (name_val or (prev[0] if prev else found_code), tc_val)

        for v in node.values():
            if isinstance(v, (dict, list)):
                _walk(v, cur_term)

    for payload in payloads:
        _walk(payload, "")
    return codes, courses


def parse_dkmh_semester_map(form_html: str) -> dict[str, str]:
    """Map canonical term codes (e.g. 'HK261' -> '700') from DKMH dangKyMonHocForm HTML."""
    soup = BeautifulSoup(form_html, "html.parser")
    sem_map: dict[str, str] = {}
    id_re = re.compile(r"(?:ketQuaDangKyView|getDanhSachDotDK)\s*\(\s*this\s*,\s*(\d+)\s*\)")
    for elem in soup.find_all(onclick=True):
        onclick = str(elem.get("onclick") or "")
        m = id_re.search(onclick)
        if not m:
            continue
        hk_id = m.group(1)
        row_node = elem if elem.name == "tr" else (elem.find_parent("tr") or elem)
        row_text = row_node.get_text(" ", strip=True)
        term_canon = _normalize_optional_term(row_text)
        if term_canon and term_canon not in sem_map:
            sem_map[term_canon] = hk_id
    return sem_map


def parse_dkmh_term_courses_html(html: str) -> tuple[list[str], dict[str, tuple[str, int]]]:
    """Parse all registered courses and credits from a read-only DKMH ketQuaDangKyView response."""
    soup = BeautifulSoup(html, "html.parser")
    codes: list[str] = []
    seen: set[str] = set()
    courses: dict[str, tuple[str, int]] = {}

    # 1. Panel titles (same markup as getKetQuaDangKy.action)
    for panel in soup.find_all("div", class_="panel"):
        title = panel.find(class_="panel-title")
        if title is None:
            continue
        txt = title.get_text(" ", strip=True)
        m_code = _COURSE_CODE_RE.search(txt.upper())
        if not m_code:
            continue
        code = m_code.group(1)
        name_clean = re.sub(
            r"^\s*" + re.escape(code) + r"\s*[-:]?\s*", "", txt, flags=re.IGNORECASE
        ).strip()
        if code not in seen:
            seen.add(code)
            codes.append(code)
        if code not in courses:
            courses[code] = (name_clean or code, 0)

    # 2. Table rows (handles both summary table and detail tables)
    for tbl in soup.find_all("table"):
        rows = [
            [c.get_text(" ", strip=True) for c in tr.find_all(["td", "th"])]
            for tr in tbl.find_all("tr")
        ]
        if not rows:
            continue
        parsed_tbl = parse_mybk_tkb_tables("", [rows])
        for code in parsed_tbl["active"]:
            if code not in seen:
                seen.add(code)
                codes.append(code)
            name_c, tc_c = parsed_tbl["active_courses"].get(code, (code, 0))
            prev = courses.get(code)
            if prev is None or (prev[1] == 0 and tc_c > 0):
                courses[code] = (
                    name_c
                    if len(name_c) >= len(prev[0] if prev else "")
                    else (prev[0] if prev else code),
                    tc_c if tc_c > 0 else (prev[1] if prev else 0),
                )

    return codes, courses

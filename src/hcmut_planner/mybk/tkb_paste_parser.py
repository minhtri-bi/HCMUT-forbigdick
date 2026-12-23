"""MyBK TKB paste, HTML table, and JSON timetable row extractors (Layer 4).

MIT License Attribution:
    Student 2024+ / Legacy MyBK tab-separated timetable paste parsing is adapted from
    ``bkalendar/core`` (Copyright (c) 2022 BKalendar, MIT License).
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any, Literal

from ..domain.calendar_math import (
    _SEM_LONG_RE,
    _SEM_SHORT_RE,
    _weeks_list_to_indexed_tuple,
    parse_semester_number,
    parse_week_pipe_string,
    period_to_hm,
)
from ..domain.models import TkbCalendarRow
from ..domain.text import COURSE_CODE_FIND_RE as _COURSE_CODE_RE
from .offering_evidence import BILLABLE_HEADERS, BILLABLE_KEYS, billable_count, first_field

_TIME_RANGE_RE = re.compile(r"(\d{1,2})\s*:\s*(\d{2})\s*[-–]\s*(\d{1,2})\s*:\s*(\d{2})")


def _parse_weekday_cell(raw: str) -> int | None:
    cleaned = raw.strip().lower()
    if not cleaned or cleaned in {"--", "-", "0", "none", "chưa có"}:
        return None
    if (
        cleaned in {"cn", "chủ nhật", "chu nhat", "8"}
        or "chủ nhật" in cleaned
        or "chu nhat" in cleaned
    ):
        return 8
    m = re.search(r"(\d)", cleaned)
    if not m:
        return None
    val = int(m.group(1))
    return val if 2 <= val <= 8 else None


def _parse_time_range(raw: str) -> tuple[tuple[int, int], tuple[int, int]] | None:
    m = _TIME_RANGE_RE.search(raw.strip())
    if not m:
        return None
    sh, sm, eh, em = int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4))
    if sh == 0 and sm == 0 and eh == 0 and em == 0:
        return None
    if not (0 <= sh <= 23 and 0 <= sm <= 59 and 0 <= eh <= 23 and 0 <= em <= 59):
        return None
    return (sh, sm), (eh, em)


def _parse_periods_to_hm(raw: str) -> tuple[tuple[int, int], tuple[int, int]] | None:
    cleaned = raw.strip()
    if not cleaned or cleaned in {"--", "-", "0-0", "0 - 0"}:
        return None
    nums = [int(x) for x in re.findall(r"\d+", cleaned)]
    nums = [n for n in nums if 1 <= n <= 16]
    if not nums:
        return None
    return period_to_hm(min(nums), max(nums))


def _normalize_header_token(text: str) -> str:
    nfd = unicodedata.normalize("NFD", text.strip().lower())
    return re.sub(r"\s+", " ", nfd)


def _safe_credits(raw: str) -> int:
    s = raw.strip().replace(",", ".")
    if not s or s in {"--", "-"}:
        return 0
    try:
        val = round(float(s))
        return val if 0 <= val <= 30 else 0
    except ValueError:
        return 0


def _build_row_from_cells(
    *,
    semester_str: str,
    code_raw: str,
    name_raw: str,
    credits_raw: str,
    billable_raw: str,
    group_raw: str,
    weekday_raw: str,
    periods_raw: str,
    time_raw: str,
    room_raw: str,
    campus_raw: str,
    weeks_raw: str,
) -> TkbCalendarRow | None:
    m_code = _COURSE_CODE_RE.search(code_raw.strip().upper())
    if not m_code:
        return None
    weekday = _parse_weekday_cell(weekday_raw)
    if weekday is None:
        return None

    time_clean = time_raw.strip()
    if time_clean in {"--", "-", "0:00 - 0:00", "00:00 - 00:00"}:
        return None
    hm_pair = _parse_time_range(time_clean) if time_clean else None
    if hm_pair is None:
        hm_pair = _parse_periods_to_hm(periods_raw)
    if hm_pair is None:
        return None

    weeks = parse_week_pipe_string(weeks_raw, semester=semester_str or None)
    if not weeks or all(w is None for w in weeks):
        return None

    return TkbCalendarRow(
        semester=semester_str.strip(),
        code=m_code.group(1),
        name=name_raw.strip() or m_code.group(1),
        credits=_safe_credits(credits_raw),
        billable_credits=billable_count(billable_raw),
        group=group_raw.strip(),
        weekday=weekday,
        start_hm=hm_pair[0],
        end_hm=hm_pair[1],
        periods=periods_raw.strip(),
        room=room_raw.strip(),
        campus=campus_raw.strip(),
        weeks=weeks,
    )


def parse_bkalendar_paste(
    raw_text: str,
    semester_hint: str = "",
) -> tuple[int, list[TkbCalendarRow]]:
    """Parse MyBK Student 2024+ (12-col) or Legacy (11-col) tab-separated timetable paste."""
    if not raw_text or not raw_text.strip():
        raise ValueError("Vui lòng dán nội dung thời khóa biểu từ trang MyBK (Ctrl+A → Ctrl+V).")

    lines = [ln.rstrip("\r") for ln in raw_text.splitlines()]
    detected_sem: int | None = None
    if semester_hint.strip():
        parsed_hint = parse_semester_number(semester_hint, default=-1)
        if parsed_hint != -1:
            detected_sem = parsed_hint

    if detected_sem is None:
        for ln in lines:
            m_long = _SEM_LONG_RE.search(ln)
            if m_long:
                detected_sem = (int(m_long.group(2)) % 100) * 10 + int(m_long.group(1))
                break

    rows: list[TkbCalendarRow] = []
    seen_keys: set[tuple[Any, ...]] = set()
    mode: Literal["unknown", "student_2024", "student_legacy"] = "unknown"

    for ln in lines:
        stripped = ln.strip()
        if not stripped:
            continue
        low_nfd = _normalize_header_token(stripped)
        if "\t" in ln:
            cols = [c.strip() for c in ln.split("\t")]
            hdr_norm = [_normalize_header_token(c) for c in cols]
            if (
                len(cols) >= 12
                and "hoc"
                in unicodedata.normalize("NFKD", hdr_norm[0]).encode("ascii", "ignore").decode()
                and "ma"
                in unicodedata.normalize("NFKD", hdr_norm[1]).encode("ascii", "ignore").decode()
            ):
                mode = "student_2024"
                continue
            if (
                len(cols) == 11
                and "ma"
                in unicodedata.normalize("NFKD", hdr_norm[0]).encode("ascii", "ignore").decode()
                and "ten"
                in unicodedata.normalize("NFKD", hdr_norm[1]).encode("ascii", "ignore").decode()
            ):
                mode = "student_legacy"
                continue

            if stripped.startswith(("Trình bày từ dòng", "Tổng số tín chỉ đăng ký")):
                continue

            row_obj: TkbCalendarRow | None = None
            if len(cols) >= 12 and (
                mode == "student_2024"
                or (
                    re.fullmatch(r"20\d{2}[123]", cols[0])
                    and _COURSE_CODE_RE.search(cols[1].upper())
                )
            ):
                row_sem_num = (
                    parse_semester_number(cols[0], default=-1)
                    if re.fullmatch(r"20\d{2}[123]", cols[0])
                    else -1
                )
                if detected_sem is None and row_sem_num != -1:
                    detected_sem = row_sem_num
                if detected_sem is not None and row_sem_num != -1 and row_sem_num != detected_sem:
                    continue
                row_obj = _build_row_from_cells(
                    semester_str=cols[0],
                    code_raw=cols[1],
                    name_raw=cols[2],
                    credits_raw=cols[3],
                    billable_raw=cols[4],
                    group_raw=cols[5],
                    weekday_raw=cols[6],
                    periods_raw=cols[7],
                    time_raw=cols[8],
                    room_raw=cols[9],
                    campus_raw=cols[10],
                    weeks_raw=cols[11],
                )
            elif len(cols) == 11 and (
                mode == "student_legacy" or _COURSE_CODE_RE.search(cols[0].upper())
            ):
                row_obj = _build_row_from_cells(
                    semester_str=str(detected_sem or ""),
                    code_raw=cols[0],
                    name_raw=cols[1],
                    credits_raw=cols[2],
                    billable_raw=cols[3],
                    group_raw=cols[4],
                    weekday_raw=cols[5],
                    periods_raw=cols[6],
                    time_raw=cols[7],
                    room_raw=cols[8],
                    campus_raw=cols[9],
                    weeks_raw=cols[10],
                )
            if row_obj is not None:
                dedupe_key = (
                    row_obj.code,
                    row_obj.group,
                    row_obj.weekday,
                    row_obj.start_hm,
                    row_obj.end_hm,
                    row_obj.room,
                    row_obj.weeks,
                )
                if dedupe_key not in seen_keys:
                    seen_keys.add(dedupe_key)
                    rows.append(row_obj)
        elif "hoc ky" in unicodedata.normalize("NFKD", low_nfd).encode("ascii", "ignore").decode():
            m_long = _SEM_LONG_RE.search(stripped)
            if m_long and detected_sem is None:
                detected_sem = (int(m_long.group(2)) % 100) * 10 + int(m_long.group(1))

    if not rows:
        raise ValueError(
            "Không nhận diện được bảng Thời khóa biểu MyBK hợp lệ. "
            "Hãy mở trang Thời khóa biểu trên MyBK, bấm Ctrl+A rồi Ctrl+C và dán toàn bộ vào ô."
        )
    semester = detected_sem if detected_sem is not None else parse_semester_number(semester_hint)
    return semester, rows


def parse_tkb_rows_from_tables(
    page_text: str,
    tables: list[list[list[str]]],
    *,
    semester_hint: str = "",
) -> list[TkbCalendarRow]:
    """Extract structured ``TkbCalendarRow`` entries from MyBK DOM HTML tables."""
    active_term_raw = ""
    target_sem: int | None = None
    m_cur = re.search(r"(?<!\d)(20\d{2}[123])[^\n]*\(Hiện hành\)", page_text, re.IGNORECASE)
    if m_cur:
        active_term_raw = m_cur.group(1)
        parsed_cur = parse_semester_number(active_term_raw, default=-1)
        target_sem = parsed_cur if parsed_cur != -1 else None
    if target_sem is None and semester_hint.strip():
        parsed_hint = parse_semester_number(semester_hint, default=-1)
        if parsed_hint != -1:
            active_term_raw = semester_hint.strip()
            target_sem = parsed_hint
    if target_sem is None:
        m_t = _SEM_SHORT_RE.search(page_text)
        if m_t:
            active_term_raw = m_t.group(1)
            parsed_t = parse_semester_number(active_term_raw, default=-1)
            target_sem = parsed_t if parsed_t != -1 else None

    rows: list[TkbCalendarRow] = []
    seen_keys: set[tuple[Any, ...]] = set()

    for table in tables:
        if not table:
            continue
        col_map: dict[str, int] = {}
        start_row = 0
        first_row = table[0]
        header_hits = 0
        for idx, hdr in enumerate(first_row):
            norm = (
                unicodedata.normalize("NFKD", hdr.strip().lower())
                .encode("ascii", "ignore")
                .decode()
            )
            norm = re.sub(r"\s+", " ", norm).strip()
            if norm in {"hoc ky", "hk"}:
                col_map["semester"] = idx
                header_hits += 1
            elif norm in {"ma mh", "ma mon hoc", "msmh"} or "ma mh" in norm or "ma mon" in norm:
                col_map["code"] = idx
                header_hits += 1
            elif "ten mon" in norm:
                col_map["name"] = idx
                header_hits += 1
            elif norm in BILLABLE_HEADERS:
                col_map["billable"] = idx
                header_hits += 1
            elif norm in {"tin chi", "tc", "so tc", "so tin chi"} and "hoc phi" not in norm:
                col_map["credits"] = idx
                header_hits += 1
            elif "nhom" in norm:
                col_map["group"] = idx
                header_hits += 1
            elif norm == "thu" or norm.startswith("thu "):
                col_map["weekday"] = idx
                header_hits += 1
            elif norm == "tiet" or "tiet hoc" in norm:
                col_map["periods"] = idx
                header_hits += 1
            elif "gio" in norm:
                col_map["time"] = idx
                header_hits += 1
            elif "phong" in norm:
                col_map["room"] = idx
                header_hits += 1
            elif "co so" in norm:
                col_map["campus"] = idx
                header_hits += 1
            elif "tuan" in norm:
                col_map["weeks"] = idx
                header_hits += 1
        if header_hits >= 3:
            start_row = 1

        for raw_row in table[start_row:]:
            cells = [c.strip() for c in raw_row]
            if len(cells) < 7:
                continue

            row_obj: TkbCalendarRow | None = None
            if "code" in col_map and "weekday" in col_map and "weeks" in col_map:

                def _cell(key: str, _cm: dict[str, int] = col_map, _row: list[str] = cells) -> str:
                    i = _cm.get(key)
                    return _row[i] if i is not None and i < len(_row) else ""

                sem_cell = _cell("semester")
                if sem_cell and target_sem is not None:
                    row_sem = parse_semester_number(sem_cell, default=target_sem)
                    if row_sem != target_sem:
                        continue
                row_obj = _build_row_from_cells(
                    semester_str=sem_cell or active_term_raw,
                    code_raw=_cell("code"),
                    name_raw=_cell("name"),
                    credits_raw=_cell("credits"),
                    billable_raw=_cell("billable"),
                    group_raw=_cell("group"),
                    weekday_raw=_cell("weekday"),
                    periods_raw=_cell("periods"),
                    time_raw=_cell("time"),
                    room_raw=_cell("room"),
                    campus_raw=_cell("campus"),
                    weeks_raw=_cell("weeks"),
                )
            elif len(cells) >= 12 and _COURSE_CODE_RE.search(cells[1].upper()):
                if (
                    re.fullmatch(r"20\d{2}[123]", cells[0])
                    and target_sem is not None
                    and parse_semester_number(cells[0], default=target_sem) != target_sem
                ):
                    continue
                row_obj = _build_row_from_cells(
                    semester_str=cells[0] or active_term_raw,
                    code_raw=cells[1],
                    name_raw=cells[2],
                    credits_raw=cells[3],
                    billable_raw=cells[4],
                    group_raw=cells[5],
                    weekday_raw=cells[6],
                    periods_raw=cells[7],
                    time_raw=cells[8],
                    room_raw=cells[9],
                    campus_raw=cells[10],
                    weeks_raw=cells[11],
                )
            elif len(cells) == 11 and _COURSE_CODE_RE.search(cells[0].upper()):
                row_obj = _build_row_from_cells(
                    semester_str=active_term_raw,
                    code_raw=cells[0],
                    name_raw=cells[1],
                    credits_raw=cells[2],
                    billable_raw=cells[3],
                    group_raw=cells[4],
                    weekday_raw=cells[5],
                    periods_raw=cells[6],
                    time_raw=cells[7],
                    room_raw=cells[8],
                    campus_raw=cells[9],
                    weeks_raw=cells[10],
                )

            if row_obj is not None:
                dedupe_key = (
                    row_obj.code,
                    row_obj.group,
                    row_obj.weekday,
                    row_obj.start_hm,
                    row_obj.end_hm,
                    row_obj.room,
                    row_obj.weeks,
                )
                if dedupe_key not in seen_keys:
                    seen_keys.add(dedupe_key)
                    rows.append(row_obj)

    return rows


def extract_tkb_rows_from_json(
    payloads: list[Any],
    active_term_hint: str = "",
) -> list[TkbCalendarRow]:
    """Extract structured ``TkbCalendarRow`` entries from passive MyBK TKB JSON payloads."""
    target_sem: int | None = None
    if active_term_hint.strip():
        parsed_hint = parse_semester_number(active_term_hint, default=-1)
        if parsed_hint != -1:
            target_sem = parsed_hint
    rows: list[TkbCalendarRow] = []
    seen_keys: set[tuple[Any, ...]] = set()

    code_keys = ("maMonHoc", "ma_mh", "maMH", "msmh", "courseCode", "course_code", "code")
    name_keys = ("tenMonHoc", "ten_mh", "tenMH", "courseName", "course_name", "name")
    tc_keys = ("soTinChi", "so_tc", "soTC", "tinChi", "credits", "tc")
    term_keys = ("hocKy", "maHocKy", "hk", "hoc_ky", "term", "namHocHocKy", "semester")
    group_keys = ("nhomTo", "nhom_to", "nhomLop", "nhom", "group")
    day_keys = ("thu", "ngayHoc", "weekday", "day")
    time_keys = ("gioHoc", "gio_hoc", "time", "khungGio")
    period_keys = ("tiet", "tietHoc", "tiet_hoc", "periods")
    room_keys = ("phong", "phongHoc", "phong_hoc", "room")
    campus_keys = ("coSo", "co_so", "campus")
    week_keys = ("tuanHoc", "tuan_hoc", "tuan", "weeks", "weeks_raw")

    def _first_str(node: dict[str, Any], keys: tuple[str, ...]) -> str:
        for k in keys:
            val = node.get(k)
            if val is not None and str(val).strip():
                return str(val).strip()
        return ""

    def _walk(node: Any, inherited_term: str) -> None:
        if isinstance(node, list):
            for item in node:
                _walk(item, inherited_term)
            return
        if not isinstance(node, dict):
            return

        cur_term = inherited_term
        for tk in term_keys:
            if tk in node and node.get(tk) is not None:
                s = str(node.get(tk)).strip()
                if s:
                    cur_term = s
                    break

        code_raw = _first_str(node, code_keys)
        day_raw = _first_str(node, day_keys)
        weeks_val = next((node.get(wk) for wk in week_keys if node.get(wk) is not None), None)
        if code_raw and day_raw and weeks_val is not None:
            if target_sem is not None and cur_term:
                row_sem = parse_semester_number(cur_term, default=target_sem)
                if row_sem != target_sem:
                    return
            time_raw = _first_str(node, time_keys)
            periods_raw = _first_str(node, period_keys)
            if not periods_raw and node.get("tietBatDau") and node.get("tietKetThuc"):
                periods_raw = f"{node['tietBatDau']}-{node['tietKetThuc']}"
            if isinstance(weeks_val, list):
                wk_nums = [
                    int(x)
                    for x in weeks_val
                    if isinstance(x, (int, str)) and str(x).strip().isdigit()
                ]
                weeks_tuple = _weeks_list_to_indexed_tuple(
                    wk_nums,
                    semester=(cur_term or active_term_hint or None),
                )
                weeks_raw_str = "|".join(str(w) if w is not None else "--" for w in weeks_tuple)
            else:
                weeks_raw_str = str(weeks_val)

            row_obj = _build_row_from_cells(
                semester_str=cur_term or active_term_hint,
                code_raw=code_raw,
                name_raw=_first_str(node, name_keys),
                credits_raw=_first_str(node, tc_keys),
                billable_raw=first_field(node, BILLABLE_KEYS),
                group_raw=_first_str(node, group_keys),
                weekday_raw=day_raw,
                periods_raw=periods_raw,
                time_raw=time_raw,
                room_raw=_first_str(node, room_keys),
                campus_raw=_first_str(node, campus_keys),
                weeks_raw=weeks_raw_str,
            )
            if row_obj is not None:
                dedupe_key = (
                    row_obj.code,
                    row_obj.group,
                    row_obj.weekday,
                    row_obj.start_hm,
                    row_obj.end_hm,
                    row_obj.room,
                    row_obj.weeks,
                )
                if dedupe_key not in seen_keys:
                    seen_keys.add(dedupe_key)
                    rows.append(row_obj)

        for v in node.values():
            if isinstance(v, (dict, list)):
                _walk(v, cur_term)

    for payload in payloads:
        _walk(payload, "")
    return rows


__all__ = [
    "extract_tkb_rows_from_json",
    "parse_bkalendar_paste",
    "parse_tkb_rows_from_tables",
]

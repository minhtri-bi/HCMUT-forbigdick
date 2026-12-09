"""Import visible tables or reviewed exports. Never keep arbitrary page text or columns."""

import csv
import io
import re
from pathlib import Path
from typing import Any, Literal

from bs4 import BeautifulSoup
from pydantic import TypeAdapter

from .domain.models import Campus, Grade, Section, Slot
from .domain.schedule import (
    _EXEMPT_PASS_LETTER_ALIASES,
    _weeks,
    campus,
    canonicalize_mybk_grade_letter,
    normalize_mybk_grade,
    parse_week_mask,
)
from .domain.text import norm_alnum as norm

__all__ = [
    "_EXEMPT_PASS_LETTER_ALIASES",
    "Campus",
    "Grade",
    "Section",
    "Slot",
    "Source",
    "_weeks",
    "campus",
    "canonicalize_mybk_grade_letter",
    "load_records",
    "norm",
    "normalize_mybk_grade",
    "parse_tables",
    "parse_week_mask",
    "rows_to_records",
]

Source = Literal["grades", "active", "sections"]


_ALIASES = {
    "code": ("code", "ma mh", "ma mon hoc", "ma hoc phan"),
    "letter": ("letter", "diem chu", "diem he chu"),
    "score": ("score", "diem he 10", "diem tong ket", "diem so"),
    "attempted": ("attempted",),
    "group": ("group", "nhom", "nhom lop", "ma nhom", "nhom mh"),
    "subgroup": ("subgroup", "to", "to th", "to thuc hanh"),
    "day": ("day", "thu", "thu hoc"),
    "start": ("start", "tiet bd", "tiet bat dau"),
    "end": ("end", "tiet kt", "tiet ket thuc"),
    "duration": ("duration", "so tiet"),
    "room": ("room", "phong", "phong hoc"),
    "weeks": ("weeks", "tuan", "tuan hoc"),
    "campus": ("campus", "co so"),
    "capacity": ("capacity", "si so toi da", "si so max"),
    "registered": ("registered", "da dang ky", "si so hien tai"),
}
_HEADER = {alias: key for key, names in _ALIASES.items() for alias in names}


def _columns(headers: list[str], source: Source) -> dict[str, int] | None:
    columns: dict[str, int] = {}
    for i, name in enumerate(headers):
        key = _HEADER.get(norm(name))
        if key:
            if key in columns:
                raise ValueError(f"ambiguous table: two {key} columns")
            columns[key] = i
    if "code" not in columns:
        return None
    if source == "grades" and not ({"letter", "score"} & columns.keys()):
        return None
    if source == "sections" and not (
        {"day", "group", "start"} <= columns.keys() and {"end", "duration"} & columns.keys()
    ):
        return None
    return columns


def rows_to_records(rows: list[dict[str, str]], source: Source) -> list[Any]:
    codes: dict[str, None] = {}
    grades: list[Grade] = []
    sections: dict[tuple[str, str, str], dict[str, Any]] = {}
    for number, row in enumerate(rows, 1):
        if not any(row.values()):
            continue
        try:
            code = row["code"].strip().upper()
            if not re.fullmatch(r"[A-Z][A-Z0-9_]{1,19}", code):
                raise ValueError("invalid or missing course code")
            if source == "grades":
                if code in codes:
                    raise ValueError("duplicate grade; select the official effective result")
                attendance = row.get("attempted", "").lower()
                if attendance not in {"", "false", "true", "0", "1"}:
                    raise ValueError("invalid attempted flag")
                letter_norm, score_norm = normalize_mybk_grade(row.get("letter"), row.get("score"))
                grades.append(
                    Grade.model_validate(
                        {
                            "code": code,
                            "letter": letter_norm,
                            "score": score_norm,
                            "attempted": attendance in {"true", "1"},
                        }
                    )
                )
            codes[code] = None
            if source != "sections":
                continue
            group, subgroup = row["group"], row.get("subgroup", "")
            key = (code, group, subgroup)
            if key not in sections:
                sections[key] = {"code": code, "group": group, "subgroup": subgroup, "slots": []}
            item = sections[key]
            for field in ("registered", "capacity"):
                if row.get(field):
                    value = int(row[field])
                    if field in item and item[field] != value:
                        raise ValueError(f"inconsistent section {field}")
                    item[field] = value
            day = norm(row["day"]).removeprefix("thu ")
            start = int(row["start"])
            end = int(row["end"]) if row.get("end") else start + int(row["duration"]) - 1
            room = row.get("room", "")
            item["slots"].append(
                Slot.model_validate(
                    {
                        "day": 8 if day in {"cn", "chu nhat"} else int(day),
                        "start": start,
                        "end": end,
                        "weeks": _weeks(row.get("weeks", "")),
                        "room": room,
                        "campus": campus(row.get("campus", ""), room),
                    }
                )
            )
        except (ValueError, KeyError) as exc:
            raise ValueError(f"{source} row {number}: {exc}") from exc
    if source == "active":
        return list(codes)
    if source == "grades":
        return [g.model_dump(mode="json") for g in grades]
    # A common lecture must be duplicated within each linked subgroup in the input.
    # Never offer a standalone lecture if a mixed table did not identify that linkage.
    for code, group, subgroup in sections:
        if subgroup and (code, group, "") in sections:
            raise ValueError(f"{code} {group}: resolve common lecture/subgroup linkage first")
    return [Section.model_validate(s).model_dump(mode="json") for s in sections.values()]


def parse_tables(tables: list[list[list[str]]], source: Source) -> list[Any]:
    rows: list[dict[str, str]] = []
    found = False
    for table in tables:
        for index, header in enumerate(table):
            columns = _columns(header, source)
            if columns is None:
                continue
            found = True
            for cells in table[index + 1 :]:
                if cells == header or not any(cells):
                    continue
                if len(cells) != len(header):
                    raise ValueError("merged or incomplete table rows; provide a reviewed export")
                rows.append({key: cells[i].strip() for key, i in columns.items()})
            break
    if not found:
        raise ValueError(f"no identifiable {source} table; no snapshot saved")
    return rows_to_records(rows, source)


def load_records(path: Path, source: Source) -> list[Any]:
    text = path.read_text(encoding="utf-8-sig")
    match path.suffix.lower():
        case ".json":
            records = TypeAdapter(list[Any]).validate_json(text)
            if source == "active":
                return [Grade(code=code).code for code in records]
            model = Grade if source == "grades" else Section
            return [model.model_validate(record).model_dump(mode="json") for record in records]
        case ".html" | ".htm":
            soup = BeautifulSoup(text, "html.parser")
            tables = [
                [
                    [
                        cell.get_text(" ", strip=True)
                        for cell in row.find_all(["th", "td"], recursive=False)
                    ]
                    for row in table.find_all("tr")
                    if row.find_parent("table") is table
                ]
                for table in soup.find_all("table")
            ]
        case ".csv":
            tables = [list(csv.reader(io.StringIO(text)))]
        case _:
            raise ValueError("expected .json, .csv or .html")
    return parse_tables(tables, source)

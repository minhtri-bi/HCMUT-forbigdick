"""Import visible tables or reviewed exports. Never keep arbitrary page text or columns."""

import csv
import io
import re
import unicodedata
from pathlib import Path
from typing import Any, Literal

from bs4 import BeautifulSoup
from pydantic import TypeAdapter

from .models import Campus, Grade, Section, Slot

Source = Literal["grades", "active", "sections"]


def norm(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.casefold().replace("đ", "d"))
    folded = "".join(ch for ch in text if not unicodedata.combining(ch))
    return " ".join(re.findall(r"[a-z0-9]+", folded))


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


def parse_week_mask(mask: str) -> tuple[int, ...]:
    """Decode compact MyBK DKMH week mask like '123--6789-12345678------------'."""
    cleaned = mask.strip()
    if not cleaned:
        return ()
    if (
        not re.fullmatch(r"[0-9-]+", cleaned)
        or "-" not in cleaned
        or re.fullmatch(r"\d{1,2}-\d{1,2}", cleaned)
        or (len(cleaned) < 8 and "--" not in cleaned)
    ):
        return _weeks(cleaned)
    weeks = tuple(idx for idx, ch in enumerate(cleaned, 1) if ch != "-" and idx <= 53)
    return weeks


def _weeks(value: str) -> tuple[int, ...]:
    if not value:
        return ()
    stripped = value.strip()
    if re.fullmatch(r"[0-9-]{8,}", stripped) and "--" in stripped:
        return parse_week_mask(stripped)
    values: set[int] = set()
    for part in re.split(r"[,;\s]+", stripped):
        match = re.fullmatch(r"(\d+)(?:[-–](\d+))?", part)
        if not match:
            raise ValueError("unrecognized week notation; review week numbers")
        first, last = int(match[1]), int(match[2] or match[1])
        if not 1 <= first <= last <= 53:
            raise ValueError("invalid week interval")
        values.update(range(first, last + 1))
    return tuple(sorted(values))


def campus(label: str, room: str) -> Campus:
    mapping: dict[str, Campus] = {
        "1": "CS1",
        "cs1": "CS1",
        "2": "CS2",
        "cs2": "CS2",
        "online": "ONLINE",
    }
    if label:
        return mapping.get(norm(label), "UNKNOWN")
    if re.fullmatch(r"H[1236][- .]\w+", room.upper()):
        return "CS2"
    if re.fullmatch(r"[ABC]\d{1,2}[- .]\w+", room.upper()):
        return "CS1"
    return "UNKNOWN"


_EXEMPT_PASS_LETTER_ALIASES: dict[str, str] = {
    "M": "MT",
    "MIỄN": "MT",
    "MIEN": "MT",
    "Đ": "DT",
    "ĐẠT": "DT",
    "DAT": "DT",
}


def canonicalize_mybk_grade_letter(letter: str | None) -> str | None:
    """Normalize MyBK grade letter aliases (M/MIỄN/MIEN -> MT, Đ/ĐẠT/DAT -> DT)."""
    raw = unicodedata.normalize("NFC", letter or "").strip().upper()
    if not raw or raw in {"--", "-", "N/A"}:
        return None
    return _EXEMPT_PASS_LETTER_ALIASES.get(raw, raw)


def normalize_mybk_grade(
    letter: str | None, score: str | float | None
) -> tuple[str | None, float | None]:
    """Normalize MyBK CTĐT special numeric codes (12=MT, 21=DT, 13/15/17/--=ungraded) and exempt aliases."""
    raw_letter = unicodedata.normalize("NFC", letter or "").strip().upper()
    is_exempt_alias = raw_letter in _EXEMPT_PASS_LETTER_ALIASES
    clean_letter = canonicalize_mybk_grade_letter(letter)
    if is_exempt_alias:
        return clean_letter, None
    if score is None:
        return clean_letter, None
    raw_score = unicodedata.normalize("NFC", str(score)).strip().replace(",", ".")
    if raw_score in {"", "--", "-", "N/A"}:
        return clean_letter, None
    try:
        numeric = float(raw_score)
    except ValueError:
        upper = raw_score.upper()
        if upper in _EXEMPT_PASS_LETTER_ALIASES:
            return clean_letter or _EXEMPT_PASS_LETTER_ALIASES[upper], None
        if upper in {
            "MT",
            "DT",
            "RT",
            "CH",
            "VT",
            "CT",
            "KD",
            "KĐ",
            "V",
            "A+",
            "A",
            "B+",
            "B",
            "C+",
            "C",
            "D+",
            "D",
            "F",
        }:
            return clean_letter or upper, None
        raise ValueError(f"invalid score value: {score!r}") from None
    if numeric == 12.0:
        return clean_letter or "MT", None
    if numeric == 21.0:
        return clean_letter or "DT", None
    if numeric in {13.0, 15.0, 17.0} or numeric > 10.0:
        return clean_letter, None
    return clean_letter, numeric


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

"""Import the two 2024 HCMUT CS PDFs or a reviewed mandatory-term table."""

import csv
import re
import unicodedata
from bisect import bisect_right
from collections import defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal

import pdfplumber
from openpyxl import load_workbook
from pdfplumber.page import Page
from pdfplumber.table import Table
from pydantic import TypeAdapter

from ..domain.models import Code, Course, Rule

_CODE = TypeAdapter(Code)
_DECIMAL = re.compile(r"[0-9]+")
_HEADING = re.compile(r"([A-K](?:\.\s*[0-9]+)*)\s*\.(?:\s*\.)*\s*(.+?)\s*\[(BB|TC)]\s*([0-9]+)")
_RELATION = re.compile(r"([A-Z][A-Z0-9_]*)\s*\(([A-Z]+)\)")
_RULE_KINDS: dict[str, Literal["recommended", "prerequisite", "corequisite"]] = {
    "KN": "recommended",
    "TQ": "prerequisite",
    "SH": "corequisite",
}
_ELECTIVES = frozenset({"B.2.3", "E.1", "E.2", "G"})
_SPECIALTIES = ("F.1", "F.2", "F.3", "F.4", "F.5")
_ROADMAP_HEADER = ("code", "mandatory_term")
_SEMESTER = re.compile(r"Học kỳ ([1-8]) \(Semester \1\)")
_OPTION_NUMBER = re.compile(r"([0-9]+)\.([0-9]+)")
_PE_SLOT = re.compile(r"Giáo dục thể chất học phần ([12])")
_FREE_SLOT = re.compile(r"Tự chọn tự do ([0-9]+) tín chỉ")
_GROUP_SLOT = re.compile(
    r"Tự chọn (nhóm [ABC]|Quản lý) \(chọn ([0-9]+) tín chỉ trong các học phần sau\)( \*\*)?"
)
_SLOT_GROUPS = {"nhóm A": "E.1", "nhóm B": "E.2", "nhóm C": None, "Quản lý": "B.2.3"}
_MANDATORY_HEADER = {
    "Các học phần bắt buộc (Compulsary Courses)",
    "Các học phần bắt buộc (Compulsary Courses",
}
_ELECTIVE_HEADER = "Các học phần tự chọn (Elective Courses)"
_ROADMAP_PDF_HEADER = (
    "STT No.",
    "Mã học phần (Course ID)",
    "Tên học phần (Course Title)",
    "Tín chỉ (Credits)",
    "Học phần tiên quyết/song hành (Prerequisites)",
    "Ghi chú (Notes)",
)

# Points measured from the PDF's ruled grid, not character offsets from layout text.
_COLUMNS = (14.70, 66.06, 117.42, 390.30, 441.66, 523.14, 574.50)
_ROADMAP_COLUMNS = (14.70, 46.38, 109.02, 403.02, 456.66, 536.58, 591.06)
# The source prints some titles beyond their right border; credits are right-aligned.
_CREDIT_START = 418.0
_TOLERANCE = 0.8


@dataclass(slots=True)
class _Band:
    page: int
    band: int
    glyphs: list[dict[str, Any]]
    dividers: tuple[float, ...]
    leading_fragment: bool
    trailing_fragment: bool


@dataclass(slots=True)
class _CourseRow:
    group: str
    pages: list[int]
    row: int
    name: str
    credits: int
    requirements: str
    notes: str


def _clean(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text).split())


def _text(glyphs: Iterable[dict[str, Any]]) -> str:
    return _clean(pdfplumber.utils.extract_text(list(glyphs), x_tolerance=2.5, y_tolerance=2))


def _center(glyph: dict[str, Any]) -> float:
    return (glyph["top"] + glyph["bottom"]) / 2


def _near(a: float, b: float) -> bool:
    return abs(a - b) <= _TOLERANCE


def _horizontal_rules(page: Page, left: float, right: float) -> list[float]:
    # The lines in this Print To PDF export are filled narrow rectangles.
    return sorted(
        _center(rect)
        for rect in page.rects
        if rect["height"] < 2 and _near(rect["x0"], left) and _near(rect["x1"], right)
    )


def _table(page: Page, number: int, columns: tuple[float, ...], source: str) -> Table:
    tables = page.find_tables()
    if len(tables) != 1:
        raise ValueError(f"Unsupported 2024 HCMUT CS {source} grid on page {number}")
    table = tables[0]
    edges = {x for cell in table.cells for x in (cell[0], cell[2])}
    if any(not any(_near(x, expected) for expected in columns) for x in edges) or any(
        not any(_near(x, expected) for x in edges) for expected in columns
    ):
        raise ValueError(f"Unsupported 2024 HCMUT CS {source} columns on page {number}")
    return table


def _bands(page: Page, number: int) -> Iterator[_Band]:
    _, top, _, bottom = _table(page, number, _COLUMNS, "catalog").bbox

    full = _horizontal_rules(page, 15.12, 574.92)
    dividers = _horizontal_rules(page, 117.84, 390.72)
    if not full:
        raise ValueError(f"Missing full-width catalog row rules on page {number}")
    edges = [top, *(y for y in full if top + _TOLERANCE < y < bottom - _TOLERANCE), bottom]
    leading = not any(_near(y, top) for y in full)
    trailing = not any(_near(y, bottom) for y in full)
    bands: list[list[dict[str, Any]]] = [[] for _ in range(len(edges) - 1)]
    for glyph in page.chars:
        y = _center(glyph)
        index = bisect_right(edges, y) - 1
        # On a partial page band, centered glyphs may cross the printable boundary.
        if index == -1 and leading and _near(y, top):
            index = 0
        elif index == len(bands) and trailing and _near(y, bottom):
            index -= 1
        if 0 <= index < len(bands):
            bands[index].append(glyph)
    for i, glyphs in enumerate(bands):
        yield _Band(
            number,
            i + 1,
            glyphs,
            tuple(y for y in dividers if edges[i] + _TOLERANCE < y < edges[i + 1] - _TOLERANCE),
            leading and i == 0,
            trailing and i == len(bands) - 1,
        )


def _cells(band: _Band, *, header: bool = False) -> tuple[str, ...]:
    credit_start = _COLUMNS[3] if header else _CREDIT_START
    boundaries = (_COLUMNS[1], _COLUMNS[2], credit_start, _COLUMNS[4], _COLUMNS[5])
    columns: list[list[dict[str, Any]]] = [[] for _ in range(6)]
    for glyph in band.glyphs:
        x = (glyph["x0"] + glyph["x1"]) / 2
        col = bisect_right(boundaries, x)
        if col == 2 and not header and band.dividers and _center(glyph) >= band.dividers[0]:
            continue  # The ruled lower title cell is the English translation.
        columns[col].append(glyph)
    return tuple(_text(column) for column in columns)


def _read_groups(
    pdf: pdfplumber.PDF,
    issues: list[dict[str, Any]],
) -> tuple[dict[str, dict[str, Any]], dict[str, list[_CourseRow]], set[str], int]:
    groups: dict[str, dict[str, Any]] = {}
    rows: dict[str, list[_CourseRow]] = defaultdict(list)
    unsafe: set[str] = set()
    group = None
    expected = 1
    split: tuple[str, _CourseRow] | None = None
    physical_rows = 0
    for page_number, page in enumerate(pdf.pages, 1):
        bands = _bands(page, page_number)
        if page_number == 1:
            title = page.extract_text()
            first, second = next(bands), next(bands, None)
            if (
                second is None
                or "BACHELOR PROGRAM - YEAR 2024" not in title
                or "Major: Computer Science - 128.0 Credits" not in title
                or _cells(first, header=True)[0] != "STT"
                or _cells(second, header=True)
                != (
                    "No.",
                    "(Course ID)",
                    "(Course Title)",
                    "(Credits)",
                    "(Prerequisites)",
                    "(Notes)",
                )
            ):
                raise ValueError("Unsupported 2024 HCMUT CS catalog title or table headers")
        for band in bands:
            # The F.1 heading extends into the credits cell. The print stream keeps
            # its heading glyphs before the right-aligned credit glyphs.
            raw = _clean("".join(glyph["text"] for glyph in band.glyphs))
            location = {"page": band.page, "band": band.band}
            if split and not band.leading_fragment:
                issues.append({"kind": "unpaired_page_split", "code": split[0], **asdict(split[1])})
                unsafe.add(split[0])
                split = None
            if heading := _HEADING.fullmatch(raw):
                group_id, title, flag, credits = heading.groups()
                group = group_id.replace(" ", "")
                if (
                    group in groups
                    or int(credits) > 128
                    or band.leading_fragment
                    or band.trailing_fragment
                ):
                    issues.append({"kind": "invalid_group", "text": raw, **location})
                    group = None
                else:
                    groups[group] = {
                        "title": title,
                        "designation": flag,
                        "credits": int(credits),
                        **location,
                    }
                expected = 1
                continue
            if re.match(r"^[A-Z]\.", raw):
                issues.append({"kind": "unknown_group_heading", "text": raw, **location})
                group = None
                continue

            physical_rows += 1
            number, code, name, credits, requirements, notes = _cells(band)
            try:
                code = _CODE.validate_python(code)
            except ValueError:
                code = None
            if (
                group is None
                or code is None
                or not _DECIMAL.fullmatch(number)
                or int(number) == 0
                or not name
                or not _DECIMAL.fullmatch(credits)
                or int(credits) > 128
                or len(band.dividers)
                != (0 if band.leading_fragment or band.trailing_fragment else 1)
            ):
                issues.append({"kind": "invalid_course_row", "text": raw, **location})
                if code is not None:
                    unsafe.add(code)
                if split:
                    unsafe.add(split[0])
                    split = None
                continue

            item = _CourseRow(
                group, [band.page], int(number), name, int(credits), requirements, notes
            )
            if band.leading_fragment:
                if (
                    split is None
                    or split[0] != code
                    or split[1].group != item.group
                    or split[1].row != item.row
                    or split[1].credits != item.credits
                ):
                    issues.append(
                        {"kind": "unpaired_page_split", "code": code, "text": raw, **location}
                    )
                    unsafe.add(code)
                    if split:
                        unsafe.add(split[0])
                else:
                    # The first page has the Vietnamese title, the next has English.
                    original = split[1]
                    original.pages.append(band.page)
                    if item.requirements not in ("", original.requirements) or item.notes not in (
                        "",
                        original.notes,
                    ):
                        issues.append(
                            {"kind": "conflicting_page_split", "code": code, **asdict(item)}
                        )
                        unsafe.add(code)
                split = None
                continue
            if item.row != expected:
                issues.append(
                    {
                        "kind": "row_sequence_gap",
                        "group": group,
                        "expected": expected,
                        "actual": item.row,
                        **location,
                    }
                )
            expected = item.row + 1
            rows[code].append(item)
            if band.trailing_fragment:
                split = (code, item)
    if split:
        issues.append({"kind": "unpaired_page_split", "code": split[0], **asdict(split[1])})
        unsafe.add(split[0])
    if not {"A", "K"} <= groups.keys():
        raise ValueError(
            "Incomplete or unsupported 2024 HCMUT CS catalog: missing opening/closing groups"
        )
    return groups, rows, unsafe, physical_rows


def _rules(code: str, row: _CourseRow, issues: list[dict[str, Any]]) -> tuple[Rule, ...] | None:
    rules = []
    if row.requirements:
        for token in row.requirements.split(","):
            match = _RELATION.fullmatch(token.strip())
            if not match:
                issues.append({"kind": "ambiguous_rule_expression", "code": code, **asdict(row)})
                return None
            target, relation = match.groups()
            try:
                target = _CODE.validate_python(target)
            except ValueError:
                issues.append({"kind": "ambiguous_rule_expression", "code": code, **asdict(row)})
                return None
            if relation not in _RULE_KINDS:
                issues.append(
                    {
                        "kind": "unresolved_relation",
                        "code": code,
                        "target": target,
                        "relation": relation,
                        "pages": row.pages,
                    }
                )
            rules.append(Rule(kind=_RULE_KINDS.get(relation, "unresolved"), code=target))
    return tuple(sorted(set(rules), key=lambda rule: (rule.code, rule.kind)))


def read_catalog(path: Path) -> dict[str, Any]:
    """Return Snapshot-shape drafts plus provenance; never infer a specialty or semester."""
    if path.suffix.lower() != ".pdf":
        raise ValueError("Catalog input must be the 2024 HCMUT CS catalog PDF")
    issues: list[dict[str, Any]] = []
    with pdfplumber.open(path) as pdf:
        page_count = len(pdf.pages)
        groups, rows, unsafe, physical_rows = _read_groups(pdf, issues)

    blocks = {group: data["credits"] for group, data in groups.items() if group in _ELECTIVES}
    if specialties := [group for group in _SPECIALTIES if group in groups]:
        issues.append({"kind": "specialty_selection_required", "groups": specialties})
    if "G" in blocks:
        issues.append(
            {
                "kind": "open_elective_membership_not_listed",
                "group": "G",
                "page": groups["G"]["page"],
            }
        )
    if pe_groups := [group for group in ("J.1", "J.2") if group in groups]:
        issues.append({"kind": "zero_credit_choices_require_review", "groups": pe_groups})

    courses = []
    memberships = {}
    for code, variants in rows.items():
        memberships[code] = [asdict(row) for row in variants]
        assigned = {row.group for row in variants}
        parsed_rules = [_rules(code, row, issues) for row in variants]
        definitions = {
            (row.name, row.credits, rules)
            for row, rules in zip(variants, parsed_rules, strict=True)
        }
        if len(definitions) != 1:
            issues.append({"kind": "conflicting_course_rows", "code": code})
            continue
        name, credits, rules = definitions.pop()
        if code in unsafe or rules is None:
            continue
        block = next(iter(assigned)) if len(assigned) == 1 else None
        if assigned & blocks.keys() and block is None:
            issues.append(
                {"kind": "ambiguous_elective_membership", "code": code, "groups": sorted(assigned)}
            )
        courses.append(
            Course(
                code=code,
                name=name,
                credits=credits,
                block=block if block in blocks else None,
                rules=rules,
            )
        )

    imported = {course.code for course in courses}
    for course in courses:
        for rule in course.rules:
            if rule.code not in imported:
                issues.append(
                    {
                        "kind": "rule_target_not_imported",
                        "code": course.code,
                        "target": rule.code,
                        "pages": sorted({p for row in rows[course.code] for p in row.pages}),
                    }
                )
    return {
        "source": path.name,
        "courses": [course.model_dump(mode="json") for course in courses],
        "blocks": blocks,
        "groups": groups,
        "memberships": memberships,
        "issues": issues,
        "requires_review": bool(issues),
        "coverage": {
            "pages": page_count,
            "physical_course_bands": physical_rows,
            "logical_course_rows": sum(map(len, rows.values())),
            "unique_course_codes": len(rows),
            "imported_courses": len(courses),
            "zero_credit_courses": sum(course.credits == 0 for course in courses),
        },
    }


@dataclass(slots=True)
class _Slot:
    semester: int
    page: int
    row: str
    title: str
    kind: str
    catalog_group: str | None
    required_credits: int
    options: list[dict[str, Any]]


def _roadmap_pdf_rows(pdf: pdfplumber.PDF) -> Iterator[tuple[int, int, tuple[str, ...]]]:
    for page_number, page in enumerate(pdf.pages, 1):
        table = _table(page, page_number, _ROADMAP_COLUMNS, "roadmap")
        for band, raw in enumerate(table.extract(), 1):
            if len(raw) != 6:
                raise ValueError(
                    f"Unsupported roadmap row layout on page {page_number}, band {band}"
                )
            if raw[0] is None:
                # A bilingual continuation within a vertically merged number/code cell.
                if any(raw[col] for col in (1, 3, 4, 5)):
                    raise ValueError(
                        f"Unexpected roadmap continuation data on page {page_number}, band {band}"
                    )
                continue
            cells = tuple(_clean(cell or "") for cell in raw)
            if page_number == 1 and band == 1:
                title = _clean(page.extract_text())
                if (
                    cells != _ROADMAP_PDF_HEADER
                    or "KẾ HOẠCH GIẢNG DẠY CHƯƠNG TRÌNH CỬ NHÂN KHÓA 2024" not in title
                    or "Ngành: Khoa học Máy tính (Computer Science) Tổng số tín chỉ: 128.0"
                    not in title
                ):
                    raise ValueError("Unsupported 2024 HCMUT CS roadmap title or table headers")
                continue
            yield page_number, band, cells


def _roadmap_pdf(path: Path) -> dict[str, Any]:
    terms: dict[str, int] = {}
    mandatory_rows: dict[str, dict[str, Any]] = {}
    semesters: list[dict[str, int]] = []
    slots: list[_Slot] = []
    issues: list[dict[str, Any]] = []
    semester = 0
    part = None
    slot = None
    expected = 1
    with pdfplumber.open(path) as pdf:
        for page, band, (number, code, name, credits, requirements, notes) in _roadmap_pdf_rows(
            pdf
        ):
            at = f"{path.name}: page {page}, band {band}"
            if heading := _SEMESTER.fullmatch(number):
                if int(heading[1]) != semester + 1 or not _DECIMAL.fullmatch(credits):
                    raise ValueError(f"{at}: invalid semester sequence or credit total")
                semester += 1
                semesters.append(
                    {"semester": semester, "total_credits": int(credits), "page": page}
                )
                part = slot = None
                continue
            if number in _MANDATORY_HEADER or number == _ELECTIVE_HEADER:
                next_part = "mandatory" if number in _MANDATORY_HEADER else "elective"
                if not semester or (part, next_part) not in (
                    (None, "mandatory"),
                    ("mandatory", "elective"),
                ):
                    raise ValueError(f"{at}: unexpected mandatory/elective heading")
                part, slot, expected = next_part, None, 1
                continue
            if part is None or not name:
                raise ValueError(f"{at}: roadmap row outside a recognized semester section")

            option = _OPTION_NUMBER.fullmatch(number)
            is_pe_option = not number and slot is not None and slot.kind == "physical_education"
            if option or is_pe_option:
                if (
                    slot is None
                    or slot.kind == "free"
                    or (
                        option
                        and (option[1] != slot.row or int(option[2]) != len(slot.options) + 1)
                    )
                ):
                    raise ValueError(f"{at}: elective option does not follow its parent slot")
            else:
                if number != str(expected):
                    raise ValueError(f"{at}: expected numbered roadmap row {expected}")
                expected += 1
                slot = None

            if not code and not (option or is_pe_option):
                if (
                    part == "mandatory"
                    and (pe := _PE_SLOT.fullmatch(name))
                    and int(pe[1]) == semester
                ):
                    slot = _Slot(
                        semester, page, number, name, "physical_education", f"J.{pe[1]}", 0, []
                    )
                    issues.append(
                        {
                            "kind": "physical_education_choice_count_not_stated",
                            "page": page,
                            "semester": semester,
                            "row": number,
                        }
                    )
                elif part == "elective" and (free := _FREE_SLOT.fullmatch(name)):
                    slot = _Slot(semester, page, number, name, "free", "G", int(free[1]), [])
                    issues.append(
                        {
                            "kind": "free_elective_options_not_listed",
                            "page": page,
                            "semester": semester,
                            "row": number,
                        }
                    )
                elif part == "elective" and (group := _GROUP_SLOT.fullmatch(name)):
                    slot = _Slot(
                        semester,
                        page,
                        number,
                        name,
                        "group",
                        _SLOT_GROUPS[group[1]],
                        int(group[2]),
                        [],
                    )
                    if group[3]:
                        issues.append(
                            {
                                "kind": "elective_slot_footnote_requires_review",
                                "page": page,
                                "semester": semester,
                                "row": number,
                            }
                        )
                else:
                    raise ValueError(f"{at}: unrecognized course-choice slot")
                slots.append(slot)
                continue

            try:
                code = _CODE.validate_python(code)
            except ValueError as exc:
                raise ValueError(f"{at}: invalid roadmap course code") from exc
            amount = int(credits) if _DECIMAL.fullmatch(credits) else None
            entry = {
                "name": name,
                "credits": amount,
                "page": page,
                "row": number or None,
                "requirements": requirements,
                "notes": notes,
            }
            if slot is not None:
                if amount is None:
                    issues.append(
                        {
                            "kind": "option_credits_require_review",
                            "semester": semester,
                            "code": code,
                            "page": page,
                            "row": number,
                        }
                    )
                if is_pe_option and (not code.startswith("PE") or amount != 0):
                    raise ValueError(f"{at}: unexpected physical-education option")
                if any(item["code"] == code for item in slot.options):
                    raise ValueError(f"{at}: duplicate elective option {code}")
                slot.options.append({"code": code, **entry})
            elif part != "mandatory" or amount is None:
                raise ValueError(
                    f"{at}: course row is neither mandatory with credits nor a slot option"
                )
            elif code in terms:
                raise ValueError(f"{at}: duplicate mandatory roadmap course {code}")
            else:
                terms[code] = semester
                mandatory_rows[code] = entry

    if semester != 8 or sum(term["total_credits"] for term in semesters) != 128:
        raise ValueError(
            "Incomplete 2024 HCMUT CS roadmap: expected eight semesters totaling 128 credits"
        )
    for term in semesters:
        n = term["semester"]
        listed = sum(mandatory_rows[code]["credits"] for code, t in terms.items() if t == n)
        for slot in slots:
            if slot.semester == n:
                if slot.kind != "free" and not slot.options:
                    raise ValueError(
                        f"Roadmap semester {n}, slot {slot.row}: missing course options"
                    )
                listed += slot.required_credits
        if listed != term["total_credits"]:
            raise ValueError(
                f"Roadmap semester {n}: mandatory and slot credits do not match the printed total"
            )
    return {
        "source": path.name,
        "mandatory_terms": terms,
        "mandatory_rows": mandatory_rows,
        "semesters": semesters,
        "elective_slots": [asdict(slot) for slot in slots],
        "issues": issues,
        "requires_review": bool(issues),
    }


def _mandatory_terms(rows: Iterable[Iterable[object]], source: str) -> dict[str, int]:
    terms: dict[str, int] = {}
    header_seen = False
    for number, row in enumerate(rows, 1):
        values = tuple(cell.strip() if isinstance(cell, str) else cell for cell in row)
        if all(cell in (None, "") for cell in values):
            continue
        if not header_seen:
            if values != _ROADMAP_HEADER:
                raise ValueError(f"{source}:{number}: expected header code,mandatory_term")
            header_seen = True
            continue
        if len(values) != 2:
            raise ValueError(f"{source}:{number}: expected exactly code and mandatory_term")
        code, term = values
        try:
            code = _CODE.validate_python(code)
        except ValueError as exc:
            raise ValueError(f"{source}:{number}: invalid course code") from exc
        if isinstance(term, str) and _DECIMAL.fullmatch(term):
            term = int(term)
        if type(term) is not int or term < 1:
            raise ValueError(f"{source}:{number}: mandatory_term must be a positive integer")
        if code in terms:
            raise ValueError(f"{source}:{number}: duplicate roadmap course {code}")
        terms[code] = term
    if not terms:
        raise ValueError(f"{source}: no mandatory terms in reviewed code,mandatory_term table")
    return terms


def read_roadmap(path: Path) -> dict[str, Any]:
    """Read the 2024 CS teaching-plan PDF or a reviewed two-column table."""
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        return _roadmap_pdf(path)
    if suffix == ".csv":
        with path.open(encoding="utf-8-sig", newline="") as stream:
            try:
                terms = _mandatory_terms(csv.reader(stream, strict=True), path.name)
            except csv.Error as exc:
                raise ValueError(f"{path.name}: invalid roadmap CSV: {exc}") from exc
    elif suffix == ".xlsx":
        workbook = load_workbook(path, read_only=True, data_only=False, keep_links=False)
        try:
            if len(workbook.worksheets) != 1 or len(workbook.sheetnames) != 1:
                raise ValueError(f"{path.name}: roadmap must contain exactly one worksheet")
            sheet = workbook.worksheets[0]
            terms = _mandatory_terms(sheet.values, f"{path.name}/{sheet.title}")
        finally:
            workbook.close()
    else:
        raise ValueError(
            "Roadmap input must be the 2024 CS teaching-plan PDF or a reviewed CSV/XLSX table"
        )
    return {"source": path.name, "mandatory_terms": terms}

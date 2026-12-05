import json
from pathlib import Path

import pytest
from openpyxl import Workbook
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from hcmut_planner.catalog import read_catalog, read_roadmap

_INPUTS = Path(__file__).resolve().parents[1] / "data" / "inputs"


def _public_pdf(name):
    path = _INPUTS / name
    if not path.is_file():
        pytest.skip(f"Optional public source not downloaded: {name}")
    return path


def test_public_catalog_keeps_track_memberships_and_split_zero_credit_rows():
    path = _public_pdf("2024_MT_KHMT.pdf")
    imported = json.loads(json.dumps(read_catalog(path)))
    assert imported["coverage"] == {
        "pages": 7,
        "physical_course_bands": 156,
        "logical_course_rows": 155,
        "unique_course_codes": 112,
        "imported_courses": 112,
        "zero_credit_courses": 27,
    }
    courses = {row["code"]: row for row in imported["courses"]}
    assert courses["PE1055"]["credits"] == 0
    assert courses["PE1055"]["name"] == "Cờ vua (học phần 2)"
    assert imported["memberships"]["PE1055"][0]["pages"] == [6, 7]
    assert courses["CO3109"]["name"].endswith("phần mềm")
    assert imported["groups"]["F.1"]["title"].endswith("Data Engineering and Big Data)")
    assert [item["group"] for item in imported["memberships"]["CO3135"]] == ["F.2", "F.3", "F.5"]
    assert courses["CO3135"]["block"] is None
    assert courses["CO3135"]["mandatory_term"] is None
    assert courses["CO3101"]["block"] == "E.1"
    assert imported["blocks"] == {"B.2.3": 3, "E.1": 1, "E.2": 1, "G": 9}
    assert {(r["code"], r["kind"]) for r in courses["CO2003"]["rules"]} == {
        ("CO1007", "recommended"),
        ("CO1027", "recommended"),
    }
    assert {(r["code"], r["kind"]) for r in courses["CO4337"]["rules"]} == {
        ("CO3335", "prerequisite"),
        ("CO4029", "prerequisite"),
    }
    assert courses["CO4029"]["rules"] == [{"code": "CO3335", "kind": "unresolved"}]
    assert imported["requires_review"]
    assert {issue["kind"] for issue in imported["issues"]} == {
        "specialty_selection_required",
        "zero_credit_choices_require_review",
        "open_elective_membership_not_listed",
        "unresolved_relation",
        "rule_target_not_imported",
    }


def test_public_roadmap_keeps_choices_out_of_mandatory_terms():
    path = _public_pdf("2024_MT_KHMT_roadmap.pdf")
    result = read_roadmap(path)
    terms = result["mandatory_terms"]
    assert len(terms) == 35
    assert {code for code, term in terms.items() if term == 5} == {
        "SP1035",
        "CO3093",
        "CO2013",
        "CO3001",
        "CH1003",
    }
    assert terms["MI1003"] == 2 and result["mandatory_rows"]["MI1003"]["credits"] == 0
    assert result["mandatory_rows"]["CO4029"]["requirements"] == "CO3335(SH)"
    slots = result["elective_slots"]
    assert len(slots) == 10
    options = [{option["code"] for option in slot["options"]} for slot in slots]
    assert not any(terms.keys() & codes for codes in options)
    pe = next(slot for slot in slots if slot["catalog_group"] == "J.1")
    assert pe["semester"] == 1 and pe["required_credits"] == 0
    assert {option["code"] for option in pe["options"]} >= {"PE1009", "PE1061"}
    group_b = next(slot for slot in slots if slot["catalog_group"] == "E.2")
    assert [(option["code"], option["page"]) for option in group_b["options"]] == [
        ("CO3107", 3),
        ("CO3109", 4),
        ("CO3111", 4),
    ]
    c7, c8 = [
        (slot, codes)
        for slot, codes in zip(slots, options, strict=True)
        if slot["catalog_group"] is None
    ]
    assert [(slot["semester"], slot["required_credits"]) for slot, _ in (c7, c8)] == [
        (7, 6),
        (8, 9),
    ]
    assert c7[1] == c8[1] and "CO4039" in c8[1]
    assert result["requires_review"]
    assert any(issue.get("code") == "IM1025" for issue in result["issues"])


def _mini_catalog(path):
    """A vector table with the source's column geometry but deliberately unsafe rows."""
    content = []

    def text(x, y, value):
        content.append(f"BT /F1 8 Tf 1 0 0 1 {x} {y} Tm <{value.encode('ascii').hex()}> Tj ET")

    def fill(x, y, width, height):
        content.append(f"{x} {y} {width} {height} re f")

    def line(y):
        fill(15.12, y - 0.42, 559.8, 0.84)

    text(16, 760, "BACHELOR PROGRAM - YEAR 2024")
    text(16, 740, "Major: Computer Science - 128.0 Credits")
    xs = (30, 70, 119, 430, 443, 536)
    rows = [
        ("STT", "", "Title", "", "", ""),
        ("No.", "(Course ID)", "(Course Title)", "(Credits)", "(Prerequisites)", "(Notes)"),
        "A. Mathematics [BB]4",
        ("1", "MT1003", "Calculus 1", "4", "", ""),
        ("2", "MT1005", "Calculus 2", "4", "MT1003(SH)", ""),
        ("3", "MT1007", "Linear Algebra", "3", "MT1003(TQ) or MT1005(TQ)", ""),
        "F.1. Data Engineering [TC]15",
        ("1", "CO3135", "AI Programming", "3", "", ""),
        "F.2. Software Engineering [TC]15",
        ("1", "CO3135", "AI Programming", "4", "", ""),
        "K. Graduation [BB]0",
        ("1", "ENG_GC", "English Requirement", "0", "", ""),
    ]
    y = 710
    line(y)
    for i, row in enumerate(rows):
        if isinstance(row, str):
            text(16, y - 11, row)
        elif i < 2:
            for x, value in zip((30, 70, 119, 396, 443, 536), row, strict=True):
                text(x, y - 11, value)
        else:
            for j, (x, value) in enumerate(zip(xs, row, strict=True)):
                if j == 4 and " or " in value:
                    first, second = value.split(" or ")
                    text(x, y - 12, f"{first} or")
                    text(x, y - 21, second)
                else:
                    text(x, y - (10 if j == 2 else 17), value)
            fill(117.84, y - 14.42, 272.88, 0.84)
            text(119, y - 24, "English title")
        y -= 28
        line(y)
    for x in (14.70, 66.06, 117.42, 390.30, 441.66, 523.14, 574.50):
        fill(x - 0.42, y - 0.42, 0.84, 710 - y + 0.84)

    writer = PdfWriter()
    page = writer.add_blank_page(width=595.32, height=841.92)
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    page[NameObject("/Resources")] = DictionaryObject(
        {
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): font}),
        }
    )
    stream = DecodedStreamObject()
    stream.set_data("\n".join(content).encode("ascii"))
    page.replace_contents(stream)
    writer.write(path)


def test_catalog_quarantines_conflicting_duplicates_and_ambiguous_expressions(tmp_path):
    path = tmp_path / "catalog.pdf"
    _mini_catalog(path)
    result = read_catalog(path)
    courses = {course["code"]: course for course in result["courses"]}
    assert courses["MT1005"]["rules"] == [{"code": "MT1003", "kind": "corequisite"}]
    assert "CO3135" not in courses and "MT1007" not in courses
    assert [row["credits"] for row in result["memberships"]["CO3135"]] == [3, 4]
    assert {(issue["kind"], issue.get("code")) for issue in result["issues"]} >= {
        ("conflicting_course_rows", "CO3135"),
        ("ambiguous_rule_expression", "MT1007"),
    }


@pytest.mark.parametrize("reader", [read_catalog, read_roadmap])
def test_unrelated_pdf_cannot_report_success(tmp_path, reader):
    path = tmp_path / "other.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=595.32, height=841.92)
    writer.write(path)
    with pytest.raises(ValueError, match="Unsupported.*grid"):
        reader(path)


def test_reviewed_csv_does_not_infer_terms_from_blank_rows(tmp_path):
    path = tmp_path / "plan.csv"
    path.write_text("code,mandatory_term\n\nCO2011,5\nMI1003,2\n", encoding="utf-8-sig")
    assert read_roadmap(path)["mandatory_terms"] == {"CO2011": 5, "MI1003": 2}


@pytest.mark.parametrize(
    ("body", "error"),
    [
        ("semester,code\n5,CO2011\n", "expected header"),
        ("code,mandatory_term\nCO2011,5\nCO2011,5\n", "duplicate roadmap course"),
        ("code,mandatory_term\nCO2011,0\n", "positive integer"),
        ("code,mandatory_term\nCO2011,,3\n", "exactly code and mandatory_term"),
        ("code,mandatory_term\nCO2011,\n", "positive integer"),
    ],
)
def test_csv_rejects_unreviewed_or_ambiguous_rows(tmp_path, body, error):
    path = tmp_path / "plan.csv"
    path.write_text(body, encoding="utf-8")
    with pytest.raises(ValueError, match=error):
        read_roadmap(path)


def test_xlsx_does_not_use_formula_results_as_terms(tmp_path):
    path = tmp_path / "plan.xlsx"
    book = Workbook()
    book.active.append(("code", "mandatory_term"))
    book.active.append(("CO2011", 5))
    book.save(path)
    assert read_roadmap(path)["mandatory_terms"] == {"CO2011": 5}
    book.active.append(("CO2013", "=2+3"))
    book.save(path)
    book.close()
    with pytest.raises(ValueError, match="positive integer"):
        read_roadmap(path)

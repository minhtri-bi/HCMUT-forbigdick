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


def test_pypdf_in_runtime_dependencies_for_docker_no_dev():
    """Phase 3: pypdf>=6 must live in [project].dependencies so Docker --no-dev has fallback parser."""
    import tomllib

    pyproject_path = Path(__file__).resolve().parent.parent / "pyproject.toml"
    data = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
    runtime_deps = [str(d).lower() for d in data["project"]["dependencies"]]
    dev_deps = [str(d).lower() for d in data.get("dependency-groups", {}).get("dev", [])]
    assert any(d.startswith("pypdf") for d in runtime_deps), (
        f"pypdf missing from runtime deps: {runtime_deps}"
    )
    assert not any(d.startswith("pypdf") for d in dev_deps), (
        f"pypdf duplicated in dev deps: {dev_deps}"
    )


def test_pypdf_fallback_populates_block_quotas_tracks_mandatory_and_tctl_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Phase 3: _parse_pdf_with_pypdf_fallback shares on_heading/on_course SSOT -> emits quotas, tracks, mandatory, TCTL."""
    import pdfplumber

    from hcmut_planner.catalog.parser import (
        _parse_pdf_with_pypdf_fallback,
        parse_curriculum_pdf,
    )

    pdf_path = tmp_path / "fallback_ctdt.pdf"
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
        {NameObject("/Font"): DictionaryObject({NameObject("/F1"): writer._add_object(font)})}
    )
    lines = [
        "CHUONG TRINH DAO TAO KHOA HOC MAY TINH 128 tin chi",
        "B.1. Kien thuc co so nganh [BB] 18",
        "1 CO2003 Cau truc du lieu 4 MT1003(TQ)",
        "2 CO2017 He dieu hanh 3",
        "B.2.1. Dinh huong Tri tue nhan tao [TC] 9",
        "1 CO3061 Nhap mon Tri tue nhan tao 3",
        "2 CO4337 Do an tot nghiep 4 TCTL >= 90",
    ]
    ops = ["BT", "/F1 10 Tf"]
    y = 780
    for text in lines:
        ops.append(f"1 0 0 1 40 {y} Tm ({text}) Tj")
        y -= 24
    ops.append("ET")
    stream = DecodedStreamObject()
    stream.set_data("\n".join(ops).encode("ascii"))
    page.replace_contents(stream)
    writer.write(pdf_path)

    res = _parse_pdf_with_pypdf_fallback(pdf_path, hint_kind="ctdt", faculty_id="cse")
    assert res is not None and res["status"] == "ok"
    assert "CO2003" in res["courses"] and "CO3061" in res["courses"]
    assert res["courses"]["CO2003"]["mandatory"] is True
    assert res["courses"]["CO3061"]["mandatory"] is False
    assert res["block_quotas"], f"Expected non-empty block_quotas, got {res['block_quotas']}"
    assert any(q["credits"] == 18 for q in res["block_quotas"].values())
    assert any(q["credits"] == 9 for q in res["block_quotas"].values())
    assert res["tracks"], f"Expected track populated in pypdf fallback, got {res['tracks']}"
    assert "CO3061" in res["tracks"][0]["codes"]
    assert res["tctl_gates"].get("CO4337") == 90

    # Also prove parse_curriculum_pdf falls back seamlessly when pdfplumber raises
    def _boom(*_args, **_kwargs):
        raise RuntimeError("simulated malformed pdfminer object")

    monkeypatch.setattr(pdfplumber, "open", _boom)
    res_via_main = parse_curriculum_pdf(pdf_path, hint_kind="ctdt", faculty_id="cse")
    assert res_via_main["status"] == "ok"
    assert res_via_main["block_quotas"] == res["block_quotas"]
    assert res_via_main["tracks"] == res["tracks"]


def test_partial_page_fallback_recovers_missed_courses_without_clobbering_table_rows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Phase 3: Partial page-level fallback recovers missed courses even when table extracted some rows."""
    import pdfplumber

    from hcmut_planner.catalog.parser import parse_curriculum_pdf

    class _FakeTable:
        bbox = (0, 100, 500, 300)

        def extract(self):
            return [
                ["STT", "Mã MH", "Tên môn học", "Số TC", "Môn TQ/HT", "Ghi chú"],
                ["1", "CO2003", "Cấu trúc Dữ liệu (Chuẩn bảng)", "4", "MT1003(TQ)", ""],
            ]

    class _FakePage:
        chars = "x" * 200

        def extract_text(self):
            return (
                "CHƯƠNG TRÌNH ĐÀO TẠO CẤU TRÚC 128 tín chỉ\n"
                "B.1. Kiến thức cơ sở ngành [BB] 18\n"
                "1 CO2003 Cau truc du lieu bi lech 3\n"
                "2 CO2039 Lap trinh Nang cao 3 CO1027(HT)\n"
            )

        def find_tables(self):
            return [_FakeTable()]

        def extract_words(self):
            return []

    class _FakePdf:
        def __init__(self) -> None:
            self.pages = [_FakePage()]

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return None

    dummy_pdf = tmp_path / "dummy.pdf"
    dummy_pdf.write_bytes(b"%PDF-1.4\n")
    monkeypatch.setattr(pdfplumber, "open", lambda _p: _FakePdf())
    res = parse_curriculum_pdf(dummy_pdf, hint_kind="ctdt", faculty_id="cse")
    assert res["status"] == "ok"
    # Table-parsed course is preserved verbatim (never overwritten by fallback text)
    assert res["courses"]["CO2003"]["name"] == "Cấu trúc Dữ liệu (Chuẩn bảng)"
    assert res["courses"]["CO2003"]["credits"] == 4
    # Missed course on the SAME page is recovered by partial page-level text fallback!
    assert "CO2039" in res["courses"]
    assert res["courses"]["CO2039"]["credits"] == 3


def test_classify_canonical_category_blocks_pe_defense_and_soft_skills_spillover_schoolwide():
    """Phase 3: Credit-bearing major/intro courses resist PE/defense/soft_skills heading spillover across faculties."""
    from hcmut_planner.catalog.matcher import build_program_enrichment
    from hcmut_planner.catalog.parser import classify_canonical_category

    # Heading rows themselves (XX0000) still classify as pe/defense for block_quotas
    assert (
        classify_canonical_category("XX0000", "Giáo dục thể chất", "Giáo dục thể chất", credits=0)
        == "pe"
    )
    assert (
        classify_canonical_category(
            "XX0000", "Giáo dục quốc phòng", "Giáo dục quốc phòng", credits=0
        )
        == "defense"
    )
    # Genuine 0-TC PE/MI courses stay pe/defense
    assert classify_canonical_category("PE1003", "Bóng rổ", "Giáo dục thể chất", credits=0) == "pe"
    assert (
        classify_canonical_category("MI1003", "GDQP", "Giáo dục quốc phòng", credits=0) == "defense"
    )

    # Credit-bearing engineering courses across CSE/EE/ME/IM MUST NOT spill into pe/defense
    for code, name, fac in (
        ("CO2039", "Lập trình Nâng cao", "cse"),
        ("EE2003", "Mạch điện", "ee"),
        ("ME3001", "Chi tiết máy", "me"),
        ("IM3005", "Quản trị sản xuất", "im"),
    ):
        assert (
            classify_canonical_category(code, name, "Giáo dục thể chất", credits=3, faculty_id=fac)
            != "pe"
        )
        assert (
            classify_canonical_category(
                code, name, "Giáo dục quốc phòng", credits=3, faculty_id=fac
            )
            != "defense"
        )

    # CO1005 / EE1001 / ME1001 under supplementary/soft-skills spillover stay intro (both VI and EN tracks)
    for code, name, fac in (
        ("CO1005", "Nhập môn Điện toán", "cse"),
        ("CO1005", "Introduction to Computing", "cse"),
        ("EE1001", "Introduction to Engineering", "ee"),
        ("ME1001", "Nhập môn về kỹ thuật", "me"),
    ):
        assert (
            classify_canonical_category(code, name, "Kiến thức bổ trợ", credits=3, faculty_id=fac)
            == "intro"
        )

    # School-wide engineering "An toàn *" courses (CH4159, CH4163, CO3099) repair to major_core while
    # genuine occupational safety ("An toàn lao động") & EN1003 stay soft_skills_env
    prog = {
        "id": "synth__ch__2025",
        "faculty_id": "ch",
        "faculty": "Khoa Kỹ thuật Hóa học",
        "major": "Công nghệ Thực phẩm",
        "cohort": "Khóa 2025",
        "cohort_year": 2025,
        "total_credits": 132,
        "primary_prefixes": ["CH"],
        "courses": {
            "CH4159": {"cat": "soft_skills_env", "m": True, "t": 7, "g": ["S2"], "r": []},
            "CH4163": {"cat": "soft_skills_env", "m": True, "t": 7, "g": ["S2"], "r": []},
            "ME2017": {"cat": "soft_skills_env", "m": True, "t": 4, "g": ["S2"], "r": []},
            "EN1003": {"cat": "soft_skills_env", "m": True, "t": 2, "g": ["S2"], "r": []},
        },
        "block_quotas": {},
    }
    enr = build_program_enrichment(
        prog,
        catalog={
            "courses": {
                "CH4159": {"name": "An toàn Thực phẩm", "credits": 3, "cat": "soft_skills_env"},
                "CH4163": {"name": "An toàn Sinh học", "credits": 3, "cat": "soft_skills_env"},
                "ME2017": {"name": "An toàn Lao động", "credits": 2, "cat": "soft_skills_env"},
                "EN1003": {
                    "name": "Con người và Môi trường",
                    "credits": 3,
                    "cat": "soft_skills_env",
                },
            }
        },
    )
    assert enr["courses"]["CH4159"]["category"] == "major_core"
    assert enr["courses"]["CH4163"]["category"] == "major_core"
    assert enr["courses"]["ME2017"]["category"] == "soft_skills_env"
    assert enr["courses"]["EN1003"]["category"] == "soft_skills_env"


def test_combined_2026_pypdf_fallback_teaching_plan_and_partial_page_quota_preservation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Review-fix: pypdf fallback handles D.1->D.2 teaching_plan; partial fallback never clobbers table block_quotas & recovers D.2 mandatory_terms."""
    import pdfplumber

    from hcmut_planner.catalog.parser import (
        _parse_pdf_with_pypdf_fallback,
        parse_curriculum_pdf,
    )

    # 1. pypdf fallback on combined_2026 PDF transitions D.1 Structure -> D.2 Teaching Plan
    pdf_path = tmp_path / "combined_2026_fallback.pdf"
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
        {NameObject("/Font"): DictionaryObject({NameObject("/F1"): writer._add_object(font)})}
    )
    lines = [
        "D.1. Cau truc chuong trinh dao tao 128 tin chi",
        "B.1. Kien thuc co so nganh [BB] 18",
        "1 CO2003 Cau truc du lieu 4",
        "2 CO2039 Lap trinh Nang cao 3",
        "D.2. Ke hoach giang day",
        "Hoc ky 1",
        "1 CO2003 Cau truc du lieu 4",
        "Hoc ky 2",
        "1 CO2039 Lap trinh Nang cao 3",
    ]
    ops = ["BT", "/F1 10 Tf"]
    y = 780
    for text in lines:
        ops.append(f"1 0 0 1 40 {y} Tm ({text}) Tj")
        y -= 24
    ops.append("ET")
    stream = DecodedStreamObject()
    stream.set_data("\n".join(ops).encode("ascii"))
    page.replace_contents(stream)
    writer.write(pdf_path)

    res_pypdf = _parse_pdf_with_pypdf_fallback(pdf_path, hint_kind="ctdt", faculty_id="cse")
    assert res_pypdf is not None and res_pypdf["status"] == "ok"
    assert res_pypdf["block_quotas"].get("B.1", {}).get("credits") == 18
    assert res_pypdf["mandatory_terms"].get("CO2003") == 1
    assert res_pypdf["mandatory_terms"].get("CO2039") == 2

    # 2. Partial-page fallback MUST NOT clobber table-parsed block_quotas (e.g. when prereq MT1003 appears in text)
    #    AND MUST recover missed mandatory_terms on D.2 teaching-plan pages for courses already seen in D.1!
    class _StructTable:
        bbox = (0, 100, 500, 300)

        def extract(self):
            return [
                ["STT", "Mã MH", "Tên môn học", "Số TC", "Môn TQ/HT", "Ghi chú"],
                ["B.1. Kiến thức cơ sở ngành [BB] 18", None, None, None, None, None],
                ["1", "CO2003", "Cấu trúc Dữ liệu", "4", "MT1003(TQ)", ""],
                ["2", "CO2039", "Lập trình Nâng cao", "3", "", ""],
            ]

    class _D2Table:
        bbox = (0, 100, 500, 300)

        def extract(self):
            return [
                ["Kế hoạch giảng dạy", None, None, None, None, None],
                ["Học kỳ 3", None, None, None, None, None],
                ["STT", "Mã MH", "Tên môn học", "Số TC", "Môn TQ/HT", "Ghi chú"],
                ["1", "CO2003", "Cấu trúc Dữ liệu", "4", "", ""],
            ]

    class _StructPage:
        chars = "x" * 200

        def extract_text(self):
            return (
                "D.1. Cấu trúc chương trình đào tạo 128 tín chỉ\n"
                "B.1. Kiến thức cơ sở ngành [BB] 99\n"
                "1 CO2003 Cau truc du lieu 4 MT1003(TQ)\n"
                "2 CO2039 Lap trinh Nang cao 3\n"
            )

        def find_tables(self):
            return [_StructTable()]

        def extract_words(self):
            return []

    class _D2Page:
        chars = "x" * 200

        def extract_text(self):
            return (
                "D.2. Kế hoạch giảng dạy\n"
                "Học kỳ 3\n"
                "1 CO2003 Cau truc du lieu 4\n"
                "2 CO2039 Lap trinh Nang cao 3\n"
            )

        def find_tables(self):
            return [_D2Table()]

        def extract_words(self):
            return []

    class _FakeCombinedPdf:
        def __init__(self) -> None:
            self.pages = [_StructPage(), _D2Page()]

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return None

    dummy_pdf = tmp_path / "combined_dummy.pdf"
    dummy_pdf.write_bytes(b"%PDF-1.4\n")
    monkeypatch.setattr(pdfplumber, "open", lambda _p: _FakeCombinedPdf())
    res_comb = parse_curriculum_pdf(dummy_pdf, hint_kind="ctdt", faculty_id="cse")
    assert res_comb["status"] == "ok"
    # Table-parsed quota 18 MUST NOT be overwritten by raw text's corrupted 99
    assert res_comb["block_quotas"]["B.1"]["credits"] == 18
    # D.2 partial-page fallback MUST recover CO2039's mandatory term = 3 even though CO2039 was already in courses!
    assert res_comb["mandatory_terms"].get("CO2003") == 3
    assert res_comb["mandatory_terms"].get("CO2039") == 3

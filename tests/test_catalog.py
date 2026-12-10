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


def test_k2026_combined_banner_does_not_flip_to_teaching_plan_and_parses_talent_asterisk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Phase 3: Combined D.1+D.2 section title & 'D.2. Chuyên ngành' keep structure mode; '*' talent codes parse."""
    import pdfplumber

    from hcmut_planner.catalog.parser import parse_curriculum_pdf

    class _D1Table:
        bbox = (0, 80, 500, 420)

        def extract(self):
            return [
                [
                    (
                        "D. CẤU TRÚC VÀ KẾ HOẠCH CHƯƠNG TRÌNH ĐÀO TẠO / CURRICULUM STRUCTURE AND TEACHING\n"
                        "PLAN\nD.1. Cấu trúc chương trình đào tạo / Curriculum structure"
                    ),
                    None,
                    None,
                    None,
                    None,
                ],
                ["STT", "Mã học phần", "Tên học phần", "Tín chỉ", "Điều kiện đăng ký"],
                [
                    "A.1. Toán (yêu cầu 15 tín chỉ) / Mathematics (require 15 credits)",
                    None,
                    None,
                    None,
                    None,
                ],
                ["1", "MT1003", "Giải tích 1 / Calculus 1", "4", ""],
                ["C.1. Bắt buộc cơ sở ngành (yêu cầu 20 tín chỉ)", None, None, None, None],
                ["2", "CO2003*", "Cấu trúc dữ liệu / Data Structures", "4", "TQ[MT1003]"],
                [
                    "D.2. Chuyên ngành (yêu cầu 9 tín chỉ) / Speciality courses (require 9 credits)",
                    None,
                    None,
                    None,
                    None,
                ],
                ["3", "CO3061", "Nhập môn AI / Intro to AI", "3", ""],
                [
                    "F. Học phần tốt nghiệp (yêu cầu 10 tín chỉ) / Graduation Module (require 10 credits)",
                    None,
                    None,
                    None,
                    None,
                ],
                ["4", "CO4347*", "Đồ án Tốt nghiệp / Capstone Project", "4", "TQ[CO2003]"],
            ]

    class _D2Table:
        bbox = (0, 500, 500, 720)

        def extract(self):
            return [
                ["D.2. Kế hoạch giảng dạy / Teaching plan", None, None, None, None],
                ["STT", "Mã học phần", "Tên học phần", "Tín chỉ", "Điều kiện đăng ký"],
                ["Học kỳ 1 (Semester 1)", None, None, "16", ""],
                ["1", "MT1003", "Giải tích 1 / Calculus 1", "4", ""],
                ["Học kỳ 3 (Semester 3)", None, None, "17", ""],
                ["1", "CO2003*", "Cấu trúc dữ liệu / Data Structures", "4", ""],
            ]

    class _FakeK2026Page:
        chars = "x" * 300
        height = 842.0

        def extract_text(self):
            return (
                "Mã chương trình đào tạo DH_CQ_MT_7480106_2026\n"
                "Số tín chỉ yêu cầu 129\n"
                "D. CẤU TRÚC VÀ KẾ HOẠCH CHƯƠNG TRÌNH ĐÀO TẠO / CURRICULUM STRUCTURE AND TEACHING PLAN\n"
                "D.1. Cấu trúc chương trình đào tạo / Curriculum structure\n"
                "D.2. Chuyên ngành (yêu cầu 9 tín chỉ)\n"
                "MT1003 CO2003* CO3061 CO4347*\n"
                "D.2. Kế hoạch giảng dạy / Teaching plan\n"
            )

        def find_tables(self):
            return [_D1Table(), _D2Table()]

        def extract_words(self):
            # Include both "D.2. Chuyên ngành" (inside _D1Table at top=260) and "D.2. Kế hoạch giảng dạy" (at top=490)
            return [
                {"text": "D.2.", "x0": 20.0, "top": 260.0},
                {"text": "Chuyên", "x0": 45.0, "top": 260.0},
                {"text": "ngành", "x0": 90.0, "top": 260.0},
                {"text": "D.2.", "x0": 20.0, "top": 490.0},
                {"text": "Kế", "x0": 45.0, "top": 490.0},
                {"text": "hoạch", "x0": 65.0, "top": 490.0},
                {"text": "giảng", "x0": 100.0, "top": 490.0},
                {"text": "dạy", "x0": 135.0, "top": 490.0},
            ]

    class _FakePdf:
        def __init__(self) -> None:
            self.pages = [_FakeK2026Page()]

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return None

    dummy = tmp_path / "k2026_combined.pdf"
    dummy.write_bytes(b"%PDF-1.4\n")
    monkeypatch.setattr(pdfplumber, "open", lambda _p: _FakePdf())
    res = parse_curriculum_pdf(dummy, hint_kind="combined", faculty_id="cse")
    assert res["status"] == "ok"
    assert res["detected_kind"] == "combined_2026"
    assert res["block_quotas"]["A.1"]["credits"] == 15
    assert res["block_quotas"]["C.1"]["credits"] == 20
    assert res["block_quotas"]["D.2"]["credits"] == 9
    assert res["block_quotas"]["F"]["credits"] == 10
    assert "CO2003" in res["courses"] and res["courses"]["CO2003"]["credits"] == 4
    assert "CO4347" in res["courses"] and res["courses"]["CO4347"]["cat"] == "graduation"
    assert res["mandatory_terms"] == {"MT1003": 1, "CO2003": 3}


def test_honors_credit_column_and_roman_multiline_headings():
    """Phase 3: 'Honors Credit' must not overwrite Credits col; Roman I/II.1 headings capture quotas cleanly."""
    from hcmut_planner.catalog.parser import _detect_table_columns, _parse_block_heading

    cols = _detect_table_columns(
        [
            "STT\nNo.",
            "MSMH\nCourse ID",
            "Tên môn học\nCourse Title",
            "Tín chỉ\nCredit",
            "Khối kiến thức\nSubject Group",
            "Môn cốt lõi TN\nHonors Credit",
        ]
    )
    assert cols is not None
    assert cols["credits"] == 3
    assert cols["notes"] == 5

    h_roman = _parse_block_heading("I. Các môn bắt buộc (Compulsary Courses) 87")
    assert h_roman is not None and h_roman["id"] == "I" and h_roman["quota"] == 87

    h_roman_sub = _parse_block_heading("II.1 Chuyên ngành: Kỹ thuật Cơ điện tử 43")
    assert h_roman_sub is not None and h_roman_sub["id"] == "II.1" and h_roman_sub["quota"] == 43

    # 2024+ lettered block I. Điều kiện tốt nghiệp must NOT be misparsed as Roman mandatory block
    h_grad_cond = _parse_block_heading("I. Điều kiện tốt nghiệp (yêu cầu 2 môn học)")
    assert h_grad_cond is not None and h_grad_cond["id"] == "I" and h_grad_cond["quota"] is None

    # 2022-2023 plain elective group headings
    h_elec = _parse_block_heading("Nhóm tự chọn A (chọn 12 tín chỉ trong các học phần sau)")
    assert h_elec is not None and h_elec["flag"] == "TC" and h_elec["quota"] == 12

    # Vietnamese 'toán' homographs ('tính toán', 'an toàn', 'kế toán', 'toàn cầu') must NOT classify specialty tracks as math_science
    from hcmut_planner.catalog.parser import _is_track_heading, classify_canonical_category

    for specialty_title in (
        "Chuyên ngành: Hệ thống tính toán hiện đại",
        "Định hướng: An toàn thông tin",
        "Chuyên ngành: Kế toán doanh nghiệp",
        "Chuyên ngành: Quản trị toàn cầu",
    ):
        assert (
            classify_canonical_category("XX0000", specialty_title, specialty_title)
            != "math_science"
        )
        assert _is_track_heading("II.1", specialty_title, True) is True
    assert (
        classify_canonical_category("XX0000", "Toán và Khoa học Tự nhiên", "Toán") == "math_science"
    )


def test_incomplete_khgd_only_cohort_inherits_prior_ctdt_in_build_catalog_bundle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Phase 3: Early-year KHGD-only cohort (<35 courses, <=4 sems) inherits nearest prior CTĐT structure."""
    from hcmut_planner.catalog import parser as catalog_parser

    prior_courses = {
        f"ME{1000 + i}": {
            "name": f"Học phần {i}",
            "credits": 3,
            "groups": ["CO_SO_NGANH"],
            "cat": "major_foundation",
            "mandatory": True,
            "rules": [],
        }
        for i in range(50)
    }
    prior_courses["MT1003"] = {
        "name": "Giải tích 1",
        "credits": 4,
        "groups": ["TOAN"],
        "cat": "math_science",
        "mandatory": True,
        "rules": [],
    }
    parsed_by_fid = {
        "FID_2023_CTDT": {
            "status": "ok",
            "program_code": "2023_CK_SN",
            "total_credits": 162,
            "courses": prior_courses,
            "mandatory_terms": {},
            "block_quotas": {
                "S3": {
                    "title": "Tự chọn tự do: 9 tín chỉ",
                    "mandatory": False,
                    "credits": 9,
                    "cat": "free_elective",
                }
            },
            "tracks": [],
            "tctl_gates": {},
        },
        "FID_2023_KHGD": {
            "status": "ok",
            "program_code": "",
            "total_credits": 162,
            "courses": {},
            "mandatory_terms": {"MT1003": 1, "ME1005": 5, "ME1010": 7},
            "block_quotas": {},
            "tracks": [],
            "tctl_gates": {},
        },
        "FID_2024_KHGD_Y1": {
            "status": "ok",
            "program_code": "",
            "total_credits": 162,
            "courses": {
                "MT1003": {
                    "name": "Giải tích 1",
                    "credits": 4,
                    "groups": [],
                    "cat": "math_science",
                    "mandatory": True,
                    "rules": [],
                }
            },
            "mandatory_terms": {"MT1003": 1},
            "block_quotas": {},
            "tracks": [],
            "tctl_gates": {},
        },
    }

    def _fake_parse(pdf_path: Path, *, hint_kind: str = "ctdt", faculty_id: str = ""):
        return parsed_by_fid[pdf_path.stem]

    monkeypatch.setattr(catalog_parser, "parse_curriculum_pdf", _fake_parse)
    spa_index = {
        "index_url": "https://hcmut.edu.vn/test",
        "chunk_url": "https://hcmut.edu.vn/chunk.js",
        "faculties_count": 1,
        "majors_count": 1,
        "total_links": 3,
        "unique_file_ids_count": 3,
        "rows": [
            {
                "faculty": "Khoa Cơ khí",
                "major": "Song ngành Thử nghiệm",
                "combined": [],
                "ctdt": [{"cohort": "2023", "cohort_year": 2023, "file_id": "FID_2023_CTDT"}],
                "khgd": [
                    {"cohort": "Từ 2024", "cohort_year": 2024, "file_id": "FID_2024_KHGD_Y1"},
                    {"cohort": "2023", "cohort_year": 2023, "file_id": "FID_2023_KHGD"},
                ],
            }
        ],
    }
    dl_res = {fid: {"status": "cached"} for fid in parsed_by_fid}
    cat, audit = catalog_parser.build_catalog_bundle(
        spa_index=spa_index,
        pdf_dir=tmp_path,
        download_results=dl_res,
        parse_workers=1,
    )
    p24 = cat["programs"]["ck__song_nganh_thu_nghiem__2024"]
    assert len(p24["courses"]) == 51
    assert p24["total_credits"] == 162
    assert p24["block_quotas"]["S3"]["credits"] == 9
    assert p24["courses"]["MT1003"]["t"] == 1
    assert p24["courses"]["ME1005"]["t"] == 5
    audit_24 = next(
        a for a in audit["programs"] if a["program_id"] == "ck__song_nganh_thu_nghiem__2024"
    )
    assert audit_24["file_ids"] == {"khgd": "FID_2024_KHGD_Y1"}
    assert audit_24["inherited_ctdt_from"] == 2023


def test_fetch_hcmut_curricula_script_reuses_catalog_sync_ssot():
    """Phase 3: scripts/fetch_hcmut_curricula.py delegates SPA/Drive parsing to catalog.sync SSOT."""
    import importlib.util

    from hcmut_planner.catalog import sync as catalog_sync

    script_path = Path(__file__).resolve().parents[1] / "scripts" / "fetch_hcmut_curricula.py"
    spec = importlib.util.spec_from_file_location("fetch_hcmut_curricula_mod", script_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    assert mod.fetch_spa_curriculum_index is catalog_sync.fetch_spa_curriculum_index
    assert mod.extract_drive_file_id is catalog_sync.extract_drive_file_id
    assert mod.parse_cohort_year is catalog_sync.parse_cohort_year
    assert mod.is_valid_pdf_bytes is catalog_sync.is_valid_pdf_bytes
    assert mod.is_valid_pdf_file is catalog_sync.is_valid_pdf_file

    # Verify group_spa_index_to_remote_rows pairs combined/ctdt/khgd cleanly
    grouped = catalog_sync.group_spa_index_to_remote_rows(
        {
            "rows": [
                {
                    "faculty": "Khoa Khoa học và Kỹ thuật Máy tính",
                    "major": "Khoa học Máy tính",
                    "combined": [
                        {"cohort": "Từ 2026", "cohort_year": 2026, "file_id": "FID_2026_COMB"}
                    ],
                    "ctdt": [{"cohort": "Từ 2024", "cohort_year": 2024, "file_id": "FID_2024_C"}],
                    "khgd": [{"cohort": "2024", "cohort_year": 2024, "file_id": "FID_2024_K"}],
                }
            ]
        }
    )
    by_key = {r["key"]: r for r in grouped}
    assert by_key["cse__khoa_hoc_may_tinh__2026"]["file_ids"] == {"combined": "FID_2026_COMB"}
    assert by_key["cse__khoa_hoc_may_tinh__2024"]["file_ids"] == {
        "ctdt": "FID_2024_C",
        "khgd": "FID_2024_K",
    }


def test_review_parser_and_quota_root_cause_regressions():
    """Phase 3 review: cover duplicated numeric prefixes, 3-level/variant IDs, ** appendix isolation,
    'Ngành (Major)', leading-STT 'Nhóm tự chọn', bare 'Quản lý' non-hijack, track heading rules,
    shared-PDF track filter safety, and dotless A1/A11 + cross-root OR-branch quota math."""
    from hcmut_planner.catalog.parser import (
        _fallback_parse_page_text,
        _filter_tracks_for_shared_pdf_major,
        _is_track_heading,
        _make_pdf_parse_callbacks,
        _parse_block_heading,
    )
    from hcmut_planner.domain.models import WorkspaceCourse
    from hcmut_planner.rules.academic import compute_canonical_block_quotas

    # 1. Duplicated-prefix, space-dot, 3-level, and variant (_b) numeric headings (e.g. IM QTKD 2025)
    h1 = _parse_block_heading(
        "1. 1. Kiến thức giáo dục đại cương: (Compulsory General Knowledge: ) [BB] 39"
    )
    assert (
        h1 is not None
        and h1["id"] == "S1"
        and h1["quota"] == 39
        and h1["title"].startswith("Kiến thức")
    )
    h1b = _parse_block_heading(
        "1.1_b. 1.1_b Nhóm tự chọn Khoa học tự nhiên (Chọn ít nhất 3 tín chỉ): [TC] 3"
    )
    assert h1b is not None and h1b["id"] == "S1.1_b" and h1b["flag"] == "TC" and h1b["quota"] == 3
    h21 = _parse_block_heading("2.1 . 2.1 Kiến thức Cơ sở ngành: (Core Courses:) [BB] 29")
    assert h21 is not None and h21["id"] == "S2.1" and h21["quota"] == 29
    h221 = _parse_block_heading(
        "2.2.1. Tự chọn ngành Quản trị kinh doanh (chọn 6 tín chỉ trong các môn sau): [TC]"
    )
    assert (
        h221 is not None and h221["id"] == "S2.2.1" and h221["flag"] == "TC" and h221["quota"] == 6
    )

    # 2. 'Ngành (Major)' plain heading, STT-prefixed 'Nhóm tự chọn', cover-line rejection, and bare 'Quản lý' non-hijack
    h_nganh = _parse_block_heading("Ngành (Major)")
    assert h_nganh is not None and h_nganh["flag"] == "BB"
    h_stt_nhom = _parse_block_heading("4 Nhóm tự chọn A (chọn 3 tín chỉ trong các học phần sau)")
    assert h_stt_nhom is not None and h_stt_nhom["flag"] == "TC" and h_stt_nhom["quota"] == 3
    assert _parse_block_heading("Chuyên ngành: Kỹ thuật Y sinh - 129.0 Tín chỉ") is None
    assert _parse_block_heading("Quản lý rủi ro chuỗi cung ứng") is None
    assert _parse_block_heading("Quản lý (Management for Engineers)") is not None

    # 3. Track heading rules: explicit 'Chuyên ngành: Quản lý ...' MUST be a track;
    #    mandatory 'Cơ sở Ngành/Chuyên ngành' and generic 'Chuyên ngành (Major Courses)' must NOT.
    assert _is_track_heading("II.1", "Chuyên ngành: Quản lý Công nghiệp", True) is True
    assert (
        _is_track_heading("II.4", "Chuyên ngành: Quản lý Tài nguyên Đất và Khoáng sản", True)
        is True
    )
    assert _is_track_heading("III.1", "Cơ sở Ngành/Chuyên ngành (Core courses)", True) is False
    assert _is_track_heading("C2", "Chuyên ngành (Major Courses)", True) is False
    assert (
        _is_track_heading(
            "D.2.2.1.1", "Bắt buộc chuyên ngành (Compulsory Speciality Courses)", True
        )
        is False
    )

    # 4. _filter_tracks_for_shared_pdf_major must NOT drop valid tracks on a single-major PDF
    #    even when one specialty shares a name with a sibling major (e.g. IM 2020 QLCN + QTKD).
    im_2020_tracks = [
        {"id": "II.1", "label": "Chuyên ngành: Quản lý Công nghiệp", "codes": ["IM3001"]},
        {"id": "II.2", "label": "Chuyên ngành: Quản trị Kinh doanh", "codes": ["IM3055"]},
    ]
    im_filtered = _filter_tracks_for_shared_pdf_major(
        im_2020_tracks,
        "Quản lý công nghiệp",
        ["Quản lý công nghiệp", "Quản trị Kinh doanh", "Kỹ thuật Hệ thống Công nghiệp"],
        shared_file_id=False,
    )
    assert len(im_filtered) == 2

    # 5. '**' specialty appendix must NOT overwrite main curriculum block_quotas
    state: dict = {
        "mode": "structure",
        "started_structure": True,
        "block_id": "",
        "block_title": "",
        "parent_title": "",
        "sub_parent_title": "",
        "mandatory": True,
        "semester": None,
        "in_elective_sem": False,
    }
    courses: dict = {}
    m_terms: dict = {}
    bq: dict = {}
    tracks: dict = {}
    gates: dict = {}
    on_h, on_c = _make_pdf_parse_callbacks(
        state, courses, m_terms, bq, tracks, gates, faculty_id="ge"
    )
    appendix_sample = (
        "Nhóm tự chọn A (chọn 7 tín chỉ trong các học phần sau) **\n"
        "1 GE3001 Thăm dò địa chất 3\n"
        "3. Tự chọn tự do: 9 tín chỉ (Free Electives: 9 Credits)\n"
        "Học phần trong nhóm tự chọn ** được quy định cho chuyên ngành (Courses in the Elective Group ** specified for the Speciality)\n"
        "** Chuyên ngành: Địa chất môi trường\n"
        "Nhóm tự chọn A (chọn 1 tín chỉ trong các học phần sau)\n"
        "1 GE3001 Thăm dò địa chất 3"
    )
    _fallback_parse_page_text(
        appendix_sample,
        state=state,
        on_heading=on_h,
        on_course=on_c,
    )
    assert bq["NHOM_TU_CHON_A_C"]["credits"] == 7
    assert state["mode"] == "appendix"

    # 5b. Spanning-cell fallback_credits must NOT misparse wrapped prerequisite continuation lines
    #     like "CH2003 (KN) CH2051 (TQ)" as a course row for CH2003!
    from hcmut_planner.catalog.parser import _parse_spanning_cell_lines

    span_state = dict(state, mode="structure", block_id="CO_SO_NGANH", block_title="Cơ sở ngành")
    span_courses: dict = {}
    span_on_h, span_on_c = _make_pdf_parse_callbacks(
        span_state, span_courses, {}, {}, {}, {}, faculty_id="ch"
    )
    _parse_spanning_cell_lines(
        "Cơ sở ngành (Core)\nQuá trình thiết bị\n12 CH3011\nCH2003 (KN) CH2051 (TQ)",
        state=span_state,
        on_heading=span_on_h,
        on_course=span_on_c,
        fallback_credits=3,
    )
    assert "CH3011" in span_courses and span_courses["CH3011"]["credits"] == 3
    assert "CH2003" not in span_courses

    # 6. Rules quota edge cases: dotless A1=15 not masked by A11=0; S1.1 vs S1.1_b sibling;
    #    elective-only math_science leaf preserves uncovered mandatory math courses.
    q_edge = compute_canonical_block_quotas(
        {
            "total_credits": 27,
            "block_quotas": {
                "A1": {"title": "Toán", "mandatory": True, "credits": 15, "cat": "math_science"},
                "A11": {"title": "GDQP", "mandatory": True, "credits": 0, "cat": "defense"},
                "S1.1": {"title": "Toán 2", "mandatory": True, "credits": 9, "cat": "math_science"},
                "S1.1_b": {
                    "title": "KHTN tự chọn",
                    "mandatory": False,
                    "credits": 3,
                    "cat": "math_science",
                },
            },
            "courses": {},
        },
        {},
    )
    assert q_edge.get("math_science") == 27

    q_elec_plus_mand = compute_canonical_block_quotas(
        {
            "total_credits": 12,
            "block_quotas": {
                "NHOM_TU_CHON_SCI": {
                    "title": "Nhóm tự chọn A (chọn 3 TC)",
                    "mandatory": False,
                    "credits": 3,
                    "cat": "math_science",
                }
            },
            "courses": {
                "CH1003": {"g": ["NHOM_TU_CHON_SCI"], "cat": "math_science", "m": False},
                "MT1007": {"g": ["TOAN_MATHEMATICS"], "cat": "math_science", "m": True},
                "MT1017": {"g": ["TOAN_MATHEMATICS"], "cat": "math_science", "m": True},
                "IM1017": {"g": ["TOAN_MATHEMATICS"], "cat": "math_science", "m": True},
            },
        },
        {
            "CH1003": WorkspaceCourse(
                code="CH1003",
                name="Hóa đại cương",
                credits=3,
                groups=("NHOM_TU_CHON_SCI",),
                canonical_category="math_science",
                is_mandatory=False,
            ),
            "MT1007": WorkspaceCourse(
                code="MT1007",
                name="ĐSTT",
                credits=3,
                groups=("TOAN_MATHEMATICS",),
                canonical_category="math_science",
                is_mandatory=True,
            ),
            "MT1017": WorkspaceCourse(
                code="MT1017",
                name="Giải tích KD",
                credits=3,
                groups=("TOAN_MATHEMATICS",),
                canonical_category="math_science",
                is_mandatory=True,
            ),
            "IM1017": WorkspaceCourse(
                code="IM1017",
                name="Thống kê KD",
                credits=3,
                groups=("TOAN_MATHEMATICS",),
                canonical_category="math_science",
                is_mandatory=True,
            ),
        },
        primary_prefixes=("IM",),
    )
    assert q_elec_plus_mand.get("math_science") == 12


def test_all_318_packaged_curricula_disk_and_runtime_invariants():
    """Phase 3.4: Verify BOTH raw on-disk packaged shards AND runtime enrichment/quotas across all 318 HCMUT CTĐTs."""
    from hcmut_planner.catalog.matcher import (
        _repair_external_overlay_category,
        build_program_enrichment,
    )
    from hcmut_planner.catalog.store import clear_catalog_caches, load_hcmut_catalog
    from hcmut_planner.domain.models import WorkspaceCourse
    from hcmut_planner.rules.academic import compute_canonical_block_quotas

    clear_catalog_caches()
    cat = load_hcmut_catalog()
    programs = cat["programs"]
    global_courses = cat["courses"]

    assert len(programs) == 318
    assert cat["meta"]["faculties_count"] == 13
    assert cat["meta"]["majors_count"] == 68
    assert len(global_courses) >= 2000

    ee_dual_2024_seen = 0
    k2026_seen = 0
    intro_codes = {"CO1005", "EE1001", "ME1001"}

    for pid, prog in sorted(programs.items()):
        raw_courses = prog["courses"]
        raw_bq = prog.get("block_quotas") or {}
        raw_track_ids = {t["id"] for t in (prog.get("tracks") or [])}
        cohort_year = int(prog["cohort_year"])
        total_credits = int(prog.get("total_credits") or 132)

        # 1. Disk-level completeness: zero truncated shards, zero mandatory=0 shards
        assert len(raw_courses) >= 40, f"{pid} truncated on disk: {len(raw_courses)} courses"
        mand_cnt = sum(1 for info in raw_courses.values() if info.get("m"))
        assert mand_cnt > 0, f"{pid} has mandatory=0 on disk"

        # 2. Disk-level spillover & overlay-repair hygiene: zero credit-bearing PE/defense/grad_condition,
        #    zero credit-bearing courses inside PE/defense blocks, zero S2->soft_skills_env,
        #    zero intro courses mislabeled as soft_skills_env, zero >6 TC soft_skills_env block quotas,
        #    zero packaged shards needing matcher._repair_external_overlay_category, and zero
        #    direct-course "Chuyên ngành:"/"Định hướng:" blocks missing from tracks.
        for code, cinfo in raw_courses.items():
            base = global_courses.get(code, {})
            cr = int(base.get("credits", 0))
            raw_cat = cinfo.get("cat")
            if cr > 0 and not code.startswith(("PE", "MI", "SA")):
                assert raw_cat not in {"pe", "defense", "grad_condition"}, (
                    f"{pid} disk spillover: {code} ({cr} TC) has cat={raw_cat!r}"
                )
            if cr >= 2 and "S2" in (cinfo.get("g") or []):
                assert raw_cat != "soft_skills_env", (
                    f"{pid} disk S2 soft_skills_env spillover on {code}"
                )
            if code in intro_codes:
                assert raw_cat != "soft_skills_env", (
                    f"{pid} intro course {code} mislabeled as soft_skills_env on disk"
                )
            eff_cat = raw_cat or base.get("cat") or "major_elective"
            assert (
                _repair_external_overlay_category(
                    code.upper(),
                    str(base.get("name") or code),
                    cr,
                    eff_cat,
                    list(cinfo.get("g") or []),
                    base,
                    cinfo,
                )
                == eff_cat
            ), f"{pid} packaged course {code} still triggered external overlay repair"

        for bid, bq_val in raw_bq.items():
            if bq_val.get("cat") == "soft_skills_env":
                # PFIEV 5-year curricula group Intro (3) + Management (3) + Environment (3) = 9 TC under
                # "2.2. Kỹ năng nghề nghiệp (Professional skills)"; all other faculties stay <= 6 TC.
                max_soft_cr = 9 if pid.startswith("vp__") else 6
                assert int(bq_val.get("credits") or 0) <= max_soft_cr, (
                    f"{pid} oversized soft_skills_env block_quota {bid}: {bq_val}"
                )
            if bq_val.get("cat") in {"pe", "defense"}:
                pe_cr = sum(
                    int(global_courses.get(c, {}).get("credits", 0))
                    for c, ci in raw_courses.items()
                    if bid in (ci.get("g") or [])
                )
                assert pe_cr == 0, f"{pid} has {pe_cr} TC credit-bearing courses inside {bid}"
            b_title_l = str(bq_val.get("title") or "").lower()
            if "chuyên ngành:" in b_title_l or "định hướng:" in b_title_l:
                direct_cnt = sum(1 for ci in raw_courses.values() if bid in (ci.get("g") or []))
                if direct_cnt > 0:
                    assert bid in raw_track_ids, (
                        f"{pid} specialty block {bid} ({bq_val.get('title')!r}) missing from tracks"
                    )

        # 3. Runtime enrichment + canonical block quotas across ALL 318 curricula (tight [90%, 110%] band!)
        enr = build_program_enrichment(prog, catalog=cat)
        wc_map = {
            code: WorkspaceCourse(
                code=code,
                name=info["name"],
                credits=info["credits"],
                groups=tuple(info["groups"]),
                mandatory_term=info["mandatory_term"],
                canonical_category=info["category"],
                is_mandatory=info["mandatory"],
            )
            for code, info in enr["courses"].items()
        }
        quotas = compute_canonical_block_quotas(
            enr, wc_map, primary_prefixes=enr.get("primary_prefixes") or ()
        )
        qsum = sum(quotas.values())
        ratio = qsum / total_credits
        assert 0.90 <= ratio <= 1.10, (
            f"{pid} runtime quota sum {qsum}/{total_credits} ({ratio:.1%}) out of [90%, 110%]: {quotas}"
        )
        assert quotas.get("major_elective", 0) <= 45, (
            f"{pid} runtime major_elective dump ({quotas.get('major_elective')} TC): {quotas}"
        )
        assert not (quotas.get("major_elective", 0) > 45 and quotas.get("major_foundation", 0) == 0)

        # 4. All 6 EE Dual-Degree K2024 programs repaired (>=70 courses, ~162-163 TC quotas)
        if pid.startswith("ee__song_nganh_") and cohort_year == 2024:
            ee_dual_2024_seen += 1
            assert len(raw_courses) >= 70, f"{pid} has only {len(raw_courses)} courses"
            assert total_credits in (162, 163), f"{pid} unexpected total_credits={total_credits}"
            assert raw_bq, f"{pid} missing block_quotas"
            assert 150 <= qsum <= 175, f"{pid} unexpected quota sum {qsum}: {quotas}"

        # 5. All 44 text-layer K2026 programs across all 13 faculties have full D.1 block_quotas & accurate totals
        if cohort_year == 2026:
            k2026_seen += 1
            assert len(raw_bq) >= 10, f"{pid} under-parsed K2026 block_quotas ({len(raw_bq)})"
            assert 0.90 <= ratio <= 1.10, (
                f"{pid} K2026 quota sum {qsum}/{total_credits} ({ratio:.1%}) out of [90%, 110%]: {quotas}"
            )

    assert ee_dual_2024_seen == 6
    assert k2026_seen == 44

    # Spot-check previously broken multi-faculty K2026, talent-core '*', and legacy 2020-2025 programs
    assert "CO4347" in programs["cse__ky_thuat_may_tinh__2026"]["courses"]
    assert programs["ma__ky_thuat_vat_lieu__2026"]["block_quotas"]
    assert programs["im__quan_tri_kinh_doanh__2026"]["block_quotas"]
    assert programs["ck__ky_thuat_det__2026"]["block_quotas"]
    assert programs["xd__ky_thuat_xay_dung__2026"]["block_quotas"]
    assert len(programs["im__quan_tri_kinh_doanh__2025"]["block_quotas"]) >= 18
    assert programs["vp__hang_khong__2020"]["total_credits"] == 163
    assert len(programs["im__quan_ly_cong_nghiep__2020"]["tracks"]) == 2
    assert len(programs["ge__ky_thuat_dia_chat__2020"]["tracks"]) == 4
    assert len(programs["cse__khoa_hoc_may_tinh__2020"]["tracks"]) == 6

"""Regression & integration tests for P1 fixes (P1-1 .. P1-5)."""

from __future__ import annotations

from hcmut_planner.catalog.demo import build_demo_extra_course_and_sections
from hcmut_planner.catalog.matcher import search_aux_catalog_courses
from hcmut_planner.catalog.parser import classify_canonical_category
from hcmut_planner.catalog.store import get_program_by_id
from hcmut_planner.domain.models import (
    Grade,
    InteractiveFilter,
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
    WorkspaceSlot,
)
from hcmut_planner.mybk.enrichment import (
    _build_dkmh_workspace_course,
    _prepare_course_enrichment,
)
from hcmut_planner.mybk.parsers import parse_dkmh_sections_html
from hcmut_planner.planner.solver import solve_interactive
from hcmut_planner.rules.academic import (
    check_tctl_gate_with_tag,
    compute_canonical_block_quotas,
    evaluate_standing,
)


def _slot(day: int, start: int, end: int) -> WorkspaceSlot:
    return WorkspaceSlot(day=day, start=start, end=end, room="H6-201", campus="CS2")


def _sec(code: str, group: str, day: int, start: int, end: int) -> WorkspaceSection:
    return WorkspaceSection(
        code=code,
        group=group,
        registered=10,
        capacity=50,
        slots=(_slot(day, start, end),),
    )


# ---------------------------------------------------------------------------
# P1-1: Non-double-counted block quotas, free_elective priority & CTTT track split
# ---------------------------------------------------------------------------


def test_p1_1_block_quotas_no_double_counting_and_free_elective_classification():
    # 1. cse__khoa_hoc_may_tinh__2026: previously summed all 5 tracks (188 TC), now exact 128 TC!
    khmt_26 = get_program_by_id("cse__khoa_hoc_may_tinh__2026")
    assert khmt_26 is not None
    bq_26 = compute_canonical_block_quotas(khmt_26, {})
    assert sum(bq_26.values()) == 128

    # 2. as__co_ky_thuat__2024: N / N1 / N2 "Môn tự chọn tự do (... chuẩn đầu ra ...)" -> free_elective (9 TC)
    ckt_24 = get_program_by_id("as__co_ky_thuat__2024")
    assert ckt_24 is not None
    bq_ckt = compute_canonical_block_quotas(ckt_24, {})
    assert bq_ckt.get("free_elective") == 9
    assert (
        classify_canonical_category(
            "",
            "Môn tự chọn tự do (không trùng 50% chuẩn đầu ra)",
            "Môn tự chọn tự do (không trùng 50% chuẩn đầu ra)",
        )
        == "free_elective"
    )

    # 3. CTTT 2024 programs have isolated 5-track subsets (not 20 mixed tracks across 4 specialties)
    for pid in (
        "tt__ky_thuat_dieu_khien_va_tu_dong_hoa__2024",
        "tt__he_thong_nang_luong__2024",
        "tt__he_thong_vien_thong__2024",
        "tt__vi_mach_he_thong_phan_cung__2024",
    ):
        prog_tt = get_program_by_id(pid)
        assert prog_tt is not None
        assert len(prog_tt.get("tracks") or ()) == 5


# ---------------------------------------------------------------------------
# P1-2: Auto-scan SK* for K25+, aux/0-TC catalog search & no free_elective mislabeling
# ---------------------------------------------------------------------------


def test_p1_2_k25_auto_scan_sk_and_aux_course_classification():
    # 1. K25 student on 2024 CTĐT without SK* in courses_map gets auto_sk_codes + "SK" search prefix
    mybk_courses = {
        f"CO10{i:02d}": WorkspaceCourse(code=f"CO10{i:02d}", name=f"Môn {i}", credits=3)
        for i in range(1, 17)
    }
    prep = _prepare_course_enrichment(
        ctdt_data={
            "program_name": "Khoa học Máy tính K25",
            "student_class": "MT25KH01",
            "courses": mybk_courses,
            "grades": {},
            "earned_credits": 14,
        },
        tkb_data={"active": [], "active_courses": {}, "detected_prefix": "L"},
        registered_d1={},
        enrichment={},
    )
    assert "SK1001" in prep["auto_sk_codes"]
    assert "SK1001" in prep["wanted_codes"]
    assert any(p.startswith("SK") for p in prep["search_prefixes"])

    # 2. Adding SK1001 / SA0004 / LA0017 / PE1003 via extra-course path MUST NOT label free_elective!
    for code, expected_cat in (
        ("SK1001", "soft_skills_env"),
        ("SA0004", "grad_condition"),
        ("LA0017", "foreign_lang"),
        ("PE1003", "pe"),
        ("SP1041", "soft_skills_env"),
    ):
        built = build_demo_extra_course_and_sections(code, outside_ctdt=True)
        assert built is not None
        course_dict, _secs = built
        assert course_dict["canonical_category"] == expected_cat
        assert course_dict["outside_ctdt"] is False

        live_c = _build_dkmh_workspace_course(code, "", 0, {}, outside_ctdt=True)
        assert live_c.canonical_category == expected_cat
        assert live_c.outside_ctdt is False

    # 3. Aux catalog search surfaces SK*, SA0001..0009, LA0017/19, JP K25+ codes
    aux_res = search_aux_catalog_courses(query="SK1001")
    assert any(
        item["code"] == "SK1001" and item["bucket"] == "sk_skills" for item in aux_res["items"]
    )
    aux_shcd = search_aux_catalog_courses(bucket="shcd")
    assert any(item["code"] == "SA0004" for item in aux_shcd["items"])


# ---------------------------------------------------------------------------
# P1-3: CP-SAT cap for in-CTĐT free_elective AND major_elective remaining credits
# ---------------------------------------------------------------------------


def test_p1_3_in_ctdt_free_elective_and_major_elective_cp_sat_caps():
    # Program needs 3 TC free_elective (in-CTĐT!) and 6 TC major_elective.
    # Supply 3 in-CTĐT free_elective (9 TC) + 4 major_elective (12 TC) + 2 mandatory (6 TC).
    # Request min_credits=12, max_credits=18 -> solver must cap free_elective <= 4 TC (3+1 tol)
    # and major_elective <= 8 TC (6+2 tol)!
    ws = WorkspaceData(
        term="HK262",
        program_name="Synthetic Cap Program",
        student_class="CO2401",
        detected_prefix="L",
        target_semester=6,
        earned_credits=70,
        courses=(
            WorkspaceCourse(
                code="CO3001",
                name="Bắt buộc 1",
                credits=3,
                mandatory_term=6,
                canonical_category="major_core",
                is_mandatory=True,
            ),
            WorkspaceCourse(
                code="CO3002",
                name="Bắt buộc 2",
                credits=3,
                mandatory_term=6,
                canonical_category="major_core",
                is_mandatory=True,
            ),
            WorkspaceCourse(
                code="CO3201",
                name="TCCN 1",
                credits=3,
                canonical_category="major_elective",
                is_mandatory=False,
            ),
            WorkspaceCourse(
                code="CO3203",
                name="TCCN 2",
                credits=3,
                canonical_category="major_elective",
                is_mandatory=False,
            ),
            WorkspaceCourse(
                code="CO3205",
                name="TCCN 3",
                credits=3,
                canonical_category="major_elective",
                is_mandatory=False,
            ),
            WorkspaceCourse(
                code="CO3207",
                name="TCCN 4",
                credits=3,
                canonical_category="major_elective",
                is_mandatory=False,
            ),
            # In-CTĐT free_elective courses (outside_ctdt=False!)
            WorkspaceCourse(
                code="IM2001",
                name="TCTD 1",
                credits=3,
                canonical_category="free_elective",
                is_mandatory=False,
                outside_ctdt=False,
            ),
            WorkspaceCourse(
                code="IM2003",
                name="TCTD 2",
                credits=3,
                canonical_category="free_elective",
                is_mandatory=False,
                outside_ctdt=False,
            ),
            WorkspaceCourse(
                code="IM2005",
                name="TCTD 3",
                credits=3,
                canonical_category="free_elective",
                is_mandatory=False,
                outside_ctdt=False,
            ),
        ),
        sections=(
            _sec("CO3001", "L01", 2, 2, 4),
            _sec("CO3002", "L01", 2, 7, 9),
            _sec("CO3201", "L01", 3, 2, 4),
            _sec("CO3203", "L01", 3, 7, 9),
            _sec("CO3205", "L01", 4, 2, 4),
            _sec("CO3207", "L01", 4, 7, 9),
            _sec("IM2001", "L01", 5, 2, 4),
            _sec("IM2003", "L01", 5, 7, 9),
            _sec("IM2005", "L01", 6, 2, 4),
        ),
    )
    # Build synthetic overlay program with explicit block_quotas: free_elective=3, major_elective=6
    fake_overlay = {
        "programs": {
            "cse__synthetic_cap__2024": {
                "id": "cse__synthetic_cap__2024",
                "faculty_id": "cse",
                "faculty": "CSE",
                "major": "Synthetic Cap Program",
                "cohort": "2024",
                "cohort_year": 2024,
                "total_credits": 128,
                "primary_prefixes": ["CO"],
                "block_quotas": {
                    "C": {
                        "title": "Bắt buộc ngành",
                        "mandatory": True,
                        "credits": 6,
                        "cat": "major_core",
                    },
                    "F": {
                        "title": "TC chuyên ngành",
                        "mandatory": False,
                        "credits": 6,
                        "cat": "major_elective",
                    },
                    "G": {
                        "title": "Tự chọn tự do",
                        "mandatory": False,
                        "credits": 3,
                        "cat": "free_elective",
                    },
                },
                "tracks": [],
                "tctl_gates": {},
                "courses": {},
            }
        }
    }
    ws_with_prog = ws.model_copy(update={"program_id": "cse__synthetic_cap__2024"})
    res = solve_interactive(
        ws_with_prog,
        InteractiveFilter(min_credits=12, max_credits=18, allowed_prefixes=("L",)),
        catalog_overlay=fake_overlay,
    )
    assert res["status"] == "OPTIMAL"
    assert res["clusters"]
    for cl in res["clusters"]:
        fe_cr = sum(
            c["credits"] for c in cl["added_courses"] if c["code"] in {"IM2001", "IM2003", "IM2005"}
        )
        me_cr = sum(
            c["credits"]
            for c in cl["added_courses"]
            if c["code"] in {"CO3201", "CO3203", "CO3205", "CO3207"}
        )
        assert fe_cr <= 4
        assert me_cr <= 8


# ---------------------------------------------------------------------------
# P1-4: Flexible TCTL gates by mandatory_term & 5-year proportional thresholds
# ---------------------------------------------------------------------------


def test_p1_4_flexible_tctl_gates_for_early_term_and_five_year_programs():
    standing_y2 = evaluate_standing(earned_credits=40, active_credits=0)
    # 3xxx course scheduled in HK4 (mandatory_term=4) is EXEMPT from SV_N3 (>=55 TC) gate!
    assert check_tctl_gate_with_tag("EE3001", standing_y2, mandatory_term=4) is None
    # 3xxx course in HK5 (mandatory_term=5) is STILL gated!
    assert check_tctl_gate_with_tag("EE3001", standing_y2, mandatory_term=5) is not None

    standing_y3 = evaluate_standing(earned_credits=70, active_credits=0)
    # 4xxx course scheduled in HK6 (mandatory_term=6) is EXEMPT from SV_N4 (>=85 TC) gate!
    assert check_tctl_gate_with_tag("ME4001", standing_y3, mandatory_term=6) is None
    assert check_tctl_gate_with_tag("ME4001", standing_y3, mandatory_term=7) is not None

    # 5-year 163-TC PFIEV program requires proportional ĐATN threshold (~127 TC instead of 100 TC)
    standing_105 = evaluate_standing(earned_credits=105, active_credits=0)
    assert (
        check_tctl_gate_with_tag(
            "ME4337", standing_105, name="Đồ án Tốt nghiệp", total_credits_required=128
        )
        is None
    )
    hit_5yr = check_tctl_gate_with_tag(
        "ME4337", standing_105, name="Đồ án Tốt nghiệp", total_credits_required=163
    )
    assert hit_5yr is not None
    assert "127" in hit_5yr[0]


# ---------------------------------------------------------------------------
# P1-5: DKMH section HTML restriction_note parsing & serialization
# ---------------------------------------------------------------------------


def test_p1_5_parse_dkmh_restriction_note_and_serialize():
    html = """
    <table class="gridTable">
      <tr>
        <th>Nhóm-Tổ</th><th>ĐK/Sĩ số</th><th>Ngôn ngữ</th><th>Nhóm LT</th>
        <th>Giảng viên</th><th>Nhóm BT</th><th>GV BT</th><th>Ghi chú</th><th>Thao tác</th>
      </tr>
      <tr>
        <td>L01</td><td>20/60</td><td>V</td><td>L01</td>
        <td>TS. Nguyễn A</td><td></td><td></td><td>Chỉ dành cho SV Khoa MT K24</td><td>Đăng ký</td>
      </tr>
      <tr>
        <td colspan="9">
          <table>
            <tr><td>Thứ 2</td><td>2-4</td><td>H6-201</td><td>2</td><td>123456789012345</td></tr>
          </table>
        </td>
      </tr>
    </table>
    """
    secs = parse_dkmh_sections_html("CO2017", html)
    assert len(secs) == 1
    assert secs[0].restriction_note == "Chỉ dành cho SV Khoa MT K24"

    ws = WorkspaceData(
        term="HK262",
        courses=(WorkspaceCourse(code="CO2017", name="Hệ điều hành", credits=3),),
        sections=tuple(secs),
    )
    res = solve_interactive(
        ws, InteractiveFilter(min_credits=3, max_credits=6, allowed_prefixes=("L",))
    )
    cand = next(c for c in res["candidates"] if c["code"] == "CO2017")
    assert cand["open_sections"][0]["restriction_note"] == "Chỉ dành cho SV Khoa MT K24"


def test_p1_review_regressions_quotas_zero_rem_caps_and_aux_custom():
    # 1. Block quotas: preserve AND-siblings, fix A1->A.1.1, bilingual doubled IDs, cross-root dedup, K26 fallback
    for pid, checks in (
        ("as__vat_ly_ky_thuat__2024", {"major_elective": 9, "free_elective": 9}),
        ("im__quan_ly_cong_nghiep__2024", {"major_elective": 18, "free_elective": 9}),
        ("ge__ky_thuat_dia_chat__2024", {"major_elective": 9, "free_elective": 9}),
        ("gt__ky_thuat_hang_khong__2024", {"major_elective": 6, "free_elective": 9}),
        (
            "vp__xay_dung_dan_dung_cong_nghiep_va_hieu_qua__2024",
            {
                "math_science": 36,
                "foreign_lang": 20,
                "major_foundation": 39,
                "major_core": 4,
                "major_elective": 12,
                "free_elective": 9,
            },
        ),
        ("xd__kinh_te_xay_dung__2024", {"math_science": 30, "free_elective": 9}),
        ("xd__ky_thuat_trac_dia_ban_do__2024", {"free_elective": 9, "major_elective": 3}),
        ("ck__ky_thuat_co_dien_tu__2024", {"major_foundation": 29, "free_elective": 9}),
    ):
        prog = get_program_by_id(pid)
        assert prog is not None
        q = compute_canonical_block_quotas(prog, {})
        for cat, expected_val in checks.items():
            assert q.get(cat) == expected_val, f"{pid} {cat}: got {q.get(cat)} != {expected_val}"

    # Format-2 K26 empty block_quotas fallback yields non-trivial core/gen-ed sums
    from hcmut_planner.catalog.demo import build_demo_workspace_for_program

    prog_k26 = get_program_by_id("cse__ky_thuat_may_tinh__2026")
    assert prog_k26 is not None
    ws_k26 = build_demo_workspace_for_program("cse__ky_thuat_may_tinh__2026")
    q_k26 = compute_canonical_block_quotas(prog_k26, {c.code: c for c in ws_k26.courses})
    assert sum(q_k26.values()) >= 80

    # 2. When remaining FE == 0 and ME == 0, CP-SAT must NOT stuff unpinned electives
    ws_zero_rem = WorkspaceData(
        term="HK262",
        program_id="cse__khoa_hoc_may_tinh__2024",
        program_name="Khoa học Máy tính 2024",
        detected_prefix="L",
        target_semester=6,
        earned_credits=90,
        courses=(
            WorkspaceCourse(
                code="IM1021", name="FE 1", credits=3, canonical_category="free_elective"
            ),
            WorkspaceCourse(
                code="GE1013", name="FE 2", credits=3, canonical_category="free_elective"
            ),
            WorkspaceCourse(
                code="CH1003", name="FE 3", credits=3, canonical_category="free_elective"
            ),
            WorkspaceCourse(
                code="CO3021", name="ME 1", credits=3, canonical_category="major_elective"
            ),
            WorkspaceCourse(
                code="CO3027", name="ME 2", credits=3, canonical_category="major_elective"
            ),
            WorkspaceCourse(
                code="CO3029", name="ME 3", credits=3, canonical_category="major_elective"
            ),
            WorkspaceCourse(
                code="CO3033", name="ME 4", credits=3, canonical_category="major_elective"
            ),
            WorkspaceCourse(
                code="CO3115", name="ME 5", credits=3, canonical_category="major_elective"
            ),
            WorkspaceCourse(
                code="CO3011", name="ME 6", credits=3, canonical_category="major_elective"
            ),
            WorkspaceCourse(
                code="XX2001",
                name="Core 1",
                credits=3,
                canonical_category="major_core",
                is_mandatory=True,
                mandatory_term=5,
            ),
            WorkspaceCourse(
                code="XX2002",
                name="Core 2",
                credits=3,
                canonical_category="major_core",
                is_mandatory=True,
                mandatory_term=5,
            ),
            WorkspaceCourse(
                code="XX2003",
                name="Core 3",
                credits=3,
                canonical_category="major_core",
                is_mandatory=True,
                mandatory_term=5,
            ),
            WorkspaceCourse(
                code="XX2004",
                name="Core 4",
                credits=3,
                canonical_category="major_core",
                is_mandatory=True,
                mandatory_term=5,
            ),
            WorkspaceCourse(
                code="YY1001",
                name="Extra In-CTDT FE",
                credits=3,
                canonical_category="free_elective",
                is_mandatory=False,
                outside_ctdt=False,
            ),
            WorkspaceCourse(
                code="ZZ3001",
                name="Extra ME",
                credits=3,
                canonical_category="major_elective",
                is_mandatory=False,
            ),
        ),
        grades=tuple(
            Grade(code=c, letter="A", score=9.0, attempted=True)
            for c in (
                "IM1021",
                "GE1013",
                "CH1003",
                "CO3021",
                "CO3027",
                "CO3029",
                "CO3033",
                "CO3115",
                "CO3011",
            )
        ),
        sections=(
            WorkspaceSection(
                code="XX2001",
                group="L01",
                slots=(WorkspaceSlot(day=2, start=2, end=4, campus="CS2"),),
            ),
            WorkspaceSection(
                code="XX2002",
                group="L01",
                slots=(WorkspaceSlot(day=3, start=2, end=4, campus="CS2"),),
            ),
            WorkspaceSection(
                code="XX2003",
                group="L01",
                slots=(WorkspaceSlot(day=4, start=2, end=4, campus="CS2"),),
            ),
            WorkspaceSection(
                code="XX2004",
                group="L01",
                slots=(WorkspaceSlot(day=5, start=2, end=4, campus="CS2"),),
            ),
            WorkspaceSection(
                code="YY1001",
                group="L01",
                slots=(WorkspaceSlot(day=2, start=7, end=9, campus="CS2"),),
            ),
            WorkspaceSection(
                code="ZZ3001",
                group="L01",
                slots=(WorkspaceSlot(day=4, start=7, end=9, campus="CS2"),),
            ),
        ),
    )
    res_zr = solve_interactive(
        ws_zero_rem,
        InteractiveFilter(
            min_credits=12, max_credits=18, allowed_prefixes=("L",), enforce_tctl_gate=False
        ),
    )
    assert res_zr["clusters"]
    top_picked = {c["code"] for c in res_zr["clusters"][0]["added_courses"]}
    assert top_picked == {"XX2001", "XX2002", "XX2003", "XX2004"}

    # 3. search_aux_catalog_courses never suggests non-schedulable SA4001/ENG_GC_600
    assert search_aux_catalog_courses(query="SA4001")["custom_code_candidate"] is None
    assert search_aux_catalog_courses(query="ENG_GC_600")["custom_code_candidate"] is None
    la_cand = search_aux_catalog_courses(query="LA1003")["custom_code_candidate"]
    assert la_cand is not None and la_cand["credits"] == 2 and "Anh văn" in la_cand["name"]


def test_p1_quotas_k2027_cttt2024_and_coarse_containers_no_double_counting():
    from hcmut_planner.catalog.demo import build_demo_workspace_for_program
    from hcmut_planner.catalog.store import load_catalog_index

    def _ws_quotas(pid: str) -> tuple[dict, dict[str, int], dict[str, int]]:
        prog = get_program_by_id(pid)
        assert prog is not None, f"Missing program {pid}"
        ws = build_demo_workspace_for_program(pid)
        assert ws is not None, f"Missing demo workspace for {pid}"
        cmap = {c.code: c for c in ws.courses}
        prefs = prog.get("primary_prefixes", ())
        return (
            prog,
            compute_canonical_block_quotas(prog, {}, primary_prefixes=prefs),
            compute_canonical_block_quotas(prog, cmap, primary_prefixes=prefs),
        )

    # 1. All 4 K2027 programs: coarse B ("Giáo dục chung"=31) & D ("Ngành/Chuyên ngành")
    #    must decompose cleanly without double-counting GenEd or major_core/major_elective.
    for pid, expected_total, expected_core, expected_me in (
        ("gt__ky_thuat_giao_thong_thong_minh__2027", 131, 22, 9),
        ("as__ky_thuat_luong_tu__2027", 132, 17, 6),
        ("ma__ky_thuat_che_bien_khoang_san__2027", 133, 17, 9),
        ("gt__ky_thuat_phuong_tien_khong_nguoi_lai__2027", 132, 20, 9),
    ):
        _prog, _qe, qw = _ws_quotas(pid)
        assert sum(qw.values()) == expected_total, f"{pid}: {sum(qw.values())} != {expected_total}"
        assert qw.get("political_law") == 14, f"{pid}: {qw}"
        assert qw.get("foreign_lang") == 8, f"{pid}: {qw}"
        assert qw.get("intro") == 3, f"{pid}: {qw}"
        assert qw.get("soft_skills_env") == 3, f"{pid}: {qw}"
        assert qw.get("management") == 3, f"{pid}: {qw}"
        assert qw.get("major_core") == expected_core, f"{pid}: {qw}"
        assert qw.get("major_elective") == expected_me, f"{pid}: {qw}"

    # 2. All 4 CTTT 2024 programs: multi-level OR-branch pruning on A.5 / B.2 + B.1 orientation -> major_elective
    for pid in (
        "tt__vi_mach_he_thong_phan_cung__2024",
        "tt__ky_thuat_dieu_khien_va_tu_dong_hoa__2024",
        "tt__he_thong_nang_luong__2024",
        "tt__he_thong_vien_thong__2024",
    ):
        _prog, qe, qw = _ws_quotas(pid)
        for label, q in (("empty", qe), ("ws", qw)):
            assert sum(q.values()) == 124, f"{pid} ({label}): {sum(q.values())} != 124 ({q})"
            assert q.get("intro") == 3, f"{pid} ({label}): intro={q.get('intro')}"
            assert q.get("major_core") == 9, f"{pid} ({label}): major_core={q.get('major_core')}"
            assert q.get("major_elective") == 12, f"{pid} ({label}): me={q.get('major_elective')}"
            assert q.get("free_elective") == 9, f"{pid} ({label}): fe={q.get('free_elective')}"

    # Classifier regression: elective "(Orientation)" is major_elective; standalone Orientation stays intro
    assert (
        classify_canonical_category(
            "",
            "",
            "Các môn tự chọn cơ sở ngành (định hướng) - Nhóm A (Elective Core Courses (Orientation) - Group A)",
            mandatory=False,
        )
        == "major_elective"
    )
    assert classify_canonical_category("", "", "Engineering Orientation", mandatory=True) == "intro"

    # 3. Coarse GenEd containers, management B.2.3 cap, overflowing pools & under-parsed spillover
    _p_ge, _qe_ge, qw_ge = _ws_quotas("ge__ky_thuat_dia_chat__2024")
    assert sum(qw_ge.values()) == 132
    assert qw_ge.get("political_law") == 13
    assert qw_ge.get("foreign_lang") == 8
    # Official PDF S1.1 = S1.1.1(15) + S1.1.2(8) + S1.1.3(7) = 30 TC
    assert qw_ge.get("math_science") == 30

    _p_vp1, _qe_vp1, qw_vp1 = _ws_quotas("vp__vat_lieu_va_nang_luong__2024")
    assert sum(qw_vp1.values()) == 163
    assert qw_vp1.get("foreign_lang") == 20
    # Official PFIEV PDF (163 TC): III.1(19)+IV.1-foundation(9)=28, III.2(14)+IV.1-core(3)=17, III.3(12)+IV.2(6)=18
    assert qw_vp1.get("major_foundation") == 28
    assert qw_vp1.get("major_core") == 17
    assert qw_vp1.get("major_elective") == 18
    assert qw_vp1.get("free_elective") == 9
    assert qw_vp1.get("graduation") == 13

    _p_vp2, _qe_vp2, qw_vp2 = _ws_quotas("vp__vat_lieu_polymer_va_composite__2024")
    # Official PFIEV PDF (163 TC): S1(36)+S2(42)+S3(III.1=28,III.2=27,III.3=6)+S4(9)+S5(15) = 163
    assert sum(qw_vp2.values()) == 163
    assert qw_vp2.get("foreign_lang") == 20
    assert qw_vp2.get("math_science") == 36
    assert qw_vp2.get("major_foundation") == 28
    assert qw_vp2.get("major_core") == 27
    assert qw_vp2.get("major_elective") == 6
    assert qw_vp2.get("free_elective") == 9
    assert qw_vp2.get("graduation") == 15

    _p_vp3, _qe_vp3, qw_vp3 = _ws_quotas("vp__xay_dung_dan_dung_cong_nghiep_va_hieu_qua__2024")
    assert sum(qw_vp3.values()) <= 163
    assert qw_vp3.get("foreign_lang") == 20  # spilled sibling under under-parsed S1 must be kept

    _p_ck, _qe_ck, qw_ck = _ws_quotas("ck__cong_nghe_det_may__2024")
    assert sum(qw_ck.values()) == 131
    assert qw_ck.get("management") == 3  # 5 mandatory-flagged B2.3 management courses capped at 3
    assert qw_ck.get("soft_skills_env") == 3

    _p_ma, _qe_ma, qw_ma = _ws_quotas("ma__ky_thuat_vat_lieu__2024")
    assert sum(qw_ma.values()) == 132
    assert qw_ma.get("foreign_lang") == 8

    _p_gt, _qe_gt, qw_gt = _ws_quotas("gt__ky_thuat_o_to__2024")
    assert sum(qw_gt.values()) == 132

    _p_xd, qe_xd, qw_xd = _ws_quotas("xd__kien_truc__2024")
    assert (
        sum(qe_xd.values()) == sum(qw_xd.values()) <= 140
    )  # I.2.4=14 no longer doubled with A.3.4.*

    # 4. Boundary & edge cases: None/empty program, outside_ctdt management course does not pollute quota
    assert compute_canonical_block_quotas(None, {}) == {}
    assert compute_canonical_block_quotas({"block_quotas": None, "courses": None}, {}) == {}
    ext_mgmt = WorkspaceCourse(
        code="IM1021",
        name="Khởi nghiệp",
        credits=3,
        canonical_category="free_elective",
        is_mandatory=False,
        outside_ctdt=True,
    )
    q_ext = compute_canonical_block_quotas(
        {"block_quotas": {"G": {"title": "Tự chọn tự do", "credits": 9, "cat": "free_elective"}}},
        {"IM1021": ext_mgmt},
    )
    assert q_ext == {"free_elective": 9}

    # 5. Catalog-wide K24+ sanity invariant: zero programs over-counted by > 8 TC
    idx = load_catalog_index()
    for fac in idx.get("faculties", []):
        for maj in fac.get("majors", []):
            for cohort in maj.get("cohorts", []):
                if (cohort.get("cohort_year") or 0) < 2024:
                    continue
                pid = cohort["program_id"]
                prog, _qe, qw = _ws_quotas(pid)
                tc = int(prog.get("total_credits") or 0)
                if tc > 0:
                    assert sum(qw.values()) <= tc + 8, (
                        f"{pid} over-counted: sum={sum(qw.values())} > tc+8 ({tc + 8}), q={qw}"
                    )


def test_p1_quotas_enrichment_schema_partial_ws_qlcn_2020_and_or_branch_edge_cases():
    from hcmut_planner.catalog.demo import build_demo_workspace_for_program
    from hcmut_planner.catalog.matcher import build_program_enrichment

    # 1. Production build_program_enrichment() schema ("groups" instead of "g") must agree with
    #    raw catalog dict even when workspace courses have empty groups, non-PDF MyBK groups,
    #    or is_mandatory=None, AND when K2027 workspaces are partial or empty.
    for pid, expected_total in (
        ("gt__ky_thuat_giao_thong_thong_minh__2027", 131),
        ("as__ky_thuat_luong_tu__2027", 132),
        ("ma__ky_thuat_che_bien_khoang_san__2027", 133),
        ("ge__ky_thuat_dia_chat__2024", 132),
        ("gt__ky_thuat_o_to__2024", 132),
    ):
        prog = get_program_by_id(pid)
        assert prog is not None
        enr = build_program_enrichment(prog)
        ws = build_demo_workspace_for_program(pid)
        cmap = {c.code: c for c in ws.courses}
        prefs = prog.get("primary_prefixes", ())

        q_raw = compute_canonical_block_quotas(prog, cmap, primary_prefixes=prefs)
        q_enr = compute_canonical_block_quotas(enr, cmap, primary_prefixes=prefs)
        q_nogrp = compute_canonical_block_quotas(
            enr,
            {k: v.model_copy(update={"groups": ()}) for k, v in cmap.items()},
            primary_prefixes=prefs,
        )
        q_nonpdf = compute_canonical_block_quotas(
            enr,
            {k: v.model_copy(update={"groups": ("Khối kiến thức MyBK",)}) for k, v in cmap.items()},
            primary_prefixes=prefs,
        )
        q_nonemand = compute_canonical_block_quotas(
            enr,
            {k: v.model_copy(update={"is_mandatory": None}) for k, v in cmap.items()},
            primary_prefixes=prefs,
        )
        assert q_enr == q_raw
        assert sum(q_enr.values()) == expected_total
        assert q_nogrp == q_enr
        assert q_nonpdf == q_enr
        assert q_nonemand == q_enr

        if pid.endswith("__2027"):
            partial = {k: v for k, v in cmap.items() if v.mandatory_term in (1, 2)}
            assert compute_canonical_block_quotas(enr, partial, primary_prefixes=prefs) == q_enr
            assert compute_canonical_block_quotas(enr, {}, primary_prefixes=prefs) == q_enr

    # 2. QLCN (im) majors:
    #    (a) Real 2023 shards parse cleanly to exact 132 TC without hijacking "Quản lý ..." course titles.
    for pid in (
        "im__ky_thuat_he_thong_cong_nghiep__2023",
        "im__logistics_va_quan_ly_chuoi_cung_ung__2023",
    ):
        prog = get_program_by_id(pid)
        assert prog is not None
        enr = build_program_enrichment(prog)
        ws = build_demo_workspace_for_program(pid)
        cmap = {c.code: c for c in ws.courses}
        q = compute_canonical_block_quotas(
            enr, cmap, primary_prefixes=prog.get("primary_prefixes", ())
        )
        assert q.get("management") == 3, f"{pid}: {q}"
        assert q.get("major_foundation") == 34, f"{pid}: {q}"
        assert q.get("major_core") == 18, f"{pid}: {q}"
        assert sum(q.values()) == 132, f"{pid}: {q}"

    #    (b) QLCN (IM primary_prefix) must NOT have multi-course management blocks capped at 3 TC,
    #        whereas non-IM engineering majors DO cap B.2.3 gen-ed management at 3 TC.
    synth_mgmt_courses = {
        f"IM20{i:02d}": WorkspaceCourse(
            code=f"IM20{i:02d}",
            name=f"Quản trị học phần {i}",
            credits=3,
            canonical_category="management",
            is_mandatory=True,
        )
        for i in range(1, 8)
    }
    synth_prog = {
        "block_quotas": {},
        "courses": {c: {"cat": "management", "m": True, "g": []} for c in synth_mgmt_courses},
    }
    q_im_uncapped = compute_canonical_block_quotas(
        synth_prog, synth_mgmt_courses, primary_prefixes=("IM",)
    )
    q_non_im_capped = compute_canonical_block_quotas(
        synth_prog, synth_mgmt_courses, primary_prefixes=("CO",)
    )
    assert q_im_uncapped.get("management") == 21
    assert q_non_im_capped.get("management") == 3

    # 3. 2020 shards:
    #    (a) Cleanly resynced as__vat_ly_ky_thuat__2020 parses I (87 TC) + 1 pruned specialty track II.1 (42 TC)
    #        without triple-counting all 3 specialties or losing management=3.
    p_vlkt = get_program_by_id("as__vat_ly_ky_thuat__2020")
    assert p_vlkt is not None
    ws_vlkt = build_demo_workspace_for_program("as__vat_ly_ky_thuat__2020")
    q_vlkt = compute_canonical_block_quotas(
        build_program_enrichment(p_vlkt),
        {c.code: c for c in ws_vlkt.courses},
        primary_prefixes=p_vlkt.get("primary_prefixes", ()),
    )
    assert q_vlkt.get("major_foundation") == 30
    assert q_vlkt.get("major_core") == 34
    assert q_vlkt.get("graduation") == 8
    assert q_vlkt.get("management") == 3

    #    (b) Legacy/overlay 2020 shard where block II (free_elective=9) caught IM* management or major_core
    #        courses must STILL not swallow those courses into free_elective coverage.
    legacy_ii_courses = {
        "AS2053": WorkspaceCourse(
            code="AS2053",
            name="Thiết bị chẩn đoán hình ảnh y học",
            credits=3,
            groups=("II",),
            canonical_category="major_core",
            is_mandatory=True,
        ),
        "IM1021": WorkspaceCourse(
            code="IM1021",
            name="Khởi nghiệp",
            credits=3,
            groups=("II",),
            canonical_category="management",
            is_mandatory=False,
        ),
    }
    q_legacy_ii = compute_canonical_block_quotas(
        {
            "block_quotas": {
                "II": {
                    "title": "Các môn bắt buộc và tự chọn của chuyên ngành",
                    "credits": 9,
                    "cat": "free_elective",
                }
            },
            "courses": {
                "AS2053": {"cat": "major_core", "m": True, "g": ["II"]},
                "IM1021": {"cat": "management", "m": False, "g": ["II"]},
            },
        },
        legacy_ii_courses,
        primary_prefixes=("AS",),
    )
    assert q_legacy_ii.get("free_elective") == 9
    assert q_legacy_ii.get("major_core") == 3
    assert q_legacy_ii.get("management") == 3

    for pid_20 in ("ck__cong_nghe_det_may__2020", "ee__ky_thuat_dien__2020"):
        p20 = get_program_by_id(pid_20)
        assert p20 is not None
        ws20 = build_demo_workspace_for_program(pid_20)
        q20 = compute_canonical_block_quotas(
            build_program_enrichment(p20),
            {c.code: c for c in ws20.courses},
            primary_prefixes=p20.get("primary_prefixes", ()),
        )
        assert q20.get("management") == 3, f"{pid_20}: {q20}"

    # 4. Thermal Engineering 2024 Design Project "Orientation" must be major_core, not intro.
    assert (
        classify_canonical_category(
            "",
            "",
            "Đồ án thiết kế dành cho SV chuyên ngành Kỹ thuật Nhiệt - Đồ án thiết kế hướng TB trao đổi nhiệt (Design Project in Heat Exchanger Orientation)",
            mandatory=True,
        )
        == "major_core"
    )
    p_nh = get_program_by_id("ck__ky_thuat_nhiet__2024")
    assert p_nh is not None
    assert p_nh["block_quotas"]["A.1"]["cat"] == "major_core"
    assert p_nh["block_quotas"]["B.1"]["cat"] == "major_core"
    assert p_nh["courses"]["ME3151"]["cat"] == "major_core"
    assert p_nh["courses"]["ME3199"]["cat"] == "major_core"
    ws_nh = build_demo_workspace_for_program("ck__ky_thuat_nhiet__2024")
    q_nh = compute_canonical_block_quotas(
        build_program_enrichment(p_nh),
        {c.code: c for c in ws_nh.courses},
        primary_prefixes=p_nh.get("primary_prefixes", ()),
    )
    assert q_nh.get("intro") == 3
    # Official PDF (132 TC): C2.1(10) + A.1(2) + A.2(7) = 19 major_core, C2.3.1 = 6 major_elective
    assert q_nh.get("major_core") == 19
    assert q_nh.get("major_elective") == 6
    assert sum(q_nh.values()) == 132

    # 5. OR-branch pruning preserves non-heavy additive sibling alongside 2 heavy OR-tracks.
    synth_additive_or = {
        "total_credits": 20,
        "block_quotas": {
            "C": {"title": "Chuyên ngành", "credits": 20, "cat": "major_core"},
            "C.1": {"title": "Bắt buộc chung", "credits": 5, "cat": "major_core"},
            "C.2": {"title": "Định hướng 1", "credits": 15, "cat": "major_elective"},
            "C.3": {"title": "Định hướng 2", "credits": 15, "cat": "major_elective"},
        },
        "tracks": [],
        "courses": {},
    }
    assert compute_canonical_block_quotas(synth_additive_or, {}) == {
        "major_core": 5,
        "major_elective": 15,
    }

    # 6. Courses belonging exclusively to pruned OR-branches must NOT leak into Step 5 fallback.
    synth_excluded_leak = {
        "total_credits": 20,
        "block_quotas": {
            "F": {"title": "Chuyên ngành", "credits": 20, "cat": "major_elective"},
            "F.1": {"title": "Định hướng A", "credits": 20, "cat": "major_elective"},
            "F.2": {"title": "Định hướng B", "credits": 20, "cat": "major_core"},
        },
        "tracks": [{"id": "F.1", "credits": 20}, {"id": "F.2", "credits": 20}],
        "courses": {
            "CO3001": {"g": ["F.1"], "cat": "major_elective", "m": False},
            "CO3002": {"g": ["F.2"], "cat": "major_core", "m": True},
        },
    }
    cmap_leak = {
        "CO3001": WorkspaceCourse(
            code="CO3001",
            name="Elec A",
            credits=20,
            groups=("F.1",),
            canonical_category="major_elective",
            is_mandatory=False,
        ),
        "CO3002": WorkspaceCourse(
            code="CO3002",
            name="Core B",
            credits=20,
            groups=("F.2",),
            canonical_category="major_core",
            is_mandatory=True,
        ),
    }
    assert compute_canonical_block_quotas(synth_excluded_leak, cmap_leak) == {"major_elective": 20}

    # 7. outside_ctdt=True course with is_mandatory=None never inflates CTĐT category quotas.
    ext_lang = WorkspaceCourse(
        code="LA2011",
        name="Tiếng Nhật tăng cường",
        credits=4,
        canonical_category="foreign_lang",
        is_mandatory=None,
        outside_ctdt=True,
    )
    q_ext_lang = compute_canonical_block_quotas(
        {"block_quotas": {"G": {"title": "Tự chọn tự do", "credits": 9, "cat": "free_elective"}}},
        {"LA2011": ext_lang},
    )
    assert q_ext_lang == {"free_elective": 9}

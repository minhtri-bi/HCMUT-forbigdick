"""Regression & integration tests for P0 HCMUT registration & solver fixes (P0-1 .. P0-6)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from hcmut_planner.curriculum_catalog import load_shared_courses
from hcmut_planner.domain.models import (
    Grade,
    InteractiveFilter,
    Rule,
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
    WorkspaceSlot,
)
from hcmut_planner.mybk_scanner import _prepare_course_enrichment
from hcmut_planner.planner_advanced import solve_interactive
from hcmut_planner.rules.academic import (
    check_tctl_gate_with_tag,
    evaluate_standing,
    is_non_gpa_course,
)
from hcmut_planner.rules.config import is_japanese_language_course, pe_part
from hcmut_planner.rules.tracks import (
    detect_class_prefix_from_progress,
    get_track_prefix_presets,
    match_student_class_track,
    resolve_student_track_profile,
    summarize_workspace_prefixes,
)
from hcmut_planner.rules.zero_credit import (
    audit_student_requirements,
    classify_zero_credit_course,
    solver_policy_for_course,
)


def _slot(day: int, start: int, end: int, room: str = "H6-201") -> WorkspaceSlot:
    return WorkspaceSlot(day=day, start=start, end=end, room=room, campus="CS2")


def _sec(code: str, group: str, day: int, start: int, end: int) -> WorkspaceSection:
    return WorkspaceSection(
        code=code,
        group=group,
        registered=10,
        capacity=50,
        slots=(_slot(day, start, end),),
    )


# ---------------------------------------------------------------------------
# P0-1: PE1003 / PE1005 / PE1007 parts & Vietnamese/English name regex
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("code", "name", "expected"),
    [
        ("PE1003", "", 1),
        ("PE1005", "", 2),
        ("PE1007", "", 3),
        ("PE1003", "Physical Education 1", 1),
        ("PE1005", "Physical Education 2", 2),
        ("PE1007", "Physical Education 3", 3),
        ("PE1999", "Giáo dục thể chất 1", 1),
        ("PE1998", "Giáo dục thể chất 2", 2),
        ("PE1997", "Giáo dục thể chất 3", 3),
        ("PE1996", "Physical Education 2 (Tennis)", 2),
    ],
)
def test_p0_1_pe_part_codes_and_bilingual_names(code: str, name: str, expected: int):
    assert pe_part(code, name) == expected
    zc = classify_zero_credit_course(code, name, credits=0, canonical_category="pe")
    assert zc.bucket == "pe"
    assert zc.subgroup == f"pe_hp{expected}"


# ---------------------------------------------------------------------------
# P0-2: Multi-prefix tracks, dynamic MyBK prefixes & safe 0-TC/PE fallback
# ---------------------------------------------------------------------------


def test_p0_2_dynamic_prefixes_and_multi_prefix_presets():
    # Dynamic MyBK prefixes (DTQ, CCQ, VL, TX) are preserved and labeled cleanly
    summary = summarize_workspace_prefixes(["L01", "DTQ01", "CCQ02", "VL01", "TX01", "TN01"])
    codes = {row["code"]: row for row in summary}
    assert {"L", "DTQ", "CCQ", "VL", "TX", "TN"} <= set(codes)
    assert codes["DTQ"]["official"] is False
    assert codes["L"]["official"] is True

    # InteractiveFilter accepts multi-prefix combinations & dynamic valid alpha prefixes
    flt_cntn = InteractiveFilter(allowed_prefixes=("TN", "L"))
    assert flt_cntn.allowed_prefixes == ("TN", "L")
    flt_dyn = InteractiveFilter(allowed_prefixes=("DTQ", "CC"))
    assert flt_dyn.allowed_prefixes == ("DTQ", "CC")

    # Still rejects invalid / malformed prefix tokens
    with pytest.raises(ValidationError):
        InteractiveFilter(allowed_prefixes=("123",))
    with pytest.raises(ValidationError):
        InteractiveFilter(allowed_prefixes=("TOOLONG",))

    presets = {p["track"]: p["prefixes"] for p in get_track_prefix_presets()}
    assert presets["CNTN"] == ["TN", "L"]
    assert presets["CTTT"] == ["TT", "CC"]
    assert presets["CTQT"] == ["CN", "DT", "CC"]
    assert presets["SN"] == ["L", "K"]


def test_p0_2_cntn_multi_prefix_and_safe_pe_oisp_fallback():
    # CNTN student with TN+L can take TN major course AND L gen-ed course together
    ws_cntn = WorkspaceData(
        term="HK262",
        program_name="Khoa học Máy tính - Kỹ sư Tài năng (CNTN)",
        student_class="MT24KHTN01",
        detected_prefix="TN",
        target_semester=4,
        earned_credits=45,
        courses=(
            WorkspaceCourse(code="CO2017", name="Hệ điều hành", credits=3, mandatory_term=4),
            WorkspaceCourse(
                code="SP1031", name="Triết học Mác - Lênin", credits=3, mandatory_term=1
            ),
            WorkspaceCourse(
                code="PE1003", name="Physical Education 1", credits=0, canonical_category="pe"
            ),
        ),
        sections=(
            _sec("CO2017", "TN01", 2, 2, 4),
            _sec("SP1031", "L01", 3, 2, 4),
            # PE1003 has LA01 (must NEVER match prefix L!), L01 (should be chosen for CNTN), and CC01
            _sec("PE1003", "LA01", 4, 2, 3),
            _sec("PE1003", "CC01", 4, 4, 5),
            _sec("PE1003", "L01", 5, 2, 3),
        ),
    )
    res = solve_interactive(
        ws_cntn,
        InteractiveFilter(min_credits=6, max_credits=10, allowed_prefixes=("TN", "L")),
    )
    assert res["status"] == "OPTIMAL"
    cand = {c["code"]: c for c in res["candidates"]}
    assert "CO2017" in cand and "SP1031" in cand and "PE1003" in cand
    # PE1003 MUST NOT match LA01 under L prefix!
    pe_groups = [s["group"] for s in cand["PE1003"]["open_sections"]]
    assert pe_groups == ["L01"]

    # OISP (CTTA/DHNB) fallback for PE when allowed_prefixes=("A",) prefers CC over L
    ws_oisp = WorkspaceData(
        term="HK262",
        program_name="Khoa học Máy tính ĐHNB",
        student_class="MT24KHNB",
        detected_prefix="A",
        target_semester=4,
        earned_credits=45,
        courses=(
            WorkspaceCourse(code="CO2017", name="Hệ điều hành", credits=3, mandatory_term=4),
            WorkspaceCourse(
                code="PE1005", name="Physical Education 2", credits=0, canonical_category="pe"
            ),
        ),
        sections=(
            _sec("CO2017", "A01", 2, 2, 4),
            _sec("PE1005", "L01", 4, 2, 3),
            _sec("PE1005", "CC01", 5, 2, 3),
        ),
    )
    res_oisp = solve_interactive(
        ws_oisp,
        InteractiveFilter(min_credits=3, max_credits=10, allowed_prefixes=("A",)),
    )
    cand_oisp = {c["code"]: c for c in res_oisp["candidates"]}
    assert [s["group"] for s in cand_oisp["PE1005"]["open_sections"]] == ["CC01"]


# ---------------------------------------------------------------------------
# P0-3: Unified track & prefix detection across all 8 tracks & class codes
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("cls_code", "expected_track"),
    [
        ("MT24KHTN", "CNTN"),
        ("MT24KHTN01", "CNTN"),
        ("MT24TN01", "CNTN"),
        ("CC24KHM1", "CTTA"),
        ("MT24KHCC01", "CTTA"),
        ("CK24VP01", "PFIEV"),
        ("VP24HK01", "PFIEV"),
        ("EE24TT01", "CTTT"),
        ("TT24EE01", "CTTT"),
        ("DD25DT01", "CTQT"),
        ("MT24KHDT", "CTQT"),
        ("MT24CN01", "CTQT"),
        ("MT24KHNB", "DHNB"),
        ("MT24NB01", "DHNB"),
        ("MT24KH01", None),
        ("CK24CD02", None),
        ("CNTT2401", None),
    ],
)
def test_p0_3_class_code_track_regex(cls_code: str, expected_track: str | None):
    assert match_student_class_track(cls_code) == expected_track


def test_p0_3_unified_prefix_and_track_resolution():
    # "Cử nhân" in CQ program MUST NOT map to CN!
    det_cq = detect_class_prefix_from_progress(
        program_name="Cử nhân Khoa học Máy tính 2024",
        student_class="MT24KH01",
        section_groups=["L01", "CN01"],
    )
    assert det_cq["prefix"] == "L"
    assert det_cq["track"] == "CQ"
    assert det_cq["recommended_prefixes"] == ["L"]

    # "CNTN" keyword + class code MT24KHTN -> TN + L recommended when both open
    det_cntn = detect_class_prefix_from_progress(
        program_name="Khoa học Máy tính CNTN",
        student_class="MT24KHTN",
        section_groups=["TN01", "L01"],
    )
    assert det_cntn["prefix"] == "TN"
    assert det_cntn["track"] == "CNTN"
    assert det_cntn["recommended_prefixes"] == ["TN", "L"]

    # CTQT NUT EE Japanese codes (LA1021..LA3017) -> CTQT (DT/CN), NEVER ĐHNB (A)!
    det_ctqt_jp = detect_class_prefix_from_progress(
        course_codes=["LA1021", "LA1025", "EE2003"],
        program_name="Kỹ thuật Điện - Điện tử",
        section_groups=["DT01", "CC01", "A01"],
    )
    assert det_ctqt_jp["track"] == "CTQT"
    assert det_ctqt_jp["prefix"] in {"DT", "CN"}
    assert "A" not in det_ctqt_jp["recommended_prefixes"]

    # Transient allowed_prefixes=("A",) resolves to DHNB when no enrolled signal exists
    prof_dhnb = resolve_student_track_profile(allowed_prefixes=("A",))
    assert prof_dhnb.track == "DHNB"


# ---------------------------------------------------------------------------
# P0-4: Japanese K25+ KT/KN pairing, CTQT NUT EE jp_max=2, English title, A05+, catalog seed
# ---------------------------------------------------------------------------


def test_p0_4_japanese_helper_tctl_and_catalog_metadata():
    assert is_japanese_language_course("LA9999", "Japanese 1") is True
    assert is_japanese_language_course("LA9998", "Tiếng Nhật chuyên ngành") is True
    assert is_japanese_language_course("SP1043", "Japanese Culture") is False
    assert is_japanese_language_course("SP1043", "Văn hóa Nhật") is False

    # Any Japanese language 3xxx/4xxx course bypasses SV_N3/SV_N4 TCTL gate & is non-GPA
    standing_y1 = evaluate_standing(earned_credits=15, active_credits=0)
    assert check_tctl_gate_with_tag("LA3099", standing_y1, name="Japanese 6") is None
    assert is_non_gpa_course("LA3099", name="Japanese 6", credits=0) is True

    # Catalog shared courses now includes 26 new JP codes + clean LA2019 + SP soft_skills_env
    shared = load_shared_courses()
    assert shared["LA2019"]["name"] == "Tiếng Nhật 4"
    for code in ("LA1049", "LA1051", "LA2021", "LA2023", "LA1021", "LA3017", "SA0001", "LA0017"):
        assert code in shared
    assert shared["SP1013"]["cat"] == "soft_skills_env"
    assert shared["SP1041"]["cat"] == "soft_skills_env"


def test_p0_4_dhnb_k25_kt_kn_pairing_and_ctqt_nut_jp_max_2():
    # 1. CTQT NUT EE allows jp_max=2 (general JP + specialized JP in the same term)
    prof_nut = resolve_student_track_profile(
        program_name="CTQT Điện - Điện tử Nagaoka (NUT)",
        course_codes=["LA1021", "LA1025"],
    )
    assert prof_nut.jp_curriculum_variant == "ctqt_nut_ee"
    audit_nut = audit_student_requirements(
        profile=prof_nut,
        courses_by_code={
            "LA1021": WorkspaceCourse(code="LA1021", name="Tiếng Nhật 1", credits=0),
            "LA1025": WorkspaceCourse(code="LA1025", name="Tiếng Nhật CN 1", credits=0),
        },
        earned_codes=set(),
        active_codes=set(),
        d1_codes=set(),
    )
    zc_gen = classify_zero_credit_course("LA1021", "Tiếng Nhật 1", credits=0, profile=prof_nut)
    pol_nut = solver_policy_for_course(
        zc_gen,
        profile=prof_nut,
        requirements_audit=audit_nut,
        zero_credit_mode="include",
        is_tier1=True,
    )
    assert pol_nut.cap_group_limit == 2

    # 2. ĐHNB K25+: KT (LA1049) & KN (LA1051) must be taken together (never split!)
    # Make LA1051 conflict with a pinned course -> neither LA1049 nor LA1051 should be taken alone!
    ws_k25 = WorkspaceData(
        term="HK261",
        program_name="Khoa học Máy tính ĐHNB",
        student_class="MT25KHNB",
        detected_prefix="A",
        cohort_year=2025,
        target_semester=2,
        earned_credits=16,
        courses=(
            WorkspaceCourse(code="CO1023", name="Hệ thống số", credits=3, mandatory_term=2),
            WorkspaceCourse(code="CO1027", name="Kỹ thuật lập trình", credits=3, mandatory_term=2),
            WorkspaceCourse(
                code="LA1049",
                name="Tiếng Nhật 1 - Kiến thức",
                credits=0,
                mandatory_term=2,
                is_mandatory=True,
            ),
            WorkspaceCourse(
                code="LA1051",
                name="Tiếng Nhật 1 - Kỹ năng",
                credits=0,
                mandatory_term=2,
                is_mandatory=True,
            ),
        ),
        sections=(
            _sec("CO1023", "A01", 2, 2, 4),
            _sec("CO1027", "A01", 3, 2, 4),
            _sec("LA1049", "A01", 4, 2, 3),
            # LA1051 clashes with CO1023 -> cannot take LA1051 with CO1023!
            _sec("LA1051", "A01", 2, 2, 4),
        ),
    )
    res_split = solve_interactive(
        ws_k25,
        InteractiveFilter(
            min_credits=6,
            max_credits=10,
            allowed_prefixes=("A",),
            pinned_codes=("CO1023", "CO1027"),
        ),
    )
    assert res_split["status"] == "OPTIMAL"
    for cl in res_split["clusters"]:
        codes = {c["code"] for c in cl["added_courses"]}
        assert ("LA1049" in codes) == ("LA1051" in codes)

    # When LA1051 has a free slot (even on overflow A05 when A01-A02 absent), both KT & KN are paired!
    ws_k25_ok = ws_k25.model_copy(
        update={
            "sections": (
                _sec("CO1023", "A01", 2, 2, 4),
                _sec("CO1027", "A01", 3, 2, 4),
                _sec("LA1049", "A05", 4, 2, 3),
                _sec("LA1051", "A05", 5, 2, 3),
            )
        }
    )
    res_pair = solve_interactive(
        ws_k25_ok,
        InteractiveFilter(
            min_credits=6,
            max_credits=10,
            allowed_prefixes=("A",),
            pinned_codes=("CO1023", "CO1027"),
        ),
    )
    assert res_pair["status"] == "OPTIMAL"
    top_codes = {c["code"] for c in res_pair["clusters"][0]["added_courses"]}
    assert {"LA1049", "LA1051"} <= top_codes


# ---------------------------------------------------------------------------
# P0-5: Corequisite (SH) coupling + Prior (HT) allows failed F attempt
# ---------------------------------------------------------------------------


def test_p0_5_corequisite_sh_coupling_and_prior_ht_failed_attempt():
    ws = WorkspaceData(
        term="HK262",
        program_name="Kỹ thuật Hóa học",
        student_class="CH2401",
        detected_prefix="L",
        target_semester=4,
        earned_credits=40,
        courses=(
            WorkspaceCourse(code="CH1003", name="Hóa đại cương", credits=3, mandatory_term=1),
            # CH2003 has HT (prior) CH1003 -> student failed CH1003 with F -> MUST be ALLOWED!
            WorkspaceCourse(
                code="CH2003",
                name="Hóa hữu cơ",
                credits=3,
                mandatory_term=4,
                rules=(Rule(kind="prior", code="CH1003"),),
            ),
            # CH2005 has TQ (prerequisite) CH1003 -> student failed CH1003 with F -> MUST be BLOCKED!
            WorkspaceCourse(
                code="CH2005",
                name="Hóa phân tích",
                credits=3,
                mandatory_term=4,
                rules=(Rule(kind="prerequisite", code="CH1003"),),
            ),
            # CH2011 (Lab) has SH (corequisite) CH2009 (Lecture) -> taking CH2011 requires CH2009!
            WorkspaceCourse(code="CH2009", name="Quá trình thiết bị", credits=3, mandatory_term=4),
            WorkspaceCourse(
                code="CH2011",
                name="TN Quá trình thiết bị",
                credits=2,
                mandatory_term=4,
                rules=(Rule(kind="corequisite", code="CH2009"),),
            ),
            # CH2013 has SH CH2099 which has NO open sections -> MUST be pruned with Thiếu SH!
            WorkspaceCourse(
                code="CH2013",
                name="TN Vật lý Hóa",
                credits=2,
                mandatory_term=4,
                rules=(Rule(kind="corequisite", code="CH2099"),),
            ),
            WorkspaceCourse(code="CH2099", name="Vật lý Hóa", credits=3, mandatory_term=4),
        ),
        grades=(Grade(code="CH1003", letter="F", score=2.5, attempted=True),),
        sections=(
            _sec("CH2003", "L01", 2, 2, 4),
            _sec("CH2005", "L01", 3, 2, 4),
            _sec("CH2009", "L01", 4, 2, 4),
            _sec("CH2011", "L01", 5, 2, 3),
            _sec("CH2013", "L01", 6, 2, 3),
        ),
    )

    res = solve_interactive(
        ws,
        InteractiveFilter(min_credits=3, max_credits=8, allowed_prefixes=("L",)),
    )
    assert res["status"] == "OPTIMAL"
    cand_codes = {c["code"] for c in res["candidates"]}
    excl_map = {e["code"]: e for e in res["excluded"]}

    # HT satisfied by F; TQ blocked by F; missing SH pruned!
    assert "CH2003" in cand_codes
    assert "CH2005" in excl_map and "TQ" in excl_map["CH2005"]["reason"]
    assert "CH2013" in excl_map and "SH" in excl_map["CH2013"]["reason"]

    # No cluster may ever take CH2011 (Lab) without CH2009 (corequisite Lecture)
    assert res["clusters"]
    for cl in res["clusters"]:
        picked = {c["code"] for c in cl["added_courses"]}
        if "CH2011" in picked:
            assert "CH2009" in picked


# ---------------------------------------------------------------------------
# P0-6: Protect non-CQ MyBK CTĐT (CTQT 2+2, CTTA, ĐHNB, CNTN) from CQ PDF injection
# ---------------------------------------------------------------------------


def test_p0_6_protect_non_cq_mybk_ctdt_from_cq_pdf_overwrites():
    # Simulate a CTQT 2+2 KHMT student whose MyBK CTĐT only has 6 year 1-2 courses
    # and explicitly marks CO2013 as elective (is_mandatory=False).
    mybk_courses = {
        "MT1003": WorkspaceCourse(code="MT1003", name="Giải tích 1", credits=4, is_mandatory=True),
        "MT1005": WorkspaceCourse(code="MT1005", name="Giải tích 2", credits=4, is_mandatory=True),
        "CO1005": WorkspaceCourse(
            code="CO1005", name="Nhập môn Điện toán", credits=3, is_mandatory=True
        ),
        "CO1027": WorkspaceCourse(
            code="CO1027", name="Kỹ thuật lập trình", credits=3, is_mandatory=True
        ),
        "CO2003": WorkspaceCourse(code="CO2003", name="CTDL & GT", credits=4, is_mandatory=True),
        "CO2013": WorkspaceCourse(code="CO2013", name="Hệ CSDL", credits=4, is_mandatory=False),
    }
    prep = _prepare_course_enrichment(
        ctdt_data={
            "program_name": "Khoa học Máy tính - Chuyển tiếp Quốc tế (CTQT 2+2)",
            "program_code": "DH_DT_MT_7480101_2024",
            "student_class": "MT24KHDT01",
            "courses": mybk_courses,
            "grades": {},
            "earned_credits": 14,
        },
        tkb_data={"active": [], "active_courses": {}, "detected_prefix": "DT"},
        registered_d1={},
        enrichment={},
    )
    enriched_map = prep["courses_map"]
    # MUST NOT inject year 3-4 CQ courses like CO4337 (Đồ án Tốt nghiệp) or CO3005
    assert "CO4337" not in enriched_map
    assert set(enriched_map.keys()) == set(mybk_courses.keys())
    # MUST preserve MyBK's explicit is_mandatory=False on CO2013
    assert enriched_map["CO2013"].is_mandatory is False
    # Still enriches metadata (rules/groups) on existing MyBK courses
    assert enriched_map["CO2003"].rules


def test_p0_review_regressions_rt_ht_jp_retake_d1_tracks_and_sh_chain():
    # 1. Withdrawn RT and pending CH must NEVER satisfy HT (prior)
    ws_rt = WorkspaceData(
        term="HK262",
        detected_prefix="L",
        earned_credits=30,
        courses=(
            WorkspaceCourse(code="CO1023", name="Hệ thống số", credits=3),
            WorkspaceCourse(
                code="CO2007",
                name="Kiến trúc Máy tính",
                credits=4,
                rules=(Rule(kind="prior", code="CO1023"),),
            ),
        ),
        grades=(Grade(code="CO1023", letter="RT", score=None, attempted=True),),
        sections=(
            WorkspaceSection(
                code="CO2007",
                group="L01",
                slots=(WorkspaceSlot(day=2, start=2, end=5, campus="CS2"),),
            ),
        ),
    )
    res_rt = solve_interactive(
        ws_rt, InteractiveFilter(min_credits=0, max_credits=18, allowed_prefixes=("L",))
    )
    assert not any(c["code"] == "CO2007" for c in res_rt["candidates"])
    assert any(e["code"] == "CO2007" for e in res_rt["excluded"])

    # 2. DHNB K25+ standalone failed JP retake (LA1049) is NOT blocked by partner LA1051
    ws_jp_retake = WorkspaceData(
        term="HK262",
        program_name="Khoa học Máy tính - DH_DHNB_MT_NG_7480101_2025",
        student_class="MT25KHNB",
        cohort_year=2025,
        detected_prefix="A",
        earned_credits=20,
        courses=(
            WorkspaceCourse(
                code="CO1007",
                name="Cấu trúc rời rạc",
                credits=4,
                mandatory_term=2,
                is_mandatory=True,
            ),
            WorkspaceCourse(
                code="LA1049", name="Tiếng Nhật 1 - Kiến thức", credits=0, is_mandatory=False
            ),
            WorkspaceCourse(
                code="LA1051", name="Tiếng Nhật 1 - Kỹ năng", credits=0, is_mandatory=False
            ),
        ),
        grades=(Grade(code="LA1049", letter="F", score=2.0, attempted=True),),
        sections=(
            WorkspaceSection(
                code="CO1007",
                group="A01",
                slots=(WorkspaceSlot(day=2, start=2, end=5, campus="CS2"),),
            ),
            WorkspaceSection(
                code="LA1049",
                group="A01",
                slots=(WorkspaceSlot(day=3, start=2, end=4, campus="CS2"),),
            ),
            WorkspaceSection(
                code="LA1051",
                group="A01",
                slots=(WorkspaceSlot(day=4, start=2, end=4, campus="CS2"),),
            ),
        ),
    )
    res_jp = solve_interactive(
        ws_jp_retake,
        InteractiveFilter(
            min_credits=4,
            max_credits=18,
            allowed_prefixes=("A",),
            enforce_tctl_gate=False,
            zero_credit_mode="auto",
        ),
    )
    assert res_jp["clusters"]
    assert "LA1049" in {c["code"] for c in res_jp["clusters"][0]["added_courses"]}

    # 3. CNTN/CTTT/CTQT/SN tracks are NOT demoted when D1 registered shared L or CC courses
    cntn_d1 = detect_class_prefix_from_progress(
        registered_d1={"MT1003": "L01", "SP1031": "L02"},
        program_name="Kỹ sư Tài năng Khoa học Máy tính (CNTN)",
        section_groups=["TN01", "L01"],
    )
    assert cntn_d1["track"] == "CNTN"
    assert set(cntn_d1["recommended_prefixes"]) == {"TN", "L"}

    cttt_d1 = detect_class_prefix_from_progress(
        registered_d1={"MT1003": "CC01"},
        program_name="Chương trình Tiên tiến Điện - Điện tử (CTTT)",
        faculty_id="tt",
        section_groups=["TT01", "CC01"],
    )
    assert cttt_d1["track"] == "CTTT"
    assert set(cttt_d1["recommended_prefixes"]) == {"TT", "CC"}

    # Fallback prefix A/CC/VP must NEVER mix L into non-CQ tracks
    fb_a = detect_class_prefix_from_progress(fallback_prefix="A", section_groups=["A01", "L01"])
    assert fb_a["track"] == "DHNB"
    assert fb_a["recommended_prefixes"] == ["A"]

    fb_cc = detect_class_prefix_from_progress(fallback_prefix="CC", section_groups=["CC01", "L01"])
    assert fb_cc["track"] == "CTTA"
    assert fb_cc["recommended_prefixes"] == ["CC"]

    # resolve_student_track_profile recognizes English "Japanese" titles and DTQ/CCQ prefixes
    prof_jp_en = resolve_student_track_profile(course_names=["Japanese 1"], detected_prefix="A")
    assert prof_jp_en.track == "DHNB"
    prof_dtq = resolve_student_track_profile(registered_d1={"CO2003": "DTQ01"})
    assert prof_dtq.track == "CTQT"

    # 4. D1 fallback for PE keeps L-vs-CC boundary instead of leaking CC sections to CQ students
    ws_pe_d1 = WorkspaceData(
        term="HK262",
        detected_prefix="L",
        earned_credits=20,
        registered_d1={"PE1003": "L01"},
        courses=(WorkspaceCourse(code="PE1003", name="Physical Education 1", credits=0),),
        sections=(
            WorkspaceSection(
                code="PE1003",
                group="L01",
                slots=(WorkspaceSlot(day=2, start=2, end=3, campus="CS2"),),
            ),
            WorkspaceSection(
                code="PE1003",
                group="L02",
                slots=(WorkspaceSlot(day=3, start=2, end=3, campus="CS2"),),
            ),
            WorkspaceSection(
                code="PE1003",
                group="CC01",
                slots=(WorkspaceSlot(day=4, start=2, end=3, campus="CS1"),),
            ),
        ),
    )
    res_pe = solve_interactive(
        ws_pe_d1, InteractiveFilter(min_credits=0, max_credits=18, allowed_prefixes=("TN",))
    )
    d1_groups = {s["group"] for s in res_pe["course_sections"]["PE1003"]}
    assert "L02" in d1_groups
    assert "CC01" not in d1_groups

    # 5. 3-course SH chain A -> B -> C with clash on C preserves SH invariant on all clusters
    ws_sh3 = WorkspaceData(
        term="HK262",
        detected_prefix="L",
        earned_credits=30,
        courses=(
            WorkspaceCourse(
                code="CH2001",
                name="Lab A",
                credits=3,
                rules=(Rule(kind="corequisite", code="CH2002"),),
            ),
            WorkspaceCourse(
                code="CH2002",
                name="Lec B",
                credits=3,
                rules=(Rule(kind="corequisite", code="CH2003"),),
            ),
            WorkspaceCourse(code="CH2003", name="Lec C", credits=3),
            WorkspaceCourse(
                code="CH1001", name="Core D", credits=3, mandatory_term=2, is_mandatory=True
            ),
            WorkspaceCourse(
                code="CH1002", name="Core E", credits=3, mandatory_term=2, is_mandatory=True
            ),
        ),
        sections=(
            WorkspaceSection(
                code="CH2001",
                group="L01",
                slots=(WorkspaceSlot(day=2, start=2, end=4, campus="CS2"),),
            ),
            WorkspaceSection(
                code="CH2002",
                group="L01",
                slots=(WorkspaceSlot(day=3, start=2, end=4, campus="CS2"),),
            ),
            WorkspaceSection(
                code="CH2003",
                group="L01",
                slots=(WorkspaceSlot(day=4, start=2, end=4, campus="CS2"),),
            ),
            WorkspaceSection(
                code="CH1001",
                group="L01",
                slots=(WorkspaceSlot(day=4, start=2, end=4, campus="CS2"),),
            ),
            WorkspaceSection(
                code="CH1002",
                group="L01",
                slots=(WorkspaceSlot(day=5, start=2, end=4, campus="CS2"),),
            ),
        ),
    )
    res_sh3 = solve_interactive(
        ws_sh3,
        InteractiveFilter(
            min_credits=6, max_credits=15, allowed_prefixes=("L",), enforce_tctl_gate=False
        ),
    )
    assert res_sh3["clusters"]
    for cl in res_sh3["clusters"]:
        picked = {c["code"] for c in cl["added_courses"]}
        if "CH2001" in picked:
            assert "CH2002" in picked and "CH2003" in picked
        if "CH2002" in picked:
            assert "CH2003" in picked

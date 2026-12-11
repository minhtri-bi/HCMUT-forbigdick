"""Comprehensive tests for the HCMUT Zero-Credit Requirements & Milestone Framework (Phases 1-3)."""

from __future__ import annotations

import json
import subprocess
import threading
from http.client import HTTPConnection
from pathlib import Path

import pytest
from pydantic import ValidationError

from hcmut_planner.app.schemas import _sanitize_extra_course_codes
from hcmut_planner.app.server import create_server
from hcmut_planner.catalog.parser import (
    _COURSE_CODE_RE,
    classify_canonical_category,
)
from hcmut_planner.domain.models import (
    ZERO_CREDIT_BUCKET_IDS,
    Grade,
    InteractiveFilter,
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
    WorkspaceSlot,
)
from hcmut_planner.mybk import enrichment as mybk_enrichment
from hcmut_planner.mybk import parsers as mybk_parsers
from hcmut_planner.planner.solver import solve_interactive
from hcmut_planner.rules.academic import (
    check_tctl_gate_with_tag,
    evaluate_standing,
    is_non_gpa_category_or_code,
)
from hcmut_planner.rules.config import (
    ALL_JAPANESE_LANGUAGE_CODES,
    CNTN_D3_RE,
    EXIT_LANGUAGE_ALIASES,
    JAPANESE_LANGUAGE_CODES,
    JP_CTQT_NUT_ALL_CODES,
    JP_CTQT_NUT_EE_CODES,
    JP_CTQT_NUT_GENERAL_CODES,
    JP_DHNB_K24_CODES,
    JP_DHNB_K25_CODES,
    OISP_SOCIAL_SKILL_CODES,
    OISP_SOFT_SKILL_CODE,
    SHCD_SCHEDULABLE_CODES,
    SK_SUPPLEMENTARY_CODES,
    is_cntn_d3_code,
    is_japanese_language_course,
)
from hcmut_planner.rules.tracks import resolve_student_track_profile
from hcmut_planner.rules.zero_credit import (
    audit_student_requirements,
    classify_zero_credit_course,
    evaluate_credit_floor_warning,
    solver_policy_for_course,
)


def _sec(
    code: str,
    group: str,
    day: int,
    start: int,
    end: int,
    *,
    campus: str = "CS2",
    registered: int = 10,
    capacity: int = 50,
) -> WorkspaceSection:
    return WorkspaceSection(
        code=code,
        group=group,
        registered=registered,
        capacity=capacity,
        slots=(
            WorkspaceSlot(
                day=day,
                start=start,
                end=end,
                room="H6-201",
                campus=campus,  # type: ignore[arg-type]
                weeks=(1, 2, 3, 4, 5),
            ),
        ),
    )


def _course(
    code: str,
    name: str,
    credits: int,
    *,
    category: str = "major_required",
    groups: tuple[str, ...] = (),
    mandatory_term: int | None = 1,
) -> WorkspaceCourse:
    return WorkspaceCourse(
        code=code,
        name=name,
        credits=credits,
        canonical_category=category,
        groups=groups,
        mandatory_term=mandatory_term,
    )


def test_declarative_rulebook_counts_and_rules_sync() -> None:
    """Verify exact 34 Japanese codes, 8 SK codes, SP1041 + 9 social skills, CNTN D.3, and hcmut_rules sync."""
    assert len(JP_DHNB_K24_CODES) == 8
    assert len(JP_DHNB_K25_CODES) == 16
    assert len(JP_CTQT_NUT_GENERAL_CODES) == 6
    assert len(JP_CTQT_NUT_EE_CODES) == 4
    assert len(JP_CTQT_NUT_ALL_CODES) == 10
    assert len(ALL_JAPANESE_LANGUAGE_CODES) == 34
    assert ALL_JAPANESE_LANGUAGE_CODES == JAPANESE_LANGUAGE_CODES

    for code in ALL_JAPANESE_LANGUAGE_CODES:
        assert is_japanese_language_course(code), f"Missing Japanese code in hcmut_rules: {code}"
        assert is_non_gpa_category_or_code(code), f"Japanese code must be non-GPA: {code}"
        cls = classify_zero_credit_course(code, credits=0)
        assert cls.is_zero_credit is True
        assert cls.bucket == "jp_lang"
        assert cls.schedulable is True

    # SP1043 is Japanese Culture (0 TC), NOT a Japanese language LA* code
    assert "SP1043" not in ALL_JAPANESE_LANGUAGE_CODES
    assert is_japanese_language_course("SP1043") is False
    assert is_non_gpa_category_or_code("SP1043") is True
    sp1043 = classify_zero_credit_course("SP1043", credits=0)
    assert sp1043.bucket == "jp_culture"
    assert sp1043.is_non_gpa is True

    # 8 K25+ Supplementary Skills
    assert SK_SUPPLEMENTARY_CODES == frozenset(
        {"SK1001", "SK1003", "SK2001", "SK2003", "SK3001", "SK3003", "SK4001", "SK4003"}
    )
    for sk in SK_SUPPLEMENTARY_CODES:
        assert is_non_gpa_category_or_code(sk) is True
        cls = classify_zero_credit_course(sk, credits=0)
        assert cls.bucket == "sk_skills"
        assert cls.schedulable is True
        # SK3001 / SK4001 must NEVER be blocked by generic 3xxx/4xxx TCTL gates for Year 1/2
        yr1_standing = evaluate_standing(earned_credits=12, active_credits=0)
        assert check_tctl_gate_with_tag(sk, yr1_standing, name="Kỹ năng bổ trợ") is None, (
            f"{sk} should not be blocked by TCTL gate"
        )

    # K<=24 OISP Skills: SP1041 + 9 social skills
    assert OISP_SOFT_SKILL_CODE == "SP1041"
    assert len(OISP_SOCIAL_SKILL_CODES) == 9
    for sp in OISP_SOCIAL_SKILL_CODES | {OISP_SOFT_SKILL_CODE}:
        assert is_non_gpa_category_or_code(sp) is True
        cls = classify_zero_credit_course(sp, credits=0)
        assert cls.bucket == "sp_oisp"
        assert cls.subgroup == ("sp_soft" if sp == "SP1041" else "sp_social")

    # CNTN D.3 across all 7 faculties + negative cases
    cntn_samples = ("CO200B", "EE100E", "ME403A", "CH200D", "CI213B", "AS200B", "EN200B")
    for code in cntn_samples:
        assert is_cntn_d3_code(code) is True
        assert CNTN_D3_RE.fullmatch(code) is not None
        assert _COURSE_CODE_RE.fullmatch(code) is not None
        assert is_non_gpa_category_or_code(code) is True
        cls = classify_zero_credit_course(code, credits=0)
        assert cls.bucket == "cntn_d3"
        assert cls.counts_toward_credit_floor is False
        assert classify_canonical_category(code, "Học phần mở rộng", "D.3") in {
            "major_foundation",
            "major_core",
        }

    for non_cntn in ("CO2003", "CO200", "CO200BB", "1A200B", "SP1031", "MT1003"):
        assert is_cntn_d3_code(non_cntn) is False
        assert is_non_gpa_category_or_code(non_cntn) is False

    # Remedial English (LA0017 / LA0019) excluded from 11-TC floor & GPA
    for rem_code in ("LA0017", "LA0019"):
        cls = classify_zero_credit_course(rem_code, credits=0)
        assert cls.bucket == "remedial_en"
        assert cls.counts_toward_credit_floor is False
        assert is_non_gpa_category_or_code(rem_code) is True

    # SHCD schedulable (SA0001-SA0009) vs non-schedulable CTXH (SA4001)
    assert "SA0004" in SHCD_SCHEDULABLE_CODES
    assert "SA0005" in SHCD_SCHEDULABLE_CODES
    assert "SA4001" not in SHCD_SCHEDULABLE_CODES
    assert classify_zero_credit_course("SA0004", credits=0).bucket == "shcd"
    assert classify_zero_credit_course("SA0004", credits=0).schedulable is True
    assert classify_zero_credit_course("SA4001", credits=0).bucket == "grad_condition"
    assert classify_zero_credit_course("SA4001", credits=0).schedulable is False
    # Preserve existing catalog canonical classification contract for SA0002
    assert classify_canonical_category("SA0002", "Công tác xã hội", "Hoạt động") == "grad_condition"

    # Non-course exit certificate codes recognized by catalog regex
    for cert in ("ENG_GC_600", "ENG_GT_700", "ENG_GE_2", "JPN_GC", "JPN_N2", "FRA_GC", "CNTTCB"):
        assert _COURSE_CODE_RE.fullmatch(cert) is not None
        assert is_non_gpa_category_or_code(cert) is True
    assert {"JPN_GC", "JPN_N2", "JPN_N3"} <= EXIT_LANGUAGE_ALIASES["JPN_GC"]


@pytest.mark.parametrize(
    (
        "program_name",
        "student_class",
        "detected_prefix",
        "registered_d1",
        "expected_track",
        "expected_cohort",
        "expected_pe",
        "expected_sk_quota",
        "expected_sp_oisp",
        "expected_mos",
        "expected_exit_lang",
    ),
    [
        (
            "Khoa học Máy tính (2024)",
            "MT24KH01",
            "L",
            None,
            "CQ",
            2024,
            "L",
            0,
            False,
            False,
            "ENG_GC_600",
        ),
        (
            "Khoa học Máy tính (2025)",
            "MT25KH01",
            "L",
            None,
            "CQ",
            2025,
            "L",
            1,
            False,
            False,
            "ENG_GC_600",
        ),
        # Legacy default detected_prefix='A' MUST NOT falsely trigger DHNB without DHNB cues
        (
            "Kỹ thuật Cơ khí (2024)",
            "CK24CD01",
            "A",
            None,
            "CQ",
            2024,
            "L",
            0,
            False,
            False,
            "ENG_GC_600",
        ),
        (
            "Kỹ sư Tài năng KHMT (2025)",
            "MT25TN01",
            "TN",
            None,
            "CNTN",
            2025,
            "L",
            1,
            False,
            False,
            "ENG_GT_700",
        ),
        (
            "KHMT Giảng dạy bằng Tiếng Anh (2023)",
            "MT23CC01",
            "CC",
            None,
            "CTTA",
            2023,
            "CC",
            0,
            True,
            True,
            "ENG_GE_2",
        ),
        (
            "KHMT Giảng dạy bằng Tiếng Anh (2025)",
            "MT25CC01",
            "CC",
            None,
            "CTTA",
            2025,
            "CC",
            4,
            False,
            True,
            "ENG_GE_2",
        ),
        (
            "Chương trình Tiên tiến Điện - Điện tử (2024)",
            "DD24TT01",
            "TT",
            None,
            "CTTT",
            2024,
            "CC",
            0,
            True,
            True,
            "ENG_GE_2",
        ),
        (
            "Chương trình Tiên tiến Điện - Điện tử (2025)",
            "DD25TT01",
            "TT",
            None,
            "CTTT",
            2025,
            "CC",
            4,
            False,
            True,
            "ENG_GE_2",
        ),
        (
            "KHMT Định hướng Nhật Bản (2023)",
            "MT23NB01",
            "A",
            {"CO1005": "A01"},
            "DHNB",
            2023,
            "CC",
            0,
            True,
            False,
            "JPN_GC",
        ),
        (
            "KHMT Định hướng Nhật Bản (2024)",
            "MT24NB01",
            "A",
            {"CO1005": "A01"},
            "DHNB",
            2024,
            "CC",
            0,
            True,
            True,
            "JPN_GC",
        ),
        (
            "KHMT Định hướng Nhật Bản (2025)",
            "MT25NB01",
            "A",
            {"CO1005": "A01"},
            "DHNB",
            2025,
            "CC",
            4,
            False,
            True,
            "JPN_GC",
        ),
        (
            "Chuyển tiếp Quốc tế Kỹ thuật Điện (2025)",
            "DD25DT01",
            "DT",
            None,
            "CTQT",
            2025,
            "CC",
            4,
            False,
            False,
            "ENG_GT_700",
        ),
        (
            "Chuyển tiếp Quốc tế Nhật Bản NUT Điện - Điện tử (2025)",
            "DD25DT02",
            "DT",
            None,
            "CTQT",
            2025,
            "CC",
            4,
            False,
            False,
            "JPN_GC",
        ),
        (
            "Kỹ sư Chất lượng cao Việt - Pháp PFIEV (2025)",
            "VP25HT01",
            "VP",
            None,
            "PFIEV",
            2025,
            "CC",
            1,
            False,
            False,
            "ENG_GT_700 + FRA_GC",
        ),
        (
            "Song ngành KHMT - Toán ứng dụng (2025)",
            "MT25K01",
            "K",
            None,
            "SN",
            2025,
            "L",
            1,
            False,
            False,
            "ENG_GC_600",
        ),
    ],
)
def test_track_and_cohort_resolution_matrix(
    program_name: str,
    student_class: str,
    detected_prefix: str,
    registered_d1: dict[str, str] | None,
    expected_track: str,
    expected_cohort: int,
    expected_pe: str,
    expected_sk_quota: int,
    expected_sp_oisp: bool,
    expected_mos: bool,
    expected_exit_lang: str,
) -> None:
    """Verify exact track, cohort, PE prefix, SK/SP quotas, MOS, and exit language rules across all 8 tracks."""
    profile = resolve_student_track_profile(
        program_name=program_name,
        student_class=student_class,
        detected_prefix=detected_prefix,
        registered_d1=registered_d1,
    )
    assert profile.track == expected_track
    assert profile.cohort_year == expected_cohort
    assert profile.expected_pe_prefix == expected_pe
    assert profile.sk_quota == expected_sk_quota
    assert profile.requires_sp_oisp is expected_sp_oisp
    assert profile.mos_required is expected_mos
    assert profile.exit_lang_code == expected_exit_lang
    assert profile.cnttcb_required is (expected_cohort >= 2021)
    assert profile.k24_gened_gates_applicable is (expected_cohort >= 2024)
    if expected_track == "CNTN":
        assert profile.requires_cntn_d3 is True
    if expected_track == "DHNB":
        assert profile.requires_jp_lang is True
        assert profile.requires_jp_culture is True
        assert profile.jp_curriculum_variant == (
            "dhnb_k25" if expected_cohort >= 2025 else "dhnb_k24"
        )
    if expected_track == "CTQT" and "NUT" in program_name:
        assert profile.jp_curriculum_variant == "ctqt_nut_ee"
        assert profile.requires_jp_lang is True
        assert profile.requires_jp_culture is True
    elif expected_track == "CTQT":
        assert profile.requires_jp_culture is False
    if expected_track == "PFIEV":
        assert profile.exit_lang_codes == ("ENG_GT_700", "FRA_GC")
    else:
        assert profile.exit_lang_codes == (expected_exit_lang,)
    if expected_sk_quota == 4:
        assert profile.sk_yearly_milestones == ((2, 2), (3, 3), (4, 4))
    else:
        assert profile.sk_yearly_milestones == ()


def test_audit_milestones_mybk_vs_self_check_and_sk_overdue() -> None:
    """Verify MyBK vs self-check verification honesty, SK overdue alerts, PFIEV & Lab LMS milestones."""
    # 1. K25 CTTA Year-2 student with only 1 SK done (overdue vs Y1>=2 / Y2>=3) and SA4001 earned
    prof_ctta_k25 = resolve_student_track_profile(
        program_name="Kỹ thuật Hóa học Giảng dạy bằng Tiếng Anh (2025)",
        student_class="HC25CC01",
        faculty_id="ch",
        detected_prefix="CC",
        target_semester=4,
        projected_tctl=35,
    )
    assert prof_ctta_k25.is_lab_faculty is True
    assert prof_ctta_k25.academic_year == 2

    courses_by_code = {
        "PE1003": _course("PE1003", "Bóng đá (Học phần 1)", 0, category="pe", groups=("J.1",)),
        "SK1001": _course("SK1001", "Kỹ năng học tập đại học", 0, category="major_elective"),
        "SA4001": _course("SA4001", "Công tác xã hội", 0, category="grad_condition"),
    }
    audit = audit_student_requirements(
        profile=prof_ctta_k25,
        courses_by_code=courses_by_code,
        earned_codes={"PE1003", "SK1001", "SA4001"},
        plan_credits=9,
        plan_courses=[
            {"code": "CH2003", "credits": 3},
            {"code": "CH2005", "credits": 3},
            {"code": "CH2007", "credits": 3},
            {"code": "LA0017", "credits": 0},
        ],
    )
    bmap = {b["id"]: b for b in audit["buckets"]}
    assert bmap["sk_skills"]["quota"] == 4
    assert bmap["sk_skills"]["effective_done"] == 1
    assert bmap["sk_skills"]["status"] == "overdue"
    assert audit["summary"]["has_urgent_gate"] is True

    mmap = {m["id"]: m for m in audit["milestones"]}
    # SA4001 present in earned_codes -> MyBK verified
    assert mmap["ctxh_sa4001"]["verification_source"] == "mybk"
    assert mmap["ctxh_sa4001"]["status"] == "verified_mybk"
    # CNTTCB & MOS absent -> strictly self_check (never falsely claim MyBK verified)
    assert mmap["cnttcb"]["verification_source"] == "self_check"
    assert mmap["mos_excel"]["verification_source"] == "self_check"
    assert mmap["exit_language"]["code"] == "ENG_GE_2"
    assert mmap["exit_language"]["verification_source"] == "self_check"
    # Lab faculty reminder present
    assert "lab_safety_lms" in mmap
    assert mmap["lab_safety_lms"]["verification_source"] == "self_check"
    # Credit floor warning triggers (< 11 TC) with exact HCMUT terminology
    assert audit["credit_floor"]["below_floor"] is True
    assert "11 TC" in audit["credit_floor"]["warning"]
    assert "lớp dự thính Anh văn theo nhu cầu (1A–4A)" in audit["credit_floor"]["warning"]
    assert "chương trình 1A–4A" not in audit["credit_floor"]["warning"]

    # 2. PFIEV student gets HK4 stage exam + 3 internships milestones (Thực tập Kỹ sư)
    prof_pfiev = resolve_student_track_profile(
        program_name="Chương trình Việt - Pháp PFIEV (2024)",
        student_class="VP24CD01",
        faculty_id="vp",
        detected_prefix="VP",
    )
    audit_pfiev = audit_student_requirements(
        profile=prof_pfiev,
        courses_by_code={
            "VP2001": _course("VP2001", "Thực tập công nhân", 2),
            "VP3001": _course("VP3001", "Thực tập kỹ thuật", 2),
            "VP4001": _course("VP4001", "Thực tập kỹ sư", 4),
        },
        earned_codes={"VP2001", "VP3001", "VP4001"},
    )
    pm = {m["id"]: m for m in audit_pfiev["milestones"]}
    assert "pfiev_stage_exam" in pm
    assert pm["pfiev_stage_exam"]["verification_source"] == "self_check"
    assert pm["pfiev_internships"]["verification_source"] == "mybk"
    assert pm["pfiev_internships"]["status"] == "verified_mybk"
    assert "Thực tập Kỹ sư" in pm["pfiev_internships"]["detail"]
    assert "Thực tập Tốt nghiệp" not in pm["pfiev_internships"]["detail"]


def test_credit_floor_warning_boundaries() -> None:
    """Verify 11-credit floor excludes 0-TC, CNTN D.3, and LA0017/LA0019; 0 TC empty plan does not false-warn."""
    # 9 TC + 0-TC PE + CNTN D.3 + LA0017 -> 9 TC (< 11)
    w_low = evaluate_credit_floor_warning(
        plan_courses=[
            {"code": "CO2003", "credits": 4},
            {"code": "CO2011", "credits": 3},
            {"code": "SP1031", "credits": 2},
            {"code": "PE1003", "credits": 0},
            {"code": "CO200B", "credits": 0},
            {"code": "LA0017", "credits": 2},  # even if credits field non-zero, excluded by code
        ]
    )
    assert w_low["below_floor"] is True
    assert w_low["plan_floor_credits"] == 9
    assert "11 TC" in w_low["warning"]

    # Exactly 11 TC -> OK
    w_ok = evaluate_credit_floor_warning(
        plan_courses=[
            {"code": "CO2003", "credits": 4},
            {"code": "CO2011", "credits": 4},
            {"code": "CO2007", "credits": 3},
        ]
    )
    assert w_ok["below_floor"] is False
    assert w_ok["plan_floor_credits"] == 11
    assert w_ok["warning"] == ""

    # Empty plan (0 TC) -> does not false-warn
    w_zero = evaluate_credit_floor_warning(plan_credits=0)
    assert w_zero["below_floor"] is False


def test_solver_policy_for_course_edge_cases() -> None:
    """Direct unit tests for solver_policy_for_course across PE, SK, SP, SHCD, and mode overrides."""
    prof_k24 = resolve_student_track_profile(
        program_name="KHMT Giảng dạy bằng Tiếng Anh (2024)",
        student_class="MT24CC01",
        detected_prefix="CC",
    )
    audit = audit_student_requirements(
        profile=prof_k24,
        courses_by_code={
            "PE1003": _course("PE1003", "Bóng đá HP1", 0, category="pe", groups=("J.1",)),
            "SP1013": _course("SP1013", "Kỹ năng xã hội 1", 0, category="major_elective"),
        },
        earned_codes={"PE1003", "SP1013"},
    )
    # 1. Another HP1 PE course is auto-suppressed with "Học phần 1" reason
    pe_hp1_other = classify_zero_credit_course(
        "PE1005",
        name="Bóng rổ (Học phần 1)",
        credits=0,
        groups=("J.1",),
        profile=prof_k24,
    )
    pol_pe = solver_policy_for_course(pe_hp1_other, profile=prof_k24, requirements_audit=audit)
    assert pol_pe.exclude is True
    assert pol_pe.exclude_category == "completed"
    assert "Học phần 1" in pol_pe.exclude_reason

    # 2. Another social skill (SP1015) is auto-suppressed when SP1013 already done
    sp1015 = classify_zero_credit_course(
        "SP1015",
        name="Kỹ năng xã hội 2",
        credits=0,
        profile=prof_k24,
    )
    pol_sp = solver_policy_for_course(sp1015, profile=prof_k24, requirements_audit=audit)
    assert pol_sp.exclude is True
    assert pol_sp.exclude_category == "completed"

    # 3. Pinning overrides auto-suppression
    pol_sp_pin = solver_policy_for_course(
        sp1015,
        profile=prof_k24,
        requirements_audit=audit,
        is_pinned=True,
    )
    assert pol_sp_pin.exclude is False
    assert pol_sp_pin.allow_in_cp_sat is True

    # 4. SA4001 is ALWAYS excluded even if pinned
    sa4001 = classify_zero_credit_course(
        "SA4001",
        name="Công tác xã hội",
        credits=0,
        profile=prof_k24,
    )
    pol_ctxh = solver_policy_for_course(
        sa4001,
        profile=prof_k24,
        requirements_audit=audit,
        is_pinned=True,
    )
    assert pol_ctxh.exclude is True
    assert pol_ctxh.exclude_category == "grad_cond"


def test_interactive_filter_zero_credit_validation() -> None:
    """InteractiveFilter validates zero_credit_mode and zero_credit_buckets strictly."""
    flt = InteractiveFilter(
        zero_credit_mode="include",
        zero_credit_buckets=("sk_skills", "shcd", "sk_skills"),
    )
    assert flt.zero_credit_mode == "include"
    assert flt.zero_credit_buckets == ("sk_skills", "shcd")

    with pytest.raises(ValidationError):
        InteractiveFilter(zero_credit_mode="invalid_mode")  # type: ignore[arg-type]

    with pytest.raises(ValidationError):
        InteractiveFilter(zero_credit_buckets=("not_a_bucket",))  # type: ignore[arg-type]


def test_solver_zero_credit_auto_suppression_per_group_caps_and_modes() -> None:
    """Verify CP-SAT per-group caps, SK/SP auto-suppression, pin safety, modes, and Tier-1 credit precedence."""
    core_courses = (
        _course("CO1005", "Nhập môn Điện toán", 3),
        _course("MT1003", "Giải tích 1", 4),
        _course("PH1003", "Vật lý 1", 4),
        _course("CO1023", "Hệ thống số", 3),
    )
    core_sections = (
        _sec("CO1005", "CC01", 2, 2, 4),
        _sec("MT1003", "CC01", 3, 2, 5),
        _sec("PH1003", "CC01", 4, 2, 5),
        _sec("CO1023", "CC01", 5, 2, 4),
    )
    sk_courses = (
        _course("SK1001", "Kỹ năng học tập", 0, category="major_elective"),
        _course("SK1003", "Kỹ năng giao tiếp", 0, category="major_elective"),
        _course("SK2001", "Kỹ năng làm việc nhóm", 0, category="major_elective"),
        _course("SK2003", "Kỹ năng quản lý thời gian", 0, category="major_elective"),
    )
    sk_sections = (
        _sec("SK1001", "CC01", 2, 7, 8),
        _sec("SK1003", "CC01", 3, 7, 8),
        _sec("SK2001", "CC01", 4, 7, 8),
        _sec("SK2003", "CC01", 5, 7, 8),
    )
    shcd_courses = (
        _course("SA0004", "Sinh hoạt công dân định kỳ", 0, category="grad_condition"),
        _course("SA4001", "Công tác xã hội", 0, category="grad_condition"),
    )
    shcd_sections = (
        _sec("SA0004", "CC01", 6, 2, 4),
        _sec("SA4001", "CC01", 6, 7, 8),
    )

    # Case 1: K25 CTTA student with 4 open SK courses -> auto mode caps at sk_max_per_term=2
    ws_k25 = WorkspaceData(
        term="HK251",
        program_name="Khoa học Máy tính Giảng dạy bằng Tiếng Anh (2025)",
        student_class="MT25CC01",
        detected_prefix="CC",
        courses=core_courses + sk_courses + shcd_courses,
        sections=core_sections + sk_sections + shcd_sections,
        earned_credits=0,
    )

    res_auto = solve_interactive(
        ws_k25,
        InteractiveFilter(
            min_credits=11,
            max_credits=18,
            allowed_prefixes=("CC",),
            zero_credit_mode="auto",
        ),
    )
    assert res_auto["clusters"], "Expected feasible schedule for K25 CTTA"
    assert res_auto["requirements_audit"]["profile"]["track"] == "CTTA"
    assert res_auto["requirements_audit"]["profile"]["sk_quota"] == 4
    # Auto mode preserves anti-stuffing: elective SK stay selectable in candidates without forcing
    cand_auto = {c["code"] for c in res_auto["candidates"]}
    assert {"SK1001", "SK1003", "SK2001", "SK2003"} <= cand_auto
    # SA4001 must stay excluded as non-schedulable grad_cond
    excluded_map = {e["code"]: e for e in res_auto["excluded"]}
    assert "SA4001" in excluded_map
    assert excluded_map["SA4001"]["category"] == "grad_cond"

    # Case 1b: include mode activates SK scheduling WITH per-term cap <= min(remaining=4, max_per_term=2)
    res_inc_sk = solve_interactive(
        ws_k25,
        InteractiveFilter(
            min_credits=11,
            max_credits=18,
            allowed_prefixes=("CC",),
            zero_credit_mode="include",
            zero_credit_buckets=("sk_skills",),
        ),
    )
    assert res_inc_sk["clusters"], "Expected feasible schedule with SK include mode"
    top_codes = {c["code"] for c in res_inc_sk["clusters"][0]["added_courses"]}
    sk_picked = top_codes & {"SK1001", "SK1003", "SK2001", "SK2003"}
    assert 1 <= len(sk_picked) <= 2, f"Expected per-term SK cap 1..2, got {sk_picked}"

    # Case 2: Once 4 SK courses are already passed, ALL remaining SK courses auto-suppress!
    ws_k25_done = WorkspaceData(
        term="HK252",
        program_name="Khoa học Máy tính Giảng dạy bằng Tiếng Anh (2025)",
        student_class="MT25CC01",
        detected_prefix="CC",
        courses=core_courses
        + (_course("SK3001", "Kỹ năng tư duy phản biện", 0, category="major_elective"),),
        sections=core_sections + (_sec("SK3001", "CC01", 2, 7, 8),),
        grades=(
            Grade(code="SK1001", letter="DT"),
            Grade(code="SK1003", letter="DT"),
            Grade(code="SK2001", letter="DT"),
            Grade(code="SK2003", letter="DT"),
        ),
        earned_credits=30,
    )
    res_done = solve_interactive(
        ws_k25_done,
        InteractiveFilter(min_credits=11, max_credits=18, allowed_prefixes=("CC",)),
    )
    exc_done = {e["code"]: e for e in res_done["excluded"]}
    assert "SK3001" in exc_done
    assert exc_done["SK3001"]["category"] == "completed"

    # Case 3: include mode + zero_credit_buckets=("shcd",) actively schedules SA0004
    res_shcd = solve_interactive(
        ws_k25,
        InteractiveFilter(
            min_credits=11,
            max_credits=18,
            allowed_prefixes=("CC",),
            zero_credit_mode="include",
            zero_credit_buckets=("shcd",),
        ),
    )
    assert res_shcd["clusters"]
    top_shcd = {c["code"] for c in res_shcd["clusters"][0]["added_courses"]}
    assert "SA0004" in top_shcd
    assert "SA4001" not in top_shcd

    # Case 4: pin_only keeps 0-TC selectable in candidates without auto-adding unpinned 0-TC
    res_pin_only = solve_interactive(
        ws_k25,
        InteractiveFilter(
            min_credits=11,
            max_credits=18,
            allowed_prefixes=("CC",),
            zero_credit_mode="pin_only",
        ),
    )
    cand_pin_only = {c["code"] for c in res_pin_only["candidates"]}
    assert "SK1001" in cand_pin_only
    top_pin_only = {c["code"] for c in res_pin_only["clusters"][0]["added_courses"]}
    assert not (top_pin_only & {"SK1001", "SK1003", "SK2001", "SK2003"})

    # Case 5: exclude mode hides unpinned 0-TC from candidates
    res_exclude = solve_interactive(
        ws_k25,
        InteractiveFilter(
            min_credits=11,
            max_credits=18,
            allowed_prefixes=("CC",),
            zero_credit_mode="exclude",
        ),
    )
    cand_excl = {c["code"] for c in res_exclude["candidates"]}
    assert not (cand_excl & {"SK1001", "SK1003", "SK2001", "SK2003", "SA0004"})

    # Case 6: Pinning 2 courses in the SAME cap group (SP1013 + SP1015) must NOT become INFEASIBLE
    ws_k24_oisp = WorkspaceData(
        term="HK251",
        program_name="KHMT Giảng dạy bằng Tiếng Anh (2024)",
        student_class="MT24CC01",
        detected_prefix="CC",
        courses=core_courses
        + (
            _course("SP1013", "Kỹ năng xã hội 1", 0, category="major_elective"),
            _course("SP1015", "Kỹ năng xã hội 2", 0, category="major_elective"),
        ),
        sections=core_sections
        + (
            _sec("SP1013", "CC01", 2, 7, 8),
            _sec("SP1015", "CC01", 3, 7, 8),
        ),
    )
    res_pinned_both = solve_interactive(
        ws_k24_oisp,
        InteractiveFilter(
            min_credits=11,
            max_credits=18,
            allowed_prefixes=("CC",),
            pinned_codes=("SP1013", "SP1015"),
        ),
    )
    assert res_pinned_both["clusters"], "Pinning 2 courses in same cap group must stay feasible"
    picked_both = {c["code"] for c in res_pinned_both["clusters"][0]["added_courses"]}
    assert {"SP1013", "SP1015"} <= picked_both

    # Case 7: Direct slot clash — Credit Tier-1 mandatory strictly beats 0-TC mandatory
    ws_clash = WorkspaceData(
        term="HK251",
        program_name="Kỹ sư Tài năng KHMT (2025)",
        student_class="MT25TN01",
        detected_prefix="TN",
        courses=(
            _course("CO2003", "Cấu trúc dữ liệu", 4),
            _course("CO200B", "Mở rộng CTDL (D.3)", 0, groups=("D.3",)),
            _course("MT2013", "Xác suất Thống kê", 4),
            _course("CO2011", "Mô hình hóa Toán học", 3),
        ),
        sections=(
            _sec("CO2003", "TN01", 2, 2, 4),
            _sec("CO200B", "TN01", 2, 2, 4),
            _sec("MT2013", "TN01", 3, 2, 4),
            _sec("CO2011", "TN01", 4, 2, 4),
        ),
    )
    res_clash = solve_interactive(
        ws_clash,
        InteractiveFilter(min_credits=7, max_credits=14, allowed_prefixes=("TN",)),
    )
    assert res_clash["clusters"]
    top_clash = {c["code"] for c in res_clash["clusters"][0]["added_courses"]}
    assert "CO2003" in top_clash
    assert "CO200B" not in top_clash

    # Case 8: 11-TC credit floor warning emitted on low-credit cluster
    ws_low = WorkspaceData(
        term="HK251",
        program_name="Khoa học Máy tính (2024)",
        student_class="MT24KH01",
        detected_prefix="L",
        courses=(
            _course("CO2003", "Cấu trúc dữ liệu", 4),
            _course("CO2011", "Mô hình hóa", 3),
            _course("PE1003", "Bóng đá HP1", 0, category="pe", groups=("J.1",)),
        ),
        sections=(
            _sec("CO2003", "L01", 2, 2, 4),
            _sec("CO2011", "L01", 3, 2, 4),
            _sec("PE1003", "L01", 4, 2, 3),
        ),
    )
    res_low = solve_interactive(
        ws_low,
        InteractiveFilter(min_credits=4, max_credits=10, allowed_prefixes=("L",)),
    )
    assert res_low["clusters"]
    assert res_low["clusters"][0]["total_credits"] == 7
    assert "11 TC" in res_low["clusters"][0]["credit_floor_warning"]


def test_webapp_api_zero_credit_fields_and_cntn_extra_codes(tmp_path: Path) -> None:
    """Verify HTTP API /api/state, /api/solve validation, requirements_audit payload, and CNTN D.3 extra scan."""
    assert _sanitize_extra_course_codes(["CO200B", "ee100e", "BAD", "CO2003"]) == [
        "CO200B",
        "EE100E",
        "CO2003",
    ]

    srv, state = create_server(
        host="127.0.0.1",
        port=0,
        root_dir=tmp_path,
        cloud_mode=False,
        start_monitor=False,
    )
    ws = WorkspaceData(
        term="HK251",
        program_name="KHMT Định hướng Nhật Bản (2025)",
        student_class="MT25NB01",
        detected_prefix="A",
        courses=(
            _course("CO1005", "Nhập môn Điện toán", 3),
            _course("MT1003", "Giải tích 1", 4),
            _course("PH1003", "Vật lý 1", 4),
            _course("LA1049", "Tiếng Nhật 1 (Kiến thức)", 0, category="foreign_lang"),
            _course("SK1001", "Kỹ năng bổ trợ 1", 0, category="major_elective"),
        ),
        sections=(
            _sec("CO1005", "A01", 2, 2, 4),
            _sec("MT1003", "A01", 3, 2, 5),
            _sec("PH1003", "A01", 4, 2, 5),
            _sec("LA1049", "A01", 5, 2, 4),
            _sec("SK1001", "A01", 6, 2, 3),
        ),
    )
    state.load_workspace(ws)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        conn = HTTPConnection("127.0.0.1", port, timeout=10)
        conn.request("GET", "/api/state")
        resp = conn.getresponse()
        body = json.loads(resp.read().decode("utf-8"))
        assert resp.status == 200
        assert "requirements_audit" in body
        assert body["requirements_audit"]["profile"]["track"] == "DHNB"
        assert body["requirements_audit"]["profile"]["jp_curriculum_variant"] == "dhnb_k25"
        csrf = state.csrf_token

        # Valid POST /api/solve with zero_credit_mode & zero_credit_buckets
        payload = json.dumps(
            {
                "min_credits": 11,
                "max_credits": 18,
                "allowed_prefixes": ["A"],
                "zero_credit_mode": "include",
                "zero_credit_buckets": ["jp_lang", "sk_skills"],
            }
        )
        conn.request(
            "POST",
            "/api/solve",
            body=payload,
            headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
        )
        resp2 = conn.getresponse()
        body2 = json.loads(resp2.read().decode("utf-8"))
        assert resp2.status == 200
        assert body2["filter"]["zero_credit_mode"] == "include"
        assert body2["filter"]["zero_credit_buckets"] == ["jp_lang", "sk_skills"]
        assert body2["requirements_audit"]["profile"]["track"] == "DHNB"
        assert body2["result"]["requirements_audit"]["profile"]["track"] == "DHNB"

        # Invalid zero_credit_buckets rejected cleanly with HTTP 400
        bad_payload = json.dumps({"zero_credit_buckets": ["unknown_bucket"]})
        conn.request(
            "POST",
            "/api/solve",
            body=bad_payload,
            headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
        )
        resp3 = conn.getresponse()
        resp3.read()
        assert resp3.status == 400
        conn.close()
    finally:
        srv.shutdown()
        srv.server_close()


def test_frontend_zero_credit_dom_css_docs_and_node_gpa_helper() -> None:
    """Verify Phase 3 DOM IDs, CSS selectors, docs coverage, and app.js isNonGpaCourseClient via Node."""
    web_dir = Path(__file__).resolve().parents[1] / "src" / "hcmut_planner" / "web"
    index_html = (web_dir / "index.html").read_text(encoding="utf-8")
    styles_css = (web_dir / "styles.css").read_text(encoding="utf-8")
    app_js = (web_dir / "app.js").read_text(encoding="utf-8")
    docs_html = (web_dir / "docs.html").read_text(encoding="utf-8")

    # 1. Required DOM IDs & attributes in index.html
    for token in (
        'data-cand-role="zero_credit"',
        'id="stageFloorHint"',
        'id="roadmapRequirementsCard"',
        'id="roadmapTrackBadge"',
        'id="roadmapFloorBanner"',
        'id="roadmapZeroCreditGrid"',
        'id="roadmapMilestonesList"',
        'id="zeroCreditFilterBox"',
        'id="selZeroCreditMode"',
        'id="zeroCreditBucketChips"',
        'data-help-key="zero_credit_filter"',
        'data-help-key="roadmap_zero_credit"',
    ):
        assert token in index_html, f"Missing token in index.html: {token}"

    for bid in ZERO_CREDIT_BUCKET_IDS:
        assert f'data-zc-bucket="{bid}"' in index_html, f"Missing bucket chip in index.html: {bid}"

    # 2. Required CSS selectors in styles.css
    for sel in (
        ".zc-filter-box",
        ".zc-bucket-chips",
        ".zc-bucket-chip",
        ".pick-zc-row",
        ".roadmap-floor-banner",
        ".roadmap-zc-grid",
        ".rm-zc-card",
        ".roadmap-milestones-wrap",
        ".rm-ms-row",
        ".rm-ms-check",
    ):
        assert sel in styles_css, f"Missing selector in styles.css: {sel}"

    # 3. Tier 3 docs.html coverage
    for doc_kw in (
        "SK1001–SK4003",
        "SP1041",
        "SP1043",
        "SA0001–SA0009",
        "SA4001",
        "LA0017",
        "CNTTCB",
        "MOS Excel",
        "11 TC",
        "1A–4A",
    ):
        assert doc_kw in docs_html, f"Missing zero-credit docs keyword: {doc_kw}"

    # 4. Execute isNonGpaCourseClient directly in Node.js to confirm client/server parity
    start = app_js.index("const GPA_NON_GPA_PREFIXES")
    end = app_js.index("function hashShortHex", start)
    snippet = app_js[start:end]
    node_script = (
        snippet
        + "\n"
        + """
        const cases = [
          [{ code: 'CO200B', credits: 3 }, true],
          [{ code: 'EE100E', credits: 3 }, true],
          [{ code: 'LA1053', credits: 3 }, true],
          [{ code: 'LA1025', credits: 3 }, true],
          [{ code: 'SP1041', credits: 2 }, true],
          [{ code: 'SP1043', credits: 2 }, true],
          [{ code: 'SP1013', credits: 2 }, true],
          [{ code: 'LA0017', credits: 2 }, true],
          [{ code: 'JPN_GC', credits: 2 }, true],
          [{ code: 'FRA_GC', credits: 2 }, true],
          [{ code: 'CNTTCB', credits: 2 }, true],
          [{ code: 'MOS_EXCEL', credits: 2 }, true],
          [{ code: 'CO2003', credits: 4 }, false],
          [{ code: 'MT1003', credits: 4 }, false],
          [{ code: 'SP1031', credits: 2 }, false],
        ];
        for (const [c, exp] of cases) {
          const got = isNonGpaCourseClient(c);
          if (got !== exp) {
            console.error('MISMATCH', c.code, 'got', got, 'exp', exp);
            process.exit(1);
          }
        }
        console.log('NODE_GPA_PARITY_OK');
        """
    )
    proc = subprocess.run(
        ["node", "-e", node_script],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "NODE_GPA_PARITY_OK" in proc.stdout

    # 5. Execute parseExtraCourseCodesInput directly in Node.js to confirm CNTN D.3 support
    p_start = app_js.index("function parseExtraCourseCodesInput")
    p_end = app_js.index("const EXCLUDED_CATEGORY_LABELS", p_start)
    parse_script = (
        app_js[p_start:p_end]
        + "\n"
        + """
        const got = parseExtraCourseCodesInput("CO200B, ee100e; CO2003 BAD 1234");
        if (JSON.stringify(got) !== JSON.stringify(["CO200B", "EE100E", "CO2003"])) {
          console.error("PARSE_MISMATCH", got);
          process.exit(1);
        }
        console.log("NODE_EXTRA_PARSE_OK");
        """
    )
    proc2 = subprocess.run(
        ["node", "-e", parse_script],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "NODE_EXTRA_PARSE_OK" in proc2.stdout


def test_class_code_track_detection_and_filter_prefix_isolation() -> None:
    """Verify real HCMUT <FACULTY><YY><TRACK><SEQ> class parsing, filter prefix isolation, and cohort edges."""
    for cls, pname, exp in (
        ("MT25TN01", "Khoa học Máy tính (2025)", "CNTN"),
        ("MT25CC01", "Khoa học Máy tính (2025)", "CTTA"),
        ("DD24TT01", "Kỹ thuật Điện - Điện tử (2024)", "CTTT"),
        ("MT25VP01", "Khoa học Máy tính (2025)", "PFIEV"),
        ("MT24NB01A", "Khoa học Máy tính (2024)", "DHNB"),
        ("DD25DT01", "Kỹ thuật Điện (2025)", "CTQT"),
        ("MT25CN01", "Khoa học Máy tính (2025)", "CTQT"),
        ("MT24CNPM01", "Khoa học Máy tính (2024)", "CQ"),
    ):
        prof = resolve_student_track_profile(
            program_name=pname,
            student_class=cls,
            detected_prefix="",
        )
        assert prof.track == exp, f"{cls} resolved to {prof.track}, expected {exp}"

    # Transient UI prefix filter (allowed_prefixes) must NOT overwrite confirmed CQ enrollment
    prof_cq_filtered = resolve_student_track_profile(
        program_name="Khoa học Máy tính (2025)",
        student_class="MT25KH01",
        detected_prefix="L",
        allowed_prefixes=("CC",),
    )
    assert prof_cq_filtered.track == "CQ"
    assert prof_cq_filtered.sk_quota == 1
    assert prof_cq_filtered.mos_required is False

    # Cohort boundary edges: K20 (<K21 CNTTCB), K22 CTTA (<K23 MOS), K23 DHNB (<K24 MOS)
    prof_k20 = resolve_student_track_profile(
        program_name="Khoa học Máy tính (2020)",
        student_class="MT20KH01",
        detected_prefix="L",
    )
    assert prof_k20.cnttcb_required is False
    assert prof_k20.k24_gened_gates_applicable is False

    prof_ctta_k22 = resolve_student_track_profile(
        program_name="KHMT Giảng dạy bằng Tiếng Anh (2022)",
        student_class="MT22CC01",
        detected_prefix="CC",
    )
    assert prof_ctta_k22.mos_required is False

    # Non-faculty prefixes (LA/SK/SP/PE/MI/SA) must never match CNTN D.3
    for bad_d3 in ("LA100A", "SK100A", "SP100A", "PE100A", "MI100A", "SA100A"):
        assert is_cntn_d3_code(bad_d3) is False


def test_solver_d1_zero_credit_caps_spurious_credits_and_only_zero_floor() -> None:
    """Verify D1 in-term cap subtraction, spurious non-zero credits on 0-TC courses, and 0-TC-only floor warning."""
    core_courses = (
        _course("CO1005", "Nhập môn Điện toán", 3),
        _course("MT1003", "Giải tích 1", 4),
        _course("PH1003", "Vật lý 1", 4),
    )
    core_sections = (
        _sec("CO1005", "CC01", 2, 2, 4),
        _sec("MT1003", "CC01", 3, 2, 5),
        _sec("PH1003", "CC01", 4, 2, 5),
    )

    # 1. K25 CTTA student already has 2 SK in D1 (sk_max_per_term=2) -> CP-SAT adds 0 more unpinned SK
    ws_d1_sk = WorkspaceData(
        term="HK251",
        program_name="KHMT Giảng dạy bằng Tiếng Anh (2025)",
        student_class="MT25CC01",
        detected_prefix="CC",
        courses=core_courses
        + (
            _course("SK1001", "SK 1", 0, category="soft_skills_env"),
            _course("SK1003", "SK 2", 0, category="soft_skills_env"),
            _course("SK2001", "SK 3", 0, category="soft_skills_env"),
            _course("SK2003", "SK 4", 0, category="soft_skills_env"),
        ),
        sections=core_sections
        + (
            _sec("SK1001", "CC01", 2, 7, 8),
            _sec("SK1003", "CC01", 3, 7, 8),
            _sec("SK2001", "CC01", 4, 7, 8),
            _sec("SK2003", "CC01", 5, 7, 8),
        ),
        registered_d1={"SK1001": "CC01", "SK1003": "CC01"},
    )
    res_d1_sk = solve_interactive(
        ws_d1_sk,
        InteractiveFilter(
            min_credits=11,
            max_credits=18,
            allowed_prefixes=("CC",),
            zero_credit_mode="include",
            zero_credit_buckets=("sk_skills",),
        ),
    )
    assert res_d1_sk["clusters"]
    added_sk = [
        c["code"] for c in res_d1_sk["clusters"][0]["added_courses"] if c["code"].startswith("SK")
    ]
    assert added_sk == [], f"D1 already has 2 SK (max_per_term=2); got extra {added_sk}"

    # 2. Intrinsically 0-TC courses with spurious MyBK credits (MI1003=8, PE1041=1, LA0017=2)
    ws_spurious = WorkspaceData(
        term="HK251",
        program_name="Khoa học Máy tính (2025)",
        student_class="MT25KH01",
        detected_prefix="L",
        courses=(
            _course("CO1005", "NMĐT", 3),
            _course("MT1003", "GT1", 4),
            _course("PH1003", "VL1", 4),
            _course("LA0017", "Anh văn cơ bản 1", 2, category="foreign_lang"),
            _course("MI1003", "Giáo dục Quốc phòng", 8, category="defense"),
            _course("PE1041", "Cầu lông HP2", 1, category="pe", groups=("J.2",)),
        ),
        sections=(
            _sec("CO1005", "L01", 2, 2, 4),
            _sec("MT1003", "L01", 3, 2, 5),
            _sec("PH1003", "L01", 4, 2, 5),
            _sec("LA0017", "L01", 5, 2, 4),
            _sec("MI1003", "L01", 5, 7, 8),
            _sec("PE1041", "L01", 6, 2, 3),
        ),
    )
    res_pin_only = solve_interactive(
        ws_spurious,
        InteractiveFilter(
            min_credits=11,
            max_credits=18,
            allowed_prefixes=("L",),
            zero_credit_mode="pin_only",
        ),
    )
    assert res_pin_only["clusters"]
    picked_po = {c["code"] for c in res_pin_only["clusters"][0]["added_courses"]}
    assert not (picked_po & {"LA0017", "MI1003", "PE1041"})
    assert res_pin_only["clusters"][0]["total_credits"] == 11

    # Even if MI1003(8) + PE1041(1) are pinned, they must NOT inflate credit floor or total_credits
    res_pinned_mi = solve_interactive(
        ws_spurious,
        InteractiveFilter(
            min_credits=7,
            max_credits=12,
            allowed_prefixes=("L",),
            pinned_codes=("MI1003", "PE1041"),
        ),
    )
    assert res_pinned_mi["clusters"]
    assert res_pinned_mi["clusters"][0]["total_credits"] <= 11

    # 3. Non-empty plan with ONLY 0-TC courses triggers <11 TC warning; MI1003(8)+PE1041(1) excluded from floor
    w_only_zero = evaluate_credit_floor_warning(
        plan_courses=[
            {"code": "PE1041", "credits": 1},
            {"code": "MI1003", "credits": 8},
            {"code": "LA0017", "credits": 2},
        ]
    )
    assert w_only_zero["below_floor"] is True
    assert w_only_zero["plan_floor_credits"] == 0
    assert "11 TC" in w_only_zero["warning"]

    # 4. D1 dropped PE HP1 unlocks another HP1 sport
    ws_pe_drop = WorkspaceData(
        term="HK251",
        program_name="KHMT Giảng dạy bằng Tiếng Anh (2024)",
        student_class="MT24CC01",
        detected_prefix="CC",
        courses=core_courses
        + (
            _course("PE1001", "Bóng chuyền HP1", 0, category="pe", groups=("J.1",)),
            _course("PE1009", "Bóng rổ HP1", 0, category="pe", groups=("J.1",)),
        ),
        sections=core_sections
        + (
            _sec("PE1001", "CC01", 2, 7, 8),
            _sec("PE1009", "CC01", 5, 2, 3),
        ),
        registered_d1={"PE1001": "CC01"},
    )
    res_drop = solve_interactive(
        ws_pe_drop,
        InteractiveFilter(
            min_credits=11,
            max_credits=18,
            allowed_prefixes=("CC",),
            excluded_codes=("PE1001",),
        ),
    )
    assert any(c["code"] == "PE1009" for c in res_drop["candidates"])

    # 5. Audit d1 vs active separation for SP OISP & JP Culture, and clean K24 Y4 progress formatting
    prof_dhnb_k24 = resolve_student_track_profile(
        program_name="KHMT Định hướng Nhật Bản (2024)",
        student_class="MT24NB01",
        detected_prefix="A",
    )
    audit_d1 = audit_student_requirements(
        profile=prof_dhnb_k24,
        courses_by_code={
            "SP1041": _course("SP1041", "Kỹ năng mềm", 0, category="soft_skills_env"),
            "SP1043": _course("SP1043", "Văn hóa Nhật", 0, category="soft_skills_env"),
        },
        earned_codes=set(),
        d1_codes={"SP1041", "SP1043"},
        block_quotas={"math_science": 30, "management": 0},
        block_done_credits={"math_science": 23, "management": 0},
    )
    bmap_d1 = {b["id"]: b for b in audit_d1["buckets"]}
    assert bmap_d1["sp_oisp"]["d1"] == 1
    assert bmap_d1["sp_oisp"]["active"] == 0
    assert bmap_d1["jp_culture"]["d1"] == 1
    assert bmap_d1["jp_culture"]["active"] == 0
    mmap_d1 = {m["id"]: m for m in audit_d1["milestones"]}
    assert "0/0" not in mmap_d1["k24_gened_y4"]["progress_label"]


def test_mybk_scanner_cntn_d3_exit_certs_and_pre_scrape_pruning() -> None:
    """Verify mybk_scanner parses CNTN D.3 & exit certs and preserves SK3xxx/LA3xxx/SA0004 in pre-scrape pruning."""

    ctdt_rows = [
        {"mamonhoc": "CO200B", "tenmonhoc": "Mở rộng CTDL (D.3)", "sotc": 0},
        {"mamonhoc": "SK3001", "tenmonhoc": "Kỹ năng viết đề án", "sotc": 0},
        {"mamonhoc": "LA3029", "tenmonhoc": "Tiếng Nhật 5 (KT)", "sotc": 0},
        {"mamonhoc": "SA0004", "tenmonhoc": "SHCD định kỳ", "sotc": 0},
        {"mamonhoc": "SA4001", "tenmonhoc": "Công tác xã hội", "sotc": 0},
        {"mamonhoc": "ENG_GC_600", "tenmonhoc": "Chuẩn đầu ra TA", "sotc": 0},
        {"mamonhoc": "CNTTCB", "tenmonhoc": "Chứng chỉ Tin học CB", "sotc": 0},
        {"mamonhoc": "CO3005", "tenmonhoc": "Nguyên lý NNLT", "sotc": 4},
    ]
    grade_rows = [
        {"maMonHoc": "CO200B", "tenMonHoc": "Mở rộng CTDL", "soTinChi": 0, "diemChu": "DT"},
        {"maMonHoc": "ENG_GC_600", "tenMonHoc": "Chuẩn TA", "soTinChi": 0, "diemChu": "DT"},
        {"maMonHoc": "CNTTCB", "tenMonHoc": "CNTTCB", "soTinChi": 0, "diemChu": "DT"},
    ]
    parsed = mybk_parsers.parse_mybk_ctdt_api_json({}, {}, ctdt_rows, grade_rows)
    assert {"CO200B", "ENG_GC_600", "CNTTCB", "SA0004", "SK3001", "LA3029"} <= set(
        parsed["courses"]
    )
    assert {"CO200B", "ENG_GC_600", "CNTTCB"} <= set(parsed["grades"])

    # Pre-scrape pruning for Year-1 student (12 TCTL) keeps SK3001, LA3029, SA0004, unpassed EE100E,
    # while pruning SA4001, ENG_GC_600, CNTTCB, and credit-bearing 3xxx CO3005.
    courses_prune = dict(parsed["courses"])
    courses_prune["EE100E"] = WorkspaceCourse(code="EE100E", name="Mở rộng Mạch (D.3)", credits=0)
    enriched = mybk_enrichment._prepare_course_enrichment(
        ctdt_data={
            "program_name": "Kỹ sư Tài năng KHMT (2025)",
            "student_class": "MT25TN01",
            "earned_credits": 12,
            "gpa_4": 3.5,
            "gpa_10": 8.5,
            "courses": courses_prune,
            "grades": parsed["grades"],
        },
        tkb_data={
            "active_term": "HK251",
            "student_class": "MT25TN01",
            "active": [],
            "active_courses": {},
            "detected_prefix": "TN",
            "tkb_rows": [],
        },
        registered_d1={},
        enrichment={},
    )
    wanted = enriched["wanted_codes"]
    assert {"EE100E", "SK3001", "LA3029", "SA0004"} <= wanted
    assert not (wanted & {"SA4001", "ENG_GC_600", "CNTTCB", "CO3005"})

    # DKMH search HTML parser recognizes CNTN D.3 codes
    html_search = (
        '<table><tr onclick="getThongTinNhomLopMonHoc(this, 99123)">'
        "<td>1</td><td>CO200B</td><td>Mở rộng CTDL</td><td>0</td></tr></table>"
    )
    found = mybk_parsers._parse_dkmh_search_all_ids(html_search)
    assert "CO200B" in found and found["CO200B"][0] == "99123"


def test_official_exit_languages_pfiev_dual_and_jpn_n2() -> None:
    """Verify official exit language codes (CNTN=ENG_GT_700, CTTA/CTTT=ENG_GE_2, PFIEV=ENG_GT_700+FRA_GC, JPN_N2)."""

    # 1. CNTN requires ENG_GT_700 (ENG_GC_600 alone must NOT satisfy it)
    prof_cntn = resolve_student_track_profile(
        program_name="Kỹ sư Tài năng KHMT (2025)",
        student_class="MT25TN01",
        detected_prefix="TN",
    )
    assert prof_cntn.exit_lang_code == "ENG_GT_700"
    assert prof_cntn.exit_lang_codes == ("ENG_GT_700",)
    audit_cntn_600 = audit_student_requirements(
        profile=prof_cntn, courses_by_code={}, earned_codes={"ENG_GC_600"}
    )
    ms_cntn_600 = {m["id"]: m for m in audit_cntn_600["milestones"]}["exit_language"]
    assert ms_cntn_600["status"] == "self_check"
    assert ms_cntn_600["verification_source"] == "self_check"

    audit_cntn_700 = audit_student_requirements(
        profile=prof_cntn, courses_by_code={}, earned_codes={"ENG_GT_700"}
    )
    ms_cntn_700 = {m["id"]: m for m in audit_cntn_700["milestones"]}["exit_language"]
    assert ms_cntn_700["status"] == "verified_mybk"
    assert ms_cntn_700["verification_source"] == "mybk"

    # 2. CTTA & CTTT require ENG_GE_2 (ENG_GT_700 alone must NOT satisfy it)
    for pname, cls, pref in (
        ("KHMT Giảng dạy bằng Tiếng Anh (2025)", "MT25CC01", "CC"),
        ("Chương trình Tiên tiến Điện - Điện tử (2025)", "DD25TT01", "TT"),
    ):
        prof_en = resolve_student_track_profile(
            program_name=pname, student_class=cls, detected_prefix=pref
        )
        assert prof_en.exit_lang_code == "ENG_GE_2"
        assert prof_en.exit_lang_codes == ("ENG_GE_2",)
        audit_wrong = audit_student_requirements(
            profile=prof_en, courses_by_code={}, earned_codes={"ENG_GT_700"}
        )
        assert {m["id"]: m for m in audit_wrong["milestones"]}["exit_language"][
            "status"
        ] == "self_check"
        audit_ok = audit_student_requirements(
            profile=prof_en, courses_by_code={}, earned_codes={"ENG_GE_2"}
        )
        assert {m["id"]: m for m in audit_ok["milestones"]}["exit_language"][
            "status"
        ] == "verified_mybk"

    # 3. DHNB accepts JPN_N2 alias and mybk_scanner parses JPN_N2 cleanly
    prof_dhnb = resolve_student_track_profile(
        program_name="KHMT Định hướng Nhật Bản (2025)",
        student_class="MT25NB01",
        detected_prefix="A",
    )
    audit_n2 = audit_student_requirements(
        profile=prof_dhnb, courses_by_code={}, earned_codes={"JPN_N2"}
    )
    ms_n2 = {m["id"]: m for m in audit_n2["milestones"]}["exit_language"]
    assert ms_n2["status"] == "verified_mybk"
    assert ms_n2["verification_source"] == "mybk"
    assert "JPN_N2" in ms_n2["progress_label"]
    parsed_n2 = mybk_parsers.parse_mybk_ctdt_api_json(
        {},
        {},
        [{"mamonhoc": "JPN_N2", "tenmonhoc": "Chuẩn Tiếng Nhật N2", "sotc": 0}],
        [
            {
                "maMonHoc": "JPN_N2",
                "tenMonHoc": "Chuẩn Tiếng Nhật N2",
                "soTinChi": 0,
                "diemChu": "DT",
            }
        ],
    )
    assert "JPN_N2" in parsed_n2["courses"]
    assert "JPN_N2" in parsed_n2["grades"]

    # 4. PFIEV requires BOTH ENG_GT_700 AND FRA_GC (1 of 2 shows exact progress, NOT verified_mybk)
    prof_pfiev = resolve_student_track_profile(
        program_name="Kỹ sư Chất lượng cao Việt - Pháp PFIEV (2025)",
        student_class="VP25HT01",
        faculty_id="vp",
        detected_prefix="VP",
    )
    assert prof_pfiev.exit_lang_codes == ("ENG_GT_700", "FRA_GC")

    ms_0 = {
        m["id"]: m
        for m in audit_student_requirements(
            profile=prof_pfiev, courses_by_code={}, earned_codes=set()
        )["milestones"]
    }["exit_language"]
    assert ms_0["status"] == "self_check"
    assert ms_0["verification_source"] == "self_check"
    assert ms_0["required_codes"] == ["ENG_GT_700", "FRA_GC"]
    assert ms_0["matched_codes"] == []
    assert ms_0["missing_codes"] == ["ENG_GT_700", "FRA_GC"]
    assert "0/2" in ms_0["progress_label"]

    ms_fra_only = {
        m["id"]: m
        for m in audit_student_requirements(
            profile=prof_pfiev, courses_by_code={}, earned_codes={"FRA_GC"}
        )["milestones"]
    }["exit_language"]
    assert ms_fra_only["status"] == "self_check"
    assert ms_fra_only["verification_source"] == "self_check"
    assert ms_fra_only["matched_codes"] == ["FRA_GC"]
    assert ms_fra_only["missing_codes"] == ["ENG_GT_700"]
    assert "1/2" in ms_fra_only["progress_label"]
    assert "FRA_GC" in ms_fra_only["progress_label"]
    assert "ENG_GT_700" in ms_fra_only["progress_label"]

    ms_eng_only = {
        m["id"]: m
        for m in audit_student_requirements(
            profile=prof_pfiev, courses_by_code={}, earned_codes={"ENG_GT_700"}
        )["milestones"]
    }["exit_language"]
    assert ms_eng_only["status"] == "self_check"
    assert ms_eng_only["matched_codes"] == ["ENG_GT_700"]
    assert ms_eng_only["missing_codes"] == ["FRA_GC"]

    ms_both = {
        m["id"]: m
        for m in audit_student_requirements(
            profile=prof_pfiev, courses_by_code={}, earned_codes={"ENG_GT_700", "FRA_B1"}
        )["milestones"]
    }["exit_language"]
    assert ms_both["status"] == "verified_mybk"
    assert ms_both["verification_source"] == "mybk"
    assert ms_both["missing_codes"] == []
    assert "2/2" in ms_both["progress_label"]


@pytest.mark.parametrize(
    (
        "target_semester",
        "expected_year",
        "sk_earned_count",
        "exp_sk_req",
        "exp_sk_upcoming",
        "exp_bucket_status",
        "exp_ms_status",
        "exp_urgent",
        "exp_ctxh_req",
        "exp_ctxh_upcoming",
    ),
    [
        # Year 1: 0 required now, upcoming end-of-Y1 target = 2 (NEVER false-alarm on 0 SK!)
        (1, 1, 0, 0, 2, "in_progress", "upcoming", False, 0, 4),
        (2, 1, 1, 0, 2, "in_progress", "upcoming", False, 0, 4),
        (2, 1, 2, 0, 2, "in_progress", "verified_mybk", False, 0, 4),
        # Year 2: 2 required now, upcoming end-of-Y2 target = 3
        (3, 2, 1, 2, 3, "overdue", "action_needed", True, 4, 8),
        (3, 2, 2, 2, 3, "in_progress", "upcoming", False, 4, 8),
        (4, 2, 3, 2, 3, "in_progress", "verified_mybk", False, 4, 8),
        # Year 3: 3 required now, upcoming end-of-Y3 target = 4
        (5, 3, 2, 3, 4, "overdue", "action_needed", True, 8, 12),
        (5, 3, 3, 3, 4, "in_progress", "upcoming", False, 8, 12),
        (6, 3, 4, 3, 4, "satisfied", "verified_mybk", False, 8, 12),
        # Year 4: 4 required now, upcoming = 4; CTXH Year 4/ĐATN = 12, TN = 15
        (7, 4, 3, 4, 4, "overdue", "action_needed", True, 12, 15),
        (7, 4, 4, 4, 4, "satisfied", "verified_mybk", False, 12, 15),
    ],
)
def test_sk_k25_and_ctxh_year_gating_no_false_alarm(
    target_semester: int,
    expected_year: int,
    sk_earned_count: int,
    exp_sk_req: int,
    exp_sk_upcoming: int,
    exp_bucket_status: str,
    exp_ms_status: str,
    exp_urgent: bool,
    exp_ctxh_req: int,
    exp_ctxh_upcoming: int,
) -> None:
    """Verify QĐ 1260 PL3.C (CTXH) and PL3.D (SK K25+ OISP) year gating without off-by-one false alarms."""
    sk_pool = ("SK1001", "SK1003", "SK2001", "SK2003")
    prof = resolve_student_track_profile(
        program_name="KHMT Giảng dạy bằng Tiếng Anh (2025)",
        student_class="MT25CC01",
        detected_prefix="CC",
        target_semester=target_semester,
    )
    assert prof.academic_year == expected_year
    assert prof.sk_yearly_milestones == ((2, 2), (3, 3), (4, 4))

    audit = audit_student_requirements(
        profile=prof,
        courses_by_code={
            c: _course(c, f"Kỹ năng bổ trợ {i + 1}", 0, category="soft_skills_env")
            for i, c in enumerate(sk_pool)
        },
        earned_codes=set(sk_pool[:sk_earned_count]),
    )
    sk_bucket = {b["id"]: b for b in audit["buckets"]}["sk_skills"]
    mmap = {m["id"]: m for m in audit["milestones"]}
    sk_ms = mmap["sk_yearly_milestones"]
    ctxh_ms = mmap["ctxh_sa4001"]

    assert sk_bucket["required_now"] == exp_sk_req
    assert sk_bucket["upcoming_target"] == exp_sk_upcoming
    assert sk_bucket["status"] == exp_bucket_status
    assert "Năm 2 (hết N1) ≥ 2" in sk_bucket["note"]
    assert "Năm 3 (hết N2) ≥ 3" in sk_bucket["note"]
    assert "Năm 4 (hết N3) ≥ 4" in sk_bucket["note"]

    assert sk_ms["required_now"] == exp_sk_req
    assert sk_ms["upcoming_target"] == exp_sk_upcoming
    assert sk_ms["status"] == exp_ms_status
    assert audit["summary"]["has_urgent_gate"] is exp_urgent

    assert ctxh_ms["required_now"] == exp_ctxh_req
    assert ctxh_ms["upcoming_target"] == exp_ctxh_upcoming
    assert "Năm 2: 4 · Năm 3: 8 · Năm 4/ĐATN: 12 · TN: 15 ngày" in ctxh_ms["progress_label"]


def test_ctqt_nut_ee_requires_sp1043_and_terminology_hygiene() -> None:
    """Verify CTQT Japan NUT EE requires SP1043 and exact HCMUT Vietnamese terminology across config/docs/changelog."""
    prof_nut = resolve_student_track_profile(
        program_name="Chuyển tiếp Quốc tế Kỹ thuật Điện (2026)",
        student_class="DD26DT01",
        detected_prefix="DT",
        course_codes={"LA1021", "LA1025", "SP1043"},
    )
    assert prof_nut.track == "CTQT"
    assert prof_nut.jp_curriculum_variant == "ctqt_nut_ee"
    assert prof_nut.requires_jp_lang is True
    assert prof_nut.requires_jp_culture is True

    cls_sp = classify_zero_credit_course("SP1043", "Văn hóa Nhật", credits=0, profile=prof_nut)
    assert cls_sp.bucket == "jp_culture"
    assert cls_sp.mandatory_for_profile is True

    audit_nut = audit_student_requirements(
        profile=prof_nut,
        courses_by_code={"SP1043": _course("SP1043", "Văn hóa Nhật", 0)},
        earned_codes=set(),
    )
    jpc_bucket = {b["id"]: b for b in audit_nut["buckets"]}["jp_culture"]
    assert jpc_bucket["applicable"] is True
    assert "CTQT Nhật" in jpc_bucket["note"]

    # Non-Japan CTQT must NOT require SP1043
    prof_ctqt_en = resolve_student_track_profile(
        program_name="Chuyển tiếp Quốc tế Kỹ thuật Điện (2026)",
        student_class="DD26DT01",
        detected_prefix="DT",
    )
    assert prof_ctqt_en.jp_curriculum_variant == "none"
    assert prof_ctqt_en.requires_jp_culture is False

    # Exact HCMUT terminology across JSON config, docs.html, changelog.json, and index.html
    pkg_dir = Path(__file__).resolve().parents[1] / "src" / "hcmut_planner"
    req_json_txt = (pkg_dir / "hcmut_requirements.json").read_text(encoding="utf-8")
    docs_txt = (pkg_dir / "web" / "docs.html").read_text(encoding="utf-8")
    changelog_txt = (pkg_dir / "web" / "changelog.json").read_text(encoding="utf-8")
    index_txt = (pkg_dir / "web" / "index.html").read_text(encoding="utf-8")

    expected_audit_phrase = "lớp dự thính Anh văn theo nhu cầu (1A–4A), học phần liên thông Thạc sĩ"
    for label, txt in (
        ("hcmut_requirements.json", req_json_txt),
        ("docs.html", docs_txt),
        ("changelog.json", changelog_txt),
        ("index.html", index_txt),
    ):
        assert "chương trình 1A–4A" not in txt, f"Stale phrase in {label}"
        assert expected_audit_phrase in txt, f"Missing exact audit phrase in {label}"

    for label, txt in (
        ("hcmut_requirements.json", req_json_txt),
        ("docs.html", docs_txt),
        ("changelog.json", changelog_txt),
    ):
        assert "Thực tập Tốt nghiệp" not in txt, f"Stale PFIEV internship term in {label}"
        assert "Thực tập Kỹ sư" in txt, f"Missing Thực tập Kỹ sư in {label}"


def test_failed_zero_credit_retake_ranks_first_in_auto_mode() -> None:
    """Unpinned failed 0-TC retakes (LA1049=F, MI1003=KD) on a free weekday rank #1 in auto mode without distorting rubric or anti-stuffing."""
    # 4 credit courses fill Tue/Wed/Thu/Fri (1 free weekday = Mon).
    # Failed 0-TC LA1049 sits on Mon P1-P3 (eliminates the only free weekday AND is early P1!).
    # Non-failed elective SK1001 sits on Sat to confirm anti-stuffing stays untouched.
    ws_la_fail = WorkspaceData(
        term="HK252",
        program_name="KHMT Định hướng Nhật Bản (2025)",
        student_class="MT25NB01",
        detected_prefix="A",
        courses=(
            _course("CO1005", "Nhập môn Điện toán", 3),
            _course("MT1003", "Giải tích 1", 4),
            _course("PH1003", "Vật lý 1", 4),
            _course("CO1023", "Hệ thống số", 3),
            _course("LA1049", "Tiếng Nhật 1 (Kiến thức)", 0, category="foreign_lang"),
            _course("SK1001", "Kỹ năng học tập", 0, category="soft_skills_env"),
        ),
        sections=(
            _sec("CO1005", "A01", 3, 2, 4),
            _sec("MT1003", "A01", 4, 2, 5),
            _sec("PH1003", "A01", 5, 2, 5),
            _sec("CO1023", "A01", 6, 2, 4),
            _sec("LA1049", "A01", 2, 1, 3),  # Mon P1-P3 (takes last free weekday + early slot)
            _sec("SK1001", "A01", 7, 2, 3),  # Elective SK on Sat
        ),
        grades=(Grade(code="LA1049", letter="F"),),
        earned_credits=0,
    )
    res_la = solve_interactive(
        ws_la_fail,
        InteractiveFilter(
            min_credits=11,
            max_credits=18,
            allowed_prefixes=("A",),
            zero_credit_mode="auto",
        ),
    )
    assert res_la["clusters"], "Expected feasible schedule with failed LA1049 retake"
    top_la = res_la["clusters"][0]
    top_la_codes = {c["code"] for c in top_la["added_courses"]}
    assert "LA1049" in top_la_codes, (
        f"Failed 0-TC LA1049 retake must rank #1 in auto mode; top={top_la_codes}"
    )
    assert "SK1001" not in top_la_codes, "Elective SK1001 must remain unstuffed in auto mode"
    assert 0.0 <= float(top_la["rubric_score"]) <= 100.0

    # Also holds under light_load rank_mode (higher weekly_rhythm penalty for 0 free weekdays + P1)
    res_la_light = solve_interactive(
        ws_la_fail,
        InteractiveFilter(
            min_credits=11,
            max_credits=18,
            allowed_prefixes=("A",),
            zero_credit_mode="auto",
            rank_mode="light_load",
        ),
    )
    assert res_la_light["clusters"]
    assert "LA1049" in {c["code"] for c in res_la_light["clusters"][0]["added_courses"]}

    # Also verify MI1003 = KD (không đạt) sitting on Saturday ranks #1 in auto mode
    ws_mi_kd = WorkspaceData(
        term="HK252",
        program_name="Khoa học Máy tính (2025)",
        student_class="MT25KH01",
        detected_prefix="L",
        courses=(
            _course("CO1005", "Nhập môn Điện toán", 3),
            _course("MT1003", "Giải tích 1", 4),
            _course("PH1003", "Vật lý 1", 4),
            _course("CO1023", "Hệ thống số", 3),
            _course("MI1003", "Giáo dục Quốc phòng", 0, category="defense"),
        ),
        sections=(
            _sec("CO1005", "L01", 3, 2, 4),
            _sec("MT1003", "L01", 4, 2, 5),
            _sec("PH1003", "L01", 5, 2, 5),
            _sec("CO1023", "L01", 6, 2, 4),
            _sec("MI1003", "L01", 7, 1, 4),  # Sat P1-P4
        ),
        grades=(Grade(code="MI1003", letter="KD"),),
        earned_credits=0,
    )
    res_mi = solve_interactive(
        ws_mi_kd,
        InteractiveFilter(
            min_credits=11,
            max_credits=18,
            allowed_prefixes=("L",),
            zero_credit_mode="auto",
        ),
    )
    assert res_mi["clusters"]
    top_mi_codes = {c["code"] for c in res_mi["clusters"][0]["added_courses"]}
    assert "MI1003" in top_mi_codes

    # Direct slot clash: mandatory credit-bearing Tier-1 CO2003 (4 TC) STILL beats failed 0-TC LA1049!
    ws_clash_fail = WorkspaceData(
        term="HK252",
        program_name="KHMT Định hướng Nhật Bản (2025)",
        student_class="MT25NB01",
        detected_prefix="A",
        courses=(
            _course("CO2003", "Cấu trúc dữ liệu", 4),
            _course("MT1003", "Giải tích 1", 4),
            _course("PH1003", "Vật lý 1", 4),
            _course("CO1005", "Nhập môn Điện toán", 3),
            _course("LA1049", "Tiếng Nhật 1 (KT)", 0, category="foreign_lang"),
        ),
        sections=(
            _sec("CO2003", "A01", 2, 2, 4),
            _sec("LA1049", "A01", 2, 2, 4),  # Exact clash with CO2003!
            _sec("MT1003", "A01", 3, 2, 5),
            _sec("PH1003", "A01", 4, 2, 5),
            _sec("CO1005", "A01", 5, 2, 4),
        ),
        grades=(Grade(code="LA1049", letter="F"),),
        earned_credits=0,
    )
    res_clash_fail = solve_interactive(
        ws_clash_fail,
        InteractiveFilter(
            min_credits=11,
            max_credits=18,
            allowed_prefixes=("A",),
            zero_credit_mode="auto",
        ),
    )
    assert res_clash_fail["clusters"]
    top_clash_codes = {c["code"] for c in res_clash_fail["clusters"][0]["added_courses"]}
    assert "CO2003" in top_clash_codes
    assert "LA1049" not in top_clash_codes


def test_failed_zero_credit_retake_hard_adversarial_cases() -> None:
    """Verify failed 0-TC retakes rank #1 under multi-day free_days, equal-credit alt electives, and max_clusters cutoffs."""
    # 1. Multi-session Mon+Sat failed LA1049 in free_days mode (rubric drop > 25 pts must NOT drop LA1049)
    ws_mon_sat = WorkspaceData(
        term="HK252",
        program_name="KHMT Định hướng Nhật Bản (2025)",
        student_class="MT25NB01",
        detected_prefix="A",
        courses=(
            _course("CO1005", "Nhập môn Điện toán", 3),
            _course("MT1003", "Giải tích 1", 4),
            _course("PH1003", "Vật lý 1", 4),
            _course("CO1023", "Hệ thống số", 3),
            _course("LA1049", "Tiếng Nhật 1 (KT)", 0, category="foreign_lang"),
        ),
        sections=(
            _sec("CO1005", "A01", 3, 2, 4),
            _sec("MT1003", "A01", 4, 2, 5),
            _sec("PH1003", "A01", 5, 2, 5),
            _sec("CO1023", "A01", 6, 2, 4),
            WorkspaceSection(
                code="LA1049",
                group="A01",
                label="A01",
                slots=(
                    WorkspaceSlot(day=2, start=1, end=3, campus="CS1", room="B1"),
                    WorkspaceSlot(day=7, start=1, end=3, campus="CS1", room="B1"),
                ),
            ),
        ),
        grades=(Grade(code="LA1049", letter="F"),),
        earned_credits=0,
    )
    res_fd = solve_interactive(
        ws_mon_sat,
        InteractiveFilter(
            min_credits=11,
            max_credits=18,
            allowed_prefixes=("A",),
            zero_credit_mode="auto",
            rank_mode="free_days",
        ),
    )
    assert res_fd["clusters"]
    assert "LA1049" in {c["code"] for c in res_fd["clusters"][0]["added_courses"]}

    # 2. Equal-credit interchangeable Tier-2 electives: CO2091 (compatible) + LA1049 must beat CO2093 (clashes)
    ws_alt_elec = WorkspaceData(
        term="HK252",
        program_name="KHMT Định hướng Nhật Bản (2025)",
        student_class="MT25NB01",
        detected_prefix="A",
        courses=(
            _course("CO1005", "Nhập môn Điện toán", 3),
            _course("MT1003", "Giải tích 1", 4),
            _course("PH1003", "Vật lý 1", 4),
            _course("CO2091", "Tự chọn A", 3, category="major_elective"),
            _course("CO2093", "Tự chọn B", 3, category="major_elective"),
            _course("LA1049", "Tiếng Nhật 1 (KT)", 0, category="foreign_lang"),
        ),
        sections=(
            _sec("CO1005", "A01", 3, 2, 4),
            _sec("MT1003", "A01", 4, 2, 5),
            _sec("PH1003", "A01", 5, 2, 5),
            _sec("CO2091", "A01", 6, 2, 4),
            _sec("CO2093", "A01", 2, 2, 4),  # Clashes with LA1049 on Mon
            _sec("LA1049", "A01", 2, 1, 3),
        ),
        grades=(Grade(code="LA1049", letter="F"),),
        earned_credits=60,
    )
    for rm in ("balanced", "light_load", "free_days"):
        res_alt = solve_interactive(
            ws_alt_elec,
            InteractiveFilter(
                min_credits=14,
                max_credits=14,
                allowed_prefixes=("A",),
                zero_credit_mode="auto",
                rank_mode=rm,
            ),
        )
        assert res_alt["clusters"]
        top_alt = {c["code"] for c in res_alt["clusters"][0]["added_courses"]}
        assert {"LA1049", "CO2091"} <= top_alt, f"Failed in rank_mode={rm}: top={top_alt}"

    # 3. Direct clash vs mandatory Tier-1 course STILL protects Tier-1 even when an equal-TC Tier-2 elective fits LA1049
    ws_t1_vs_t2 = WorkspaceData(
        term="HK252",
        program_name="KHMT Định hướng Nhật Bản (2025)",
        student_class="MT25NB01",
        detected_prefix="A",
        courses=(
            _course("CO1005", "Nhập môn Điện toán", 3),
            _course("MT1003", "Giải tích 1", 4),
            _course("PH1003", "Vật lý 1", 4),
            _course("CO1023", "Hệ thống số", 3, category="major_core"),  # Tier-1 mandatory!
            _course("CO2091", "Tự chọn A", 3, category="major_elective"),  # Tier-2 elective
            _course("LA1049", "Tiếng Nhật 1 (KT)", 0, category="foreign_lang"),
        ),
        sections=(
            _sec("CO1005", "A01", 3, 2, 4),
            _sec("MT1003", "A01", 4, 2, 5),
            _sec("PH1003", "A01", 5, 2, 5),
            _sec("CO1023", "A01", 2, 2, 4),  # Clashes with LA1049!
            _sec("CO2091", "A01", 6, 2, 4),  # Compatible with LA1049
            _sec("LA1049", "A01", 2, 1, 3),
        ),
        grades=(Grade(code="LA1049", letter="F"),),
        earned_credits=60,
    )
    res_t1 = solve_interactive(
        ws_t1_vs_t2,
        InteractiveFilter(
            min_credits=14,
            max_credits=14,
            allowed_prefixes=("A",),
            zero_credit_mode="auto",
            rank_mode="balanced",
        ),
    )
    assert res_t1["clusters"]
    top_t1 = {c["code"] for c in res_t1["clusters"][0]["added_courses"]}
    assert "CO1023" in top_t1, f"Tier-1 CO1023 must beat Tier-2 CO2091 + LA1049; got {top_t1}"
    assert "LA1049" not in top_t1


def test_ctqt_japan_detection_nagaoka_sp1043_no_cap_nhat_false_positive() -> None:
    """CTQT Japan NUT EE matches Nagaoka/SP1043 without false-positiving on Vietnamese 'Cập nhật'."""
    prof_nagaoka = resolve_student_track_profile(
        program_name="Kỹ thuật Điện (Nagaoka 2026)",
        program_id="ee__DEE_KY_THUAT_DIEN_2026_CTQT",
    )
    assert prof_nagaoka.track == "CTQT"
    assert prof_nagaoka.jp_curriculum_variant == "ctqt_nut_ee"
    assert prof_nagaoka.requires_jp_lang is True
    assert prof_nagaoka.requires_jp_culture is True
    assert prof_nagaoka.exit_lang_codes == ("JPN_GC",)

    prof_sp_only = resolve_student_track_profile(
        program_name="Chuyển tiếp Quốc tế Kỹ thuật Điện (2026)",
        program_id="ee__DEE_KY_THUAT_DIEN_2026_CTQT",
        course_codes={"SP1043"},
    )
    assert prof_sp_only.track == "CTQT"
    assert prof_sp_only.jp_curriculum_variant == "ctqt_nut_ee"
    assert prof_sp_only.requires_jp_culture is True

    # Vietnamese "Cập nhật" folds to "cap nhat" — MUST NOT trigger Japan CTQT!
    prof_cap_nhat = resolve_student_track_profile(
        program_name="Chuyển tiếp Quốc tế - Cập nhật 2026",
        program_id="ee__CTQT_AU_2026",
    )
    assert prof_cap_nhat.track == "CTQT"
    assert prof_cap_nhat.jp_curriculum_variant == "none"
    assert prof_cap_nhat.requires_jp_lang is False
    assert prof_cap_nhat.requires_jp_culture is False
    assert prof_cap_nhat.exit_lang_codes == ("ENG_GT_700",)


def test_sk_k25_milestone_copy_and_html_table_certificate_parsing() -> None:
    """Verify SK milestone progress/detail honesty (no '4/2' or premature Y3/Y4 claims) and HTML table cert parsing."""

    sk_pool = ("SK1001", "SK1003", "SK2001", "SK2003")
    sk_courses = {
        c: _course(c, f"Kỹ năng bổ trợ {i + 1}", 0, category="soft_skills_env")
        for i, c in enumerate(sk_pool)
    }
    prof_y1 = resolve_student_track_profile(
        program_name="KHMT Giảng dạy bằng Tiếng Anh (2025)",
        student_class="MT25CC01",
        detected_prefix="CC",
        target_semester=1,
    )
    # Year 1 with 2/4 SK -> meets end-of-N1 target (>=2), must NOT claim meeting Y3/Y4 or show '4/2'
    ms_y1_2 = {
        m["id"]: m
        for m in audit_student_requirements(
            profile=prof_y1, courses_by_code=sk_courses, earned_codes={"SK1001", "SK1003"}
        )["milestones"]
    }["sk_yearly_milestones"]
    assert ms_y1_2["status"] == "verified_mybk"
    assert ms_y1_2["progress_label"] == "2/4 môn (đạt mốc ≥ 2)"
    assert "đã đạt mục tiêu hết N1 (≥ 2)" in ms_y1_2["detail"]
    assert "(đáp ứng mốc Năm 2" not in ms_y1_2["detail"]

    # Year 1 with 4/4 SK -> '4/4 môn (đủ định mức)', NEVER '4/2'
    ms_y1_4 = {
        m["id"]: m
        for m in audit_student_requirements(
            profile=prof_y1, courses_by_code=sk_courses, earned_codes=set(sk_pool)
        )["milestones"]
    }["sk_yearly_milestones"]
    assert ms_y1_4["status"] == "verified_mybk"
    assert "4/2" not in ms_y1_4["progress_label"]
    assert ms_y1_4["progress_label"] == "4/4 môn (đủ định mức)"

    # HTML DOM table parser (parse_mybk_ctdt_tables) extracts exit languages & certificates
    parsed_html = mybk_parsers.parse_mybk_ctdt_tables(
        page_text="Ngành: PFIEV\nKhóa: 2025",
        tables=[
            [
                ["STT", "Mã môn học", "Tên môn học", "Số TC", "Điểm chữ"],
                ["1", "ENG_GT_700", "Chuẩn đầu ra Tiếng Anh", "0", "DT"],
                ["2", "ENG_GE_2", "Chuẩn đầu ra Tiếng Anh QT", "0", "DT"],
                ["3", "FRA_GC", "Chuẩn đầu ra Tiếng Pháp DELF B1", "0", "DT"],
                ["4", "JPN_N2", "Chuẩn đầu ra Tiếng Nhật N2", "0", "DT"],
                ["5", "CNTTCB", "Chứng chỉ Tin học cơ bản", "0", "DT"],
                ["6", "MOS_EXCEL", "Chứng chỉ MOS Excel", "0", "DT"],
            ]
        ],
    )
    expected_certs = {"ENG_GT_700", "ENG_GE_2", "FRA_GC", "JPN_N2", "CNTTCB", "MOS_EXCEL"}
    assert expected_certs <= set(parsed_html["courses"])
    assert expected_certs <= set(parsed_html["grades"])

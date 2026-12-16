"""Plan ranking, retake policy, and workload limits."""

from __future__ import annotations

import csv
import io
import time

import pytest
from hk262_scenarios import _sample_hk262_workspace
from pydantic import ValidationError

from hcmut_planner.domain.models import (
    Grade,
    InteractiveFilter,
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
    WorkspaceSlot,
)
from hcmut_planner.mybk.http_client import clear_shared_dkmh_cache
from hcmut_planner.planner.eligibility import _prepare_solve_context
from hcmut_planner.planner.export import export_clusters_csv, export_plan_detail_csv
from hcmut_planner.planner.rubric import _grade_kind, score_plan_rubric
from hcmut_planner.planner.solver import solve_interactive
from hcmut_planner.rules.academic import (
    PLAN_RANKING_LABELS,
    PLAN_RANKING_WEIGHTS,
    WORKLOAD_RUBRIC,
    WORKLOAD_SCALE,
    assess_course,
    build_plan_ranking_rubric,
    focus_relevance,
    is_retake_eligible_course,
)
from hcmut_planner.rules.config import pe_part


@pytest.fixture(autouse=True)
def _reset_shared_dkmh_cache():
    clear_shared_dkmh_cache()
    yield
    clear_shared_dkmh_cache()


def test_interactive_solver_data_light_retake_and_pairwise_conflict():
    ws = _sample_hk262_workspace()
    flt = InteractiveFilter(
        min_credits=14,
        max_credits=18,
        allowed_prefixes=("A",),
        focus_track="data",
        max_workload=3,
        exclude_projects=True,
        allow_retake=True,
        prefer_retake_over_hard_specialty=True,
        exclude_unmet_kn_specialty=True,
    )
    res = solve_interactive(ws, flt)
    assert res["status"] == "OPTIMAL"
    assert res["standing"]["year_level"] == "SV_N3"

    # CO3101 (project) and CO3133 (unmet KN CO3061) must be excluded.
    excluded_codes = {e["code"] for e in res["excluded"]}
    assert "CO3101" in excluded_codes
    assert "CO3133" in excluded_codes

    # Top clusters must reach 18 TC using Data Core (CO3029 or CO3135) + MT1005 retake + light IM.
    top_sets = [{c["code"] for c in cl["added_courses"]} for cl in res["clusters"][:2]]
    assert {"CO3029", "MT1005", "IM1023"} in top_sets
    assert {"CO3135", "MT1005", "IM1013"} in top_sets

    # Pairwise diagnostics must prove CO3029 x CO3135 conflict in Class A.
    pairs = {frozenset((cf["code_a"], cf["code_b"])) for cf in res["pairwise_conflicts"]}
    assert frozenset(("CO3029", "CO3135")) in pairs

    # Check safe D2 action ordering on the CO3029 plan: CO3029 must come AFTER CO2039 swap.
    p_co3029 = next(
        cl
        for cl in res["clusters"]
        if {c["code"] for c in cl["added_courses"]} == {"CO3029", "MT1005", "IM1023"}
    )
    step_codes = [s["code"] for s in p_co3029["steps"] if s["step"].startswith("Bước")]
    assert step_codes.index("CO2039") < step_codes.index("CO3029")
    assert step_codes.index("MT1005") < step_codes.index("CO2039")

    # Export CSVs must have UTF-8 BOM and full Vietnamese course names.
    plan_csv = export_plan_detail_csv(p_co3029, "HK262")
    assert plan_csv.startswith(b"\xef\xbb\xbf")
    text = plan_csv.decode("utf-8-sig")
    assert "Khai phá Dữ liệu" in text
    assert "Giải tích 2" in text

    cl_csv = export_clusters_csv(res)
    assert cl_csv.startswith(b"\xef\xbb\xbf")
    rows = list(csv.reader(io.StringIO(cl_csv.decode("utf-8-sig"))))
    assert len(rows) >= 3


def test_solver_enforces_max_workload_without_retake_pref_and_no_double_count_active_retake():
    ws_base = _sample_hk262_workspace()
    # Add a heavy 4-TC course (CO3005 workload=5) and mark already-earned MT1005 inside active
    ws = ws_base.model_copy(
        update={
            "earned_credits": 42,
            "active": (*ws_base.active, "MT1005"),
            "courses": (
                *ws_base.courses,
                WorkspaceCourse(code="CO3005", name="Nguyên lý Ngôn ngữ Lập trình", credits=4),
            ),
            "sections": (
                *ws_base.sections,
                WorkspaceSection(
                    code="CO3005",
                    group="A01",
                    registered=10,
                    capacity=80,
                    slots=(WorkspaceSlot(day=2, start=5, end=6, room="B4-201", campus="CS1"),),
                ),
            ),
        }
    )
    res = solve_interactive(
        ws,
        InteractiveFilter(
            allowed_prefixes=("A",),
            max_workload=3,
            prefer_retake_over_hard_specialty=False,
            assume_current_term_passed=True,
        ),
    )
    # CO3005 (workload 5/5) must still be excluded even when prefer_retake_over_hard_specialty=False.
    excluded = {e["code"]: e["reason"] for e in res["excluded"]}
    assert "CO3005" in excluded and "vượt ngưỡng" in excluded["CO3005"]
    # MT1005 (4 TC, already earned with C) in active must NOT be double-counted into active_credits.
    # active non-earned = CO2003(4)+CO2007(4)+MT2013(4)+CO2011(3)+CO2001(3) = 18 TC (not 22 TC).
    assert res["standing"]["active_credits"] == 18


def test_workload_rubric_scoring_and_unified_two_tier_classification():
    assert len(WORKLOAD_RUBRIC) == 6
    assert [s["level"] for s in WORKLOAD_SCALE] == ["1/5", "2/5", "3/5", "4/5", "5/5"]

    a_im = assess_course(
        "IM1025",
        "Quản lý Dự án cho Kỹ sư",
        3,
        ("B.2.3",),
        is_retake=False,
        unmet_kn_codes=(),
        active_or_d1_codes=set(),
        earned_codes=set(),
    )
    assert a_im.workload == 1 and a_im.tier == 2 and a_im.tier_label == "Tầng 2 · Tự chọn"
    assert a_im.workload_score <= 1 and len(a_im.workload_factors) >= 2

    a_sp = assess_course(
        "SP1035",
        "Chủ nghĩa Xã hội Khoa học",
        2,
        ("B.1",),
        is_retake=False,
        unmet_kn_codes=(),
        active_or_d1_codes=set(),
        earned_codes=set(),
        mandatory_term=4,
        target_semester=4,
    )
    assert a_sp.workload == 1 and a_sp.tier == 1 and a_sp.tier_label == "Tầng 1 · Bắt buộc"

    a_retake = assess_course(
        "MT1005",
        "Giải tích 2",
        4,
        ("A",),
        is_retake=True,
        unmet_kn_codes=(),
        active_or_d1_codes=set(),
        earned_codes={"MT1005"},
    )
    assert (
        a_retake.workload == 2
        and a_retake.tier == 2
        and a_retake.tier_label == "Tầng 2 · Cải thiện"
    )
    assert any("-2đ" in f for f in a_retake.workload_factors)

    a_data = assess_course(
        "CO3029",
        "Khai phá Dữ liệu",
        3,
        ("F.1", "F.3", "F.5"),
        is_retake=False,
        unmet_kn_codes=(),
        active_or_d1_codes=set(),
        earned_codes=set(),
    )
    assert a_data.workload == 3 and a_data.tier == 2

    a_compiler = assess_course(
        "CO3005",
        "Nguyên lý Ngôn ngữ Lập trình",
        4,
        ("C",),
        is_retake=False,
        unmet_kn_codes=(),
        active_or_d1_codes=set(),
        earned_codes=set(),
    )
    assert a_compiler.workload == 5 and a_compiler.tier == 1

    a_gap = assess_course(
        "CO3133",
        "Học sâu và Ứng dụng",
        3,
        ("F.3", "F.5"),
        is_retake=False,
        unmet_kn_codes=("CO3061",),
        active_or_d1_codes=set(),
        earned_codes=set(),
    )
    assert a_gap.workload == 5
    assert any("+2đ" in f and "KN" in f for f in a_gap.workload_factors)


def test_tier2_flexible_modes_retake_threshold_and_max_retakes():
    ws_base = _sample_hk262_workspace()
    # Add one Tier-1 mandatory course (SP1035) alongside Tier-2 electives and MT1005 retake
    ws = ws_base.model_copy(
        update={
            "courses": (
                *ws_base.courses,
                WorkspaceCourse(
                    code="SP1035",
                    name="Chủ nghĩa Xã hội Khoa học",
                    credits=2,
                    groups=("B.1",),
                    mandatory_term=4,
                ),
            ),
            "sections": (
                *ws_base.sections,
                WorkspaceSection(
                    code="SP1035",
                    group="A03",
                    registered=50,
                    capacity=80,
                    slots=(WorkspaceSlot(day=5, start=2, end=3, room="C6-402", campus="CS1"),),
                ),
            ),
        }
    )

    # 1. new_only excludes MT1005 retake while returning rubric metadata
    r_new = solve_interactive(
        ws,
        InteractiveFilter(
            min_credits=10,
            max_credits=18,
            allowed_prefixes=("A",),
            max_workload=3,
            tier2_mode="new_only",
        ),
    )
    assert len(r_new["workload_rubric"]) == 6 and len(r_new["workload_scale"]) == 5
    assert all(c["code"] != "MT1005" for cl in r_new["clusters"] for c in cl["added_courses"])
    assert any(e["code"] == "MT1005" for e in r_new["excluded"])

    # 2. retake_only keeps Tier-1 mandatory (SP1035) and retake (MT1005), excludes Tier-2 electives
    r_ret = solve_interactive(
        ws,
        InteractiveFilter(
            min_credits=10,
            max_credits=16,
            allowed_prefixes=("A",),
            max_workload=3,
            tier2_mode="retake_only",
        ),
    )
    cand_codes = {c["code"] for c in r_ret["candidates"]}
    assert "SP1035" in cand_codes and "MT1005" in cand_codes
    assert "CO3029" not in cand_codes and "IM1023" not in cand_codes

    # 3. prefer_new vs prefer_retake shifts top pick when choosing 1 Tier-2 course (d1=8TC, cap=12TC)
    r_pnew = solve_interactive(
        ws_base,
        InteractiveFilter(
            min_credits=11,
            max_credits=12,
            allowed_prefixes=("A",),
            max_workload=3,
            focus_track="all",
            tier2_mode="prefer_new",
            max_d1_edits=0,
        ),
    )
    r_pret = solve_interactive(
        ws_base,
        InteractiveFilter(
            min_credits=11,
            max_credits=12,
            allowed_prefixes=("A",),
            max_workload=3,
            focus_track="all",
            tier2_mode="prefer_retake",
            max_d1_edits=0,
        ),
    )
    assert r_pnew["clusters"][0]["added_courses"][0]["is_retake"] is False
    assert r_pret["clusters"][0]["added_courses"][0]["code"] == "MT1005"

    # 4. retake_min_grade="D+" filters out C-graded MT1005
    r_dplus = solve_interactive(
        ws_base,
        InteractiveFilter(
            min_credits=10,
            max_credits=18,
            allowed_prefixes=("A",),
            max_workload=3,
            tier2_mode="balanced",
            retake_min_grade="D+",
        ),
    )
    assert all(c["code"] != "MT1005" for c in r_dplus["candidates"])

    # 5. max_retakes=0 caps retakes at 0 even in balanced mode
    r_zero = solve_interactive(
        ws_base,
        InteractiveFilter(
            min_credits=10,
            max_credits=18,
            allowed_prefixes=("A",),
            max_workload=3,
            tier2_mode="balanced",
            max_retakes=0,
        ),
    )
    assert all(
        sum(1 for c in cl["added_courses"] if c["is_retake"]) == 0 for cl in r_zero["clusters"]
    )
    # Every added course exposes tier, workload_score, and workload_factors
    sample_c = r_zero["clusters"][0]["added_courses"][0]
    assert sample_c["tier"] in (1, 2)
    assert isinstance(sample_c["workload_score"], int)
    assert len(sample_c["workload_factors"]) >= 2


def test_pe_block_completion_and_zero_credit_anti_stuffing():
    # Detects PE parts from both J.1/J.2 groups and fallback code/name when catalog group is missing
    assert pe_part("PE1023", "Võ (Vovinam, Karate, Taewondo) (Học phần 1)", ()) == 1
    assert pe_part("PE1047", "Võ (Vovinam, Karate, Taewondo) (Học phần 2)", ()) == 2
    assert pe_part("PE1041", "Cầu lông (Học phần 2)", ("J.2",)) == 2
    assert pe_part("CO3029", "Khai phá Dữ liệu", ("F.1",)) is None

    ws_base = _sample_hk262_workspace()
    pe_courses = (
        WorkspaceCourse(code="PE1023", name="Võ (Học phần 1)", credits=0, groups=()),
        WorkspaceCourse(code="PE1041", name="Cầu lông (Học phần 2)", credits=0, groups=("J.2",)),
        WorkspaceCourse(code="PE1035", name="Bóng chuyền (Học phần 2)", credits=0, groups=("J.2",)),
        WorkspaceCourse(code="PE1039", name="Bóng rổ (Học phần 2)", credits=0, groups=("J.2",)),
        WorkspaceCourse(code="PE1047", name="Võ (Học phần 2)", credits=0, groups=()),
        WorkspaceCourse(code="SP1043", name="Văn hóa Nhật", credits=0, groups=()),
    )
    pe_sections = (
        WorkspaceSection(
            code="PE1035",
            group="CC03",
            registered=10,
            capacity=40,
            slots=(WorkspaceSlot(day=4, start=10, end=12, room="B12-SAN1", campus="CS1"),),
        ),
        WorkspaceSection(
            code="PE1039",
            group="CC02",
            registered=10,
            capacity=40,
            slots=(WorkspaceSlot(day=3, start=10, end=12, room="B12-SAN1", campus="CS1"),),
        ),
        WorkspaceSection(
            code="PE1047",
            group="CC02",
            registered=10,
            capacity=40,
            slots=(WorkspaceSlot(day=2, start=5, end=6, room="B12-SAN1", campus="CS1"),),
        ),
        WorkspaceSection(
            code="SP1043",
            group="A01",
            registered=7,
            capacity=60,
            slots=(WorkspaceSlot(day=6, start=2, end=3, room="A4-411", campus="CS1"),),
        ),
    )

    # Case A: Student already passed PE1023 (HP1) & PE1041 (HP2) -> all other PE HP2 must be excluded,
    # and 0-credit unpinned SP1043 must NOT be auto-stuffed into plans.
    ws_done = ws_base.model_copy(
        update={
            "courses": (*ws_base.courses, *pe_courses),
            "sections": (*ws_base.sections, *pe_sections),
            "grades": (
                *ws_base.grades,
                Grade(code="PE1023", letter="B", score=7.0, attempted=True),
                Grade(code="PE1041", letter="C", score=6.0, attempted=True),
            ),
        }
    )
    res_done = solve_interactive(
        ws_done,
        InteractiveFilter(
            min_credits=14,
            max_credits=18,
            allowed_prefixes=(),
            max_workload=3,
            focus_track="data",
        ),
    )
    excl_map = {e["code"]: e["reason"] for e in res_done["excluded"]}
    for pe_code in ("PE1035", "PE1039", "PE1047"):
        assert pe_code in excl_map and "Học phần 2" in excl_map[pe_code]
    assert all(
        not c["code"].startswith("PE") for cl in res_done["clusters"] for c in cl["added_courses"]
    )
    # SP1043 (0 TC) stays selectable in candidates, but is not auto-stuffed when unpinned
    assert any(c["code"] == "SP1043" for c in res_done["candidates"])
    assert all(c["code"] != "SP1043" for cl in res_done["clusters"] for c in cl["added_courses"])
    # Pinning SP1043 explicitly still works!
    res_pin = solve_interactive(
        ws_done,
        InteractiveFilter(
            min_credits=14,
            max_credits=18,
            allowed_prefixes=(),
            max_workload=3,
            pinned_codes=("SP1043",),
        ),
    )
    assert any(c["code"] == "SP1043" for c in res_pin["clusters"][0]["added_courses"])

    # Case B: Student has NOT passed PE Part 2 yet -> solver picks at most 1 PE Part 2 sport per plan
    ws_todo = ws_base.model_copy(
        update={
            "courses": (*ws_base.courses, *pe_courses),
            "sections": (*ws_base.sections, *pe_sections),
        }
    )
    res_todo = solve_interactive(
        ws_todo,
        InteractiveFilter(
            min_credits=14,
            max_credits=18,
            allowed_prefixes=(),
            max_workload=3,
            focus_track="data",
        ),
    )
    for cl in res_todo["clusters"]:
        pe2_count = sum(
            1 for c in cl["added_courses"] if c["code"] in {"PE1035", "PE1039", "PE1047"}
        )
        assert pe2_count <= 1


def test_zero_credit_courses_never_evaluated_as_retake():
    assert not is_retake_eligible_course("PE1041", "Cầu lông (Học phần 2)", 0, ("J.2",))
    assert not is_retake_eligible_course("LA1053", "Tiếng Nhật 2", 0, ())
    assert not is_retake_eligible_course("MI1003", "Giáo dục Quốc phòng", 0, ("I",))
    assert not is_retake_eligible_course("SA4001", "Hoạt động sinh viên", 0, ("K",))
    assert is_retake_eligible_course("MT1005", "Giải tích 2", 4, ("A",))

    # Even if assess_course is called with is_retake=True on a 0-credit course, it refuses retake status
    a_zero = assess_course(
        "LA1053",
        "Tiếng Nhật 2",
        0,
        (),
        is_retake=True,
        unmet_kn_codes=(),
        active_or_d1_codes=set(),
        earned_codes={"LA1053"},
    )
    assert a_zero.is_retake is False
    assert a_zero.tier_label != "Tầng 2 · Cải thiện"

    # Interactive solver: 0-credit courses graded C never enter retake candidates, even in retake_only mode
    ws_base = _sample_hk262_workspace()
    ws = ws_base.model_copy(
        update={
            "courses": (
                *ws_base.courses,
                WorkspaceCourse(code="LA1053", name="Tiếng Nhật 2", credits=0, groups=()),
                WorkspaceCourse(
                    code="PE1041", name="Cầu lông (Học phần 2)", credits=0, groups=("J.2",)
                ),
            ),
            "sections": (
                *ws_base.sections,
                WorkspaceSection(
                    code="LA1053",
                    group="A01",
                    registered=10,
                    capacity=30,
                    slots=(WorkspaceSlot(day=2, start=5, end=6, room="B9-203", campus="CS1"),),
                ),
                WorkspaceSection(
                    code="PE1041",
                    group="CC01",
                    registered=10,
                    capacity=40,
                    slots=(WorkspaceSlot(day=3, start=10, end=12, room="B12-SAN1", campus="CS1"),),
                ),
            ),
            "grades": (
                *ws_base.grades,
                Grade(code="LA1053", letter="C", score=6.1, attempted=True),
                Grade(code="PE1041", letter="C", score=6.0, attempted=True),
            ),
        }
    )
    res = solve_interactive(
        ws,
        InteractiveFilter(
            min_credits=10,
            max_credits=16,
            allowed_prefixes=(),
            max_workload=3,
            tier2_mode="retake_only",
        ),
    )
    cand_codes = {c["code"] for c in res["candidates"]}
    assert "MT1005" in cand_codes
    assert "LA1053" not in cand_codes and "PE1041" not in cand_codes
    excl = {e["code"]: e["reason"] for e in res["excluded"]}
    assert "môn 0 TC không tính GPA" in excl["LA1053"]
    assert "môn 0 TC không tính GPA" in excl["PE1041"]

    # Production eligibility audit also blocks 0-credit courses from allow_retake=True
    ws_zero = WorkspaceData(
        term="HK262",
        detected_prefix="L",
        courses=(
            WorkspaceCourse(code="LA1053", name="Tiếng Nhật 2", credits=0),
            WorkspaceCourse(code="MT1005", name="Giải tích 2", credits=4),
        ),
        grades=(
            Grade(code="LA1053", letter="C", score=6.1, attempted=True),
            Grade(code="MT1005", letter="C", score=6.0, attempted=True),
        ),
        sections=(
            WorkspaceSection(
                code="LA1053",
                group="L01",
                slots=(WorkspaceSlot(day=2, start=2, end=3, room="B4-101", campus="CS1"),),
            ),
            WorkspaceSection(
                code="MT1005",
                group="L01",
                slots=(WorkspaceSlot(day=3, start=2, end=4, room="H6-201", campus="CS2"),),
            ),
        ),
    )
    ctx_zero = _prepare_solve_context(
        ws_zero,
        InteractiveFilter(allowed_prefixes=("L",), allow_retake=True, enforce_tctl_gate=False),
    )
    assert "MT1005" in ctx_zero.eligible_new_codes
    assert "LA1053" not in ctx_zero.eligible_new_codes
    assert "0 TC" in ctx_zero.excluded_reasons["LA1053"]


def test_failed_zero_credit_course_prioritized_after_mandatory():
    ws_base = _sample_hk262_workspace()

    # Case 1: Failed 0-credit courses (LA1053 graded F, MI1003 graded KD) MUST be prioritized
    # as required re-registrations (Tier 1, is_failed_retake=True), even in new_only + max_retakes=0
    ws_fail = ws_base.model_copy(
        update={
            "courses": (
                *ws_base.courses,
                WorkspaceCourse(code="LA1053", name="Tiếng Nhật 2", credits=0, groups=()),
                WorkspaceCourse(
                    code="MI1003", name="Giáo dục Quốc phòng", credits=0, groups=("I",)
                ),
            ),
            "sections": (
                *ws_base.sections,
                WorkspaceSection(
                    code="LA1053",
                    group="A01",
                    registered=10,
                    capacity=30,
                    slots=(WorkspaceSlot(day=2, start=5, end=6, room="B9-203", campus="CS1"),),
                ),
                WorkspaceSection(
                    code="MI1003",
                    group="A01",
                    registered=10,
                    capacity=60,
                    slots=(WorkspaceSlot(day=6, start=2, end=3, room="A4-101", campus="CS1"),),
                ),
            ),
            "grades": (
                *ws_base.grades,
                Grade(code="LA1053", letter="F", score=2.5, attempted=True),
                Grade(code="MI1003", letter="KD", score=None, attempted=True),
            ),
        }
    )
    res_fail = solve_interactive(
        ws_fail,
        InteractiveFilter(
            min_credits=14,
            max_credits=18,
            allowed_prefixes=(),
            max_workload=3,
            tier2_mode="new_only",
            max_retakes=0,
        ),
    )
    top1_by_code = {c["code"]: c for c in res_fail["clusters"][0]["added_courses"]}
    assert "LA1053" in top1_by_code and "MI1003" in top1_by_code
    assert top1_by_code["LA1053"]["tier"] == 1
    assert top1_by_code["LA1053"]["is_failed_retake"] is True
    assert top1_by_code["LA1053"]["is_retake"] is False

    # Case 2: When a failed 0-credit course (LA1053 F) conflicts at the exact same slot with a
    # credit-bearing Tier-1 mandatory course (SP1035 2 TC), the credit-bearing mandatory wins!
    ws_clash = ws_base.model_copy(
        update={
            "courses": (
                *ws_base.courses,
                WorkspaceCourse(
                    code="SP1035",
                    name="Chủ nghĩa Xã hội Khoa học",
                    credits=2,
                    groups=("B.1",),
                    mandatory_term=4,
                ),
                WorkspaceCourse(code="LA1053", name="Tiếng Nhật 2", credits=0, groups=()),
            ),
            "sections": (
                *ws_base.sections,
                WorkspaceSection(
                    code="SP1035",
                    group="A01",
                    registered=10,
                    capacity=80,
                    slots=(WorkspaceSlot(day=2, start=5, end=6, room="C6-402", campus="CS1"),),
                ),
                WorkspaceSection(
                    code="LA1053",
                    group="A01",
                    registered=10,
                    capacity=30,
                    slots=(WorkspaceSlot(day=2, start=5, end=6, room="B9-203", campus="CS1"),),
                ),
            ),
            "grades": (
                *ws_base.grades,
                Grade(code="LA1053", letter="F", score=2.5, attempted=True),
            ),
        }
    )
    res_clash = solve_interactive(
        ws_clash,
        InteractiveFilter(min_credits=13, max_credits=16, allowed_prefixes=(), max_workload=3),
    )
    clash_codes = {c["code"] for c in res_clash["clusters"][0]["added_courses"]}
    assert "SP1035" in clash_codes and "LA1053" not in clash_codes

    # Case 3: Production eligibility audit keeps failed 0-credit courses eligible to retake
    ws_fail_zero = WorkspaceData(
        term="HK262",
        program_name="Khoa học Máy tính (ĐHNB)",
        detected_prefix="A",
        courses=(WorkspaceCourse(code="LA1053", name="Tiếng Nhật 2", credits=0),),
        grades=(Grade(code="LA1053", letter="F", score=2.5, attempted=True),),
        sections=(
            WorkspaceSection(
                code="LA1053",
                group="A01",
                slots=(WorkspaceSlot(day=2, start=2, end=3, room="B4-101", campus="CS1"),),
            ),
        ),
    )
    ctx_fail_zero = _prepare_solve_context(
        ws_fail_zero,
        InteractiveFilter(allowed_prefixes=("A",), allow_retake=False, enforce_tctl_gate=False),
    )
    assert "LA1053" in ctx_fail_zero.failed_codes
    assert "LA1053" in ctx_fail_zero.eligible_new_codes


def test_plan_ranking_rubric_modes_and_meaningful_ordering():
    valid_modes = (
        "balanced",
        "on_track",
        "capstone_prep",
        "free_days",
        "max_credits",
        "keep_d1",
        "light_load",
        "gpa_boost",
        "exam_safe",
    )
    expected_keys = [
        "credits_progress",
        "roadmap_timing",
        "zero_credit_compliance",
        "capstone_runway",
        "curriculum_unlock",
        "block_quota_fit",
        "weekly_rhythm",
        "schedule_quality",
        "workload_balance",
        "academic_fit",
        "d1_stability",
        "seat_safety",
    ]
    valid_grades = {"Rất đẹp", "Tốt", "Khá", "Cân nhắc"}

    # e) InteractiveFilter accepts all 8 rank_mode values and rejects invalid values
    for mode in valid_modes:
        assert sum(PLAN_RANKING_WEIGHTS[mode].values()) == 100
        assert PLAN_RANKING_LABELS.get(mode)
        rubric = build_plan_ranking_rubric(mode)
        assert [item["key"] for item in rubric] == expected_keys
        assert sum(item["max_score"] for item in rubric) == 100
        assert all(item["active"] is True for item in rubric)
        flt_ok = InteractiveFilter(rank_mode=mode)
        assert flt_ok.rank_mode == mode

    with pytest.raises(ValidationError):
        InteractiveFilter.model_validate({"rank_mode": "invalid_mode"})

    # a) Every returned cluster has valid 8-criterion rubric metadata & whole-term metrics across all 6 modes
    ws = _sample_hk262_workspace()
    for mode in valid_modes:
        res = solve_interactive(
            ws,
            InteractiveFilter(
                min_credits=14,
                max_credits=18,
                allowed_prefixes=("A",),
                focus_track="data",
                max_workload=3,
                rank_mode=mode,
            ),
        )
        assert res["rank_mode"] == mode
        assert [item["key"] for item in res["plan_ranking_rubric"]] == expected_keys
        assert sum(item["max_score"] for item in res["plan_ranking_rubric"]) == 100
        assert res["plan_ranking_modes"] == [
            {"id": k, "label": v} for k, v in PLAN_RANKING_LABELS.items()
        ]
        assert len(res["clusters"]) >= 2

        for cand in res["candidates"]:
            assert isinstance(cand["unlocks_codes"], list)

        prev_score = 101.0
        for idx, cl in enumerate(res["clusters"], start=1):
            assert cl["rank"] == idx
            assert 0.0 <= cl["rubric_score"] <= 100.0
            assert cl["rubric_score"] <= prev_score + 1e-9
            prev_score = cl["rubric_score"]
            assert cl["rubric_grade"] in valid_grades
            assert isinstance(cl["rubric_summary"], str) and cl["rubric_summary"].strip()
            bd = cl["rubric_breakdown"]
            assert [b["key"] for b in bd] == expected_keys
            assert all(0.0 <= b["score"] <= b["max_score"] for b in bd)
            assert abs(sum(b["score"] for b in bd) - cl["rubric_score"]) <= 0.1 + 1e-9
            assert isinstance(cl["term_avg_workload"], float)
            assert isinstance(cl["heavy_btl_count"], int) and cl["heavy_btl_count"] >= 2
            assert isinstance(cl["study_days"], int) and cl["study_days"] >= 1
            assert isinstance(cl["free_weekdays"], int) and 0 <= cl["free_weekdays"] <= 5
            assert isinstance(cl["max_daily_periods"], int)
            assert isinstance(cl["has_saturday"], bool)
            assert isinstance(cl["early_late_count"], int)
            assert isinstance(cl["unlocks_total"], int)
            assert isinstance(cl["gpa_leverage_points"], float)
            for c_item in cl["added_courses"]:
                assert isinstance(c_item["unlocks_codes"], list)
            for day_list in cl["day_schedule"].values():
                for slot in day_list:
                    assert isinstance(slot["unlocks_codes"], list)

    # b) Under balanced and keep_d1, a 0-D1-swap / 0-tight plan strictly beats a 1-D1-swap / 3-tight plan
    base_cluster = {
        "total_credits": 18,
        "d1_edits_count": 0,
        "avg_workload": 2.0,
        "max_workload": 3,
        "term_avg_workload": 2.3,
        "heavy_btl_count": 2,
        "study_days": 4,
        "free_weekdays": 1,
        "max_daily_periods": 6,
        "has_saturday": False,
        "early_late_count": 0,
        "unlocks_total": 1,
        "gpa_leverage_points": 0.0,
        "specialty": "F.1/F.3/F.5",
        "focus_hits": 1,
        "has_retake": False,
        "kn_warnings": [],
        "tight_warnings": [],
        "lunch_tips": [],
        "campus_switches": 0,
        "idle_periods": 4,
        "added_courses": [
            {
                "code": "CO3029",
                "credits": 3,
                "tier": 2,
                "workload": 3,
                "is_retake": False,
                "is_failed_retake": False,
                "focus_score": 3,
                "specialty_groups": ["F.1", "F.3", "F.5"],
                "unlocks_codes": ["CO4029"],
            },
            {
                "code": "IM1023",
                "credits": 3,
                "tier": 2,
                "workload": 1,
                "is_retake": False,
                "is_failed_retake": False,
                "focus_score": 0,
                "specialty_groups": [],
                "unlocks_codes": [],
            },
        ],
    }
    risky_cluster = {
        **base_cluster,
        "d1_edits_count": 1,
        "tight_warnings": [
            "CO3029 A01 sát chỗ (75/80)",
            "IM1023 A02 sát chỗ (76/80)",
            "CO2039 A01_A01 sát chỗ (35/40)",
        ],
    }
    for mode in ("balanced", "keep_d1"):
        flt_mode = InteractiveFilter(min_credits=14, max_credits=18, rank_mode=mode)
        s_clean, g_clean, bd_clean, _ = score_plan_rubric(
            base_cluster, flt_mode, has_d1=True, max_possible_credits=18
        )
        s_risky, _g_risky, bd_risky, _ = score_plan_rubric(
            risky_cluster, flt_mode, has_d1=True, max_possible_credits=18
        )
        assert s_clean > s_risky
        assert g_clean == "Rất đẹp"
        bd_c_map = {b["key"]: b["score"] for b in bd_clean}
        bd_r_map = {b["key"]: b["score"] for b in bd_risky}
        assert bd_c_map["d1_stability"] > bd_r_map["d1_stability"]
        assert bd_c_map["seat_safety"] > bd_r_map["seat_safety"]

    # End-to-end keep_d1 check: 0-swap/open-seat 15 TC plan beats 1-swap/tight-seat 15 TC plan
    ws_keep = _sample_hk262_workspace().model_copy(
        update={
            "sections": tuple(
                s.model_copy(update={"registered": 78, "capacity": 80})
                if s.code in {"CO3029", "CO3135"}
                else s
                for s in _sample_hk262_workspace().sections
            )
        }
    )
    res_keep = solve_interactive(
        ws_keep,
        InteractiveFilter(
            min_credits=14,
            max_credits=15,
            allowed_prefixes=("A",),
            focus_track="data",
            max_workload=3,
            rank_mode="keep_d1",
        ),
    )
    assert res_keep["clusters"][0]["d1_edits_count"] == 0
    assert len(res_keep["clusters"][0]["tight_warnings"]) == 0

    # c) Under max_credits, higher-credit feasible clusters rank ahead of lower-credit clusters
    res_max = solve_interactive(
        ws,
        InteractiveFilter(
            min_credits=14,
            max_credits=18,
            allowed_prefixes=("A",),
            focus_track="data",
            max_workload=3,
            rank_mode="max_credits",
        ),
    )
    top_tc = res_max["clusters"][0]["total_credits"]
    assert top_tc == 18
    lower_tc_clusters = [cl for cl in res_max["clusters"] if cl["total_credits"] < top_tc]
    assert lower_tc_clusters
    assert res_max["clusters"][0]["rubric_score"] > lower_tc_clusters[0]["rubric_score"]

    # d) Under light_load, lower-workload / cleaner-schedule plans score higher on workload_balance & schedule_quality
    flt_light = InteractiveFilter(
        min_credits=14, max_credits=18, max_workload=4, rank_mode="light_load"
    )
    light_clean = {
        **base_cluster,
        "avg_workload": 1.5,
        "max_workload": 2,
        "term_avg_workload": 2.1,
        "heavy_btl_count": 2,
        "campus_switches": 0,
        "lunch_tips": [],
        "idle_periods": 2,
        "added_courses": [
            {
                "code": "CO3135",
                "credits": 3,
                "tier": 2,
                "workload": 2,
                "is_retake": False,
                "is_failed_retake": False,
                "focus_score": 3,
            },
            {
                "code": "IM1023",
                "credits": 3,
                "tier": 2,
                "workload": 1,
                "is_retake": False,
                "is_failed_retake": False,
                "focus_score": 0,
            },
        ],
    }
    heavy_messy = {
        **base_cluster,
        "avg_workload": 3.5,
        "max_workload": 4,
        "term_avg_workload": 3.5,
        "heavy_btl_count": 3,
        "campus_switches": 1,
        "lunch_tips": ["Thứ 4 học liền qua trưa (Tiết 6 → Tiết 7)."],
        "idle_periods": 10,
        "added_courses": [
            {
                "code": "CO3057",
                "credits": 3,
                "tier": 2,
                "workload": 4,
                "is_retake": False,
                "is_failed_retake": False,
                "focus_score": 2,
            },
            {
                "code": "CO3029",
                "credits": 3,
                "tier": 2,
                "workload": 3,
                "is_retake": False,
                "is_failed_retake": False,
                "focus_score": 3,
            },
        ],
    }
    s_light, _, bd_light, _ = score_plan_rubric(
        light_clean, flt_light, has_d1=True, max_possible_credits=18
    )
    s_heavy, _, bd_heavy, _ = score_plan_rubric(
        heavy_messy, flt_light, has_d1=True, max_possible_credits=18
    )
    bd_l_map = {b["key"]: b["score"] for b in bd_light}
    bd_h_map = {b["key"]: b["score"] for b in bd_heavy}
    assert s_light > s_heavy
    assert bd_l_map["workload_balance"] > bd_h_map["workload_balance"]
    assert bd_l_map["schedule_quality"] > bd_h_map["schedule_quality"]

    # f) Whole-term heavy BTL stacking (heavy_btl_count including D1) penalizes workload_balance
    flt_bal = InteractiveFilter(
        min_credits=14, max_credits=18, max_workload=4, rank_mode="balanced"
    )
    btl_safe = {**base_cluster, "term_avg_workload": 2.5, "heavy_btl_count": 2}
    btl_stacked = {**base_cluster, "term_avg_workload": 2.5, "heavy_btl_count": 4}
    _, _, bd_safe, _ = score_plan_rubric(btl_safe, flt_bal, has_d1=True, max_possible_credits=18)
    _, _, bd_stacked, _ = score_plan_rubric(
        btl_stacked, flt_bal, has_d1=True, max_possible_credits=18
    )
    w_safe = next(b for b in bd_safe if b["key"] == "workload_balance")
    w_stacked = next(b for b in bd_stacked if b["key"] == "workload_balance")
    assert w_safe["score"] > w_stacked["score"]
    assert "2 môn nặng BTL (Đ1+Đ2)" in w_safe["detail"]
    assert "4 môn nặng BTL (Đ1+Đ2)" in w_stacked["detail"]

    # g) weekly_rhythm favors 4-day free-weekday schedule over 6-day Saturday marathon
    flt_free = InteractiveFilter(min_credits=14, max_credits=18, rank_mode="free_days")
    rhythm_compact = {
        **base_cluster,
        "study_days": 4,
        "free_weekdays": 1,
        "max_daily_periods": 6,
        "has_saturday": False,
        "early_late_count": 0,
    }
    rhythm_marathon = {
        **base_cluster,
        "study_days": 6,
        "free_weekdays": 0,
        "max_daily_periods": 10,
        "has_saturday": True,
        "early_late_count": 2,
    }
    s_comp, _, bd_comp, _ = score_plan_rubric(
        rhythm_compact, flt_free, has_d1=True, max_possible_credits=18
    )
    s_mar, _, bd_mar, _ = score_plan_rubric(
        rhythm_marathon, flt_free, has_d1=True, max_possible_credits=18
    )
    r_comp = next(b for b in bd_comp if b["key"] == "weekly_rhythm")
    r_mar = next(b for b in bd_mar if b["key"] == "weekly_rhythm")
    assert s_comp > s_mar
    assert r_comp["score"] > r_mar["score"]
    assert "không học T7" in r_comp["detail"]
    assert "có học T7" in r_mar["detail"]

    # h) curriculum_unlock rewards downstream unlocks & cohesive F-specialty over "Liên chuyên ngành"
    unlock_good = {
        **base_cluster,
        "unlocks_total": 2,
        "specialty": "F.1/F.3/F.5",
    }
    unlock_scattered = {
        **base_cluster,
        "unlocks_total": 0,
        "specialty": "Liên chuyên ngành",
    }
    _, _, bd_ug, _ = score_plan_rubric(unlock_good, flt_bal, has_d1=True, max_possible_credits=18)
    _, _, bd_us, _ = score_plan_rubric(
        unlock_scattered, flt_bal, has_d1=True, max_possible_credits=18
    )
    u_good = next(b for b in bd_ug if b["key"] == "curriculum_unlock")
    u_scat = next(b for b in bd_us if b["key"] == "curriculum_unlock")
    assert u_good["score"] > u_scat["score"]
    assert "Mở khóa 2 môn" in u_good["detail"]
    assert "Liên chuyên ngành" in u_scat["detail"]

    # i) gpa_boost rewards 4-TC C/D retake leverage (8.0) over 2-TC C+ (3.0)
    flt_gpa = InteractiveFilter(min_credits=14, max_credits=18, rank_mode="gpa_boost")
    gpa_high = {
        **base_cluster,
        "has_retake": True,
        "gpa_leverage_points": 8.0,
    }
    gpa_low = {
        **base_cluster,
        "has_retake": True,
        "gpa_leverage_points": 3.0,
    }
    s_gh, _, bd_gh, _ = score_plan_rubric(gpa_high, flt_gpa, has_d1=True, max_possible_credits=18)
    s_gl, _, bd_gl, _ = score_plan_rubric(gpa_low, flt_gpa, has_d1=True, max_possible_credits=18)
    f_gh = next(b for b in bd_gh if b["key"] == "academic_fit")
    f_gl = next(b for b in bd_gl if b["key"] == "academic_fit")
    assert s_gh > s_gl
    assert f_gh["score"] > f_gl["score"]

    # j) focus_track="data" scores CO3029/CO3135 at 3 vs CO3027 at 1
    a_co3029 = assess_course(
        "CO3029",
        "Khai phá Dữ liệu",
        3,
        ("F.1", "F.3", "F.5"),
        is_retake=False,
        unmet_kn_codes=(),
        active_or_d1_codes=set(),
        earned_codes=set(),
    )
    a_co3135 = assess_course(
        "CO3135",
        "Lập trình cho Trí tuệ nhân tạo và Khoa học dữ liệu",
        3,
        ("F.2", "F.3", "F.5"),
        is_retake=False,
        unmet_kn_codes=(),
        active_or_d1_codes=set(),
        earned_codes=set(),
    )
    a_co3027 = assess_course(
        "CO3027",
        "Thương mại điện tử",
        3,
        ("F.1", "F.3"),
        is_retake=False,
        unmet_kn_codes=(),
        active_or_d1_codes=set(),
        earned_codes=set(),
    )
    assert focus_relevance(a_co3029, "data") == 3
    assert focus_relevance(a_co3135, "data") == 3
    assert focus_relevance(a_co3027, "data") == 1
    # Math retakes and B.2.3 management must not spoof specialty focus_score=2 under Data & AI
    a_mt = assess_course(
        "MT1005",
        "Giải tích 2",
        4,
        ("A",),
        is_retake=True,
        unmet_kn_codes=(),
        active_or_d1_codes=set(),
        earned_codes={"MT1005"},
    )
    a_im25 = assess_course(
        "IM1025",
        "Quản lý Dự án cho Kỹ sư",
        3,
        ("B.2.3",),
        is_retake=False,
        unmet_kn_codes=(),
        active_or_d1_codes=set(),
        earned_codes=set(),
    )
    assert focus_relevance(a_mt, "data") == 0
    assert focus_relevance(a_im25, "data") == 0

    # k) assess_course(..., weekly_periods=6) triggers the +2đ weekly-periods rule cleanly
    a_periods = assess_course(
        "CO3029",
        "Khai phá Dữ liệu",
        3,
        ("F.1", "F.3", "F.5"),
        is_retake=False,
        unmet_kn_codes=(),
        active_or_d1_codes=set(),
        earned_codes=set(),
        weekly_periods=6,
    )
    assert a_periods.workload_score == a_co3029.workload_score + 1
    assert any("6 tiết/tuần (+2đ)" in f for f in a_periods.workload_factors)

    # l) End-to-end solver verifies gpa_boost leverage (8.0 for 4-TC C), unlock propagation, and free_days speed
    res_gpa = solve_interactive(
        ws,
        InteractiveFilter(
            min_credits=14,
            max_credits=18,
            allowed_prefixes=("A",),
            focus_track="data",
            max_workload=3,
            rank_mode="gpa_boost",
        ),
    )
    assert res_gpa["clusters"][0]["has_retake"] is True
    assert res_gpa["clusters"][0]["gpa_leverage_points"] == 8.0
    sp1033_slots = [
        sl
        for day_list in res_gpa["clusters"][0]["day_schedule"].values()
        for sl in day_list
        if sl["code"] == "SP1033"
    ]
    assert sp1033_slots and "SP1035" in sp1033_slots[0]["unlocks_codes"]

    t0 = time.monotonic()
    # Add an alternate non-Monday section for CO2017 so free_days can free Monday via 1 safe D1 swap
    ws_free = ws.model_copy(
        update={
            "sections": (
                *ws.sections,
                WorkspaceSection(
                    code="CO2017",
                    group="A01_A02",
                    registered=30,
                    capacity=40,
                    slots=(
                        WorkspaceSlot(day=3, start=8, end=12, room="C6-508", campus="CS1"),
                        WorkspaceSlot(day=6, start=11, end=12, room="B1-301", campus="CS1"),
                    ),
                ),
            )
        }
    )
    res_free = solve_interactive(
        ws_free,
        InteractiveFilter(
            min_credits=14,
            max_credits=18,
            allowed_prefixes=("A",),
            focus_track="data",
            max_workload=3,
            rank_mode="free_days",
        ),
    )
    assert (time.monotonic() - t0) < 2.0
    assert res_free["clusters"]
    assert res_free["clusters"][0]["free_weekdays"] >= 1
    assert res_free["clusters"][0]["study_days"] <= 4


def test_retake_min_grade_supports_b_and_b_plus_thresholds():
    # 1. Unit tests for _grade_kind across letter grades B, B+, A
    g_b = Grade(code="MT1003", letter="B", score=7.5, attempted=True)
    g_bp = Grade(code="MT1005", letter="B+", score=8.2, attempted=True)
    g_a = Grade(code="PH1003", letter="A", score=8.6, attempted=True)

    # Default "C+": B, B+, A are all passed
    assert _grade_kind(g_b, "C+") == ("passed", 0)
    assert _grade_kind(g_bp, "C+") == ("passed", 0)
    assert _grade_kind(g_a, "C+") == ("passed", 0)

    # "B": B is improvable (bonus 8), B+ and A are passed
    assert _grade_kind(g_b, "B") == ("improvable", 8)
    assert _grade_kind(g_bp, "B") == ("passed", 0)
    assert _grade_kind(g_a, "B") == ("passed", 0)

    # "B+": B (bonus 8) and B+ (bonus 4) are improvable, A is passed
    assert _grade_kind(g_b, "B+") == ("improvable", 8)
    assert _grade_kind(g_bp, "B+") == ("improvable", 4)
    assert _grade_kind(g_a, "B+") == ("passed", 0)

    # Numeric-only grades (letter=None) follow score ceilings 7.0 / 8.0 / 8.5
    n_b = Grade(code="MT1003", letter=None, score=7.5, attempted=True)
    n_bp = Grade(code="MT1005", letter=None, score=8.2, attempted=True)
    n_a = Grade(code="PH1003", letter=None, score=8.6, attempted=True)

    assert _grade_kind(n_b, "C+") == ("passed", 0)
    assert _grade_kind(n_bp, "C+") == ("passed", 0)
    assert _grade_kind(n_a, "C+") == ("passed", 0)

    kind_nb_b, bonus_nb_b = _grade_kind(n_b, "B")
    assert kind_nb_b == "improvable" and bonus_nb_b >= 4
    assert _grade_kind(n_bp, "B") == ("passed", 0)
    assert _grade_kind(n_a, "B") == ("passed", 0)

    kind_nb_bp, bonus_nb_bp = _grade_kind(n_b, "B+")
    kind_nbp_bp, bonus_nbp_bp = _grade_kind(n_bp, "B+")
    assert kind_nb_bp == "improvable" and bonus_nb_bp >= 4
    assert kind_nbp_bp == "improvable" and bonus_nbp_bp >= 4
    assert _grade_kind(n_a, "B+") == ("passed", 0)

    # 2. End-to-end solve_interactive() with B, B+, and A graded courses
    def _sl(day: int, start: int, end: int) -> WorkspaceSlot:
        return WorkspaceSlot(day=day, start=start, end=end, room="H6-201", campus="CS2")

    ws = WorkspaceData(
        term="HK262",
        program_name="Khoa học Máy tính - DH_DHNB_MT_NG_7480101_2024",
        program_id="cse__khoa_hoc_may_tinh__2024",
        detected_prefix="A",
        target_semester=4,
        earned_credits=42,
        courses=(
            WorkspaceCourse(code="MT1003", name="Giải tích 1", credits=4, mandatory_term=1),
            WorkspaceCourse(code="MT1005", name="Giải tích 2", credits=4, mandatory_term=2),
            WorkspaceCourse(code="PH1003", name="Vật lý 1", credits=4, mandatory_term=1),
            WorkspaceCourse(code="CO2017", name="Hệ điều hành", credits=3, mandatory_term=4),
        ),
        grades=(g_b, g_bp, g_a),
        sections=(
            WorkspaceSection(
                code="MT1003", group="A01", registered=15, capacity=60, slots=(_sl(2, 2, 4),)
            ),
            WorkspaceSection(
                code="MT1005", group="A01", registered=15, capacity=60, slots=(_sl(3, 2, 4),)
            ),
            WorkspaceSection(
                code="PH1003", group="A01", registered=15, capacity=60, slots=(_sl(4, 2, 4),)
            ),
            WorkspaceSection(
                code="CO2017", group="A01", registered=15, capacity=60, slots=(_sl(5, 2, 4),)
            ),
        ),
    )

    # Default "C+": excludes B, B+, A
    res_cp = solve_interactive(
        ws,
        InteractiveFilter(
            min_credits=3,
            max_credits=15,
            allowed_prefixes=("A",),
            retake_min_grade="C+",
            max_workload=5,
        ),
    )
    cand_cp = {c["code"]: c for c in res_cp["candidates"]}
    excl_cp = {e["code"] for e in res_cp["excluded"]}
    assert "MT1003" in excl_cp and "MT1005" in excl_cp and "PH1003" in excl_cp
    assert "MT1003" not in cand_cp and "MT1005" not in cand_cp

    # "B": includes B (MT1003) as retake candidate, excludes B+ (MT1005) and A (PH1003)
    res_b = solve_interactive(
        ws,
        InteractiveFilter(
            min_credits=3,
            max_credits=15,
            allowed_prefixes=("A",),
            retake_min_grade="B",
            max_workload=5,
        ),
    )
    cand_b = {c["code"]: c for c in res_b["candidates"]}
    excl_b = {e["code"] for e in res_b["excluded"]}
    assert "MT1003" in cand_b and cand_b["MT1003"]["is_retake"] is True
    assert "MT1005" in excl_b and "PH1003" in excl_b

    # "B+": includes both B (MT1003) and B+ (MT1005) as retake candidates, excludes A (PH1003)
    res_bp = solve_interactive(
        ws,
        InteractiveFilter(
            min_credits=3,
            max_credits=15,
            allowed_prefixes=("A",),
            retake_min_grade="B+",
            max_workload=5,
        ),
    )
    cand_bp = {c["code"]: c for c in res_bp["candidates"]}
    excl_bp = {e["code"] for e in res_bp["excluded"]}
    assert "MT1003" in cand_bp and cand_bp["MT1003"]["is_retake"] is True
    assert "MT1005" in cand_bp and cand_bp["MT1005"]["is_retake"] is True
    assert "PH1003" in excl_bp and "PH1003" not in cand_bp


def test_audit_m3_max_workload_enforced_on_heavy_retakes_option_a() -> None:
    ws = WorkspaceData(
        term="HK262",
        detected_prefix="A",
        target_semester=4,
        earned_credits=60,
        courses=(
            WorkspaceCourse(
                code="CO3005", name="Nguyên lý Ngôn ngữ Lập trình", credits=4, groups=("C",)
            ),
            WorkspaceCourse(code="MT1005", name="Giải tích 2", credits=4, groups=("A",)),
        ),
        grades=(
            Grade(code="CO3005", letter="C", score=6.0, attempted=True),
            Grade(code="MT1005", letter="C", score=6.0, attempted=True),
        ),
        sections=(
            WorkspaceSection(
                code="CO3005",
                group="A01",
                registered=15,
                capacity=60,
                slots=(WorkspaceSlot(day=2, start=2, end=5, room="H6-101", campus="CS2"),),
            ),
            WorkspaceSection(
                code="MT1005",
                group="A01",
                registered=15,
                capacity=60,
                slots=(WorkspaceSlot(day=4, start=2, end=5, room="H1-101", campus="CS2"),),
            ),
        ),
    )

    # CO3005 retake still has workload=4/5 after -2đ discount -> excluded at max_workload=3;
    # MT1005 retake has workload=2/5 -> remains eligible.
    res = solve_interactive(
        ws,
        InteractiveFilter(
            min_credits=4,
            max_credits=8,
            allowed_prefixes=("A",),
            max_workload=3,
            tier2_mode="balanced",
        ),
    )
    cand_codes = {c["code"] for c in res["candidates"]}
    excl_map = {e["code"]: e for e in res["excluded"]}
    assert "MT1005" in cand_codes
    assert "CO3005" not in cand_codes
    assert "CO3005" in excl_map
    assert excl_map["CO3005"]["category"] == "filtered"
    assert "vượt ngưỡng" in excl_map["CO3005"]["reason"]

    # Explicit override (force_include_codes) allows CO3005 back in
    res_ov = solve_interactive(
        ws,
        InteractiveFilter(
            min_credits=4,
            max_credits=8,
            allowed_prefixes=("A",),
            max_workload=3,
            tier2_mode="balanced",
            force_include_codes=("CO3005",),
        ),
    )
    assert "CO3005" in {c["code"] for c in res_ov["candidates"]}

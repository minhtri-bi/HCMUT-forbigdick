from pathlib import Path

import pytest

from hcmut_planner.app.state import AppState
from hcmut_planner.domain.models import (
    Grade,
    InteractiveFilter,
    Rule,
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
    WorkspaceSlot,
)
from hcmut_planner.planner.eligibility import _prepare_solve_context
from hcmut_planner.planner.rubric import _grade_to_gpa4
from hcmut_planner.rules.gpa import build_gpa_workspace_summary
from hcmut_planner.rules.roadmap import evaluate_curriculum_health
from hcmut_planner.rules.standing import check_tctl_gate_with_tag, evaluate_standing


@pytest.mark.parametrize(
    "code,name,total,explicit,required",
    [
        ("ME4337", "Capstone", 163, None, 127),
        ("ME4337", "Capstone", 128, None, 100),
        ("CH4001", "Internship", 163, None, 101),
        ("EE4001", "Đồ án chuyên ngành", 163, None, 108),
        ("ME4337", "Capstone", 163, 105, 105),
        ("CO4337", "Capstone", 128, 92, 92),
        ("CO4337", "Capstone", 128, None, 105),
        ("EE4001", "Final project", 132, None, 85),
    ],
)
def test_roadmap_credit_gates(
    code: str, name: str, total: int, explicit: int | None, required: int
) -> None:
    course = WorkspaceCourse(code=code, name=name, credits=3, canonical_category="graduation")
    gates = {code: explicit} if explicit else {}
    for earned in (105, required - 1, required, required + 1):
        standing = evaluate_standing(earned_credits=earned, active_credits=0)
        report = evaluate_curriculum_health(
            {"total_credits": 128, "tctl_gates": gates},
            {code: course},
            earned_codes=set(),
            active_codes=set(),
            planned_codes=set(),
            standing=standing,
            workspace_total_credits=total,
        )
        gate = next(g for g in report["tctl_gates"] if g["code"] == code)
        blocked = check_tctl_gate_with_tag(
            code,
            standing,
            program_tctl_gates=gates,
            name=name,
            canonical_category="graduation",
            total_credits_required=total,
        )
        assert gate["required_tc"] == required
        assert gate["unlocked"] == (earned >= required) == (blocked is None)


@pytest.mark.parametrize(
    "letter,score,expected",
    [
        (None, 6.0, 2.0),
        ("C+", None, 2.5),
        ("B+", 6.0, 3.5),
        (None, 6.44, 2.0),
        (None, 6.45, 2.5),
        (None, 3.9, 0.0),
        (None, 4.0, 1.0),
        (None, 8.5, 4.0),
        (None, None, None),
    ],
)
def test_grade_conversion(letter: str | None, score: float | None, expected: float | None) -> None:
    grade = Grade(code="EE2001", score=score, letter=letter, attempts=2)
    ws = WorkspaceData(
        term="HK262",
        courses=(WorkspaceCourse(code=grade.code, name="Circuits", credits=3),),
        grades=(grade,),
    )
    summary = build_gpa_workspace_summary(ws)
    if expected is None:
        assert not summary["graded_courses"] and _grade_to_gpa4(None) == _grade_to_gpa4(grade) == 0
    else:
        display = summary["graded_courses"][0]
        assert display["gpa4"] == _grade_to_gpa4(grade) == expected
        assert display["retake_credits"] == 3 and summary["current"]["gpa_credits"] == 3


@pytest.mark.parametrize(
    "program", ["cse__khoa_hoc_may_tinh__2024", "im__quan_ly_cong_nghiep__2024"]
)
@pytest.mark.parametrize(
    "letter,score,attempts,passed",
    [
        ("KD", None, 1, False),
        ("KĐ", None, 1, False),
        (None, 3.9, 1, False),
        (None, 6.0, 1, True),
        ("MT", None, 1, True),
        ("B", None, 2, True),
        (None, None, 0, False),
    ],
)
def test_passed_search_and_planner(
    tmp_path: Path,
    program: str,
    letter: str | None,
    score: float | None,
    attempts: int,
    passed: bool,
) -> None:
    course = WorkspaceCourse(
        code="CH4125",
        name="Chemistry",
        credits=3,
        rules=(Rule(code="CH1003", kind="prerequisite"),),
    )
    ws = WorkspaceData(
        term="HK262",
        program_id=program,
        earned_credits=100,
        grades=(Grade(code="CH1003", letter=letter, score=score, attempts=attempts),)
        if attempts
        else (),
    )
    state = AppState(
        root_dir=tmp_path, workspace=ws, last_result={"standing": {"projected_tctl": 100}}
    )
    hit = state.search_tctd_catalog(query=course.code)["items"][0]
    assert ("CH1003" not in hit["gate_warning"]) == passed
    ws = ws.model_copy(
        update={
            "courses": (course,),
            "sections": (
                WorkspaceSection(
                    code=course.code, group="L01", slots=(WorkspaceSlot(day=3, start=1, end=3),)
                ),
            ),
        }
    )
    ctx = _prepare_solve_context(ws, InteractiveFilter(allowed_prefixes=("L",)))
    assert ("CH1003" in ctx.earned_codes) == passed
    if passed:
        assert course.code not in ctx.excluded_reasons
    else:
        assert "CH1003" in ctx.excluded_reasons[course.code]

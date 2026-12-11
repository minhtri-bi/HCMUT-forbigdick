"""HK262 offering-term separation and real-section-only solver tests on production WorkspaceData."""

from __future__ import annotations

from hcmut_planner.domain.models import (
    Grade,
    InteractiveFilter,
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
    WorkspaceSlot,
)
from hcmut_planner.domain.text import canonical_term
from hcmut_planner.planner.eligibility import _prepare_solve_context
from hcmut_planner.planner.solver import solve_interactive


def _workspace() -> WorkspaceData:
    courses = (
        WorkspaceCourse(
            code="SP1035", name="Chủ nghĩa Xã hội Khoa học", credits=2, mandatory_term=5
        ),
        WorkspaceCourse(code="CO3001", name="Công nghệ Phần mềm", credits=3, mandatory_term=5),
        WorkspaceCourse(code="SP1039", name="Lịch sử Đảng", credits=2, mandatory_term=6),
        WorkspaceCourse(code="CO2001", name="Kỹ năng Chuyên nghiệp", credits=3, mandatory_term=6),
        WorkspaceCourse(
            code="CO3005", name="Nguyên lý Ngôn ngữ Lập trình", credits=4, mandatory_term=6
        ),
    )
    return WorkspaceData(
        term=canonical_term("262"),
        target_semester=6,
        earned_credits=60,
        detected_prefix="L",
        courses=courses,
        grades=(
            Grade(code="SP1035", letter="B"),
            Grade(code="CO1005", letter="A"),
            Grade(code="CO1007", letter="B+"),
            Grade(code="CO1027", letter="B+"),
            Grade(code="CO2003", letter="B"),
        ),
        active=("CO2001",),
        sections=(
            WorkspaceSection(
                code="SP1039",
                group="L01",
                registered=10,
                capacity=40,
                slots=(WorkspaceSlot(day=2, start=1, end=2, campus="CS2"),),
            ),
            WorkspaceSection(
                code="CO3005",
                group="L01",
                registered=10,
                capacity=40,
                slots=(WorkspaceSlot(day=3, start=1, end=4, campus="CS2"),),
            ),
        ),
    )


def test_hk262_alias_is_separate_from_curriculum_semester() -> None:
    ws = _workspace()
    assert ws.term == "HK262"
    assert canonical_term("HK-262") == "HK262"

    flt = InteractiveFilter(
        min_credits=2,
        max_credits=6,
        allowed_prefixes=("L",),
        allow_retake=False,
        enforce_tctl_gate=False,
    )
    ctx = _prepare_solve_context(ws, flt)

    assert "SP1035" not in ctx.eligible_new_codes
    assert "CO2001" not in ctx.eligible_new_codes
    assert "SP1039" in ctx.eligible_new_codes
    assert "CO3005" in ctx.eligible_new_codes
    assert "SP1035" in ctx.excluded_reasons
    assert "CO2001" in ctx.excluded_reasons


def test_hk262_mandatory_courses_keep_real_sections_only() -> None:
    ws = _workspace()
    flt = InteractiveFilter(
        min_credits=2,
        max_credits=4,
        allowed_prefixes=("L",),
        enforce_tctl_gate=False,
    )
    result = solve_interactive(ws, flt)
    excluded_map = {item["code"]: item["reason"] for item in result["excluded"]}

    assert {section.code for section in ws.sections} == {"SP1039", "CO3005"}
    assert "CO3001" in excluded_map
    assert result["clusters"]
    for cl in result["clusters"]:
        planned_codes = {c["code"] for c in cl["added_courses"]}
        assert "CO2001" not in planned_codes
        assert "CO3001" not in planned_codes
        assert planned_codes <= {"SP1039", "CO3005"}

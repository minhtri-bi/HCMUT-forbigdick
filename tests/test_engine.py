"""Production Layer 0/1/3 eligibility, grade precedence, TQ/HT/SH/KN & retake audit tests."""

from __future__ import annotations

import pytest

from hcmut_planner.catalog.matcher import search_all_catalog_courses
from hcmut_planner.domain.grade import (
    is_grade_attempted,
    is_grade_failed,
    is_grade_passed,
    is_grade_withdrawn,
)
from hcmut_planner.domain.models import (
    Grade,
    InteractiveFilter,
    Rule,
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
    WorkspaceSlot,
)
from hcmut_planner.domain.text import canonical_term
from hcmut_planner.planner.eligibility import _prepare_solve_context
from hcmut_planner.planner.rubric import _grade_kind
from hcmut_planner.planner.solver import solve_interactive

TERM = "HK261"


def _course(
    code: str,
    *rules: Rule,
    name: str | None = None,
    credits: int = 3,
    term: int | None = None,
    groups: tuple[str, ...] = (),
    canonical_category: str = "",
) -> WorkspaceCourse:
    return WorkspaceCourse(
        code=code,
        name=name or code,
        credits=credits,
        rules=rules,
        mandatory_term=term,
        groups=groups,
        canonical_category=canonical_category,
    )


def _sec(
    code: str,
    day: int = 2,
    start: int = 2,
    end: int = 4,
    *,
    group: str = "L01",
    campus: str = "CS2",
) -> WorkspaceSection:
    return WorkspaceSection(
        code=code,
        group=group,
        registered=10,
        capacity=50,
        slots=(WorkspaceSlot(day=day, start=start, end=end, campus=campus),),
    )


def _workspace(
    *courses: WorkspaceCourse,
    sections: tuple[WorkspaceSection, ...] = (),
    grades: tuple[Grade, ...] = (),
    active: tuple[str, ...] = (),
    target_semester: int = 5,
    earned_credits: int = 60,
    detected_prefix: str = "L",
) -> WorkspaceData:
    eff_sections = sections or tuple(
        _sec(c.code, day=2 + (i % 6), start=2 + (i // 6) * 3, end=4 + (i // 6) * 3)
        for i, c in enumerate(courses)
    )
    return WorkspaceData(
        term=TERM,
        target_semester=target_semester,
        earned_credits=earned_credits,
        detected_prefix=detected_prefix,
        courses=courses,
        grades=grades,
        active=active,
        sections=eff_sections,
    )


def test_catalog_search_prefers_exact_codes_and_matches_accentless_names() -> None:
    exact = search_all_catalog_courses(query="CO2003", limit=5)
    assert exact
    assert exact[0]["code"] == "CO2003"

    vi_hits = search_all_catalog_courses(query="cau truc du lieu", limit=10)
    assert any(item["code"] == "CO2003" for item in vi_hits)

    empty_hits = search_all_catalog_courses(query="khong_ton_tai_xyz_999", limit=5)
    assert empty_hits == []


def test_curriculum_arrears_current_future_and_retake_tiers() -> None:
    ws = _workspace(
        _course("CO1001", term=4),
        _course("CO1002", term=5),
        _course("CO1003", term=6),
        _course("CO1004", term=4),
        _course("LA1001", name="Tiếng Nhật 1", credits=3),
        grades=(Grade(code="CO1001", letter="F"), Grade(code="CO1004", letter="C+")),
    )
    flt = InteractiveFilter(
        min_credits=3,
        max_credits=18,
        allowed_prefixes=("L",),
        pinned_codes=("LA1001",),
        enforce_tctl_gate=False,
    )
    ctx = _prepare_solve_context(ws, flt)

    assert "CO1001" in ctx.eligible_new_codes
    assert "CO1002" in ctx.eligible_new_codes
    assert "CO1003" in ctx.eligible_new_codes
    assert "CO1004" in ctx.eligible_new_codes
    assert "LA1001" in ctx.eligible_new_codes

    assert ctx.assessments["CO1001"].is_failed_retake is True
    assert ctx.assessments["CO1001"].tier == 1
    assert ctx.assessments["CO1002"].tier == 1
    assert ctx.assessments["CO1004"].is_retake is True
    assert ctx.assessments["CO1004"].tier == 2


@pytest.mark.parametrize(
    ("letter", "score", "expected_kind", "passes_tq"),
    [
        ("C+", 9.0, "improvable", True),
        ("B", 1.0, "passed", True),
        ("B+", None, "passed", True),
        ("A", None, "passed", True),
        ("A+", None, "passed", True),
        ("MT", 0.0, "exempt", True),
        ("DT", None, "exempt", True),
        ("F", 9.0, "failed", False),
        ("RT", 9.0, "withdrawn", False),
        ("CH", 9.0, "ungraded", False),
        ("VT", 9.0, "failed", False),
        (None, 3.9, "failed", False),
        (None, 4.0, "improvable", True),
        (None, 6.9, "improvable", True),
        (None, 7.0, "passed", True),
        (None, None, "ungraded", False),
    ],
)
def test_grade_precedence_cutoffs_and_tq_unlock(
    letter: str | None,
    score: float | None,
    expected_kind: str,
    passes_tq: bool,
) -> None:
    grade = Grade(code="CO1001", letter=letter, score=score)
    kind, _bonus = _grade_kind(grade, retake_min_grade="C+")
    assert kind == expected_kind
    assert is_grade_passed(grade) == passes_tq

    ws = _workspace(
        _course("CO1001"),
        _course("CO2001", Rule(kind="prerequisite", code="CO1001")),
        grades=(grade,),
    )
    flt = InteractiveFilter(
        min_credits=3,
        max_credits=9,
        allowed_prefixes=("L",),
        enforce_tctl_gate=False,
    )
    ctx = _prepare_solve_context(ws, flt)
    assert ("CO2001" in ctx.eligible_new_codes) == passes_tq
    if not passes_tq:
        assert "CO2001" in ctx.excluded_reasons


def test_lower_grade_improvements_rank_higher_and_can_be_disabled() -> None:
    grades = tuple(
        Grade(code=f"CO100{i}", letter=lt) for i, lt in enumerate(("D", "D+", "C", "C+"), 1)
    )
    bonuses = [_grade_kind(g, retake_min_grade="C+")[1] for g in grades]
    assert bonuses[0] > bonuses[1] > bonuses[2] > bonuses[3]

    ws = _workspace(*(_course(f"CO100{i}") for i in range(1, 5)), grades=grades)
    flt_disabled = InteractiveFilter(
        min_credits=3,
        max_credits=12,
        allowed_prefixes=("L",),
        allow_retake=False,
        enforce_tctl_gate=False,
    )
    ctx_disabled = _prepare_solve_context(ws, flt_disabled)
    assert ctx_disabled.eligible_new_codes == []
    for i in range(1, 5):
        assert f"CO100{i}" in ctx_disabled.excluded_reasons


@pytest.mark.parametrize("assume", [False, True])
def test_active_courses_excluded_and_provisional_prereqs_depend_on_flag(assume: bool) -> None:
    ws = _workspace(
        _course("CO1001"),
        _course("CO1002"),
        _course("CO2001", Rule(kind="prerequisite", code="CO1001")),
        _course("CO2002", Rule(kind="corequisite", code="CO1001")),
        _course("CO2003", Rule(kind="prior", code="CO1001")),
        _course("CO2004", Rule(kind="prerequisite", code="CO1002")),
        active=("CO1001", "CO1002"),
        grades=(Grade(code="CO1002", letter="DT"),),
    )
    flt = InteractiveFilter(
        min_credits=3,
        max_credits=15,
        allowed_prefixes=("L",),
        assume_current_term_passed=assume,
        enforce_tctl_gate=False,
    )
    ctx = _prepare_solve_context(ws, flt)

    assert "CO1001" not in ctx.eligible_new_codes
    assert "CO1001" in ctx.excluded_reasons
    assert "CO2004" in ctx.eligible_new_codes
    assert "CO2003" in ctx.eligible_new_codes  # Active course always satisfies HT (prior)
    assert ("CO2001" in ctx.eligible_new_codes) == assume
    assert ("CO2002" in ctx.eligible_new_codes) == assume
    if assume:
        assert "CO2002" not in ctx.corequisite_pairs


def test_failed_attempt_satisfies_ht_only_and_withdrawn_satisfies_neither() -> None:
    g_fail = Grade(code="CO1001", letter="F", attempted=True)
    g_rt = Grade(code="CO1002", letter="RT")
    assert is_grade_failed(g_fail) and is_grade_attempted(g_fail) and not is_grade_passed(g_fail)
    assert is_grade_withdrawn(g_rt) and not is_grade_attempted(g_rt) and not is_grade_passed(g_rt)

    ws = _workspace(
        _course("CO1001"),
        _course("CO1002"),
        _course("CO2001", Rule(kind="prior", code="CO1001")),
        _course("CO2002", Rule(kind="prerequisite", code="CO1001")),
        _course("CO2003", Rule(kind="prior", code="CO1002")),
        _course("CO2004", Rule(kind="recommended", code="CO9999")),
        _course("CO2006", Rule(kind="prerequisite", code="CO1003")),
        _course("CO2007", Rule(kind="corequisite", code="CO9999")),
        grades=(g_fail, g_rt, Grade(code="CO1003", letter="A")),
    )
    flt = InteractiveFilter(
        min_credits=3,
        max_credits=18,
        allowed_prefixes=("L",),
        exclude_unmet_kn_specialty=False,
        enforce_tctl_gate=False,
    )
    ctx = _prepare_solve_context(ws, flt)

    assert "CO2001" in ctx.eligible_new_codes  # F satisfies HT (prior)
    assert "CO2002" not in ctx.eligible_new_codes  # F does NOT satisfy TQ (prerequisite)
    assert "CO2003" not in ctx.eligible_new_codes  # RT does NOT satisfy HT (prior)
    assert "CO2004" in ctx.eligible_new_codes  # KN (recommended) is non-blocking
    assert "CO2006" in ctx.eligible_new_codes  # External passed course CO1003 unlocks CO2006
    assert "CO2007" not in ctx.eligible_new_codes  # Unsatisfiable SH corequisite is pruned


def test_reciprocal_sh_corequisites_stay_co_schedulable_while_tq_cycle_blocked() -> None:
    ws = _workspace(
        _course("ZZ1003", Rule(kind="prerequisite", code="ZZ1004")),
        _course("ZZ1004", Rule(kind="prerequisite", code="ZZ1003")),
        _course("ZZ1005", Rule(kind="corequisite", code="ZZ1006")),
        _course("ZZ1006", Rule(kind="corequisite", code="ZZ1005")),
        _course("ZZ1009"),
    )
    flt = InteractiveFilter(
        min_credits=3,
        max_credits=12,
        allowed_prefixes=("L",),
        enforce_tctl_gate=False,
    )
    res = solve_interactive(ws, flt)
    excl = {e["code"]: e["reason"] for e in res["excluded"]}
    assert "ZZ1003" in excl
    assert "ZZ1004" in excl
    assert res["clusters"]
    for cl in res["clusters"]:
        picked = {c["code"] for c in cl["added_courses"]}
        assert ("ZZ1005" in picked) == ("ZZ1006" in picked)


def test_confirmed_pass_breaks_historical_prerequisite_cycle() -> None:
    ws = _workspace(
        _course("CO1001", Rule(kind="prerequisite", code="CO1002")),
        _course("CO1002", Rule(kind="prerequisite", code="CO1001")),
        grades=(Grade(code="CO1001", letter="DT"),),
    )
    flt = InteractiveFilter(
        min_credits=3,
        max_credits=6,
        allowed_prefixes=("L",),
        enforce_tctl_gate=False,
    )
    ctx = _prepare_solve_context(ws, flt)
    assert ctx.eligible_new_codes == ["CO1002"]


def test_canonical_term_normalizes_and_rejects_empty() -> None:
    assert canonical_term("261") == "HK261"
    assert canonical_term("hk-262") == "HK262"
    assert canonical_term("20262") == "HK262"
    assert canonical_term("Học kỳ 3 Năm học 2025-2026") == "HK253"
    assert canonical_term("HK_713") == "HK_713"
    with pytest.raises(ValueError, match="empty"):
        canonical_term("   ")


def test_term_boundaries_handle_rooms_standalone_hk3_and_opaque_ids() -> None:
    from hcmut_planner.domain.text import is_summer_term

    assert is_summer_term("Học kỳ 3") is True
    assert is_summer_term("Học kì 3") is True
    assert is_summer_term("Học kỳ 3 Năm học 2025-2026 - Phòng 203") is True
    assert is_summer_term("Phòng 203") is False
    assert is_summer_term("HK_713") is False
    assert is_summer_term("HK262") is False
    assert is_summer_term("HK263_D1") is True
    assert is_summer_term("HK262_D3") is False
    assert is_summer_term("HK_263") is False
    assert canonical_term("HK262 - Phòng 203") == "HK262"
    assert canonical_term("Học kỳ 3 Năm học 2025-2026 - Phòng 203") == "HK253"

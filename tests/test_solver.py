"""Production Layer 3 CP-SAT solver, week-aware conflict, SH coreq, B.2.3 cap & pin tests."""

from __future__ import annotations

import pytest

from hcmut_planner.domain.models import (
    Grade,
    InteractiveFilter,
    Rule,
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
    WorkspaceSlot,
)
from hcmut_planner.planner.solver import solve_interactive


def _course(
    code: str,
    credits: int = 3,
    *,
    mandatory_term: int | None = None,
    groups: tuple[str, ...] = (),
    rules: tuple[Rule, ...] = (),
    canonical_category: str = "",
) -> WorkspaceCourse:
    return WorkspaceCourse(
        code=code,
        name=code,
        credits=credits,
        mandatory_term=mandatory_term,
        groups=groups,
        rules=rules,
        canonical_category=canonical_category,
    )


def _slot(
    start: int,
    end: int | None = None,
    *,
    day: int = 2,
    campus: str = "CS2",
    weeks: tuple[int, ...] = (),
) -> WorkspaceSlot:
    return WorkspaceSlot(
        day=day,
        start=start,
        end=start if end is None else end,
        campus=campus,
        weeks=weeks,
    )


def _section(
    code: str,
    *slots: WorkspaceSlot,
    group: str = "L01",
    subgroup: str = "",
    registered: int | None = 5,
    capacity: int | None = 40,
) -> WorkspaceSection:
    return WorkspaceSection(
        code=code,
        group=group,
        subgroup=subgroup,
        slots=slots,
        registered=registered,
        capacity=capacity,
    )


def _solve(
    courses: tuple[WorkspaceCourse, ...],
    sections: tuple[WorkspaceSection, ...],
    *,
    min_credits: int = 0,
    max_credits: int = 18,
    grades: tuple[Grade, ...] = (),
    registered_d1: dict[str, str] | None = None,
    **flt_kwargs,
) -> dict:
    ws = WorkspaceData(
        term="HK262",
        target_semester=5,
        earned_credits=60,
        detected_prefix="L",
        courses=courses,
        sections=sections,
        grades=grades,
        registered_d1=registered_d1 or {},
    )
    flt_kwargs.setdefault("allowed_prefixes", ("L",))
    flt_kwargs.setdefault("enforce_tctl_gate", False)
    flt_kwargs.setdefault("exclude_full", False)
    flt = InteractiveFilter(min_credits=min_credits, max_credits=max_credits, **flt_kwargs)
    return solve_interactive(ws, flt)


def _cluster_codes(cluster: dict) -> set[str]:
    return {c["code"] for c in cluster["added_courses"]} | {
        c["code"] for c in cluster.get("d1_courses", ())
    }


def _chosen_section_groups(cluster: dict) -> dict[str, str]:
    out: dict[str, str] = {}
    for st in cluster.get("steps", ()):
        if st.get("code") and (st.get("to_group") or st.get("group")):
            out[st["code"]] = st.get("to_group") or st.get("group")
    for items in (cluster.get("day_schedule") or {}).values():
        for it in items:
            if it.get("code") and it.get("group"):
                out.setdefault(it["code"], it["group"])
    return out


def test_atomic_group_and_lab_respect_hard_pins_and_credit_window() -> None:
    lecture = _slot(3, 5)
    conflicting_lab = _slot(3, 4, day=3)
    viable_lab = _slot(6, day=4)
    courses = (
        _course("CO2001", 5, mandatory_term=5),
        _course("CO2002", 5, mandatory_term=5),
        _course("CO2003", 4),
        _course("CO2004", 9, mandatory_term=5),
        _course("CO2005", 3),
    )
    sections = (
        _section("CO2001", lecture, conflicting_lab, group="L01", subgroup="01"),
        _section("CO2001", lecture, viable_lab, group="L01", subgroup="02"),
        _section("CO2002", _slot(4, 5, day=3)),
        _section("CO2003", _slot(4, day=5)),
        _section("CO2004", _slot(4, day=6)),
        _section("CO2005", _slot(5, day=5)),
    )
    result = _solve(
        courses,
        sections,
        min_credits=14,
        max_credits=18,
        pinned_codes=("CO2001", "CO2002"),
    )
    assert result["status"] == "OPTIMAL"
    assert result["clusters"]
    for cl in result["clusters"]:
        assert 14 <= cl["total_credits"] <= 18
        assert {"CO2001", "CO2002"} <= _cluster_codes(cl)
        assert _chosen_section_groups(cl)["CO2001"] == "L01/02"


def test_multi_prefix_filter_and_exact_prefix_boundary_exclusion() -> None:
    courses = (
        _course("LA1001", 3),
        _course("CO2001", 3),
        _course("CO2002", 3),
        _course("CO2003", 3),
        _course("CO2004", 3),
    )
    sections = (
        _section("LA1001", _slot(4), group="TN03"),
        _section("CO2001", _slot(4, day=3), group="CN03"),
        _section("CO2002", _slot(4, day=4), group="CC03"),
        _section("CO2003", _slot(4, day=5), group="L01"),
    )
    result = _solve(
        courses,
        sections,
        min_credits=9,
        max_credits=9,
        allowed_prefixes=("TN", "CN", "CC"),
        pinned_codes=("LA1001", "CO2001", "CO2002"),
    )
    assert result["status"] == "OPTIMAL"
    assert len(result["clusters"]) == 1
    assert set(_chosen_section_groups(result["clusters"][0]).values()) == {"TN03", "CN03", "CC03"}
    excl = {e["code"]: e["reason"] for e in result["excluded"]}
    assert "CO2003" in excl
    assert "CO2004" in excl


def test_capacity_exclude_full_vs_allow_full() -> None:
    courses = (_course("CO2001", 3),)
    sections = (
        _section("CO2001", _slot(4), group="L01", registered=22, capacity=20),
        _section("CO2001", _slot(4), group="L02", registered=5, capacity=20),
        _section("CO2001", _slot(4), group="L03", registered=5, capacity=None),
        _section("CO2001", _slot(4), group="L04", registered=None, capacity=0),
    )
    res_excl = _solve(
        courses,
        sections,
        min_credits=3,
        max_credits=3,
        pinned_codes=("CO2001",),
        exclude_full=True,
    )
    assert res_excl["status"] == "OPTIMAL"
    open_groups = {s["group"] for s in res_excl["course_sections"]["CO2001"]}
    assert open_groups == {"L02", "L03"}

    res_all = _solve(
        courses,
        sections,
        min_credits=3,
        max_credits=3,
        pinned_codes=("CO2001",),
        exclude_full=False,
    )
    assert res_all["status"] == "OPTIMAL"
    all_groups = {s["group"] for s in res_all["course_sections"]["CO2001"]}
    assert all_groups == {"L01", "L02", "L03", "L04"}


@pytest.mark.parametrize(
    ("left_weeks", "right_weeks", "start", "forbid_switch", "feasible", "switches"),
    (
        ((), (2,), 6, False, False, 0),
        ((2,), (), 7, False, True, 1),
        ((1,), (2,), 6, False, True, 0),
        ((1,), (2,), 7, True, True, 0),
        ((2,), (2,), 7, True, False, 0),
        ((53,), (), 7, True, False, 0),
    ),
)
def test_week_aware_inclusive_travel_gap_and_same_day_ban(
    left_weeks: tuple[int, ...],
    right_weeks: tuple[int, ...],
    start: int,
    forbid_switch: bool,
    feasible: bool,
    switches: int,
) -> None:
    result = _solve(
        (_course("CO2001", 3), _course("CO2002", 3)),
        (
            _section("CO2001", _slot(3, 4, campus="CS1", weeks=left_weeks)),
            _section("CO2002", _slot(start, campus="CS2", weeks=right_weeks)),
        ),
        min_credits=6,
        max_credits=6,
        pinned_codes=("CO2001", "CO2002"),
        min_gap_periods=2,
        forbid_same_day_switch=forbid_switch,
    )
    if feasible:
        assert result["status"] == "OPTIMAL"
        assert result["clusters"]
        assert result["clusters"][0]["campus_switches"] == switches
    else:
        assert result["clusters"] == []


@pytest.mark.parametrize(
    ("weeks", "feasible"),
    (
        ((4,), True),
        ((3, 4), False),
        ((), False),
    ),
)
def test_week_aware_inclusive_clash_across_sections(
    weeks: tuple[int, ...],
    feasible: bool,
) -> None:
    first = _slot(3, 5, weeks=(3,))
    second = _slot(5, 6, weeks=weeks)
    result = _solve(
        (_course("ZZ2001", 3), _course("ZZ2002", 3)),
        (_section("ZZ2001", first), _section("ZZ2002", second)),
        min_credits=6,
        max_credits=6,
        pinned_codes=("ZZ2001", "ZZ2002"),
    )
    if feasible:
        assert result["status"] == "OPTIMAL"
        assert result["clusters"]
    else:
        assert result["clusters"] == []


@pytest.mark.parametrize(
    ("weeks", "feasible"),
    (
        ((4,), True),
        ((3, 4), False),
        ((), False),
    ),
)
def test_week_aware_internal_campus_clash_within_atomic_section(
    weeks: tuple[int, ...],
    feasible: bool,
) -> None:
    first = _slot(3, 4, campus="CS1", weeks=(3,))
    second = _slot(6, 7, campus="CS2", weeks=weeks)
    result = _solve(
        (_course("ZZ2001", 3),),
        (_section("ZZ2001", first, second),),
        min_credits=3,
        max_credits=3,
        pinned_codes=("ZZ2001",),
        min_gap_periods=2,
    )
    if feasible:
        assert result["status"] == "OPTIMAL"
        assert result["clusters"]
    else:
        assert result["clusters"] == []


def test_internal_campus_clash_excludes_section_and_makes_pin_infeasible() -> None:
    result = _solve(
        (_course("CO2001", 3),),
        (_section("CO2001", _slot(3, 4, campus="CS1"), _slot(6, campus="CS2")),),
        min_credits=3,
        max_credits=3,
        pinned_codes=("CO2001",),
        min_gap_periods=2,
    )
    assert result["clusters"] == []


def test_unmet_corequisite_must_be_selected_together_and_unavailable_coreq_prunes() -> None:
    courses = (
        _course("CO2001", 3, mandatory_term=5, rules=(Rule(kind="corequisite", code="CO2002"),)),
        _course("CO2002", 3),
    )
    sections = (
        _section("CO2001", _slot(4)),
        _section("CO2002", _slot(4, day=3)),
    )
    res_both = _solve(courses, sections, min_credits=3, max_credits=6)
    assert res_both["clusters"]
    for cl in res_both["clusters"]:
        codes = _cluster_codes(cl)
        if "CO2001" in codes:
            assert "CO2002" in codes

    res_three = _solve(courses, sections, min_credits=3, max_credits=3)
    assert res_three["clusters"]
    assert all(_cluster_codes(cl) == {"CO2002"} for cl in res_three["clusters"])

    # Unavailable (full) coreq prunes dependent course transitively
    res_pruned = _solve(
        (
            _course("CO2001", 3, rules=(Rule(kind="corequisite", code="CO2002"),)),
            _course("CO2002", 3, rules=(Rule(kind="corequisite", code="CO2003"),)),
            _course("CO2003", 3),
        ),
        (
            _section("CO2001", _slot(4)),
            _section("CO2002", _slot(5)),
            _section("CO2003", _slot(6), registered=20, capacity=20),
        ),
        min_credits=3,
        max_credits=9,
        pinned_codes=("CO2001",),
        exclude_full=True,
    )
    assert res_pruned["clusters"] == []
    excl = {e["code"] for e in res_pruned["excluded"]}
    assert {"CO2001", "CO2002", "CO2003"} <= excl


def test_b23_management_elective_cap_allows_at_most_one_course() -> None:
    courses = (
        _course("IM1013", 3, groups=("B.2.3",), canonical_category="management"),
        _course("IM1023", 3, groups=("B.2.3",), canonical_category="management"),
        _course("IM1025", 3, groups=("B.2.3",), canonical_category="management"),
    )
    sections = (
        _section("IM1013", _slot(2, 4, day=2)),
        _section("IM1023", _slot(2, 4, day=3)),
        _section("IM1025", _slot(2, 4, day=4)),
    )
    res = _solve(courses, sections, min_credits=3, max_credits=9)
    assert res["status"] == "OPTIMAL"
    assert res["clusters"]
    for cl in res["clusters"]:
        b23_picked = _cluster_codes(cl) & {"IM1013", "IM1023", "IM1025"}
        assert len(b23_picked) <= 1


def test_no_plan_when_minimum_credits_cannot_be_met() -> None:
    result = _solve(
        (_course("CO2001", 3),),
        (_section("CO2001", _slot(4)),),
        min_credits=4,
        max_credits=6,
    )
    assert result["status"] == "INFEASIBLE"
    assert result["clusters"] == []


def test_distinct_clusters_enumerated_within_credit_bounds() -> None:
    result = _solve(
        (_course("ZZ2001", 2), _course("ZZ2002", 2)),
        (
            _section("ZZ2001", _slot(4), group="L01"),
            _section("ZZ2001", _slot(5), group="L02"),
            _section("ZZ2002", _slot(4, day=3), group="L01"),
        ),
        min_credits=2,
        max_credits=4,
    )
    assert result["status"] == "OPTIMAL"
    combos = {frozenset(_cluster_codes(cl)) for cl in result["clusters"]}
    assert combos == {
        frozenset({"ZZ2001", "ZZ2002"}),
        frozenset({"ZZ2001"}),
        frozenset({"ZZ2002"}),
    }

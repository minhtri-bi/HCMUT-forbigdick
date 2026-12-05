import pytest
from ortools.sat.python import cp_model

from hcmut_planner import solver
from hcmut_planner.models import (
    Audit,
    Candidate,
    Course,
    CreditRange,
    Plan,
    Profile,
    Section,
    Slot,
    Snapshot,
)


def _candidate(code, credits=3, *, tier=2, block=None, mandatory_term=None, **attrs):
    return Candidate(
        course=Course(
            code=code, name=code, credits=credits, block=block, mandatory_term=mandatory_term
        ),
        tier=tier,
        **attrs,
    )


def _slot(start, end=None, *, day=2, campus="ONLINE", weeks=()):
    return Slot(day=day, start=start, end=start if end is None else end, campus=campus, weeks=weeks)


def _section(code, *slots, group="L01", subgroup="", registered=5, capacity=20):
    return Section(
        code=code,
        group=group,
        subgroup=subgroup,
        slots=slots,
        registered=registered,
        capacity=capacity,
    )


def _run(candidates, sections, *, window=(0, 18), remaining=None, excluded=None, **settings):
    snapshot = Snapshot(
        schema_version=1,
        term="TERM5",
        courses=tuple(candidate.course for candidate in candidates),
        sections=sections,
        grades=(),
        active=(),
        blocks=remaining or {},
    )
    settings.setdefault("offering_term", snapshot.term)
    profile = Profile(credits=CreditRange(min=window[0], max=window[1]), **settings)
    audit = Audit(candidates=candidates, remaining=remaining or {}, excluded=excluded or {})
    return solver.solve(snapshot, profile, audit)


def _codes(plan: Plan) -> set[str]:
    return {section.code for section in plan.sections}


def test_atomic_group_and_lab_respect_hard_pins_and_credit_window():
    lecture = _slot(3, 5)
    conflicting_lab = _slot(3, 4, day=3)
    viable_lab = _slot(6, day=4)
    candidates = (
        _candidate("CO2001", 5, tier=1, hard=True),
        _candidate("CO2002", 5, tier=1, hard=True),
        _candidate("CO2003", 4),
        _candidate("CO2004", 9, tier=1),
        _candidate("CO2005", 3),
    )
    sections = (
        _section("CO2001", lecture, conflicting_lab, subgroup="01"),
        _section("CO2001", lecture, viable_lab, subgroup="02"),
        _section("CO2002", _slot(4, 5, day=3)),
        _section("CO2003", _slot(4, day=5)),
        _section("CO2004", _slot(4, day=6)),
        _section("CO2005", _slot(5, day=5)),
    )
    result = _run(candidates, sections, window=(14, 18))

    assert result.status == "OPTIMAL"
    assert [plan.credits for plan in result.plans] == [17, 14]
    for plan in result.plans:
        assert {"CO2001", "CO2002"} <= _codes(plan)
        assert [section for section in plan.sections if section.code == "CO2001"] == [sections[1]]


@pytest.mark.parametrize("tier", (1, 2))
def test_one_higher_tier_beats_all_lower_tier_credits_bonuses_and_soft_scores(tier):
    high = _candidate("CO2100", 6, tier=tier, bonus=-1_000_000)
    low = tuple(_candidate(f"CO210{i}", 2, tier=tier + 1, bonus=1_000_000) for i in range(1, 4))
    costly = _section("CO2100", _slot(1, campus="CS1"), _slot(10, campus="CS2"), registered=20)
    sections = (
        costly,
        *(_section(c.course.code, _slot(6, day=day)) for day, c in enumerate(low, 3)),
    )
    result = _run((high, *low), sections, window=(6, 6), same_day_switch_penalty=1000)

    assert [_codes(plan) for plan in result.plans] == [{"CO2100"}, {"CO2101", "CO2102", "CO2103"}]
    assert all(plan.optimal for plan in result.plans)


def test_lower_tier_counts_break_ties_before_bonus_within_higher_tier():
    result = _run(
        (
            _candidate("CO2201", 4, tier=1, bonus=1_000_000),
            _candidate("CO2202", 4, tier=1),
            _candidate("CO2203", 2, tier=2),
        ),
        (
            _section("CO2201", _slot(6)),
            _section("CO2202", _slot(6, day=3)),
            _section("CO2203", _slot(6)),
        ),
        window=(4, 6),
    )
    assert _codes(result.plans[0]) == {"CO2202", "CO2203"}


def test_grade_and_credit_bonuses_order_otherwise_equal_plans():
    result = _run(
        (
            _candidate("CO2301", 3, tier=3, improvement=True, bonus=10),
            _candidate("CO2302", 3, tier=3, improvement=True),
            _candidate("CO2303", 4, tier=3, improvement=True, bonus=10),
        ),
        tuple(_section(f"CO230{i}", _slot(5)) for i in range(1, 4)),
        window=(3, 4),
    )
    assert [_codes(plan) for plan in result.plans] == [{"CO2303"}, {"CO2301"}, {"CO2302"}]


def test_optional_and_config_prefix_overrides_replace_global_regex():
    candidates = (
        _candidate("LA1001", hard=True, prefixes=("TN",)),
        _candidate("CO2001", hard=True),
        _candidate("CO2002", hard=True),
        _candidate("CO2003"),
        _candidate("CO2004"),
    )
    result = _run(
        candidates,
        (
            _section("LA1001", _slot(4), group="TN03"),
            _section("LA1001", _slot(4), group="CC01"),
            _section("CO2001", _slot(4, day=3), group="CN03"),
            _section("CO2002", _slot(4, day=4), group="CC03"),
            _section("CO2003", _slot(4, day=5), group="L01"),
        ),
        window=(9, 9),
        custom_regex=r"^CC\d{2}$",
        per_course_prefix_override={"LA1001": ("L",), "CO2001": ("CN",)},
        excluded={"CO2005": "Prerequisite not met."},
    )
    assert {section.group for section in result.plans[0].sections} == {"TN03", "CN03", "CC03"}
    assert len(result.plans) == 1
    assert "prefix or regex" in result.excluded["CO2003"]
    assert "No section" in result.excluded["CO2004"]
    assert result.excluded["CO2005"] == "Prerequisite not met."


@pytest.mark.parametrize("policy", ("warn_and_penalize", "exclude_full", "ignore"))
def test_capacity_filters_scores_and_reports_only_what_is_known(policy):
    result = _run(
        (_candidate("CO2001", hard=True),),
        (
            _section("CO2001", _slot(4), group="L01", registered=22),
            _section("CO2001", _slot(4), group="L02"),
            _section("CO2001", _slot(4), group="L03", capacity=None),
            _section("CO2001", _slot(4), group="L04", registered=None, capacity=0),
        ),
        capacity_policy=policy,
    )
    groups = [plan.sections[0].group for plan in result.plans]
    warnings = {plan.sections[0].group: " ".join(plan.warnings) for plan in result.plans}
    if policy == "warn_and_penalize":
        assert set(groups[:2]) == {"L02", "L03"}
        assert set(groups[2:]) == {"L01", "L04"}
        assert "full" in warnings["L01"] and "full" in warnings["L04"]
    elif policy == "exclude_full":
        assert set(groups) == {"L02", "L03"}
    else:
        assert set(groups) == {"L01", "L02", "L03", "L04"}
    if policy == "ignore":
        assert not any(warnings.values())
    else:
        assert "unknown" in warnings["L03"]
        assert not warnings["L02"]


def test_idle_periods_and_early_start_break_secondary_ties():
    result = _run(
        (_candidate("CO2001", hard=True), _candidate("CO2002", hard=True)),
        (
            _section("CO2001", _slot(5)),
            _section("CO2002", _slot(1), group="L01"),
            _section("CO2002", _slot(9), group="L02"),
            _section("CO2002", _slot(6), group="L03"),
        ),
    )
    assert [plan.sections[1].group for plan in result.plans] == ["L03", "L02", "L01"]


@pytest.mark.parametrize(
    ("mode", "left_weeks", "right_weeks", "start", "forbid_switch", "feasible", "switches"),
    (
        ("collapsed_week", (1,), (2,), 6, False, False, 0),
        ("collapsed_week", (1,), (2,), 7, False, True, 1),
        ("week_aware", (), (2,), 6, False, False, 0),
        ("week_aware", (2,), (), 7, False, True, 1),
        ("week_aware", (1,), (2,), 6, False, True, 0),
        ("week_aware", (1,), (2,), 7, True, True, 0),
        ("week_aware", (2,), (2,), 7, True, False, 0),
        ("week_aware", (53,), (), 7, True, False, 0),
    ),
)
def test_inclusive_travel_gap_and_same_day_ban(
    mode, left_weeks, right_weeks, start, forbid_switch, feasible, switches
):
    result = _run(
        (_candidate("CO2001", hard=True), _candidate("CO2002", hard=True)),
        (
            _section("CO2001", _slot(3, 4, campus="CS1", weeks=left_weeks)),
            _section("CO2002", _slot(start, campus="CS2", weeks=right_weeks)),
        ),
        conflict_mode=mode,
        forbid_same_day_switch=forbid_switch,
    )
    if feasible:
        assert result.status == "OPTIMAL"
        assert result.plans[0].switches == switches
    else:
        assert result.status == "INFEASIBLE"
        assert not result.plans


@pytest.mark.parametrize(
    ("mode", "weeks", "feasible"),
    (
        ("collapsed_week", (4,), False),
        ("week_aware", (4,), True),
        ("week_aware", (3, 4), False),
        ("week_aware", (), False),
    ),
)
@pytest.mark.parametrize("internal", (False, True))
def test_inclusive_clash_across_or_within_atomic_sections(mode, weeks, feasible, internal):
    first = _slot(3, 5, weeks=(3,))
    second = _slot(5, 6, weeks=weeks)
    candidates = (_candidate("CO2001", hard=True),)
    if internal:
        sections = (_section("CO2001", first, second),)
    else:
        candidates += (_candidate("CO2002", hard=True),)
        sections = (_section("CO2001", first), _section("CO2002", second))
    result = _run(candidates, sections, conflict_mode=mode)

    if feasible:
        assert result.status == "OPTIMAL"
        assert result.plans[0].sections == sections
    else:
        assert result.status == "INFEASIBLE"
        assert not result.plans
        if internal:
            assert "overlapping meetings" in result.excluded["CO2001"]


def test_internal_campus_clash_excludes_a_hard_pin():
    result = _run(
        (_candidate("CO2001", hard=True),),
        (_section("CO2001", _slot(3, 4, campus="CS1"), _slot(6, campus="CS2")),),
    )
    assert result.status == "INFEASIBLE"
    assert not result.plans
    assert "campus travel conflict" in result.excluded["CO2001"]


def test_switch_flags_count_weekdays_not_pairs_or_weeks_and_warn_about_unknown():
    result = _run(
        (_candidate("CO2001", hard=True, warnings=("Provisional prerequisite CO2000.",)),),
        (
            _section(
                "CO2001",
                _slot(3, 4, campus="CS1"),
                _slot(7, 8, campus="CS2", weeks=(1, 1, 2)),
                _slot(11, 12, campus="CS1"),
                _slot(3, day=3, campus="CS1", weeks=(1,)),
                _slot(7, day=3, campus="CS2", weeks=(2,)),
                _slot(3, day=4, campus="UNKNOWN"),
                _slot(4, day=4, campus="CS2"),
                _slot(5, day=4),
            ),
        ),
        conflict_mode="week_aware",
        same_day_switch_penalty=0,
    )
    plan = result.plans[0]
    assert plan.switches == 1
    assert any(
        "unknown campus" in warning and "not verified" in warning for warning in plan.warnings
    )
    assert "Provisional prerequisite CO2000." in plan.warnings


@pytest.mark.parametrize("switch_penalty", (0, 40))
def test_secondary_prefers_no_switch_or_idle_gap_in_a_shared_week(switch_penalty):
    result = _run(
        (_candidate("CO2001", hard=True), _candidate("CO2002", hard=True)),
        (
            _section("CO2001", _slot(3, campus="CS1", weeks=(1,))),
            _section("CO2002", _slot(7, campus="CS2", weeks=(1,)), group="L01"),
            _section("CO2002", _slot(7, campus="CS2", weeks=(2,)), group="L02"),
        ),
        conflict_mode="week_aware",
        same_day_switch_penalty=switch_penalty,
    )
    assert [(plan.sections[1].group, plan.switches) for plan in result.plans] == [
        ("L02", 0),
        ("L01", 1),
    ]


def test_unmet_corequisite_must_be_selected_even_if_it_costs_a_lower_tier():
    candidates = (_candidate("CO2001", tier=1, coreqs=("CO2002",)), _candidate("CO2002", tier=3))
    sections = (_section("CO2001", _slot(4)), _section("CO2002", _slot(4, day=3)))
    assert _codes(_run(candidates, sections, window=(3, 6)).plans[0]) == {"CO2001", "CO2002"}
    assert [_codes(plan) for plan in _run(candidates, sections, window=(3, 3)).plans] == [
        {"CO2002"}
    ]


def test_unavailable_corequisite_prunes_dependants_transitively_and_fails_hard_pin():
    result = _run(
        (
            _candidate("CO2001", hard=True, coreqs=("CO2002",)),
            _candidate("CO2002", coreqs=("CO2003",)),
            _candidate("CO2003"),
        ),
        (
            _section("CO2001", _slot(4)),
            _section("CO2002", _slot(5)),
            _section("CO2003", _slot(6), registered=20),
        ),
        capacity_policy="exclude_full",
    )
    assert result.status == "INFEASIBLE"
    assert not result.plans
    assert "CO2002" in result.excluded["CO2001"]
    assert "CO2003" in result.excluded["CO2002"]
    assert "full" in result.excluded["CO2003"]


def test_elective_cap_allows_one_closing_course_but_not_after_fulfilment():
    result = _run(
        tuple(
            _candidate(f"CO200{i}", credits, block="E") for i, credits in enumerate((8, 2, 2, 3), 1)
        ),
        tuple(_section(f"CO200{i}", _slot(4, day=i + 1)) for i in range(1, 5)),
        remaining={"E": 3},
        top_k=20,
    )
    combinations = {frozenset(_codes(plan)) for plan in result.plans}
    assert frozenset(("CO2001", "CO2002")) in combinations
    assert frozenset(("CO2002", "CO2003")) in combinations
    assert frozenset(("CO2002", "CO2004")) in combinations
    assert frozenset(("CO2001", "CO2004")) not in combinations
    assert all(len(codes) <= 2 for codes in combinations)


@pytest.mark.parametrize("remaining", (0, 3))
def test_mandatory_new_credits_fill_block_while_improvements_dont_count(remaining):
    result = _run(
        (
            _candidate("CO2001", 3, tier=1, mandatory_term=5, block="E"),
            _candidate("CO2002", 3, tier=3, improvement=True, block="E"),
            _candidate("CO2003", 3, block="E"),
        ),
        tuple(_section(f"CO200{i}", _slot(4, day=i + 1)) for i in range(1, 4)),
        remaining={"E": remaining},
        top_k=20,
    )
    assert _codes(result.plans[0]) == {"CO2001", "CO2002"}
    assert result.plans[0].credits == 6
    if remaining == 0:
        assert "fulfilled" in result.excluded["CO2003"]
        assert all("CO2003" not in _codes(plan) for plan in result.plans)
    else:
        assert {"CO2002", "CO2003"} in [_codes(plan) for plan in result.plans]
        assert all(not {"CO2001", "CO2003"} <= _codes(plan) for plan in result.plans)


def test_top_k_exhaustion_includes_all_distinct_assignments_and_empty_plan():
    result = _run(
        (_candidate("CO2001", 2), _candidate("CO2002", 2)),
        (
            _section("CO2001", _slot(4), group="L01"),
            _section("CO2001", _slot(5), group="L02"),
            _section("CO2002", _slot(4, day=3)),
        ),
        top_k=10,
    )
    a, b, c = ("CO2001", "L01"), ("CO2001", "L02"), ("CO2002", "L01")
    assignments = {tuple((s.code, s.group) for s in plan.sections) for plan in result.plans}
    assert assignments == {(), (a,), (b,), (c,), (a, c), (b, c)}
    assert result.status == "OPTIMAL"
    assert [plan.credits for plan in result.plans] == [4, 4, 2, 2, 2, 0]
    assert all(plan.optimal for plan in result.plans)


def test_exact_cut_leaves_strict_supersets_feasible():
    model = cp_model.CpModel()
    a, b = model.new_bool_var("a"), model.new_bool_var("b")
    model.add(a == 1)
    solver._exclude_assignment(model, (a, b), (True, False))
    engine = cp_model.CpSolver()
    engine.parameters.num_search_workers = 1
    assert engine.solve(model) == cp_model.OPTIMAL
    assert engine.boolean_value(a) and engine.boolean_value(b)

    solver._exclude_assignment(model, (a, b), (True, True))
    assert engine.solve(model) == cp_model.INFEASIBLE


def test_no_plan_when_minimum_credits_cannot_be_met():
    result = _run((_candidate("CO2001"),), (_section("CO2001", _slot(4)),), window=(4, 6))
    assert result.status == "INFEASIBLE"
    assert not result.plans


def test_time_limit_after_first_tier_preserves_one_feasible_but_unranked_plan(monkeypatch):
    clock = iter((0.0, 0.0, 30.0))
    monkeypatch.setattr(solver, "monotonic", lambda: next(clock))
    result = _run(
        (_candidate("CO2001", tier=1, hard=True), _candidate("CO2002")),
        (_section("CO2001", _slot(4)), _section("CO2002", _slot(5))),
    )
    assert result.status == "TIME_LIMIT"
    assert len(result.plans) == 1
    assert "CO2001" in _codes(result.plans[0])
    assert not result.plans[0].optimal
    assert any("rank is not proved" in warning for warning in result.plans[0].warnings)


def test_time_limit_without_incumbent_is_not_infeasible(monkeypatch):
    clock = iter((0.0, 30.0))
    monkeypatch.setattr(solver, "monotonic", lambda: next(clock))
    result = _run((_candidate("CO2001"),), (_section("CO2001", _slot(4)),))
    assert result.status == "TIME_LIMIT"
    assert not result.plans


def test_mismatched_offering_term_is_refused():
    with pytest.raises(ValueError, match="Snapshot term"):
        _run((), (), offering_term="TERM6")

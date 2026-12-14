"""Exercise the public solver and the paths that can change a summer assignment."""

import pytest
from pydantic import ValidationError

from hcmut_planner.domain.models import (
    Grade,
    InteractiveFilter,
    PublicSectionSeat,
    Rule,
    SeatSnapshotEvent,
    SeatWatchRule,
    SmartRubricWatchConfig,
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
    WorkspaceSlot,
)
from hcmut_planner.domain.schedule import Campus
from hcmut_planner.planner.repair import repair_plan
from hcmut_planner.planner.rubric import _extract_plan_course_groups
from hcmut_planner.planner.solver import solve_interactive
from hcmut_planner.planner.upgrade_radar import (
    discover_rubric_upgrade_targets,
    evaluate_seat_event_for_session,
)
from hcmut_planner.planner.variants import enumerate_cluster_variants
from hcmut_planner.rules.term_policy import effective_filter, term_policy

A, B, C = "EE2011", "ME2013", "CH2015"


def section(code, group, *, campus: Campus = "CS2", day=2, week=1, start=1, billed=3):
    return WorkspaceSection(
        code=code,
        group=group,
        registered=5,
        capacity=60,
        offering_type="lecture",
        billable_credits=billed,
        slots=(WorkspaceSlot(day=day, start=start, end=start + 2, weeks=(week,), campus=campus),),
    )


def summer_workspace(*, demand=False, program="CQ"):
    courses = (
        WorkspaceCourse(code=A, name="Mạch điện", credits=3, mandatory_term=4),
        WorkspaceCourse(code=B, name="Cơ học", credits=3, mandatory_term=4),
        WorkspaceCourse(
            code=C,
            name="Hóa kỹ thuật",
            credits=3,
            mandatory_term=5,
            rules=(Rule(kind="prerequisite", code=A), Rule(kind="prior", code=B)),
        ),
    )
    return WorkspaceData(
        term="HK263",
        active_term="HK262",
        dot_dk_name="HK263_D1",
        earned_credits=60,
        billing_program=program,
        detected_prefix="L",
        courses=courses,
        offering_states={A: "demand", B: "demand"} if demand else {A: "scheduled", B: "scheduled"},
        demand_groups={A: ("N12-",), B: ("N2--",)} if demand else {},
        sections=()
        if demand
        else (section(A, "L01", campus="CS1"), section(A, "L02"), section(B, "L01", week=2)),
    )


def options(**kwargs):
    return InteractiveFilter(min_credits=0, max_credits=8, allowed_prefixes=("L",), **kwargs)


@pytest.mark.parametrize("term", ["HK263_D1", "HK263_D2", "HK263_HC", "HK263_BS", "20263", "HK253"])
def test_registration_term_selects_summer_not_active_or_round(term):
    ws = WorkspaceData(term=term, active_term="HK262", dot_dk_name="D1")
    normalized = effective_filter(ws, InteractiveFilter(budget_vnd=0))
    assert (normalized.min_credits, normalized.max_credits, normalized.budget_vnd) == (0, 8, 0)
    assert term_policy(term).credit_floor == 0


@pytest.mark.parametrize(
    ("term", "kind"),
    [("HK262_D3", "standard"), ("HK271", "standard"), ("HK_263", "unknown"), ("", "unknown")],
)
def test_do_not_leak_summer_into_main_or_opaque_term(term, kind):
    ws = WorkspaceData(term=term, active_term="HK263", dot_dk_name="D3")
    assert term_policy(term).kind == kind
    assert effective_filter(ws, InteractiveFilter(budget_vnd=1)) == InteractiveFilter()


@pytest.mark.parametrize("bad", [-1, 0.1, True, "5000000", 1_000_000_001])
def test_reject_invalid_budget(bad):
    with pytest.raises(ValidationError):
        InteractiveFilter(budget_vnd=bad)


def test_two_campuses_same_hours_alternating_weeks_d1_and_exact_limit():
    ws = summer_workspace().model_copy(update={"registered_d1": {B: "L01"}})
    flt = options(pinned_codes=(A,), budget_vnd=7_800_000)
    plan = solve_interactive(ws, flt)["clusters"][0]
    assert _extract_plan_course_groups(plan) == {A: "L02", B: "L01"}
    assert plan["tuition"]["upper_bound"] == 7_800_000
    assert plan["term_new_credits"] == 6 and plan["unlocked_codes"] == [C]
    assert plan["peak_weekly_periods"] == plan["longest_period_run"] == 3
    assert not plan["credit_floor_warning"]
    for amount in (7_799_999, 3_899_999, 0):
        result = solve_interactive(ws, flt.model_copy(update={"budget_vnd": amount}))
        assert not result["clusters"] and result["budget_issue"] == "over"
    overlapping = ws.model_copy(update={"sections": (*ws.sections[:2], section(B, "L01"))})
    assert not solve_interactive(overlapping, flt)["clusters"]


def test_same_geometry_different_price_reprice_variants_repair_and_radar():
    ws = summer_workspace().model_copy(
        update={"sections": (section(A, "L01", billed=4), section(A, "L02"))}
    )
    flt = options(pinned_codes=(A,))
    base = solve_interactive(ws, flt)["clusters"][0]
    assert _extract_plan_course_groups(base) == {A: "L02"}
    variants = enumerate_cluster_variants(ws, flt, base)
    assert {v["tuition"]["upper_bound"] for v in variants} == {3_900_000, 5_200_000}
    [preview] = repair_plan(ws, flt, base, code=A, target_group="L01")
    assert preview["tuition"]["upper_bound"] == 5_200_000
    limited = flt.model_copy(update={"budget_vnd": 3_900_000})
    assert not repair_plan(ws, limited, base, code=A, target_group="L01")
    assert [
        _extract_plan_course_groups(v) for v in enumerate_cluster_variants(ws, limited, base)
    ] == [{A: "L02"}]

    def targets(filters):
        return [
            o.target_group
            for o in discover_rubric_upgrade_targets(
                ws,
                filters,
                base,
                include_open_sections=True,
                min_score_gain=0,
            )
        ]

    assert targets(flt) == ["L01"] and not targets(limited)
    event = SeatSnapshotEvent(
        course_code=A,
        term=ws.term,
        sections=(
            PublicSectionSeat(
                course_code=A,
                group="L01",
                registered=9,
                capacity=60,
                slots=ws.sections[0].slots,
            ),
        ),
    )

    def explicit(budget):
        return evaluate_seat_event_for_session(
            event,
            workspace=ws,
            flt=options(budget_vnd=budget),
            baseline_cluster=base,
            explicit_rules=[SeatWatchRule(rule_id="watch", course_code=A)],
            smart_config=SmartRubricWatchConfig(),
        )

    assert explicit(5_200_000) and not explicit(5_199_999)


def test_demand_is_academic_only_and_uses_worst_case_price():
    ws = summer_workspace(demand=True)
    result = solve_interactive(ws, options())
    assert result["planning_state"] == "demand" and not result["clusters"]
    plans = {frozenset(c["code"] for c in p["courses"]): p for p in result["demand_plans"]}
    pair = plans[frozenset((A, B))]
    assert pair["unlocked_codes"] == [C] and pair["term_new_credits"] == 6
    assert not plans[frozenset((A,))]["unlocked_codes"]
    assert not plans[frozenset((B,))]["unlocked_codes"]
    assert not ({"day_schedule", "steps", "selection_id"} & pair.keys())
    assert (pair["tuition"]["lower_bound"], pair["tuition"]["upper_bound"]) == (
        7_800_000,
        8_910_000,
    )
    for amount, fits in ((8_910_000, True), (8_909_999, False)):
        constrained = solve_interactive(ws, options(budget_vnd=amount, pinned_codes=(A, B)))
        assert bool(constrained["demand_plans"]) is fits
    partner = ws.courses[0].model_copy(update={"rules": (Rule(kind="corequisite", code=B),)})
    needs_b = ws.model_copy(update={"courses": (partner, *ws.courses[1:])})
    assert not solve_interactive(needs_b, options(pinned_codes=(A,), excluded_codes=(B,)))[
        "demand_plans"
    ]


def test_tba_failed_and_empty_are_not_demand_or_free_time():
    ws = summer_workspace()
    pending = ws.sections[-1].model_copy(update={"has_tba": True})
    for state in ("tba", "failed", "empty"):
        sections = (pending,) if state == "tba" else ()
        unavailable = ws.model_copy(update={"sections": sections, "offering_states": {B: state}})
        res = solve_interactive(unavailable, options())
        assert res["planning_state"] == "unavailable"
        assert not res["clusters"] and not res["demand_plans"]
    partial = ws.model_copy(
        update={
            "sections": (ws.sections[1], pending),
            "offering_states": {A: "scheduled", B: "tba"},
        }
    )
    result = solve_interactive(partial, options())
    assert result["planning_state"] == "partial"
    assert [_extract_plan_course_groups(p) for p in result["clusters"]] == [{A: "L02"}]


def test_d1_without_a_complete_section_cannot_be_kept_as_free_time():
    ws = summer_workspace().model_copy(
        update={
            "sections": (section(A, "L02"), section(B, "L01").model_copy(update={"has_tba": True})),
            "offering_states": {A: "scheduled", B: "tba"},
            "registered_d1": {B: "L01"},
        }
    )
    result = solve_interactive(ws, options(budget_vnd=7_800_000, allow_d1_edits=True))
    assert not result["clusters"]
    assert any(B in error for error in result["pin_errors"])


def test_d1_demand_is_budgeted_and_becomes_a_course_pin_not_a_fake_group():
    ws = summer_workspace(demand=True).model_copy(update={"registered_d1": {A: "N12-"}})
    result = solve_interactive(ws, options())
    assert result["demand_plans"] and not result["clusters"]
    for plan in result["demand_plans"]:
        assert A in {c["code"] for c in plan["courses"]}
        assert plan["tuition"]["upper_bound"] >= 5_010_000
    assert not solve_interactive(ws, options(budget_vnd=5_009_999))["demand_plans"]

    scheduled = summer_workspace().model_copy(
        update={"registered_d1": ws.registered_d1, "demand_groups": ws.demand_groups}
    )
    result = solve_interactive(scheduled, options(allow_d1_edits=False, budget_vnd=3_900_000))
    assert result["summary"]["d1_count"] == 0
    assert [_extract_plan_course_groups(p) for p in result["clusters"]] == [{A: "L02"}]


def test_unpriced_course_and_over_cap_d1_never_pass_a_hard_limit():
    ws = summer_workspace(program="").model_copy(update={"registered_d1": {A: "L01"}})
    unbounded = solve_interactive(ws, options())["clusters"][0]
    assert unbounded["tuition"]["status"] == "unknown"
    limited = solve_interactive(ws, options(budget_vnd=100_000_000))
    assert limited["budget_issue"] == "unknown" and not limited["clusters"]
    over = ws.model_copy(
        update={
            "registered_d1": {A: "L01", B: "L01", C: "L01"},
            "sections": (*ws.sections, section(C, "L01", day=4)),
        }
    )
    blocked = solve_interactive(over, InteractiveFilter())
    assert not blocked["clusters"] and any("9 TC" in e for e in blocked["pin_errors"])


@pytest.mark.parametrize(("letter", "earned"), [("C", 0), ("F", 3)])
def test_repeating_a_passed_course_still_costs_money_but_never_earns_twice(letter, earned):
    ws = summer_workspace().model_copy(
        update={"grades": (Grade(code=A, letter=letter),), "sections": (section(A, "L02"),)}
    )
    plan = solve_interactive(ws, options(pinned_codes=(A,)))["clusters"][0]
    assert plan["total_credits"] == 3 and plan["term_new_credits"] == earned
    assert plan["tuition"]["upper_bound"] == 3_900_000

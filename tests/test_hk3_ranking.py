"""Keep the main-term horizon and measure summer progress on real course sets."""

import pytest
from test_hk3 import A, B, C, options, section, summer_workspace

from hcmut_planner.catalog.store import load_hcmut_catalog
from hcmut_planner.domain.models import InteractiveFilter, WorkspaceCourse
from hcmut_planner.planner.rubric import _extract_plan_course_groups
from hcmut_planner.planner.solver import solve_interactive
from hcmut_planner.rules.academic import PLAN_RANKING_WEIGHTS, effective_plan_ranking_weights
from hcmut_planner.rules.registration_profile import infer_student_registration_profile
from hcmut_planner.rules.standing import evaluate_standing


def test_catalog_summer_presets_preserve_curriculum_horizon():
    catalog = load_hcmut_catalog()
    faculties = catalog["faculties"]
    majors = [major for faculty in faculties for major in faculty["majors"]]
    ids = {pid for major in majors for pid in major["program_ids"]}
    assert len(faculties) >= 13 and len(majors) >= 68 and len(ids) >= 318
    assert ids == catalog["programs"].keys()
    horizons = set()
    for pid in ids:
        program = catalog["programs"][pid]
        profile = infer_student_registration_profile(
            program=program,
            courses_by_code={},
            assessments={},
            standing=evaluate_standing(50, 12),
            curriculum_health={"total_credits_required": program["total_credits"]},
            earned_codes=set(),
            active_codes=set(),
            failed_codes=set(),
            improvable={},
            registered_d1={},
            section_groups=(),
            term="HK263",
            active_term="HK262",
            student_class="DD24K01",
            program_name=program["major"],
        )
        progress = profile["progress_summary"]
        assert progress["current_semester"] == progress["effective_semester"] == 6, pid
        horizons.add(progress["total_terms"])
        for preset in (profile["recommended_preset"], *profile["alternative_presets"]):
            patch = preset["filter_patch"]
            assert patch["min_credits"] == 0 and 0 < patch["max_credits"] <= 8, pid
    assert {8, 10} <= horizons


@pytest.mark.parametrize(
    ("track", "prefix"),
    [
        ("CQ", "L"),
        ("CTTA", "CC"),
        ("DHNB", "A"),
        ("CNTN", "TN"),
        ("CTTT", "TT"),
        ("CTQT", "CN"),
        ("PFIEV", "VP"),
        ("SN", "K"),
    ],
)
def test_summer_academic_track_does_not_invent_a_billing_program(track, prefix):
    ws = summer_workspace(program="").model_copy(
        update={
            "detected_prefix": prefix,
            "program_name": track,
            "sections": (section(A, prefix + "01"), section(A, prefix + "Q01")),
        }
    )
    res = solve_interactive(ws, InteractiveFilter(allowed_prefixes=(prefix,), pinned_codes=(A,)))
    plan = res["clusters"][0]
    assert _extract_plan_course_groups(plan) == {A: prefix + "01"}
    if track in {"CNTN", "PFIEV", "SN"}:
        assert plan["tuition"]["upper_bound"] is None
    assert sum(m["max_score"] for m in plan["rubric_breakdown"]) == 100
    assert {m["key"]: m["max_score"] for m in plan["rubric_breakdown"]} == {
        m["key"]: m["max_score"] for m in res["plan_ranking_rubric"]
    }


def test_balanced_summer_reweights_real_workload_only():
    for mode, weights in PLAN_RANKING_WEIGHTS.items():
        assert effective_plan_ranking_weights(mode) == weights
        for d1 in (False, True):
            for pending in (False, True):
                summer = effective_plan_ranking_weights(
                    mode, has_d1=d1, has_zero_credit_pending=pending, is_summer=True
                )
                assert sum(summer.values()) == 100
                assert bool(summer["d1_stability"]) == d1
                assert bool(summer["zero_credit_compliance"]) == pending
    ws = summer_workspace()

    def workload(week):
        candidate = ws.model_copy(
            update={"sections": (section(A, "L01"), section(B, "L01", week=week, start=4))}
        )
        plan = solve_interactive(candidate, options(pinned_codes=(A, B)))["clusters"][0]
        score = next(x["score"] for x in plan["rubric_breakdown"] if x["key"] == "workload_balance")
        return plan["longest_period_run"], score

    together, heavy = workload(1)
    apart, light = workload(2)
    assert (together, apart) == (6, 3) and heavy < light


def test_new_unlocks_need_all_dependencies_and_projected_standing():
    ws = summer_workspace()
    gate = WorkspaceCourse(code="EE4997", name="Chuyên đề", credits=3, mandatory_term=8)
    candidate = ws.model_copy(update={"earned_credits": 80, "courses": (*ws.courses, gate)})
    result = solve_interactive(candidate, options())
    both = next(p for p in result["clusters"] if p["total_credits"] == 6)
    assert set(both["unlocked_codes"]) == {C, gate.code}
    assert all(not p["unlocked_codes"] for p in result["clusters"] if p["total_credits"] == 3)

"""Schedule geometry must agree across ranking, diagnostics and alternative groups."""

from __future__ import annotations

from itertools import product

import pytest

from hcmut_planner.domain.models import (
    InteractiveFilter,
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
    WorkspaceSlot,
)
from hcmut_planner.domain.schedule import day_has_campus_switch, day_has_lunch_clash, slots_conflict
from hcmut_planner.planner.solver import solve_interactive
from hcmut_planner.planner.variants import enumerate_cluster_variants


def test_week_bits_match_explicit_week_and_period_intersections() -> None:
    weeks = ((), (1,), (53,), (1, 53, 1), (0, 54))
    for left_weeks, right_weeks, campus, start in product(
        weeks, weeks, ("CS1", "CS2", "ONLINE", "UNKNOWN"), (6, 7, 8, 9)
    ):
        left = WorkspaceSlot(day=8, start=5, end=6, weeks=left_weeks, campus="CS1")
        right = WorkspaceSlot(day=8, start=start, end=start, weeks=right_weeks, campus=campus)
        a = {w for w in left_weeks if 1 <= w <= 53}
        b = {w for w in right_weeks if 1 <= w <= 53}
        shared = not a or not b or not a.isdisjoint(b)
        for forbid in (False, True):
            expected = shared and (start <= 6 or (campus == "CS2" and (forbid or start < 9)))
            assert slots_conflict(left, right, 2, forbid) == expected
            assert slots_conflict(right, left, 2, forbid) == expected
        assert day_has_campus_switch((left, right)) == (shared and campus == "CS2")
        assert day_has_lunch_clash((left, right)) == (shared and start == 7)


@pytest.mark.parametrize(
    ("prefix", "faculty", "forbid"), (("CN", "EE", False), ("VP", "CH", True), ("L", "ME", False))
)
def test_exact_course_sets_alternatives_and_pair_diagnosis(
    prefix: str, faculty: str, forbid: bool
) -> None:
    a, b, c = (f"{faculty}{n}" for n in (2011, 2013, 2015))

    def group(code, number, *slots):
        return WorkspaceSection(code=code, group=f"{prefix}{number:02d}", slots=slots)

    def slot(start, end, weeks, campus):
        return WorkspaceSlot(day=8, start=start, end=end, weeks_raw=weeks, campus=campus)

    ws = WorkspaceData(
        detected_prefix=prefix,
        target_semester=4,
        earned_credits=60,
        courses=tuple(
            WorkspaceCourse(code=k, name=k, credits=3, mandatory_term=4) for k in (a, b, c)
        ),
        sections=(
            group(a, 1, slot(1, 2, "53", "CS1")),
            group(b, 1, slot(2, 3, "53", "CS2")),  # inclusive period intersection
            group(b, 2, slot(1, 2, "1", "CS2")),  # same cell on disjoint ISO weeks
            group(b, 3, slot(4, 6, "53", "CS2")),  # one free period
            group(b, 4, slot(5, 6, "53", "CS2")),  # exactly two free periods
            group(b, 5, slot(16, 16, "unannounced", "ONLINE")),
            group(b, 6, slot(5, 6, "53", "CS2"), slot(2, 2, "53", "CS1")),
            group(c, 1, slot(1, 2, "unannounced", "CS1")),
        ),
    )
    flt = InteractiveFilter(
        allowed_prefixes=(prefix,),
        min_credits=6,
        max_credits=6,
        max_clusters=5,
        min_gap_periods=2,
        forbid_same_day_switch=forbid,
        exclude_unmet_kn_specialty=False,
    )
    result = solve_interactive(ws, flt)
    assert result["status"] == "OPTIMAL"
    code_sets = [
        frozenset(course["code"] for course in cl["added_courses"]) for cl in result["clusters"]
    ]
    assert sorted(map(sorted, code_sets)) == [[a, b], [b, c]]
    assert {
        (frozenset((p["code_a"], p["code_b"])), p["kind"]) for p in result["pairwise_conflicts"]
    } == {(frozenset((a, c)), "direct_overlap")}
    for cluster, course_set in zip(result["clusters"], code_sets, strict=True):
        expected = {f"{prefix}05"}
        if a in course_set:
            expected.add(f"{prefix}02")
        if not forbid:
            expected.add(f"{prefix}04")
        assert cluster["variant_count"] == len(expected)
        variants = enumerate_cluster_variants(ws, flt, cluster)
        groups = [
            next(row["group"] for row in v["added_courses"] if row["code"] == b) for v in variants
        ]
        assert sorted(groups) == sorted(expected)
        assert groups[0] == next(
            row["group"] for row in cluster["added_courses"] if row["code"] == b
        )


def test_top_k_after_exclusions_keeps_only_best_distinct_feasible_sets() -> None:
    # Every course has a private teaching week, but they all share week 53.
    # No two can be selected; with identical obligations the objective favors more credits.
    courses = tuple(
        WorkspaceCourse(code=f"CE29{i}1", name="Lecture", credits=i, mandatory_term=4)
        for i in range(1, 8)
    )
    ws = WorkspaceData(
        target_semester=4,
        earned_credits=60,
        detected_prefix="L",
        courses=courses,
        sections=tuple(
            WorkspaceSection(
                code=c.code,
                group="L01",
                slots=(WorkspaceSlot(day=2, start=6, end=7, weeks=(i, 53)),),
            )
            for i, c in enumerate(courses, start=1)
        ),
    )
    result = solve_interactive(
        ws, InteractiveFilter(min_credits=1, max_credits=7, max_clusters=5, rank_mode="max_credits")
    )
    assert result["status"] == "OPTIMAL"
    selected = [tuple(row["code"] for row in cl["added_courses"]) for cl in result["clusters"]]
    assert sorted(selected) == [(c.code,) for c in courses[-5:]]


def test_registered_section_hint_does_not_pin_later_alternatives() -> None:
    codes = ("ME2011", "EE2013", "CH2015")

    def meeting(code, group, day):
        return WorkspaceSection(
            code=code, group=group, slots=(WorkspaceSlot(day=day, start=2, end=3),)
        )

    ws = WorkspaceData(
        earned_credits=80,
        courses=tuple(WorkspaceCourse(code=c, name=c, credits=3, mandatory_term=4) for c in codes),
        registered_d1={codes[0]: "CC01"},
        sections=(
            meeting(codes[0], "CC01", 2),
            meeting(codes[0], "CC02", 3),
            meeting(codes[1], "CC01", 3),
            meeting(codes[2], "CC01", 2),
        ),
    )
    result = solve_interactive(
        ws,
        InteractiveFilter(
            allowed_prefixes=("CC",),
            min_credits=6,
            max_credits=6,
            max_d1_edits=1,
            allow_d1_edits=True,
            max_clusters=5,
        ),
    )
    choices = {
        plan["added_courses"][0]["code"]: plan["d1_edits_count"] for plan in result["clusters"]
    }
    assert choices == {codes[1]: 0, codes[2]: 1}

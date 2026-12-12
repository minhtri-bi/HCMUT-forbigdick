"""Subgroup identity contracts across schedule matching, solver output, and radar preservation."""

from __future__ import annotations

import pytest

from hcmut_planner.domain.models import (
    InteractiveFilter,
    PublicSectionSeat,
    SeatSnapshotEvent,
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
    WorkspaceSlot,
)
from hcmut_planner.domain.schedule import (
    find_matching_section_for_group,
    group_label_matches,
    section_matches_group,
)
from hcmut_planner.planner.solver import solve_interactive
from hcmut_planner.planner.upgrade_radar import _patch_workspace_with_live_event

PREFIXES = ("L", "CC", "A", "DTQ")


def _slot(day: int = 2, start: int = 2) -> WorkspaceSlot:
    return WorkspaceSlot(day=day, start=start, end=start + 2, campus="CS2", weeks=(1, 2, 3, 4))


def _section(code: str, group: str, subgroup: str = "", *, day: int = 2) -> WorkspaceSection:
    return WorkspaceSection(
        code=code,
        group=group,
        subgroup=subgroup,
        registered=10,
        capacity=60,
        slots=(_slot(day),),
    )


def _workspace(
    prefix: str, registered_group: str, sections: tuple[WorkspaceSection, ...]
) -> WorkspaceData:
    return WorkspaceData(
        term="HK262",
        earned_credits=60,
        detected_prefix=prefix,
        courses=(WorkspaceCourse(code="CO2001", name="Môn kiểm tra nhóm", credits=3),),
        registered_d1={"CO2001": registered_group},
        sections=sections,
    )


@pytest.mark.parametrize("prefix", PREFIXES)
def test_group_predicate_is_strict_for_explicit_subgroups_and_falls_back_for_bare_target(
    prefix: str,
) -> None:
    base = f"{prefix}01"
    same = f"{base}_{base}"
    sub2 = f"{base}_{prefix}02"
    sub3 = f"{base}_{prefix}03"

    assert group_label_matches(sub2, sub2)
    assert group_label_matches(sub2, base)  # target subgroup is missing: intentional fallback
    assert group_label_matches(base, same)  # self-subgroup spelling remains equivalent
    assert group_label_matches(base, sub2)
    assert not group_label_matches(same, sub2)
    assert not group_label_matches(sub2, sub3)

    sec_sub2 = _section("CO2001", base, f"{prefix}02")
    sec_bare = _section("CO2001", base)
    assert section_matches_group(sec_sub2, base)
    assert section_matches_group(sec_bare, sub2)
    assert not section_matches_group(_section("CO2001", base, base), sub2)
    assert find_matching_section_for_group((sec_sub2, sec_bare), sub2) is sec_sub2
    assert find_matching_section_for_group((sec_sub2,), base) is sec_sub2


@pytest.mark.parametrize("prefix", PREFIXES)
def test_solver_grid_and_steps_report_explicit_subgroup_change_as_swap(prefix: str) -> None:
    base = f"{prefix}01"
    explicit = f"{prefix}02"
    registered = _section("CO2001", base, explicit, day=2)
    sibling = _section("CO2001", base, base, day=3)
    ws = _workspace(prefix, f"{base}/{explicit}", (registered, sibling))
    result = solve_interactive(
        ws,
        InteractiveFilter(
            min_credits=3,
            max_credits=6,
            allowed_prefixes=(prefix,),
            allow_d1_edits=True,
            max_d1_edits=1,
            locked_groups={"CO2001": sibling.label},
            enforce_tctl_gate=False,
            exclude_full=False,
        ),
    )

    assert result["status"] == "OPTIMAL"
    cluster = result["clusters"][0]
    assert cluster["d1_edits_count"] == 1
    assert cluster["d1_edits"][0]["from"] == f"{base}/{explicit}"
    assert cluster["d1_edits"][0]["to"] == sibling.label
    grid_item = next(item for items in cluster["day_schedule"].values() for item in items)
    assert grid_item["role"] == "d1_swap"
    step = next(step for step in cluster["steps"] if step["code"] == "CO2001")
    assert step["action"] == "ĐỔI NHÓM Đ1"


@pytest.mark.parametrize("prefix", PREFIXES)
def test_solver_grid_and_steps_keep_subgroup_when_registered_group_is_bare(prefix: str) -> None:
    base = f"{prefix}01"
    sec = _section("CO2001", base, f"{prefix}02")
    ws = _workspace(prefix, base, (sec,))
    result = solve_interactive(
        ws,
        InteractiveFilter(
            min_credits=3,
            max_credits=6,
            allowed_prefixes=(prefix,),
            allow_d1_edits=True,
            max_d1_edits=1,
            enforce_tctl_gate=False,
            exclude_full=False,
        ),
    )

    assert result["status"] == "OPTIMAL"
    cluster = result["clusters"][0]
    assert cluster["d1_edits_count"] == 0
    grid_item = next(item for items in cluster["day_schedule"].values() for item in items)
    assert grid_item["role"] == "d1_keep"
    step = next(step for step in cluster["steps"] if step["code"] == "CO2001")
    assert step["action"] == "GIỮ NGUYÊN Đ1"


def test_live_radar_preserves_explicit_baseline_subgroup_when_event_has_sibling() -> None:
    old = _section("CO2001", "L01", "L02")
    live_sibling = PublicSectionSeat(
        course_code="CO2001",
        group="L01",
        subgroup="L03",
        registered=10,
        capacity=60,
        slots=(_slot(3),),
    )
    ws = _workspace("L", "L01/L02", (old,))
    patched = _patch_workspace_with_live_event(
        ws,
        SeatSnapshotEvent(course_code="CO2001", sections=(live_sibling,)),
        preserve_groups=("L01/L02",),
    )

    labels = {section.label for section in patched.sections if section.code == "CO2001"}
    assert labels == {"L01/L02", "L01/L03"}

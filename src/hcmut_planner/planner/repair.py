"""Bounded section repair for a server-issued plan, without another course-set solve."""

from __future__ import annotations

from typing import Any

from ..domain.models import InteractiveFilter, WorkspaceData, WorkspaceSection
from ..rules.term_policy import effective_filter
from .conflicts import SectionConflictIndex
from .constraints import CourseConstraintSpec
from .eligibility import _prepare_solve_context
from .rubric import _extract_plan_course_groups, _section_hits_busy_slots
from .variants import _enumerate_section_assignments, _score_assignments


def _affected_courses(
    candidates: dict[str, list[WorkspaceSection]],
    current: dict[str, str],
    spec: CourseConstraintSpec,
) -> set[str]:
    """Follow conflicts into current assignments only, including displaced D1 edits."""
    index = SectionConflictIndex(candidates, spec.min_gap_periods, spec.forbid_same_day_switch)
    fixed: dict[str, WorkspaceSection] = {}
    affected: set[str] = set()
    for course, sections in candidates.items():
        first = sections[0]
        if first.label != current[course]:
            affected.add(course)
            continue
        # A refreshed workspace can change an existing meeting without changing its label.
        for other, section in fixed.items():
            if index.blocked_sections(course, section) & 1:
                affected.update((course, other))
        fixed[course] = first
    pending = list(affected)
    while pending:
        course = pending.pop()
        needs_edit = any(spec.is_counted_d1_edit(course, s) for s in candidates[course])
        for other, section in fixed.items():
            if other in affected:
                continue
            if index.blocked_sections(course, section) or (
                needs_edit and spec.is_counted_d1_edit(other, section)
            ):
                affected.add(other)
                pending.append(other)
    return affected


def repair_plan(
    workspace: WorkspaceData,
    flt: InteractiveFilter,
    base: dict[str, Any],
    *,
    code: str,
    target_group: str = "",
    protected_codes: tuple[str, ...] = (),
    unavailable: frozenset[tuple[str, str]] = frozenset(),
    catalog_overlay: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Preview a specific group or rescue a lost seat. Never relax locks or drop courses."""
    flt = effective_filter(workspace, flt)
    current = _extract_plan_course_groups(base)
    if code not in current or code in protected_codes or target_group == current[code]:
        return []
    held = frozenset((c, current[c]) for c in protected_codes if c in current)
    if not target_group:
        unavailable = unavailable | {(code, current[code])}
    ctx = _prepare_solve_context(
        workspace,
        flt,
        catalog_overlay=catalog_overlay,
        exact_group_codes=frozenset(current),
        held_groups=held,
        unavailable=unavailable,
    )
    d1 = [c for c in ctx.d1_map if c in ctx.courses_by_code]
    added = [row["code"] for row in base["added_courses"]]
    if (
        ctx.pin_errors
        or set(current) != set(d1).union(added)
        or not set(added).issubset(ctx.eligible_new_codes)
    ):
        return []
    spec = CourseConstraintSpec.from_context(ctx, flt)
    valid, _ = spec.validate_course_set(
        added, d1, check_credit_bounds=True, check_elective_caps=True, check_pins=True
    )
    if not valid:
        return []

    candidates: dict[str, list[WorkspaceSection]] = {}
    for course, group in current.items():
        options = []
        for section in ctx.usable_sections.get(course, ()):
            label = section.label
            if course == code and (label == group or (target_group and label != target_group)):
                continue
            if course in protected_codes and label != group:
                continue
            original = ctx.d1_original_sec.get(course) is section
            if (
                not original
                and course not in protected_codes
                and (section.is_full or (course, label) in unavailable)
            ):
                continue
            if not section.slots or not spec.is_section_internally_allowed(course, section):
                continue
            if label != group and _section_hits_busy_slots(section, spec.custom_busy_slots):
                continue
            options.append(section)
        if not options:
            return []
        options.sort(key=lambda s: s.label != group)
        candidates[course] = options

    # A cheaper group of an otherwise unrelated course may make the requested swap feasible.
    affected = (
        set(current)
        if spec.budget_vnd is not None
        else _affected_courses(candidates, current, spec)
    )
    # Singletons still participate in the global D1 budget and week/campus checks.
    for course in current.keys() - affected:
        del candidates[course][1:]
    assignments, _ = _enumerate_section_assignments(
        list(current), candidates, constraint_spec=spec, max_raw=72, max_nodes=2000
    )
    before_days = sorted(map(int, base["day_schedule"]))
    winners: dict[str, tuple[tuple[Any, ...], dict[str, Any]]] = {}
    for assignment, plan in _score_assignments(workspace, flt, base, ctx, d1, added, assignments):
        changes = [
            {"code": c, "from_group": group, "to_group": assignment[c].label}
            for c, group in current.items()
            if group != assignment[c].label
        ]
        days = sorted(map(int, plan["day_schedule"]))
        plan["repair"] = {
            "goals": [],
            "changes": changes,
            "before_days": before_days,
            "after_days": days,
            "score_delta": round(plan["rubric_score"] - base["rubric_score"], 2),
            "idle_delta": plan["idle_periods"] - base["idle_periods"],
        }
        distance = (
            abs(len(days) - len(before_days)),
            len(set(days).symmetric_difference(before_days)),
        )
        score = -plan["rubric_score"]
        for goal, key in (
            ("keep", (len(changes), score, distance)),
            ("days", (distance, len(changes), score)),
            ("score", (score, len(changes), distance)),
        ):
            if goal not in winners or key < winners[goal][0]:
                winners[goal] = (key, plan)

    results = []
    for goal, (_, plan) in winners.items():
        if not plan["repair"]["goals"]:
            results.append(plan)
        plan["repair"]["goals"].append(goal)
    return results

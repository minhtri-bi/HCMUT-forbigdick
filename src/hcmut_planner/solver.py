"""Optimize atomic registration options using reviewed academic and timetable data."""

import re
from collections import Counter, defaultdict, deque
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from itertools import combinations
from time import monotonic
from typing import NamedTuple

from ortools.sat.python import cp_model

from .models import Audit, Candidate, Plan, Profile, Result, Section, Slot, Snapshot

_PERIODS = 16
_WEEK_COUNT = 53
_ALL_WEEKS = (1 << _WEEK_COUNT) - 1
_PHYSICAL_CAMPUSES = {"CS1", "CS2"}
_FULL_SECTION_PENALTY = 100
_FIRST_PREFERRED_PERIOD = 3


class _Meeting(NamedTuple):
    slot: Slot
    weeks: int


@dataclass(frozen=True, slots=True)
class _Option:
    section: Section
    meetings: tuple[_Meeting, ...]
    penalty: int
    warnings: tuple[str, ...]


def _meetings(section: Section, profile: Profile) -> tuple[_Meeting, ...]:
    return tuple(
        _Meeting(
            slot,
            sum(1 << (week - 1) for week in set(slot.weeks))
            if profile.conflict_mode == "week_aware" and slot.weeks
            else _ALL_WEEKS,
        )
        for slot in section.slots
    )


def _gap(left: Slot, right: Slot) -> int:
    return max(left.start, right.start) - min(left.end, right.end) - 1


def _internal_conflict(meetings: tuple[_Meeting, ...], profile: Profile) -> str | None:
    for (left, left_weeks), (right, right_weeks) in combinations(meetings, 2):
        if left.day != right.day or not left_weeks & right_weeks:
            continue
        gap = _gap(left, right)
        if gap < 0:
            return "overlapping meetings within a group/subgroup"
        if {left.campus, right.campus} == _PHYSICAL_CAMPUSES and (
            profile.forbid_same_day_switch or gap < profile.min_gap_periods
        ):
            return "campus travel conflict within a group/subgroup"
    return None


def _option(section: Section, profile: Profile, full: bool) -> _Option | str:
    meetings = _meetings(section, profile)
    if reason := _internal_conflict(meetings, profile):
        return reason

    label = f"{section.code} {section.group}"
    if section.subgroup:
        label += f"/{section.subgroup}"
    warnings = []
    penalty = sum(max(0, _FIRST_PREFERRED_PERIOD - slot.start) for slot in section.slots)
    if profile.capacity_policy != "ignore":
        if full:
            warnings.append(f"{label}: section is full in the snapshot.")
            penalty += _FULL_SECTION_PENALTY
        elif section.registered is None or section.capacity is None:
            warnings.append(f"{label}: seat availability is unknown.")
    if any(slot.campus == "UNKNOWN" for slot in section.slots):
        warnings.append(f"{label}: unknown campus; travel involving it is not verified.")
    return _Option(section, meetings, penalty, tuple(warnings))


def _eligible_options(
    snapshot: Snapshot, profile: Profile, audit: Audit, excluded: dict[str, str]
) -> dict[str, list[_Option]]:
    sections: dict[str, list[Section]] = defaultdict(list)
    for section in snapshot.sections:
        sections[section.code].append(section)
    regex = re.compile(profile.custom_regex) if profile.custom_regex is not None else None
    options = {}
    for candidate in audit.candidates:
        course = candidate.course
        code, block = course.code, course.block
        if (
            block is not None
            and course.mandatory_term is None
            and not candidate.improvement
            and audit.remaining[block] == 0
        ):
            excluded[code] = f"Elective block {block} is already fulfilled."
            continue
        if code not in sections:
            excluded[code] = "No section is offered in this snapshot."
            continue

        override = candidate.prefixes
        if override is None:
            override = profile.per_course_prefix_override.get(code)
        prefixes = tuple(
            prefix.casefold()
            for prefix in (profile.allowed_prefixes if override is None else override)
        )
        group_regex = regex if override is None else None
        filtered: Counter[str] = Counter()
        usable = []
        for section in sections[code]:
            group = section.group
            matches = (
                group_regex.search(group) is not None
                if group_regex is not None
                else group.casefold().startswith(prefixes)
            )
            if not matches:
                filtered["group rejected by prefix or regex"] += 1
                continue
            full = section.capacity == 0 or (
                section.capacity is not None
                and section.registered is not None
                and section.registered >= section.capacity
            )
            if full and profile.capacity_policy == "exclude_full":
                filtered["full section"] += 1
                continue
            option = _option(section, profile, full)
            if isinstance(option, str):
                filtered[option] += 1
            else:
                usable.append(option)
        if usable:
            options[code] = usable
        else:
            detail = "; ".join(f"{reason} ({count})" for reason, count in filtered.items())
            excluded[code] = f"No usable section: {detail}."

    # Drop courses whose unsatisfied corequisites have no selectable sections, transitively.
    required_by: dict[str, list[str]] = defaultdict(list)
    for candidate in audit.candidates:
        for coreq in candidate.coreqs:
            required_by[coreq].append(candidate.course.code)
    unavailable = deque(coreq for coreq in required_by if coreq not in options)
    while unavailable:
        coreq = unavailable.popleft()
        for code in required_by[coreq]:
            if code in options:
                del options[code]
                excluded[code] = f"Corequisite {coreq} has no selectable section."
                unavailable.append(code)
    return options


def _add_elective_caps(
    model: cp_model.CpModel,
    viable: Sequence[Candidate],
    selected: dict[str, cp_model.IntVar],
    remaining: dict[str, int],
) -> None:
    mandatory: dict[str, list[cp_model.LinearExpr]] = defaultdict(list)
    elective: dict[str, list[tuple[int, cp_model.IntVar]]] = defaultdict(list)
    for candidate in viable:
        course = candidate.course
        if candidate.improvement or course.block is None:
            continue
        take = selected[course.code]
        if course.mandatory_term is None:
            elective[course.block].append((course.credits, take))
        else:
            mandatory[course.block].append(course.credits * take)

    for block, courses in elective.items():
        if len(courses) == 1:
            _, take = courses[0]
            if block in mandatory:
                model.add(sum(mandatory[block]) < remaining[block]).only_enforce_if(take)
            continue
        takes_elective = model.new_bool_var(f"elective_{block}")
        model.add_max_equality(takes_elective, (take for _, take in courses))
        contributions = [credits * take for credits, take in courses]
        largest = model.new_int_var(0, max(credits for credits, _ in courses), f"last_{block}")
        model.add_max_equality(largest, contributions)
        # The largest selected elective can be last. All other selected new credits
        # must still leave the block unfulfilled; mandatory courses aren't capped.
        model.add(
            sum(mandatory[block]) + sum(contributions) - largest <= remaining[block] - 1
        ).only_enforce_if(takes_elective)


_IndexedMeeting = tuple[int, _Meeting]


def _travel_pairs(
    rows: list[_IndexedMeeting], options: Sequence[_Option], min_gap: int
) -> Iterator[tuple[int, int]]:
    starts: dict[tuple[str, int], list[_IndexedMeeting]] = defaultdict(list)
    for i, meeting in rows:
        slot = meeting.slot
        if slot.campus in _PHYSICAL_CAMPUSES:
            starts[slot.campus, slot.start].append((i, meeting))
    for (campus, _), meetings in starts.items():
        other = "CS2" if campus == "CS1" else "CS1"
        for i, first in meetings:
            end = first.slot.end
            # Only later meetings without enough free periods are considered here.
            # Overlapping meetings already conflict via timetable cells.
            for start in range(end + 1, min(_PERIODS, end + min_gap) + 1):
                for j, second in starts.get((other, start), ()):
                    if (
                        first.weeks & second.weeks
                        and options[i].section.code != options[j].section.code
                    ):
                        yield min(i, j), max(i, j)


def _day_patterns(rows: list[_IndexedMeeting]) -> Iterator[Iterable[_IndexedMeeting]]:
    if all(meeting.weeks == _ALL_WEEKS for _, meeting in rows):
        yield rows
        return
    # Weeks with identical timetable rows need only one copy of their constraints.
    patterns = dict.fromkeys(
        tuple(index for index, (_, meeting) in enumerate(rows) if meeting.weeks & (1 << week))
        for week in range(_WEEK_COUNT)
    )
    for active in patterns:
        if active:
            yield (rows[index] for index in active)


def _add_timetable(
    model: cp_model.CpModel,
    profile: Profile,
    options: Sequence[_Option],
    choices: Sequence[cp_model.IntVar],
) -> tuple[list[cp_model.IntVar], list[cp_model.IntVar]]:
    by_day: dict[int, list[_IndexedMeeting]] = defaultdict(list)
    for index, option in enumerate(options):
        for meeting in option.meetings:
            by_day[meeting.slot.day].append((index, meeting))

    used: dict[tuple[int, ...], cp_model.IntVar] = {}
    constrained_cells: set[tuple[int, ...]] = set()

    def active(ids: tuple[int, ...]) -> cp_model.IntVar:
        if len(ids) == 1:
            return choices[ids[0]]
        if ids not in used:
            flag = model.new_bool_var(f"active_{len(used)}")
            model.add_max_equality(flag, (choices[index] for index in ids))
            used[ids] = flag
        return used[ids]

    switches = []
    gaps = []
    travel_conflicts: set[tuple[int, int]] = set()
    for day, rows in by_day.items():
        if not profile.forbid_same_day_switch and profile.min_gap_periods:
            travel_conflicts.update(_travel_pairs(rows, options, profile.min_gap_periods))

        day_switches = []
        day_gap = None
        campus_patterns = set()
        gap_patterns = set()
        for pattern in _day_patterns(rows):
            cells: dict[int, set[int]] = defaultdict(set)
            cs1, cs2 = set(), set()
            for index, (slot, _) in pattern:
                for period in range(slot.start, slot.end + 1):
                    cells[period].add(index)
                if slot.campus == "CS1":
                    cs1.add(index)
                elif slot.campus == "CS2":
                    cs2.add(index)

            occupancy = tuple((period, tuple(sorted(cells[period]))) for period in sorted(cells))
            for _, ids in occupancy:
                if len(ids) > 1 and ids not in constrained_cells:
                    model.add_at_most_one(choices[index] for index in ids)
                    constrained_cells.add(ids)
            if cs1 and cs2:
                campus_pair = (tuple(sorted(cs1)), tuple(sorted(cs2)))
                if campus_pair not in campus_patterns:
                    campus_patterns.add(campus_pair)
                    at_cs1, at_cs2 = (active(ids) for ids in campus_pair)
                    if profile.forbid_same_day_switch:
                        model.add(at_cs1 + at_cs2 <= 1)
                    else:
                        both = model.new_bool_var(f"both_{day}_{len(day_switches)}")
                        model.add_min_equality(both, (at_cs1, at_cs2))
                        day_switches.append(both)

            earliest, latest = occupancy[0][0], occupancy[-1][0]
            if latest - earliest < 2 or occupancy in gap_patterns:
                continue
            gap_patterns.add(occupancy)
            periods = [(period, active(ids)) for period, ids in occupancy]
            start = model.new_int_var(earliest, _PERIODS, f"start_{day}_{len(gap_patterns)}")
            end = model.new_int_var(0, latest, f"end_{day}_{len(gap_patterns)}")
            model.add_min_equality(
                start, (period + (_PERIODS - period) * (1 - flag) for period, flag in periods)
            )
            model.add_max_equality(end, (period * flag for period, flag in periods))
            if day_gap is None:
                day_gap = model.new_int_var(0, _PERIODS - 2, f"idle_{day}")
            # Penalize the worst idle-period count for this weekday, without charging
            # for nonteaching time or multiplying the penalty across recurring weeks.
            model.add(day_gap >= end - start + 1 - sum(flag for _, flag in periods))

        if day_gap is not None:
            gaps.append(day_gap)
        if len(day_switches) == 1:
            switches.append(day_switches[0])
        elif day_switches:
            switches_today = model.new_bool_var(f"switch_{day}")
            model.add_max_equality(switches_today, day_switches)
            switches.append(switches_today)

    for i, j in sorted(travel_conflicts):
        model.add_at_most_one(choices[i], choices[j])
    return switches, gaps


def _exclude_assignment(
    model: cp_model.CpModel, choices: Sequence[cp_model.IntVar], selected: Sequence[bool]
) -> None:
    model.add_bool_or(
        ~choice if value else choice for choice, value in zip(choices, selected, strict=True)
    )


def _best_remaining(
    model: cp_model.CpModel,
    solver: cp_model.CpSolver,
    objectives: Sequence[cp_model.LinearExprT],
    choices: Sequence[cp_model.IntVar],
    switches: Sequence[cp_model.IntVar],
    deadline: float,
) -> tuple[str, tuple[bool, ...] | None, int]:
    locks = []
    incumbent = None
    switch_count = 0
    try:
        for level, objective in enumerate(objectives):
            seconds_left = deadline - monotonic()
            if seconds_left <= 0:
                return "TIME_LIMIT", incumbent, switch_count
            model.maximize(objective)
            solver.parameters.max_time_in_seconds = seconds_left
            status = solver.solve(model)
            if status == cp_model.INFEASIBLE:
                return "INFEASIBLE", None, 0
            if status == cp_model.MODEL_INVALID:
                raise ValueError(f"Invalid CP-SAT model: {model.validate()}")
            if status == cp_model.UNKNOWN:
                return "TIME_LIMIT", incumbent, switch_count
            incumbent = tuple(solver.boolean_value(choice) for choice in choices)
            switch_count = sum(solver.boolean_value(flag) for flag in switches)
            if status == cp_model.FEASIBLE:
                return "TIME_LIMIT", incumbent, switch_count
            if level < len(objectives) - 1:
                lock = model.new_bool_var(f"tier_lock_{level}")
                model.add(objective == solver.value(objective)).only_enforce_if(lock)
                model.add_assumption(lock)
                locks.append(lock)
        return "OPTIMAL", incumbent, switch_count
    finally:
        # Locks apply to this rank only. Disable them without rebuilding the timetable.
        model.clear_assumptions()
        for lock in locks:
            model.add(lock == 0)


def solve(snapshot: Snapshot, profile: Profile, audit: Audit) -> Result:
    """Rank plans by tier 1/2/3 counts, then by secondary score, within one search budget.

    A switch counts one weekday with meetings at both known physical campuses, not
    individual trips. In week-aware mode those meetings must co-occur in some week.
    """
    if snapshot.term != profile.offering_term:
        raise ValueError(
            f"Snapshot term {snapshot.term!r} does not match {profile.offering_term!r}."
        )

    excluded = dict(audit.excluded)
    by_code = _eligible_options(snapshot, profile, audit, excluded)
    if any(
        candidate.hard and candidate.course.code not in by_code for candidate in audit.candidates
    ):
        return Result(plans=(), status="INFEASIBLE", excluded=excluded)
    viable = [candidate for candidate in audit.candidates if candidate.course.code in by_code]

    model = cp_model.CpModel()
    courses = {
        candidate.course.code: model.new_bool_var(candidate.course.code) for candidate in viable
    }
    options = []
    choices = []
    tiers: dict[int, list[cp_model.IntVar]] = defaultdict(list)
    for candidate in viable:
        code = candidate.course.code
        take = courses[code]
        tiers[candidate.tier].append(take)
        first = len(choices)
        for option in by_code[code]:
            options.append(option)
            choices.append(model.new_bool_var(f"option_{len(choices)}"))
        model.add(sum(choices[first:]) == take)
        if candidate.hard:
            model.add(take == 1)
        for coreq in candidate.coreqs:
            model.add_implication(take, courses[coreq])

    credits = sum(candidate.course.credits * courses[candidate.course.code] for candidate in viable)
    model.add(credits >= profile.credits.min)
    model.add(credits <= profile.credits.max)
    _add_elective_caps(model, viable, courses, audit.remaining)
    switches, gaps = _add_timetable(model, profile, options, choices)
    secondary = (
        credits
        + sum(candidate.bonus * courses[candidate.course.code] for candidate in viable)
        - sum(option.penalty * choice for option, choice in zip(options, choices, strict=True))
        - profile.same_day_switch_penalty * sum(switches)
        - sum(gaps)
    )
    # Fix each proven optimum before considering the next objective. No weight or
    # secondary bonus can displace even one higher-tier course, including on ties.
    objectives: list[cp_model.LinearExprT] = [sum(tiers[tier]) for tier in sorted(tiers)]
    objectives.append(secondary)

    candidate_by_code = {candidate.course.code: candidate for candidate in viable}
    solver = cp_model.CpSolver()
    solver.parameters.num_search_workers = 1
    deadline = monotonic() + profile.time_limit_seconds
    plans = []
    status = "OPTIMAL"
    for _ in range(profile.top_k):
        status, selected, switch_count = _best_remaining(
            model, solver, objectives, choices, switches, deadline
        )
        if selected is None:
            if status == "INFEASIBLE" and plans:
                status = "OPTIMAL"  # Every feasible assignment has been enumerated.
            break
        sections = []
        warnings = []
        total_credits = 0
        for option, taken in zip(options, selected, strict=True):
            if taken:
                section = option.section
                sections.append(section)
                candidate = candidate_by_code[section.code]
                total_credits += candidate.course.credits
                warnings.extend(candidate.warnings)
                warnings.extend(option.warnings)
        if status == "TIME_LIMIT":
            warnings.append("Time limit reached; this feasible plan's rank is not proved.")
        plans.append(
            Plan(
                sections=tuple(sections),
                credits=total_credits,
                switches=switch_count,
                optimal=status == "OPTIMAL",
                warnings=tuple(dict.fromkeys(warnings)),
            )
        )
        if status != "OPTIMAL":
            break
        _exclude_assignment(model, choices, selected)
    return Result(plans=tuple(plans), status=status, excluded=excluded)

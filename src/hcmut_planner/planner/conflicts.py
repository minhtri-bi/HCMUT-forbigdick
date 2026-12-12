"""Request-local schedule geometry shared by CP models and section enumeration."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence

from ..domain.models import WorkspaceSection, WorkspaceSlot
from ..domain.schedule import ALL_WEEK_BITS, period_or_travel_conflict, slot_week_bits


def representative_week_bits(masks: Iterable[int]) -> list[int]:
    """One week from each distinct active-slot pattern, in first-week order.

    Zero is a wildcard slot and does not extend the set of known teaching weeks.
    An entirely unknown weekday has one pattern with every meeting active.
    """
    groups: list[int] = []
    for mask in set(masks):
        remaining = mask
        for i in range(len(groups)):
            previous = groups[i]
            common = previous & mask
            if common:
                remaining &= ~common
                if common != previous:
                    groups[i] = previous ^ common
                    groups.append(common)
        if remaining:
            groups.append(remaining)
    return sorted(g & -g for g in groups) or [1]


class SectionConflictIndex:
    """Index only occupied weekdays of requested courses, never an all-sections matrix.

    Section bits are local ordinals in the original candidate list. Identical meeting
    geometry is consolidated across lab groups; multiple meetings of a section set the
    same bit. The owner keeps the candidate sections alive for this one solve.
    """

    def __init__(
        self,
        candidates: Mapping[str, Sequence[WorkspaceSection]],
        min_gap: int,
        forbid_switch: bool,
    ) -> None:
        self._candidates = candidates
        self._min_gap = min_gap
        self._forbid_switch = forbid_switch
        self._meetings: dict[int, tuple[tuple[WorkspaceSlot, int], ...]] = {}
        self._courses: dict[str, dict[int, list[tuple[WorkspaceSlot, int, int]]]] = {}

    def meetings(self, section: WorkspaceSection) -> tuple[tuple[WorkspaceSlot, int], ...]:
        key = id(section)
        result = self._meetings.get(key)
        if result is None:
            result = tuple((slot, slot_week_bits(slot)) for slot in section.slots)
            self._meetings[key] = result
        return result

    def _course_days(self, code: str) -> dict[int, list[tuple[WorkspaceSlot, int, int]]]:
        by_day = self._courses.get(code)
        if by_day is None:
            grouped: dict[tuple[int, int, int, str, int], tuple[WorkspaceSlot, int]] = {}
            for idx, section in enumerate(self._candidates[code]):
                bit = 1 << idx
                for slot, weeks in self.meetings(section):
                    key = (slot.day, slot.start, slot.end, slot.campus, weeks or ALL_WEEK_BITS)
                    previous = grouped.get(key)
                    grouped[key] = (slot, bit | previous[1] if previous else bit)
            by_day = {}
            for key, (slot, members) in grouped.items():
                by_day.setdefault(slot.day, []).append((slot, key[-1], members))
            self._courses[code] = by_day
        return by_day

    def blocked_sections(self, code: str, other: WorkspaceSection) -> int:
        days = self._course_days(code)
        blocked = 0
        for slot, weeks in self.meetings(other):
            active = weeks or ALL_WEEK_BITS
            for candidate, candidate_weeks, members in days.get(slot.day, ()):
                if candidate_weeks & active and period_or_travel_conflict(
                    slot, candidate, self._min_gap, self._forbid_switch
                ):
                    blocked |= members
        return blocked

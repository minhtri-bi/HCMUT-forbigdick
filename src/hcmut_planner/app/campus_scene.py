"""Read-only campus hints for the backdrop, independent of planner preferences."""

from __future__ import annotations

import hmac
import secrets
from collections.abc import Iterable

from ..domain.models import TkbCalendarRow, WorkspaceData, WorkspaceSection, WorkspaceSlot
from ..domain.schedule import PHYSICAL_CAMPUSES, campus, find_matching_section_for_group

# A browser can remember a choice across logins without receiving a reusable login hash.
_SCENE_KEY = secrets.token_bytes(32)


def _majority(slots: Iterable[TkbCalendarRow | WorkspaceSlot]) -> str | None:
    counts = {site: 0 for site in PHYSICAL_CAMPUSES}
    for slot in slots:
        site = campus(slot.campus, slot.room)
        if site in counts:
            # Weekly rows have gaps for holidays. A missing mask counts as one meeting.
            counts[site] += sum(week is not None for week in slot.weeks) or 1
    if counts["CS1"] == counts["CS2"]:
        return None
    return "CS1" if counts["CS1"] > counts["CS2"] else "CS2"


def _registered_slots(ws: WorkspaceData) -> Iterable[WorkspaceSlot]:
    if not ws.registered_d1:
        return
    by_code: dict[str, list[WorkspaceSection]] = {code: [] for code in ws.registered_d1}
    for section in ws.sections:
        if section.code in by_code:
            by_code[section.code].append(section)
    for code, group in ws.registered_d1.items():
        selected = find_matching_section_for_group(by_code[code], group)
        if selected is not None:
            yield from selected.slots


def campus_scene(ws: WorkspaceData, *, account: str, fallback_scope: str) -> dict[str, str]:
    """Prefer the current timetable; never vote with unregistered offerings or solves."""
    scope = fallback_scope
    if account:
        scope = hmac.digest(_SCENE_KEY, account.encode(), "sha256").hex()[:24]
    site = _majority(ws.current_tkb_rows)
    source = "timetable"
    if not site:
        site = _majority(_registered_slots(ws))
        source = "registration" if site else "default"
    return {"campus": site or "CS1", "source": source, "scope": scope}

"""Opt-in wire representation of planner snapshots; never stored on AppState."""

from __future__ import annotations

import json
from http import HTTPStatus
from typing import Any

# These lists hold large records repeated across different course sets/section assignments.
# Keep each individual record opaque to the transport (including new rubric/slot fields).
_ROW_LISTS = ("added_courses", "steps", "rubric_breakdown")


def _pack_payload(payload: dict[str, Any]) -> dict[str, Any]:
    nested = payload.get("state")  # fetch-extra-courses returns a nested workspace snapshot.
    if isinstance(nested, dict):
        packed_state = _pack_payload(nested)
        if packed_state is not nested:
            return {**payload, "state": packed_state}

    result = payload.get("result")
    plans = result.get("clusters") if isinstance(result, dict) else payload.get("variants")
    if not plans or len(plans) < 2:
        return payload

    # Use an inexpensive candidate lookup, then compare the *whole* record: two meetings
    # of the same subgroup can differ even when their day/start match (weeks, room, etc.).
    # On collisions we may miss a sharing opportunity, never substitute a different row.
    seen: dict[tuple[Any, ...], int] = {}
    rows: list[dict[str, Any]] = []
    shared_rows = False

    def row_index(kind: str, row: dict[str, Any]) -> int:
        nonlocal shared_rows
        key = (
            kind,
            row.get("code", row.get("key")),
            row.get("group", row.get("to_group")),
            row.get("day"),
            row.get("start"),
            row.get("score"),
        )
        previous = seen.get(key)
        if previous is not None and rows[previous] == row:
            shared_rows = True
            return previous
        index = len(rows)
        seen[key] = index
        rows.append(row)
        return index

    compact_plans = []
    for plan in plans:
        item = plan.copy()
        for field in _ROW_LISTS:
            if field in plan:
                item[field] = [row_index(field, row) for row in plan[field]]
        if "day_schedule" in plan:
            item["day_schedule"] = {
                day: [row_index("slot", row) for row in meetings]
                for day, meetings in plan["day_schedule"].items()
            }
        compact_plans.append(item)

    if not shared_rows:
        return payload
    # Serialize unique records only. The browser can now delay parsing unused details,
    # not just rebuilding lists. Nothing is retained after sending the response.
    packed = {
        **payload,
        "plan_rows_v1": [
            json.dumps(row, separators=(",", ":"), ensure_ascii=False) for row in rows
        ],
    }
    if isinstance(result, dict):
        packed["result"] = {**result, "clusters": compact_plans}
        audit = payload.get("requirements_audit")
        if audit is not None and audit is result.get("requirements_audit"):
            del packed["requirements_audit"]
            packed["audit_from_result"] = True
    else:
        packed["variants"] = compact_plans
    return packed


def send_plan_json(handler: Any, payload: dict[str, Any], headers: dict[str, str]) -> None:
    """Only the bundled client opts in. Keep errors, exports and session snapshots canonical."""
    if handler.headers.get("X-BKPlan-Transport") == "rows-v1":
        payload = _pack_payload(payload)
    handler._send_json(HTTPStatus.OK, payload, headers)

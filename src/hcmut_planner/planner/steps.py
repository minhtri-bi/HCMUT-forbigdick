"""DKMH topological ordering & safe step sequencer for D1 drops, swaps, and D2 adds (Layer 3)."""

from __future__ import annotations

import heapq
from collections.abc import Mapping
from typing import Any

from ..domain.models import WorkspaceCourse, WorkspaceSection
from ..domain.schedule import section_matches_group
from ..domain.text import format_weekday_short_vi, format_weekday_vi
from ..rules.academic import CourseAssessment
from .rubric import _sections_conflict


def _topo_order_added_by_coreqs(
    items: list[tuple[WorkspaceCourse, WorkspaceSection, CourseAssessment]],
) -> list[tuple[WorkspaceCourse, WorkspaceSection, CourseAssessment]]:
    """Order added courses so any SH corequisite partner appears before its dependent course."""
    if len(items) <= 1:
        return list(items)
    idx_by_code = {c.code.upper(): i for i, (c, _, _) in enumerate(items)}
    n = len(items)
    adj: list[list[int]] = [[] for _ in range(n)]
    indeg = [0] * n
    for i, (course, _, _) in enumerate(items):
        for r in course.rules:
            if r.kind != "corequisite":
                continue
            dep_code = r.code.upper()
            j = idx_by_code.get(dep_code)
            if j is not None and j != i:
                # Register partner j before dependent i
                adj[j].append(i)
                indeg[i] += 1
    ready = [i for i in range(n) if indeg[i] == 0]
    heapq.heapify(ready)
    out: list[tuple[WorkspaceCourse, WorkspaceSection, CourseAssessment]] = []
    visited: set[int] = set()
    while ready:
        u = heapq.heappop(ready)
        visited.add(u)
        out.append(items[u])
        for v in adj[u]:
            indeg[v] -= 1
            if indeg[v] == 0:
                heapq.heappush(ready, v)
    for i in range(n):
        if i not in visited:
            out.append(items[i])
    return out


def _topo_order_dropped_by_coreqs(
    dropped_items: list[tuple[str, str]],
    courses_by_code: Mapping[str, WorkspaceCourse] | None,
) -> list[tuple[str, str]]:
    """Order dropped D1 courses so any SH dependent is dropped BEFORE its SH corequisite partner."""
    if len(dropped_items) <= 1 or not courses_by_code:
        return list(dropped_items)
    idx_by_code = {code.upper(): i for i, (code, _) in enumerate(dropped_items)}
    n = len(dropped_items)
    adj: list[list[int]] = [[] for _ in range(n)]
    indeg = [0] * n
    for i, (code, _) in enumerate(dropped_items):
        c_obj = courses_by_code.get(code.upper()) or courses_by_code.get(code)
        if c_obj is None:
            continue
        for r in c_obj.rules:
            if r.kind != "corequisite":
                continue
            j = idx_by_code.get(r.code.upper())
            if j is not None and j != i:
                # Drop dependent i BEFORE its SH coreq partner j
                adj[i].append(j)
                indeg[j] += 1
    ready = [i for i in range(n) if indeg[i] == 0]
    heapq.heapify(ready)
    out: list[tuple[str, str]] = []
    visited: set[int] = set()
    while ready:
        u = heapq.heappop(ready)
        visited.add(u)
        out.append(dropped_items[u])
        for v in adj[u]:
            indeg[v] -= 1
            if indeg[v] == 0:
                heapq.heappush(ready, v)
    for i in range(n):
        if i not in visited:
            out.append(dropped_items[i])
    return out


def _compute_safe_steps(
    d1_map: dict[str, str],
    d1_chosen: dict[str, WorkspaceSection],
    d1_original: dict[str, WorkspaceSection | None],
    added: list[tuple[WorkspaceCourse, WorkspaceSection, CourseAssessment]],
    min_gap: int,
    forbid_switch: bool,
    *,
    d1_dropped_map: dict[str, str] | None = None,
    d1_dropped_original: dict[str, WorkspaceSection | None] | None = None,
    max_credits: int | None = None,
    d1_credits_before: int | None = None,
    courses_by_code: Mapping[str, WorkspaceCourse] | None = None,
) -> list[dict[str, Any]]:
    """Order D2 actions safely: non-clashing/credit-safe adds -> D1 drops/swaps -> unlocked adds -> unchanged D1."""
    before_add: list[tuple[WorkspaceCourse, WorkspaceSection, CourseAssessment]] = []
    after_add: list[tuple[WorkspaceCourse, WorkspaceSection, CourseAssessment]] = []
    dropped_map = d1_dropped_map or {}
    dropped_orig = d1_dropped_original or {}
    orig_secs = [s for s in (*d1_original.values(), *dropped_orig.values()) if s is not None]

    # MyBK enforces actual period overlap (not campus travel preferences) when checking
    # whether an added course can safely be registered before D1 drops/swaps.
    for course, sec, assess in added:
        if any(_sections_conflict(sec, orig, 0, False) for orig in orig_secs):
            after_add.append((course, sec, assess))
        else:
            before_add.append((course, sec, assess))

    def _propagate_coreqs_to_after() -> None:
        nonlocal before_add
        moved = True
        while moved and before_add and after_add:
            moved = False
            after_codes = {c.code.upper() for c, _, _ in after_add}
            next_before: list[tuple[WorkspaceCourse, WorkspaceSection, CourseAssessment]] = []
            for entry in before_add:
                c_obj = entry[0]
                if any(
                    r.kind == "corequisite" and r.code.upper() in after_codes for r in c_obj.rules
                ):
                    after_add.append(entry)
                    moved = True
                else:
                    next_before.append(entry)
            before_add = next_before

    # First propagate SH dependents whose partner already clashes with D1 so they do not
    # consume pre-drop credit headroom before being deferred.
    _propagate_coreqs_to_after()

    # Credit-cap safety when dropping D1 courses: never add a new course BEFORE dropping D1
    # if doing so would temporarily exceed max_credits on MyBK!
    if dropped_map and max_credits is not None and max_credits > 0:
        if d1_credits_before is not None:
            live_tc = int(d1_credits_before)
        elif courses_by_code is not None:
            live_tc = sum(
                max(0, courses_by_code[c].credits)
                for c in (*d1_map, *dropped_map)
                if c in courses_by_code
            )
        else:
            live_tc = 0
        kept_before: list[tuple[WorkspaceCourse, WorkspaceSection, CourseAssessment]] = []
        deferred_for_cap: list[tuple[WorkspaceCourse, WorkspaceSection, CourseAssessment]] = []
        for entry in before_add:
            c_cr = max(0, int(entry[0].credits))
            if c_cr > 0 and live_tc + c_cr > max_credits:
                deferred_for_cap.append(entry)
            else:
                live_tc += c_cr
                kept_before.append(entry)
        before_add = kept_before
        after_add = [*deferred_for_cap, *after_add]

    # Re-propagate SH phase safety after credit-cap deferrals so dependent A never precedes partner B.
    _propagate_coreqs_to_after()

    before_add = _topo_order_added_by_coreqs(before_add)
    after_add = _topo_order_added_by_coreqs(after_add)
    ordered_drops = _topo_order_dropped_by_coreqs(list(dropped_map.items()), courses_by_code)

    steps: list[dict[str, Any]] = []
    step_no = 1

    def _slot_fmt(sec: WorkspaceSection) -> str:
        return "; ".join(
            f"{format_weekday_vi(sl.day)} P{sl.start}-{sl.end} ({sl.room or sl.campus})"
            for sl in sec.slots
        )

    def _weeks_fmt(sec: WorkspaceSection) -> str:
        return "; ".join(
            f"{format_weekday_short_vi(sl.day)}: {sl.weeks_raw or '*'}" for sl in sec.slots
        )

    def _seat_fmt(sec: WorkspaceSection) -> str:
        if sec.registered is None or sec.capacity is None:
            return "?"
        return f"{sec.registered}/{sec.capacity}"

    def _coreq_deps(c_obj: WorkspaceCourse, pool_codes: set[str]) -> list[str]:
        return sorted(
            {
                r.code.upper()
                for r in c_obj.rules
                if r.kind == "corequisite" and r.code.upper() in pool_codes
            }
        )

    all_added_codes = {c.code.upper() for c, _, _ in added}

    for course, sec, assess in before_add:
        steps.append(
            {
                "step": f"Bước {step_no}",
                "action": "ĐĂNG KÝ MỚI Đ2",
                "code": course.code,
                "name": course.name,
                "credits": course.credits,
                "from_group": "(Chưa ĐK)",
                "to_group": sec.label,
                "seats": _seat_fmt(sec),
                "tight": sec.is_tight,
                "schedule": _slot_fmt(sec),
                "weeks": _weeks_fmt(sec),
                "note": "Giữ chỗ trước · không đụng Đ1",
                "note_detail": assess.reason.strip(),
                "dep_tier": 0,
                "coreq_deps": _coreq_deps(course, all_added_codes),
            }
        )
        step_no += 1

    for code, cur_grp in ordered_drops:
        orig_sec = dropped_orig.get(code)
        steps.append(
            {
                "step": f"Bước {step_no}",
                "action": "HỦY MÔN Đ1",
                "code": code,
                "name": "",  # Filled by caller with course name
                "credits": 0,
                "from_group": cur_grp,
                "to_group": "",
                "seats": "",
                "tight": False,
                "schedule": _slot_fmt(orig_sec) if orig_sec is not None else "",
                "weeks": _weeks_fmt(orig_sec) if orig_sec is not None else "",
                "note": "Hủy trước khi đăng ký môn thay thế",
                "note_detail": "",
                "dep_tier": 1,
                "coreq_deps": [],
            }
        )
        step_no += 1

    raw_swaps: list[tuple[str, str, WorkspaceSection]] = []
    for code, cur_grp in d1_map.items():
        chosen = d1_chosen.get(code)
        if chosen is None:
            continue
        if not section_matches_group(chosen, cur_grp):
            raw_swaps.append((code, cur_grp, chosen))

    # Topologically sort dependent D1 swaps using pure period overlap (min_gap=0, forbid_switch=False)
    # because MyBK only rejects real slot overlap, never cross-campus travel preferences.
    ordered_swaps: list[tuple[str, str, WorkspaceSection, bool, int]] = []
    if len(raw_swaps) <= 1:
        ordered_swaps = [(c, cg, ch, False, 0) for c, cg, ch in raw_swaps]
    else:
        n_sw = len(raw_swaps)
        adj_sw: list[list[int]] = [[] for _ in range(n_sw)]
        indeg_sw: list[int] = [0] * n_sw
        for i, (code_u, _cg_u, _ch_u) in enumerate(raw_swaps):
            orig_u = d1_original.get(code_u)
            if orig_u is None:
                continue
            for j, (_code_v, _cg_v, chosen_v) in enumerate(raw_swaps):
                if i == j:
                    continue
                if _sections_conflict(chosen_v, orig_u, 0, False):
                    adj_sw[i].append(j)
                    indeg_sw[j] += 1
        level_sw: list[int] = [0] * n_sw
        ready: list[int] = [idx for idx in range(n_sw) if indeg_sw[idx] == 0]
        heapq.heapify(ready)
        visited_sw: set[int] = set()
        while ready:
            u_idx = heapq.heappop(ready)
            visited_sw.add(u_idx)
            c_u, cg_u, ch_u = raw_swaps[u_idx]
            ordered_swaps.append((c_u, cg_u, ch_u, False, level_sw[u_idx]))
            for v_idx in adj_sw[u_idx]:
                level_sw[v_idx] = max(level_sw[v_idx], level_sw[u_idx] + 1)
                indeg_sw[v_idx] -= 1
                if indeg_sw[v_idx] == 0:
                    heapq.heappush(ready, v_idx)
        max_lvl = max((lvl for _, _, _, _, lvl in ordered_swaps), default=0)
        for idx, (c_rem, cg_rem, ch_rem) in enumerate(raw_swaps):
            if idx not in visited_sw:
                ordered_swaps.append((c_rem, cg_rem, ch_rem, True, max_lvl + 1))

    for code, cur_grp, chosen, is_cycle_swap, sw_level in ordered_swaps:
        steps.append(
            {
                "step": f"Bước {step_no}",
                "action": "ĐỔI NHÓM Đ1",
                "code": code,
                "name": "",  # Filled by caller with course name
                "credits": 0,
                "from_group": cur_grp,
                "to_group": chosen.label,
                "seats": _seat_fmt(chosen),
                "tight": chosen.is_tight,
                "schedule": _slot_fmt(chosen),
                "weeks": _weeks_fmt(chosen),
                "note": f"Đổi nhóm {cur_grp} → {chosen.label}",
                "note_detail": (
                    "Đổi chéo khung giờ với môn Đ1 khác — cần hủy tạm 1 môn trên MyBK rồi đăng ký lại"
                    if is_cycle_swap
                    else ""
                ),
                "dep_tier": 2,
                "swap_order": sw_level,
                "coreq_deps": [],
            }
        )
        step_no += 1

    if dropped_map and ordered_swaps:
        after_note = "Sau khi đổi/hủy Đ1"
    elif dropped_map:
        after_note = "Sau khi hủy Đ1"
    else:
        after_note = "Sau khi đổi nhóm Đ1"
    for course, sec, assess in after_add:
        steps.append(
            {
                "step": f"Bước {step_no}",
                "action": "ĐĂNG KÝ MỚI Đ2",
                "code": course.code,
                "name": course.name,
                "credits": course.credits,
                "from_group": "(Chưa ĐK)",
                "to_group": sec.label,
                "seats": _seat_fmt(sec),
                "tight": sec.is_tight,
                "schedule": _slot_fmt(sec),
                "weeks": _weeks_fmt(sec),
                "note": after_note,
                "note_detail": assess.reason.strip(),
                "dep_tier": 3,
                "coreq_deps": _coreq_deps(course, all_added_codes),
            }
        )
        step_no += 1

    for code, cur_grp in d1_map.items():
        chosen = d1_chosen.get(code)
        if chosen is None or not chosen.slots:
            steps.append(
                {
                    "step": "Giữ nguyên",
                    "action": "GIỮ NGUYÊN Đ1",
                    "code": code,
                    "name": "",
                    "credits": 0,
                    "from_group": cur_grp,
                    "to_group": chosen.label if chosen is not None else cur_grp,
                    "seats": _seat_fmt(chosen) if chosen is not None else "?",
                    "tight": False,
                    "schedule": "Chưa có dữ liệu lịch ĐKMH",
                    "weeks": "",
                    "note": "Giữ nguyên nhóm Đ1 (chưa có dữ liệu lịch lớp để kiểm tra trùng giờ)",
                    "note_detail": "",
                    "dep_tier": 4,
                    "coreq_deps": [],
                }
            )
            continue
        if section_matches_group(chosen, cur_grp):
            steps.append(
                {
                    "step": "Giữ nguyên",
                    "action": "GIỮ NGUYÊN Đ1",
                    "code": code,
                    "name": "",
                    "credits": 0,
                    "from_group": cur_grp,
                    "to_group": chosen.label,
                    "seats": _seat_fmt(chosen),
                    "tight": False,
                    "schedule": _slot_fmt(chosen),
                    "weeks": _weeks_fmt(chosen),
                    "note": "Không cần thao tác",
                    "note_detail": "",
                    "dep_tier": 4,
                    "coreq_deps": [],
                }
            )
    return steps

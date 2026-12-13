"""Fixed-course repair must match the real solver, not a second browser rule set."""

from copy import deepcopy

import pytest

from hcmut_planner.app.errors import StaleWorkspaceError
from hcmut_planner.app.state import AppState
from hcmut_planner.domain.models import (
    InteractiveFilter,
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
    WorkspaceSlot,
)
from hcmut_planner.mybk.seat_radar import SeatFeedHub
from hcmut_planner.planner.repair import repair_plan
from hcmut_planner.planner.rubric import _extract_plan_course_groups
from hcmut_planner.planner.solver import solve_interactive
from hcmut_planner.planner.variants import enumerate_cluster_variants


def _fixture(prefix="L", faculty="EE"):
    a, b, c = (f"{faculty}{n}" for n in (2011, 2013, 2015))

    def section(code, number, day, week=1, **kw):
        return WorkspaceSection(
            code=code,
            group=f"{prefix}{number:02}",
            slots=(WorkspaceSlot(day=day, start=1, end=3, weeks=(week,), campus="CS1"),),
            **kw,
        )

    ws = WorkspaceData(
        detected_prefix=prefix,
        target_semester=4,
        earned_credits=60,
        courses=tuple(
            WorkspaceCourse(code=k, name=k, credits=3, mandatory_term=4) for k in (a, b, c)
        ),
        sections=(
            section(a, 1, 2),
            section(a, 2, 3),
            section(a, 3, 6, capacity=5, registered=5),
            section(b, 1, 3),
            section(b, 2, 4),
            section(c, 1, 4, 2),
            section(c, 2, 5),
        ),
    )
    flt = InteractiveFilter(
        allowed_prefixes=(prefix,), min_credits=9, max_credits=9, exclude_unmet_kn_specialty=False
    )
    return ws, flt, (a, b, c)


def _primary(ws, flt, codes):
    locked = flt.model_copy(
        update={"locked_groups": dict.fromkeys(codes, ws.detected_prefix + "01")}
    )
    return solve_interactive(ws, locked)["clusters"][0]


@pytest.mark.parametrize(("prefix", "faculty"), (("L", "EE"), ("VP", "CH"), ("CC", "ME")))
def test_repair_matches_full_variant_and_preserves_disjoint_weeks(prefix, faculty):
    ws, flt, codes = _fixture(prefix, faculty)
    a, b, c = codes
    base = _primary(ws, flt, codes)
    original = deepcopy(base)
    target = prefix + "02"
    expected = {a: target, b: target, c: prefix + "01"}
    reference = next(
        v
        for v in enumerate_cluster_variants(ws, flt, base)
        if _extract_plan_course_groups(v) == expected
    )
    for group in ("", target):
        [preview] = repair_plan(ws, flt, base, code=a, target_group=group)
        assert _extract_plan_course_groups(preview) == expected
        for field in ("rubric_score", "day_schedule", "steps", "total_credits", "idle_periods"):
            assert preview[field] == reference[field]
        meta = preview["repair"]
        assert meta["goals"] == ["keep", "days", "score"]
        assert meta["before_days"] == [2, 3, 4] and meta["after_days"] == [3, 4]
        assert {row["code"] for row in meta["changes"]} == {a, b}
        assert meta["score_delta"] == pytest.approx(
            reference["rubric_score"] - base["rubric_score"], abs=0.005
        )
    assert base == original
    assert not repair_plan(ws, flt, base, code=a, protected_codes=(b,))
    assert not repair_plan(ws, flt, base, code=a, unavailable=frozenset({(b, target)}))
    assert not repair_plan(ws, flt, base, code=a, target_group=prefix + "03")
    assert not repair_plan(ws, flt, base, code=a, target_group=prefix + "01")
    assert not repair_plan(ws, flt, base, code="UNKNOWN")
    locked = flt.model_copy(update={"locked_groups": {b: prefix + "01"}})
    assert not repair_plan(ws, locked, base, code=a)


def test_repair_propagates_chain_and_enforces_d1_budget():
    ws, flt, codes = _fixture()
    a, _, c = codes
    moved = ws.sections[5].model_copy(update={"slots": ws.sections[4].slots})
    ws = ws.model_copy(
        update={"sections": (*ws.sections[:5], moved, ws.sections[6]), "registered_d1": {c: "L01"}}
    )
    base = _primary(ws, flt, codes)
    [preview] = repair_plan(ws, flt, base, code=a)
    assert _extract_plan_course_groups(preview) == dict.fromkeys(codes, "L02")
    assert preview["d1_edits_count"] == 1
    assert not repair_plan(ws, flt.model_copy(update={"max_d1_edits": 0}), base, code=a)
    assert not repair_plan(ws, flt, base, code=a, protected_codes=(c,))


def test_same_time_subgroup_is_not_collapsed_or_selected_by_partial_name():
    ws, flt, codes = _fixture()
    a = codes[0]
    base = _primary(ws, flt, codes)
    twin = ws.sections[0].model_copy(update={"subgroup": "B"})
    ws = ws.model_copy(update={"sections": (*ws.sections, twin)})
    [preview] = repair_plan(ws, flt, base, code=a, target_group="L01/B")
    assert _extract_plan_course_groups(preview)[a] == "L01/B"
    assert preview["repair"]["changes"] == [{"code": a, "from_group": "L01", "to_group": "L01/B"}]
    assert not repair_plan(ws, flt, base, code=a, target_group="B")


def test_distinct_rescue_goals_rank_the_same_feasible_set():
    ws, flt, codes = _fixture()
    a, b, c = codes

    def option(code, group, day, start=1, remaining=30):
        return WorkspaceSection(
            code=code,
            group=group,
            capacity=50,
            registered=50 - remaining,
            slots=(WorkspaceSlot(day=day, start=start, end=start + 2, weeks=(1,), campus="CS1"),),
        )

    ws = ws.model_copy(
        update={
            "sections": (
                option(a, "L01", 2),
                option(a, "L02", 5, remaining=1),
                option(a, "L03", 3),
                option(b, "L01", 3),
                option(b, "L02", 2, remaining=1),
                option(b, "L03", 4, start=4),
                option(c, "L01", 4),
            )
        }
    )
    base = _primary(ws, flt, codes)
    options = repair_plan(ws, flt, base, code=a)
    by_goal = {g: p for p in options for g in p["repair"]["goals"]}
    assert len(options) == 3
    assert len(by_goal["keep"]["repair"]["changes"]) == 1
    assert by_goal["days"]["repair"]["after_days"] == [2, 3, 4]
    assert by_goal["score"]["rubric_score"] > max(
        by_goal[g]["rubric_score"] for g in ("keep", "days")
    )


def _session(tmp_path):
    ws, flt, codes = _fixture()
    state = AppState(root_dir=tmp_path, workspace=ws, cloud_mode=True, seat_feed_hub=SeatFeedHub())
    state.run_solve(flt)
    variants = state.workspace_store.get_cluster_variants(1)
    source = next(v for v in variants if set(_extract_plan_course_groups(v).values()) == {"L01"})
    return state, source, codes


def _preview(state, source, code):
    return state.workspace_store.preview_repairs(
        1,
        source["selection_id"],
        code=code,
        target_group="L02",
        protected_codes=(),
        full_groups=state.radar_manager.full_groups,
    )


def test_preview_is_single_use_session_local_and_bound_to_current_solve(tmp_path):
    state, source, (a, b, _) = _session(tmp_path)
    other, _, _ = _session(tmp_path)
    store = state.workspace_store
    [choice] = _preview(state, source, a)
    token = choice["selection_id"]
    with store.lock, pytest.raises(StaleWorkspaceError):
        store.resolve_plan_variant_locked(1, token)
    for owner, rank in ((other, 1), (state, 2)):
        with pytest.raises(StaleWorkspaceError):
            owner.workspace_store.apply_repair(
                rank, token, full_groups=owner.radar_manager.full_groups
            )
    selected = store.apply_repair(1, token, full_groups=state.radar_manager.full_groups)
    with store.lock:
        assert store.resolve_plan_variant_locked(1, selected["selection_id"]) == selected
        assert (
            _extract_plan_course_groups(
                store.resolve_plan_variant_locked(1, source["selection_id"])
            )[b]
            == "L01"
        )
    assert _extract_plan_course_groups(selected)[b] == "L02"
    with pytest.raises(StaleWorkspaceError):
        store.apply_repair(1, token, full_groups=state.radar_manager.full_groups)
    [pending] = _preview(state, source, a)
    state.run_solve(state.last_filter)
    with pytest.raises(StaleWorkspaceError):
        store.apply_repair(1, pending["selection_id"], full_groups=state.radar_manager.full_groups)
    with store.lock, pytest.raises(StaleWorkspaceError):
        store.resolve_plan_variant_locked(1, selected["selection_id"])


def test_refresh_revalidates_source_without_reauthorizing_stale_export(tmp_path):
    state, source, (a, b, _) = _session(tmp_path)
    store = state.workspace_store
    ws = state.workspace
    [pending] = _preview(state, source, a)
    full = ws.sections[0].model_copy(update={"registered": 40, "capacity": 40})
    refreshed = ws.model_copy(update={"sections": (full, *ws.sections[1:])})
    with store.lock:
        store.merge_live_sections_locked(refreshed, {a})
        with pytest.raises(StaleWorkspaceError):
            store.resolve_plan_variant_locked(1, source["selection_id"])
    assert state.get_radar_snapshot()["plan_full_groups"][a] == ["L01", "L03"]
    with pytest.raises(StaleWorkspaceError):
        store.apply_repair(1, pending["selection_id"], full_groups=state.radar_manager.full_groups)
    [fresh] = _preview(state, source, a)
    # The displaced course, not just the requested one, can fill up before confirmation.
    lost = ws.sections[4].model_copy(update={"registered": 40, "capacity": 40})
    state.seat_feed_hub.publish_public_sections(ws.dot_dk_name, ws.term, b, [lost])
    with pytest.raises(StaleWorkspaceError):
        store.apply_repair(1, fresh["selection_id"], full_groups=state.radar_manager.full_groups)
    assert not _preview(state, source, a)
    state.seat_feed_hub.publish_public_sections(ws.dot_dk_name, ws.term, b, [ws.sections[4]])
    [reopened] = _preview(state, source, a)
    confirmed = store.apply_repair(
        1, reopened["selection_id"], full_groups=state.radar_manager.full_groups
    )
    with store.lock:
        exported = store.resolve_plan_variant_locked(1, confirmed["selection_id"])
    assert _extract_plan_course_groups(exported)[a] == "L02"


def test_completed_group_can_fill_without_blocking_other_repairs(tmp_path):
    state, source, (a, _, c) = _session(tmp_path)
    ws = state.workspace
    held = ws.sections[5].model_copy(update={"registered": 40, "capacity": 40})
    refreshed = ws.model_copy(update={"sections": (*ws.sections[:5], held)})
    store = state.workspace_store
    with store.lock:
        store.merge_live_sections_locked(refreshed, {c})
    state.seat_feed_hub.publish_public_sections(ws.dot_dk_name, ws.term, c, [held])
    assert not _preview(state, source, a)
    [choice] = store.preview_repairs(
        1,
        source["selection_id"],
        code=a,
        target_group="",
        protected_codes=(c,),
        full_groups=state.radar_manager.full_groups,
    )
    selected = store.apply_repair(
        1, choice["selection_id"], full_groups=state.radar_manager.full_groups
    )
    assert _extract_plan_course_groups(selected)[c] == held.label
    assert _extract_plan_course_groups(selected)[a] == "L02"

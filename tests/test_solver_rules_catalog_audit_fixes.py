"""Comprehensive regression tests for core solver, tables, GPA, rules, catalog, and CLI audit fixes."""

from __future__ import annotations

import csv
import importlib.util
import io
import json
from datetime import UTC, datetime, timedelta, timezone
from http.client import HTTPMessage
from pathlib import Path
from typing import Any
from urllib.response import addinfourl

import pytest
from pydantic import ValidationError

from hcmut_planner.catalog import sync as catalog_sync
from hcmut_planner.catalog.matcher import (
    match_program_for_workspace,
    search_tctd_catalog_courses,
)
from hcmut_planner.catalog.store import (
    load_faculty_shard,
    load_local_overlay,
    save_local_overlay,
)
from hcmut_planner.catalog.sync import (
    _safe_https_fetch,
    _validate_sync_url,
    fetch_remote_hcmut_index,
)
from hcmut_planner.domain.models import (
    BlockedSection,
    CustomBusySlot,
    FriendTargetCourse,
    Grade,
    InteractiveFilter,
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
    WorkspaceSlot,
)
from hcmut_planner.domain.schedule import normalize_mybk_grade, parse_week_mask
from hcmut_planner.planner.cluster import _dedup_identical_sections
from hcmut_planner.planner.eligibility import build_workspace_from_d2_capture
from hcmut_planner.planner.export import export_clusters_csv, export_plan_detail_csv
from hcmut_planner.planner.rubric import (
    _compute_anchor_diff,
    _compute_friend_match_stats,
    _section_matches_friend_group,
    score_plan_rubric,
)
from hcmut_planner.planner.solver import solve_interactive
from hcmut_planner.planner.steps import _compute_safe_steps
from hcmut_planner.planner.variants import enumerate_cluster_variants
from hcmut_planner.rules.academic import (
    B23_MANAGEMENT_CODES,
    _is_qlcn_program,
    assess_tctd_warning,
    is_management_b23,
)
from hcmut_planner.rules.gpa import build_gpa_workspace_summary, simulate_gpa_projection
from hcmut_planner.rules.tracks import is_khmt_major, normalize_section_base_group


def _slot(
    day: int = 2,
    start: int = 2,
    end: int = 4,
    *,
    room: str = "H6-201",
    campus: str = "CS2",
    weeks: tuple[int, ...] = (),
    weeks_raw: str = "",
) -> WorkspaceSlot:
    return WorkspaceSlot(
        day=day,
        start=start,
        end=end,
        room=room,
        campus=campus,
        weeks=weeks,
        weeks_raw=weeks_raw,
    )


def _load_add_changelog_module():
    script_path = Path(__file__).resolve().parents[1] / "scripts" / "add_changelog.py"
    spec = importlib.util.spec_from_file_location("add_changelog_mod", script_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------------------
# 1. Solver & Tables (H-BUG-5..7, M-SOLV-1..8, L-SOLV)
# ---------------------------------------------------------------------------


def test_h_bug_5_alternating_week_same_cell_section_does_not_self_conflict() -> None:
    """Two slots on the same (day, period) for odd/even weeks in one section must solve OPTIMAL."""
    odd_even_d1 = WorkspaceSection(
        code="CO2003",
        group="A01",
        registered=20,
        capacity=60,
        slots=(
            _slot(2, 2, 4, room="H1-101", weeks=(1, 3, 5, 7, 9), weeks_raw="1-3-5-7-9-"),
            _slot(2, 2, 4, room="H6-202", weeks=(2, 4, 6, 8, 10), weeks_raw="-2-4-6-8-0"),
        ),
    )
    odd_even_new = WorkspaceSection(
        code="CO2017",
        group="A01",
        registered=15,
        capacity=60,
        slots=(
            _slot(4, 7, 9, room="H2-101", weeks=(1, 3, 5), weeks_raw="1,3,5"),
            _slot(4, 7, 9, room="H2-202", weeks=(2, 4, 6), weeks_raw="2,4,6"),
        ),
    )
    ws = WorkspaceData(
        term="HK262",
        detected_prefix="A",
        target_semester=4,
        earned_credits=60,
        courses=(
            WorkspaceCourse(code="CO2003", name="CTDL và GT", credits=4, mandatory_term=4),
            WorkspaceCourse(code="CO2017", name="Hệ điều hành", credits=3, mandatory_term=4),
        ),
        registered_d1={"CO2003": "A01"},
        sections=(odd_even_d1, odd_even_new),
    )
    res = solve_interactive(
        ws,
        InteractiveFilter(
            min_credits=7,
            max_credits=12,
            allowed_prefixes=("A",),
            max_workload=5,
        ),
    )
    assert res["status"] == "OPTIMAL"
    assert res["clusters"]
    top = res["clusters"][0]
    assert top["total_credits"] == 7
    assert any(c["code"] == "CO2017" for c in top["added_courses"])


def test_h_bug_6_preserve_d1_orig_cross_prefix_busy_and_missing_orig() -> None:
    """Owned D1 orig must be preserved across prefix filter, busy overflow, and missing D2 section."""
    # Case A: Cross-prefix D1 (orig L01 while allowed_prefixes=('A',)) with allow_d1_edits=True, max_d1_edits=0
    ws_cross = WorkspaceData(
        term="HK262",
        detected_prefix="A",
        target_semester=4,
        earned_credits=60,
        courses=(
            WorkspaceCourse(code="CO2003", name="CTDL và GT", credits=4, mandatory_term=4),
            WorkspaceCourse(code="CO2017", name="Hệ điều hành", credits=3, mandatory_term=4),
        ),
        registered_d1={"CO2003": "L01"},
        sections=(
            WorkspaceSection(
                code="CO2003", group="L01", registered=30, capacity=60, slots=(_slot(2, 2, 4),)
            ),
            WorkspaceSection(
                code="CO2003", group="A01", registered=20, capacity=60, slots=(_slot(3, 2, 4),)
            ),
            WorkspaceSection(
                code="CO2017", group="A01", registered=20, capacity=60, slots=(_slot(4, 2, 4),)
            ),
        ),
    )
    res_cross = solve_interactive(
        ws_cross,
        InteractiveFilter(
            min_credits=7,
            max_credits=12,
            allowed_prefixes=("A",),
            allow_d1_edits=True,
            max_d1_edits=0,
            max_workload=5,
        ),
    )
    assert res_cross["status"] == "OPTIMAL"
    assert res_cross["clusters"]
    step_co2003 = next(st for st in res_cross["clusters"][0]["steps"] if st["code"] == "CO2003")
    assert step_co2003["action"] == "GIỮ NGUYÊN Đ1"
    assert step_co2003["to_group"] == "L01"

    # Case B: allow_d1_edits=True + max_d1_edits=0 + custom_busy_slots hitting D1 orig -> still OPTIMAL
    res_busy_zero = solve_interactive(
        ws_cross,
        InteractiveFilter(
            min_credits=4,
            max_credits=12,
            allowed_prefixes=("A",),
            allow_d1_edits=True,
            max_d1_edits=0,
            max_workload=5,
            custom_busy_slots=(CustomBusySlot(day=2, start_period=2, end_period=4),),
        ),
    )
    assert res_busy_zero["status"] == "OPTIMAL"
    assert res_busy_zero["clusters"]

    # Case C: 2 D1 courses hit custom_busy_slots with max_d1_edits=1 -> swaps 1, keeps 1 orig -> OPTIMAL
    ws_two_busy = WorkspaceData(
        term="HK262",
        detected_prefix="A",
        target_semester=4,
        earned_credits=60,
        courses=(
            WorkspaceCourse(code="CO2003", name="CTDL và GT", credits=4, mandatory_term=4),
            WorkspaceCourse(code="CO2017", name="Hệ điều hành", credits=3, mandatory_term=4),
        ),
        registered_d1={"CO2003": "A01", "CO2017": "A01"},
        sections=(
            WorkspaceSection(
                code="CO2003", group="A01", registered=20, capacity=60, slots=(_slot(2, 2, 4),)
            ),
            WorkspaceSection(
                code="CO2003", group="A02", registered=20, capacity=60, slots=(_slot(4, 2, 4),)
            ),
            WorkspaceSection(
                code="CO2017", group="A01", registered=20, capacity=60, slots=(_slot(3, 2, 4),)
            ),
            WorkspaceSection(
                code="CO2017", group="A02", registered=20, capacity=60, slots=(_slot(5, 2, 4),)
            ),
        ),
    )
    res_two_busy = solve_interactive(
        ws_two_busy,
        InteractiveFilter(
            min_credits=7,
            max_credits=12,
            allowed_prefixes=("A",),
            allow_d1_edits=True,
            max_d1_edits=1,
            max_workload=5,
            custom_busy_slots=(
                CustomBusySlot(day=2, start_period=2, end_period=4),
                CustomBusySlot(day=3, start_period=2, end_period=4),
            ),
        ),
    )
    assert res_two_busy["status"] == "OPTIMAL"
    assert res_two_busy["clusters"]
    assert res_two_busy["clusters"][0]["d1_edits_count"] == 1

    # Case D: Missing D1 orig (not in sections) with other open section still allows 0-edit keep
    ws_missing = WorkspaceData(
        term="HK262",
        detected_prefix="A",
        target_semester=4,
        earned_credits=60,
        courses=(WorkspaceCourse(code="CO2003", name="CTDL và GT", credits=4, mandatory_term=4),),
        registered_d1={"CO2003": "A99"},
        sections=(
            WorkspaceSection(
                code="CO2003", group="A02", registered=20, capacity=60, slots=(_slot(4, 2, 4),)
            ),
        ),
    )
    res_missing = solve_interactive(
        ws_missing,
        InteractiveFilter(
            min_credits=4,
            max_credits=12,
            allowed_prefixes=("A",),
            allow_d1_edits=True,
            max_d1_edits=1,
            max_workload=5,
        ),
    )
    assert res_missing["status"] == "OPTIMAL"
    assert res_missing["clusters"][0]["d1_edits_count"] == 0
    assert res_missing["clusters"][0]["steps"][0]["to_group"] == "A99"


def test_h_bug_7_plan_b_blocked_d1_variants_with_zero_d1_edits() -> None:
    """Blocking a D1 orig section must allow Plan B variants even when allow_d1_edits=False / max=0."""
    ws = WorkspaceData(
        term="HK262",
        detected_prefix="A",
        target_semester=4,
        earned_credits=60,
        courses=(
            WorkspaceCourse(code="CO2017", name="Hệ điều hành", credits=3, mandatory_term=4),
            WorkspaceCourse(code="CO2039", name="Lập trình nâng cao", credits=3, mandatory_term=4),
        ),
        registered_d1={"CO2017": "A01"},
        sections=(
            WorkspaceSection(
                code="CO2017", group="A01", registered=59, capacity=60, slots=(_slot(2, 2, 4),)
            ),
            WorkspaceSection(
                code="CO2017", group="A02", registered=20, capacity=60, slots=(_slot(3, 2, 4),)
            ),
            WorkspaceSection(
                code="CO2017", group="A03", registered=22, capacity=60, slots=(_slot(4, 2, 4),)
            ),
            WorkspaceSection(
                code="CO2039", group="A01", registered=15, capacity=60, slots=(_slot(5, 2, 4),)
            ),
        ),
    )
    for allow_edits, max_edits in ((False, 0), (True, 0)):
        flt = InteractiveFilter(
            min_credits=6,
            max_credits=12,
            allowed_prefixes=("A",),
            allow_d1_edits=allow_edits,
            max_d1_edits=max_edits,
            max_workload=5,
            blocked_sections=(BlockedSection(code="CO2017", group="A01"),),
        )
        res = solve_interactive(ws, flt)
        assert res["status"] == "OPTIMAL"
        top = res["clusters"][0]
        assert top["variant_count"] == 2
        variants = enumerate_cluster_variants(ws, flt, top, max_variants=10)
        assert len(variants) == 2
        groups = {st["to_group"] for v in variants for st in v["steps"] if st["code"] == "CO2017"}
        assert groups == {"A02", "A03"}


def test_m_solv_1_and_2_variants_respect_locks_blocks_and_friend_match_mode() -> None:
    """enumerate_cluster_variants must never re-insert blocked/mismatched-lock groups & must honor friend_match_mode."""
    ws = WorkspaceData(
        term="HK262",
        detected_prefix="A",
        target_semester=4,
        earned_credits=60,
        courses=(
            WorkspaceCourse(code="CO2017", name="Hệ điều hành", credits=3, mandatory_term=4),
            WorkspaceCourse(code="CO2039", name="Lập trình nâng cao", credits=3, mandatory_term=4),
        ),
        sections=(
            # CO2017 A01: Tue P2-4 CS2 open (great schedule)
            WorkspaceSection(
                code="CO2017", group="A01", registered=10, capacity=60, slots=(_slot(3, 2, 4),)
            ),
            # CO2017 A02: Sat P1-3 CS1 tight 58/60 (terrible rubric vs A01)
            WorkspaceSection(
                code="CO2017",
                group="A02",
                registered=58,
                capacity=60,
                slots=(_slot(7, 1, 3, room="B4-101", campus="CS1"),),
            ),
            # CO2017 A03: Thu P2-4 CS2 open (adds a 2nd study day vs A01)
            WorkspaceSection(
                code="CO2017", group="A03", registered=12, capacity=60, slots=(_slot(5, 2, 4),)
            ),
            WorkspaceSection(
                code="CO2039", group="A01", registered=10, capacity=60, slots=(_slot(3, 5, 6),)
            ),
        ),
    )
    base_flt = InteractiveFilter(
        min_credits=6, max_credits=12, allowed_prefixes=("A",), max_workload=5
    )
    base_top = solve_interactive(ws, base_flt)["clusters"][0]

    # 1. Locked to A03 must NOT re-insert stale primary A01
    lock_flt = base_flt.model_copy(update={"locked_groups": {"CO2017": "A03"}})
    locked_vars = enumerate_cluster_variants(ws, lock_flt, base_top, max_variants=10)
    assert locked_vars
    for v in locked_vars:
        co2017_step = next(st for st in v["steps"] if st["code"] == "CO2017")
        assert co2017_step["to_group"] == "A03"

    # 2. Blocked A01 must NOT re-insert A01
    block_flt = base_flt.model_copy(
        update={"blocked_sections": (BlockedSection(code="CO2017", group="A01"),)}
    )
    blocked_vars = enumerate_cluster_variants(ws, block_flt, base_top, max_variants=10)
    assert blocked_vars
    for v in blocked_vars:
        co2017_step = next(st for st in v["steps"] if st["code"] == "CO2017")
        assert co2017_step["to_group"] != "A01"
    below_min = base_flt.model_copy(update={"min_credits": 7})
    assert not enumerate_cluster_variants(ws, below_min, base_top)
    excluded = base_flt.model_copy(update={"excluded_codes": ("CO2017",)})
    assert not enumerate_cluster_variants(ws, excluded, base_top)

    # 3. important_first does NOT override a far higher-rubric A01 with a tight Saturday CS1 friend A02,
    #    whereas max_match DOES promote friend A02 to Variant #1.
    imp_flt = base_flt.model_copy(
        update={
            "friend_targets": (FriendTargetCourse(code="CO2017", group="A02"),),
            "friend_match_mode": "important_first",
        }
    )
    imp_vars = enumerate_cluster_variants(ws, imp_flt, base_top, max_variants=10)
    imp_v0_grp = next(st["to_group"] for st in imp_vars[0]["steps"] if st["code"] == "CO2017")
    assert imp_v0_grp == "A01"

    max_flt = imp_flt.model_copy(update={"friend_match_mode": "max_match"})
    max_vars = enumerate_cluster_variants(ws, max_flt, base_top, max_variants=10)
    max_v0_grp = next(st["to_group"] for st in max_vars[0]["steps"] if st["code"] == "CO2017")
    assert max_v0_grp == "A02"


def test_m_solv_3_to_8_dedup_infeasible_csv_pe_topo_and_tables() -> None:
    """Verify M-SOLV-3..8 and L-SOLV fixes across dedup, 0-cluster status, CSVs, PE diag, topo swaps, and tables."""
    # M-SOLV-3: _dedup_identical_sections retains best-seat open fallback alongside full/tight special
    same_slots = (_slot(2, 2, 4),)
    sec_friend_tight = WorkspaceSection(
        code="CO2017", group="A01", registered=58, capacity=60, slots=same_slots
    )
    sec_open_best = WorkspaceSection(
        code="CO2017", group="A02", registered=10, capacity=60, slots=same_slots
    )
    sec_open_mid = WorkspaceSection(
        code="CO2017", group="A03", registered=35, capacity=60, slots=same_slots
    )
    kept = _dedup_identical_sections(
        "CO2017",
        [sec_friend_tight, sec_open_mid, sec_open_best],
        current_d1_group=None,
        preferred_group_norm="A01",
    )
    assert [s.group for s in kept] == ["A01", "A02"]

    # M-SOLV-4: 0-cluster solve returns INFEASIBLE (never OPTIMAL)
    ws_empty = WorkspaceData(
        term="HK262",
        detected_prefix="A",
        courses=(WorkspaceCourse(code="CO2017", name="Hệ điều hành", credits=3),),
        sections=(),
    )
    res_empty = solve_interactive(ws_empty, InteractiveFilter(min_credits=12, max_credits=18))
    assert res_empty["clusters"] == []
    assert res_empty["status"] == "INFEASIBLE"

    # M-SOLV-5: export_plan_detail_csv exports Periods 13-16; export_clusters_csv includes Sat/Sun when present
    ws_evening_wknd = WorkspaceData(
        term="HK262",
        detected_prefix="A",
        target_semester=4,
        earned_credits=60,
        courses=(
            WorkspaceCourse(code="CO2017", name="Hệ điều hành", credits=3, mandatory_term=4),
            WorkspaceCourse(code="CO2039", name="Lập trình nâng cao", credits=3, mandatory_term=4),
        ),
        sections=(
            WorkspaceSection(
                code="CO2017",
                group="A01",
                registered=15,
                capacity=60,
                slots=(_slot(7, 13, 15, room="H6-201"),),
            ),
            WorkspaceSection(
                code="CO2039",
                group="A01",
                registered=15,
                capacity=60,
                slots=(_slot(8, 2, 4, room="H6-202"),),
            ),
        ),
    )
    res_ew = solve_interactive(
        ws_evening_wknd,
        InteractiveFilter(min_credits=6, max_credits=12, allowed_prefixes=("A",), max_workload=5),
    )
    assert res_ew["clusters"]
    detail_csv = export_plan_detail_csv(res_ew["clusters"][0], "HK262").decode("utf-8-sig")
    assert "Tiết 13" in detail_csv
    assert "Tiết 15" in detail_csv
    assert "CO2017" in detail_csv
    clusters_csv = export_clusters_csv(res_ew).decode("utf-8-sig")
    rows = list(csv.reader(io.StringIO(clusters_csv)))
    assert "Thứ 7" in rows[0]
    assert "Chủ nhật" in rows[0]
    assert "CO2017" in rows[1][rows[0].index("Thứ 7")]
    assert "CO2039" in rows[1][rows[0].index("Chủ nhật")]

    # M-SOLV-6: pairwise_conflicts excludes PE sports from diag_pool
    pe_codes = ("PE1001", "PE1009", "PE1011", "PE1013")
    ws_pe = WorkspaceData(
        term="HK262",
        detected_prefix="A",
        target_semester=4,
        earned_credits=60,
        courses=tuple(
            WorkspaceCourse(code=c, name=f"Thể dục {c}", credits=0, groups=("J.1",))
            for c in pe_codes
        ),
        sections=tuple(
            WorkspaceSection(
                code=c,
                group="A01",
                registered=10,
                capacity=40,
                slots=(_slot(2 + idx, 2, 3),),
            )
            for idx, c in enumerate(pe_codes)
        ),
    )
    res_pe = solve_interactive(
        ws_pe,
        InteractiveFilter(
            min_credits=0, max_credits=12, allowed_prefixes=("A",), focus_track="all"
        ),
    )
    assert res_pe["pairwise_conflicts"] == []

    # M-SOLV-7: _compute_safe_steps topologically sorts dependent D1 swaps (B: T3->T4 before A: T2->T3)
    sec_a_old = WorkspaceSection(code="CO2003", group="A01", slots=(_slot(2, 2, 4),))
    sec_a_new = WorkspaceSection(code="CO2003", group="A02", slots=(_slot(3, 2, 4),))
    sec_b_old = WorkspaceSection(code="CO2017", group="A01", slots=(_slot(3, 2, 4),))
    sec_b_new = WorkspaceSection(code="CO2017", group="A02", slots=(_slot(4, 2, 4),))
    steps_dag = _compute_safe_steps(
        d1_map={"CO2003": "A01", "CO2017": "A01"},
        d1_chosen={"CO2003": sec_a_new, "CO2017": sec_b_new},
        d1_original={"CO2003": sec_a_old, "CO2017": sec_b_old},
        added=[],
        min_gap=2,
        forbid_switch=False,
    )
    swap_codes = [s["code"] for s in steps_dag if s["action"] == "ĐỔI NHÓM Đ1"]
    assert swap_codes == ["CO2017", "CO2003"]

    # Mutual 2-cycle degrades gracefully without dropping either step
    steps_cycle = _compute_safe_steps(
        d1_map={"CO2003": "A01", "CO2017": "A01"},
        d1_chosen={
            "CO2003": sec_a_new,
            "CO2017": WorkspaceSection(code="CO2017", group="A03", slots=(_slot(2, 2, 4),)),
        },
        d1_original={"CO2003": sec_a_old, "CO2017": sec_b_old},
        added=[],
        min_gap=2,
        forbid_switch=False,
    )
    cycle_swaps = [s for s in steps_cycle if s["action"] == "ĐỔI NHÓM Đ1"]
    assert len(cycle_swaps) == 2
    assert all("Đổi chéo" in s["note_detail"] for s in cycle_swaps)

    # M-SOLV-8 & L-SOLV: parse_week_mask("1-15"), ValueError guard, grade codes, subgroup alignment, tight_cnt, WorkspaceSlot
    assert parse_week_mask("1-15") == tuple(range(1, 16))
    assert parse_week_mask("123--678---") == (1, 2, 3, 6, 7, 8)
    for special_code in ("CT", "KD", "KĐ", "V"):
        assert normalize_mybk_grade(None, special_code) == (special_code, None)

    # Unrecognized weeks_raw="Chưa xếp" never crashes solver or d2 capture builder
    ws_free_wk = build_workspace_from_d2_capture(
        {
            "CO2017": {
                "name": "Hệ điều hành",
                "credits": 3,
                "sections": [
                    {
                        "group": "A01",
                        "registered": 10,
                        "capacity": 60,
                        "slots": [
                            {"day": 2, "start": 2, "end": 4, "room": "H6-201", "weeks": "Chưa xếp"}
                        ],
                    }
                ],
            }
        },
        catalog_enrichment={},
        grades=[],
        active=[],
        registered_d1={},
        earned_credits=60,
    )
    res_free_wk = solve_interactive(
        ws_free_wk, InteractiveFilter(min_credits=3, max_credits=12, allowed_prefixes=("A",))
    )
    assert res_free_wk["status"] == "OPTIMAL"

    # Subgroup alignment between _section_matches_friend_group, _compute_friend_match_stats, _compute_anchor_diff
    sec_sub = WorkspaceSection(code="CO2013", group="A01", subgroup="TH1", slots=(_slot(2, 2, 4),))
    assert _section_matches_friend_group(sec_sub, "A01") is True
    assert _section_matches_friend_group(sec_sub, "A01_TH1") is True
    assert _section_matches_friend_group(sec_sub, "A01_TH2") is False
    fm_sub = _compute_friend_match_stats(
        {"CO2013": sec_sub.label}, {"CO2013": "A01"}, {"CO2013"}, "balanced"
    )
    assert fm_sub["matched_exact_groups"] == 1
    ad_sub = _compute_anchor_diff({"CO2013": "A01_TH1"}, {"CO2013": "A01"}, {"CO2013": "A01"})
    assert ad_sub["kept_exact_groups"] == 1
    assert ad_sub["section_diff_count"] == 0

    # ĐHNB Japanese warning must not penalize seat_safety tight_cnt
    cl_jp = {
        "total_credits": 15,
        "added_courses": [],
        "d1_edits_count": 0,
        "d1_edits": [],
        "idle_periods": 0,
        "campus_switches": 0,
        "study_days": 4,
        "free_weekdays": 1,
        "max_daily_periods": 6,
        "has_saturday": False,
        "early_late_count": 0,
        "kn_warnings": [],
        "tight_warnings": ["LA2025 A02 lệch quy tắc Tiếng Nhật (KTMT: A03-A04)"],
        "section_seats": [],
    }
    _, _, breakdown_jp, _ = score_plan_rubric(
        cl_jp, InteractiveFilter(), has_d1=True, max_possible_credits=15
    )
    seat_row = next(r for r in breakdown_jp if r["key"] == "seat_safety")
    assert seat_row["score"] == seat_row["max_score"]

    # WorkspaceSlot rejects start > end
    with pytest.raises(ValidationError):
        WorkspaceSlot(day=2, start=5, end=2)


# ---------------------------------------------------------------------------
# 2. GPA Engine (H-BUG-9..10, M-GPA-1..3, L-GPA-1)
# ---------------------------------------------------------------------------


def test_gpa_engine_audit_fixes_ch_horizon_feasible_active_f_and_retake_rules() -> None:
    """Verify H-BUG-9, H-BUG-10, M-GPA-1..3, and L-GPA-1 end-to-end."""
    # H-BUG-9: Pending "CH" + score=0.0 must be skipped, NOT converted into "F"
    ws_ch = WorkspaceData(
        term="HK262",
        total_credits_required=128,
        courses=(
            WorkspaceCourse(code="CO2003", name="CTDL", credits=4),
            WorkspaceCourse(code="CO2013", name="CSDL", credits=4),
        ),
        grades=(
            Grade(code="CO2003", letter="A", score=9.0),
            Grade(code="CO2013", letter="CH", score=0.0),
        ),
    )
    s_ch = build_gpa_workspace_summary(ws_ch)
    assert s_ch["current"]["computed_gpa_4"] == pytest.approx(4.0)
    assert s_ch["current"]["failed_gpa_credits"] == 0
    assert [g["code"] for g in s_ch["graded_courses"]] == ["CO2003"]

    # H-BUG-10: 118 TC (GPA 3.07) + 16 active new TC in 128 TC CTĐT -> Giỏi (3.20) must be None (not 0.0)
    # Build 118 credits = 29*4 + 2 = 118 TC with average ~3.07 (72 TC B=3.0 + 46 TC B+=3.5? Let's do exact!)
    # 118 TC: 100 TC B (3.0 -> 300) + 18 TC B+ (3.5 -> 63) -> 363 / 118 = 3.07627...
    courses_118 = (
        WorkspaceCourse(code="C0001", name="Block 1", credits=25),
        WorkspaceCourse(code="C0002", name="Block 2", credits=25),
        WorkspaceCourse(code="C0003", name="Block 3", credits=25),
        WorkspaceCourse(code="C0004", name="Block 4", credits=25),
        WorkspaceCourse(code="C0005", name="Block 5", credits=18),
        WorkspaceCourse(code="A0001", name="Active 1", credits=16),
    )
    grades_118 = (
        Grade(code="C0001", letter="B", score=7.5),
        Grade(code="C0002", letter="B", score=7.5),
        Grade(code="C0003", letter="B", score=7.5),
        Grade(code="C0004", letter="B", score=7.5),
        Grade(code="C0005", letter="B+", score=8.2),
    )
    ws_over = WorkspaceData(
        term="HK262",
        total_credits_required=128,
        earned_credits=118,
        courses=courses_118,
        grades=grades_118,
        active=("A0001",),
    )
    s_over = build_gpa_workspace_summary(ws_over)
    gioi = next(t for t in s_over["graduation_horizon"]["targets"] if t["target_gpa4"] == 3.2)
    assert gioi["feasible"] is False
    assert gioi["required_avg_gpa4_all_remaining"] > 4.0
    assert gioi["required_avg_gpa4_after_active"] is None

    # M-GPA-1: 124 TC / 393 pts -> max_possible_grad_raw = 409/128 = 3.1953 (< 3.20), req_all = 4.15 -> feasible=False
    # 393 pts over 124 TC = 62 TC B+ (3.5 -> 217) + 46 TC B (3.0 -> 138) + 12 TC C+ (2.5 -> 30) + 4 TC C (2.0 -> 8) = 393
    ws_border = WorkspaceData(
        term="HK262",
        total_credits_required=128,
        earned_credits=124,
        courses=(
            WorkspaceCourse(code="B0001", name="B1", credits=30),
            WorkspaceCourse(code="B0002", name="B2", credits=30),
            WorkspaceCourse(code="B0003", name="B3", credits=2),
            WorkspaceCourse(code="B0004", name="B4", credits=30),
            WorkspaceCourse(code="B0005", name="B5", credits=16),
            WorkspaceCourse(code="B0006", name="B6", credits=12),
            WorkspaceCourse(code="B0007", name="B7", credits=4),
        ),
        grades=(
            Grade(code="B0001", letter="B+"),
            Grade(code="B0002", letter="B+"),
            Grade(code="B0003", letter="B+"),
            Grade(code="B0004", letter="B"),
            Grade(code="B0005", letter="B"),
            Grade(code="B0006", letter="C+"),
            Grade(code="B0007", letter="C"),
        ),
    )
    s_border = build_gpa_workspace_summary(ws_border)
    gioi_b = next(t for t in s_border["graduation_horizon"]["targets"] if t["target_gpa4"] == 3.2)
    assert gioi_b["required_avg_gpa4_all_remaining"] == pytest.approx(4.15)
    assert gioi_b["feasible"] is False

    # M-GPA-2 & M-GPA-3 & L-GPA-1:
    # - Active retake of failed F course CO1007 (4 TC) reduces remaining_after_active by 4
    # - Unretaken failed F course CO1009 (4 TC) with attempts=2 STILL adds 4 to unretaken_failed_credits (4 hist + 4 unretaken)
    # - Non-GPA RT course CO1011 (3 TC) with attempts=2 has retake_credits == 0
    # - Unmatched workspace.program_id with program_enrichment=None must NOT report 95% catalog confidence
    # - simulate_gpa_projection resolves credits from summary["planned_courses"]
    ws_ret = WorkspaceData(
        term="HK262",
        program_id="nonexistent__major__2099",
        total_credits_required=128,
        earned_credits=116,
        courses=(
            WorkspaceCourse(code="M0001", name="Core 1", credits=30),
            WorkspaceCourse(code="M0002", name="Core 2", credits=30),
            WorkspaceCourse(code="M0003", name="Core 3", credits=30),
            WorkspaceCourse(code="M0004", name="Core 4", credits=26),
            WorkspaceCourse(code="CO1007", name="Rời rạc", credits=4),
            WorkspaceCourse(code="CO1009", name="KTLT", credits=4),
            WorkspaceCourse(code="CO1011", name="Rút môn", credits=3),
            WorkspaceCourse(code="CO3005", name="Planned", credits=3),
        ),
        grades=(
            Grade(code="M0001", letter="B+"),
            Grade(code="M0002", letter="B+"),
            Grade(code="M0003", letter="B+"),
            Grade(code="M0004", letter="B+"),
            Grade(code="CO1007", letter="F", attempts=1),
            Grade(code="CO1009", letter="F", attempts=2),
            Grade(code="CO1011", letter="RT", attempts=2),
        ),
        active=("CO1007",),
    )
    s_ret = build_gpa_workspace_summary(
        ws_ret,
        planned_courses=[{"code": "CO3005", "name": "Planned", "credits": 3, "source": "plan"}],
    )
    assert s_ret["credit_reconciliation"]["remaining_to_graduate_now"] == 12
    assert s_ret["credit_reconciliation"]["remaining_after_active"] == 8
    # History retake = CO1009 (4 * (2-1) = 4), CO1011 RT = 0; active retake = CO1007 (4); unretaken F = CO1009 (4) -> total 12
    by_code_ret = {g["code"]: g for g in s_ret["graded_courses"]}
    assert by_code_ret["CO1011"]["retake_credits"] == 0
    assert s_ret["credit_reconciliation"]["retake_total_credits"] == 12
    assert s_ret["program_context"]["match_source"] != "catalog"
    assert s_ret["program_context"]["confidence_pct"] == 0

    proj = simulate_gpa_projection(
        s_ret,
        active_targets=[{"code": "CO3005", "target_letter": "A"}],
    )
    assert proj["projected_credits"] == s_ret["current"]["gpa_credits"] + 3


# ---------------------------------------------------------------------------
# 3. Rules, Catalog & Changelog CLI (H-BUG-11..13, M-RULE-1..2, L-RULE, M-CLI-1)
# ---------------------------------------------------------------------------


def test_h_bug_11_12_13_m_rule_1_2_and_l_rule() -> None:
    """Verify is_khmt_major, unified 8-code B.2.3, major auto-detect, TCTD M-RULE-1, sync hardening & L-RULE."""
    # H-BUG-11: CSE faculty name containing "Kỹ thuật Máy tính" must NOT misclassify KHMT
    assert (
        is_khmt_major(
            program_id="cse__khoa_hoc_may_tinh__2024",
            major_name="Khoa học Máy tính",
            program_name="Khoa học Máy tính - Khoa Khoa học và Kỹ thuật Máy tính",
        )
        is True
    )
    assert (
        is_khmt_major(
            program_name="Khoa học Máy tính - Khoa Khoa học và Kỹ thuật Máy tính",
        )
        is True
    )
    assert (
        is_khmt_major(
            program_name="Kỹ thuật Máy tính - Khoa Khoa học và Kỹ thuật Máy tính",
        )
        is False
    )
    assert is_khmt_major(program_id="cse__ky_thuat_may_tinh__2024", program_name="7480106") is False

    # H-BUG-12: Canonical 8-code B.2.3 set unified & canonical_category='free_elective' does NOT bypass;
    # 7 strict B.2.3 codes stay blocked for TCTD while IM1021 is a whole-school TCTD exemption (except QLCN/conflict).
    expected_b23 = {"IM1013", "IM1021", "IM1023", "IM1025", "IM1027", "IM1031", "IM3001", "ME1019"}
    assert B23_MANAGEMENT_CODES == expected_b23
    for code in ("IM1021", "IM1031", "ME1019", "IM1023"):
        assert is_management_b23(code, (), canonical_category="free_elective") is True
    for code in ("IM1031", "ME1019", "IM1023"):
        warn = assess_tctd_warning(code, "Quản lý", outside_ctdt=True, b23_done=True)
        assert warn is not None and warn["severity"] == "warning"
        res_search = search_tctd_catalog_courses(query=code)
        if res_search["items"]:
            assert res_search["items"][0]["eligible"] is False
    # IM1021 whole-school exemption: eligible for non-QLCN without conflict, warned for QLCN or IM1031 conflict
    im1021_ok = assess_tctd_warning(
        "IM1021",
        "Khởi nghiệp",
        outside_ctdt=True,
        program_id="cse__khoa_hoc_may_tinh__2024",
        b23_done=True,
    )
    assert im1021_ok is not None and im1021_ok["severity"] == "info"
    im1021_conflict = assess_tctd_warning(
        "IM1021",
        "Khởi nghiệp",
        outside_ctdt=True,
        program_id="cse__khoa_hoc_may_tinh__2024",
        b23_done=True,
        taken_codes=("IM1031",),
    )
    assert im1021_conflict is not None and im1021_conflict["severity"] == "warning"

    # H-BUG-13: MT faculty must not be hijacked by CSE MOET substring; im/ch/mt faculties auto-detect via 2xxx-4xxx
    env_codes = ["EN2001", "EN2003", "EN3005", "EN3007", "EN3011", "MT1003", "PH1003"]
    # The environmental engineering programs for 2021–2023 tie on these courses.
    assert match_program_for_workspace("MT", env_codes) is None
    mt_match = match_program_for_workspace("MT", env_codes, preferred_cohort=2023)
    assert mt_match is not None
    assert mt_match["id"].startswith("mt__")

    for fac_id, prefix in (("im", "IM"), ("ch", "CH"), ("mt", "EN")):
        shard = load_faculty_shard(fac_id)
        sample_prog = next(iter(shard.values()))
        upper_codes = [
            c
            for c in sample_prog["courses"]
            if c.startswith(prefix) and len(c) == 6 and c[2] in "234"
        ][:10]
        assert upper_codes
        matched = match_program_for_workspace("", upper_codes)
        assert matched is not None and matched["faculty_id"] == fac_id

    # Stage-1 multiple MOET matches tie-break by course overlap instead of dict insertion order
    synth_catalog = {
        "programs": {
            "prog_a": {
                "id": "prog_a",
                "faculty_id": "cse",
                "faculty": "CSE",
                "major": "Track A",
                "cohort": "2024",
                "cohort_year": 2024,
                "program_code": "DH_CQ_A_7480101_2024",
                "primary_prefixes": ["CO"],
                "courses": {"CO2001": {}, "CO3001": {}, "CO3002": {}},
            },
            "prog_b": {
                "id": "prog_b",
                "faculty_id": "cse",
                "faculty": "CSE",
                "major": "Track B",
                "cohort": "2024",
                "cohort_year": 2024,
                "program_code": "DH_CQ_B_7480101_2024",
                "primary_prefixes": ["CO"],
                "courses": {"CO2099": {}, "CO3098": {}, "CO3099": {}},
            },
        }
    }
    tie_match = match_program_for_workspace(
        "7480101", ["CO2099", "CO3098", "CO3099"], catalog=synth_catalog
    )
    assert tie_match is not None and tie_match["id"] == "prog_b"

    # M-RULE-1: CO3061 ("Nhập môn Trí tuệ Nhân tạo") & PH2xxx major courses are eligible for TCTD
    res_ai = search_tctd_catalog_courses(query="CO3061")
    assert len(res_ai["items"]) == 1
    assert res_ai["items"][0]["code"] == "CO3061"
    assert res_ai["items"][0]["eligible"] is True
    warn_ai = assess_tctd_warning(
        "CO3061", "Nhập môn Trí tuệ Nhân tạo", outside_ctdt=True, home_category="major_elective"
    )
    assert warn_ai is not None and warn_ai["severity"] == "info"

    res_ph = search_tctd_catalog_courses(query="PH2001")
    assert len(res_ph["items"]) == 1
    assert res_ph["items"][0]["eligible"] is True
    warn_ph = assess_tctd_warning(
        "PH2001", "Cơ sở kỹ thuật y sinh", outside_ctdt=True, home_category="major_core"
    )
    assert warn_ph is not None and warn_ph["severity"] == "info"

    # L-RULE: hyphenated base group & _is_qlcn_program("im")
    assert normalize_section_base_group("A01-A01") == "A01"
    assert normalize_section_base_group("a2-th1") == "A02"
    assert _is_qlcn_program("im") is True
    assert _is_qlcn_program("IM") is True


def test_m_rule_2_cohorts_grouped_sync_url_port_size_cap_and_atomic_writes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify M-RULE-2 cohort merge, sync port/size hardening, and atomic overlay/PDF writes."""
    # 1. _validate_sync_url enforces port in (None, 443)
    assert _validate_sync_url("https://hcmut.edu.vn/path") == "https://hcmut.edu.vn/path"
    assert _validate_sync_url("https://hcmut.edu.vn:443/path") == "https://hcmut.edu.vn:443/path"
    with pytest.raises(ValueError, match="non-443"):
        _validate_sync_url("https://hcmut.edu.vn:8443/path")

    # 2. _safe_https_fetch enforces max_bytes cap
    class _FakeOpener:
        def __init__(self, body: bytes) -> None:
            self.addheaders: list[tuple[str, str]] = []
            self._body = body

        def open(self, url: str, timeout: int = 25):
            hdrs = HTTPMessage()
            hdrs["Content-Type"] = "application/octet-stream"
            return addinfourl(io.BytesIO(self._body), hdrs, url, code=200)

    monkeypatch.setattr(
        catalog_sync.urllib.request,
        "build_opener",
        lambda *handlers: _FakeOpener(b"A" * 2048),
    )
    with pytest.raises(ValueError, match="exceeded"):
        _safe_https_fetch("https://hcmut.edu.vn/test.pdf", max_bytes=1024)

    # 3. fetch_remote_hcmut_index merges ctdt & khgd under same cohort_year even when labels differ
    fake_chunk_js = """
    "use strict";
    e.a = function() {
      return r.createElement("table", null,
        r.createElement("tbody", null,
          r.createElement("tr", null,
            r.createElement("td", {rowSpan: 1}, "Khoa Khoa học và Kỹ thuật Máy tính"),
            r.createElement("td", null, "Khoa học Máy tính"),
            r.createElement("td", null, ""),
            r.createElement("td", null, r.createElement("a", {href: "https://drive.google.com/file/d/CTDT_FILE_ID_123456/view"}, "Từ 2024")),
            r.createElement("td", null, r.createElement("a", {href: "https://drive.google.com/file/d/KHGD_FILE_ID_654321/view"}, "Khóa 2024"))
          )
        )
      );
    };
    """

    def _fake_fetch(url: str, **kwargs: Any) -> tuple[bytes, str]:
        if "chuong-trinh-dao-tao" in url:
            return b'<script src="/js/home/home.12345.js"></script>', "text/html"
        if "home.12345.js" in url:
            return (
                b'path:"/bai-viet/chuong-trinh-dao-tao-tu-khoa-2019",component:n.e(42),u:"js/home/"+e+"."+{42:"abc999"}+".js"',
                "application/javascript",
            )
        return fake_chunk_js.encode("utf-8"), "application/javascript"

    monkeypatch.setattr(catalog_sync, "_safe_https_fetch", _fake_fetch)
    remote = fetch_remote_hcmut_index()
    assert len(remote["rows"]) == 1
    row = remote["rows"][0]
    assert row["cohort_year"] == 2024
    assert row["file_ids"] == {
        "ctdt": "CTDT_FILE_ID_123456",
        "khgd": "KHGD_FILE_ID_654321",
    }

    # 4. save_local_overlay writes atomically without leaving .tmp files
    overlay_data = {
        "schema_version": 2,
        "updated_at": "2026-12-08T10:00:00+00:00",
        "courses": {"CO9999": {"name": "Test", "credits": 3}},
        "programs": {},
        "source_file_ids": {},
    }
    save_local_overlay(tmp_path, overlay_data)
    loaded = load_local_overlay(tmp_path)
    assert loaded["courses"]["CO9999"]["name"] == "Test"
    cache_dir = tmp_path / "data" / "cache"
    assert not any(p.name.endswith(".tmp") for p in cache_dir.iterdir())


def test_m_cli_1_add_changelog_naive_now_bom_and_atomic_write(tmp_path: Path) -> None:
    """scripts/add_changelog.py normalizes naive now to +07:00, reads UTF-8 BOM, and writes atomically."""
    mod = _load_add_changelog_module()
    cl_path = tmp_path / "changelog.json"
    # Pre-seed with UTF-8 BOM
    seed = [
        {
            "id": "2026-12-07-seed",
            "deployed_at": "2026-12-07T09:00:00+07:00",
            "title": "Bản cũ",
            "bullets": ["Cũ"],
            "updates_tm_script": False,
        }
    ]
    cl_path.write_text(json.dumps(seed, ensure_ascii=False), encoding="utf-8-sig")

    naive_now = datetime(2026, 12, 8, 10, 30, 0)
    entry = mod.add_changelog_entry(
        title="Sửa lỗi solver & GPA",
        bullets=["Xếp lịch: sửa lỗi tự xung đột slot tuần chẵn lẻ."],
        updates_tm_script=False,
        path=cl_path,
        now=naive_now,
    )
    # Naive datetime MUST keep 10:30:00+07:00 (NOT shift +7h to 17:30:00 on UTC hosts)
    assert entry["deployed_at"] == "2026-12-08T10:30:00+07:00"

    # Aware UTC datetime converts accurately to +07:00
    utc_now = datetime(2026, 12, 8, 3, 45, 0, tzinfo=UTC)
    entry2 = mod.add_changelog_entry(
        title="Kiểm tra múi giờ UTC",
        bullets=["CLI: chuyển múi giờ chuẩn Asia/Ho_Chi_Minh."],
        path=cl_path,
        now=utc_now,
    )
    assert entry2["deployed_at"] == "2026-12-08T10:45:00+07:00"

    # Verify atomic write persisted all 3 entries and left zero .tmp files
    parsed = json.loads(cl_path.read_text(encoding="utf-8"))
    assert len(parsed) == 3
    assert parsed[0]["id"] == entry2["id"]
    assert parsed[1]["id"] == entry["id"]
    assert parsed[2]["id"] == "2026-12-07-seed"
    assert not any(p.name.endswith(".tmp") for p in tmp_path.iterdir())
    # Ensure timedelta import check stays valid for timezone comparisons
    assert timezone(timedelta(hours=7)) == mod._VN_TZ

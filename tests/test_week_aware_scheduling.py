"""School-wide week-aware scheduling, overlap-grid UI, and .graphify harness tests."""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import threading
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen

import pytest

from hcmut_planner import webapp
from hcmut_planner.domain.models import (
    Grade,
    InteractiveFilter,
    Slot,
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
    WorkspaceSlot,
)
from hcmut_planner.domain.schedule import (
    day_has_campus_switch,
    day_has_lunch_clash,
    day_week_period_patterns,
    parse_week_mask,
    section_has_campus_switch,
    section_schedule_signature,
    sections_conflict,
    slot_week_set,
    slots_conflict,
    slots_share_week,
)
from hcmut_planner.planner.scoring import _dedup_identical_sections, _lunch_break_check
from hcmut_planner.planner.solver import solve_interactive
from hcmut_planner.planner.variants import enumerate_cluster_variants

REPO_ROOT = Path(__file__).resolve().parent.parent


def _wslot(
    day: int,
    start: int,
    end: int,
    *,
    campus: str = "CS1",
    room: str = "A4-504",
    weeks: tuple[int, ...] = (),
    weeks_raw: str = "",
) -> WorkspaceSlot:
    return WorkspaceSlot(
        day=day,
        start=start,
        end=end,
        campus=campus,  # type: ignore[arg-type]
        room=room,
        weeks=weeks,
        weeks_raw=weeks_raw,
    )


def _load_refresh_graphify_module() -> Any:
    script_path = REPO_ROOT / "scripts" / "refresh_graphify.py"
    spec = importlib.util.spec_from_file_location("refresh_graphify_mod", script_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------------------
# 1. Layer 0 domain.schedule primitives
# ---------------------------------------------------------------------------


def test_domain_week_set_and_mask_parsing() -> None:
    """Layer 0 week parsing handles MyBK positional, dashless, 1-dash, pipe, ranges, and invalid raw."""
    assert parse_week_mask("-------8-0-2-4-----") == (8, 10, 12, 14)
    assert parse_week_mask("------7-9-1-3------") == (7, 9, 11, 13)
    assert parse_week_mask("1-3-5-7") == (1, 3, 5, 7)
    assert parse_week_mask("1-7") == (1, 2, 3, 4, 5, 6, 7)
    assert parse_week_mask("8-15") == (8, 9, 10, 11, 12, 13, 14, 15)
    assert parse_week_mask("123456789012345") == tuple(range(1, 16))
    assert parse_week_mask("1234567") == (1, 2, 3, 4, 5, 6, 7)
    assert parse_week_mask("123-567") == (1, 2, 3, 5, 6, 7)
    assert parse_week_mask("123") == (1, 2, 3)
    assert parse_week_mask("-2345") == (2, 3, 4, 5)
    assert parse_week_mask("--|--|37|38|39|--|41") == (37, 38, 39, 41)
    assert parse_week_mask("1|2|3|--|5|6|") == (1, 2, 3, 5, 6)
    assert parse_week_mask("--|--|--") == ()

    for bad_raw in ("999", "99", "1-60", "-5", "1-", "100-200", "1|abc|3", "1|60|3", "Chưa xếp"):
        with pytest.raises(ValueError):
            parse_week_mask(bad_raw)

    sl_first_dashless = _wslot(5, 2, 4, weeks=(), weeks_raw="1234567")
    sl_second_half = _wslot(5, 2, 4, weeks=(), weeks_raw="-------89012345")
    assert not slots_share_week(sl_first_dashless, sl_second_half)

    sl_raw_only = _wslot(3, 9, 12, weeks=(), weeks_raw="-------8-0-2-4-----")
    assert slot_week_set(sl_raw_only) == frozenset({8, 10, 12, 14})

    sl_legacy = Slot(day=3, start=9, end=12, campus="CS1", weeks=(7, 9, 11, 13))
    assert slot_week_set(sl_legacy) == frozenset({7, 9, 11, 13})
    assert not slots_share_week(sl_raw_only, sl_legacy)

    sl_unknown = _wslot(3, 9, 12, weeks=(), weeks_raw="Chưa xếp")
    assert slot_week_set(sl_unknown) == frozenset()
    assert slots_share_week(sl_raw_only, sl_unknown) is True
    assert slots_share_week(sl_unknown, sl_legacy) is True
    assert slots_share_week(sl_unknown, _wslot(3, 9, 12)) is True


def test_domain_slots_conflict_signature_switch_and_lunch() -> None:
    """slots_conflict, signature, campus switch, and lunch clash honor shared vs disjoint weeks."""
    even_cs1 = _wslot(3, 9, 12, campus="CS1", weeks=(8, 10, 12, 14))
    odd_cs1 = _wslot(3, 9, 12, campus="CS1", weeks=(7, 9, 11, 13))
    shared_cs1 = _wslot(3, 11, 12, campus="CS1", weeks=(8, 9))
    unknown_cs1 = _wslot(3, 9, 12, campus="CS1", weeks=())

    assert not slots_conflict(even_cs1, odd_cs1, min_gap=2, forbid_switch=False)
    assert slots_conflict(even_cs1, shared_cs1, min_gap=2, forbid_switch=False)
    assert slots_conflict(even_cs1, unknown_cs1, min_gap=2, forbid_switch=False)

    half1_cs1 = _wslot(4, 2, 4, campus="CS1", weeks=(1, 2, 3, 4, 5, 6, 7))
    half2_cs2 = _wslot(4, 5, 6, campus="CS2", weeks=(8, 9, 10, 11, 12, 13, 14, 15))
    overlap_cs2 = _wslot(4, 5, 6, campus="CS2", weeks=(7, 8, 9))

    assert not slots_conflict(half1_cs1, half2_cs2, min_gap=2, forbid_switch=True)
    assert not day_has_campus_switch([half1_cs1, half2_cs2])
    assert slots_conflict(half1_cs1, overlap_cs2, min_gap=2, forbid_switch=False)
    assert slots_conflict(half1_cs1, overlap_cs2, min_gap=0, forbid_switch=True)
    assert day_has_campus_switch([half1_cs1, overlap_cs2])
    assert day_has_campus_switch([half1_cs1, _wslot(4, 9, 10, campus="CS2")])

    p56_h1 = _wslot(2, 5, 6, weeks=(1, 2, 3, 4, 5, 6, 7))
    p78_h2 = _wslot(2, 7, 8, weeks=(8, 9, 10, 11, 12, 13, 14, 15))
    p78_shared = _wslot(2, 7, 8, weeks=(7, 9, 11))
    assert not day_has_lunch_clash([p56_h1, p78_h2])
    assert day_has_lunch_clash([p56_h1, p78_shared])
    assert day_has_lunch_clash([p56_h1, _wslot(2, 7, 8)])

    patterns = day_week_period_patterns(
        [
            _wslot(5, 2, 3, weeks=(1, 2, 3)),
            _wslot(5, 9, 10, weeks=(4, 5, 6)),
        ]
    )
    assert set(patterns) == {frozenset({2, 3}), frozenset({9, 10})}

    sec_even = WorkspaceSection(code="CO2039", group="A01_A01", slots=(even_cs1,))
    sec_odd = WorkspaceSection(code="CO2039", group="A01_A02", slots=(odd_cs1,))
    sec_even_raw = WorkspaceSection(
        code="CO2039",
        group="A01_A03",
        slots=(_wslot(3, 9, 12, campus="CS1", weeks=(), weeks_raw="-------8-0-2-4-----"),),
    )
    assert section_schedule_signature(sec_even) != section_schedule_signature(sec_odd)
    assert section_schedule_signature(sec_even) == section_schedule_signature(sec_even_raw)
    assert not sections_conflict(sec_even, sec_odd, min_gap=2, forbid_switch=True)


# ---------------------------------------------------------------------------
# 2. CSE real screenshot case: CO2039 + CO2017 alternating Tuesday Labs
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("pre_parsed_weeks", (True, False))
def test_cse_co2039_and_co2017_disjoint_tuesday_labs_solve_together(
    pre_parsed_weeks: bool,
) -> None:
    """CO2039 (even weeks) + CO2017 (odd weeks) on Tue P9-12/14 solve OPTIMAL and keep D1 safe."""
    even_mask = "-------8-0-2-4-----"
    odd_mask = "------7-9-1-3------"
    full_mask = "123-4567-90123456---"

    co2039_sec = WorkspaceSection(
        code="CO2039",
        group="A04_A04",
        registered=30,
        capacity=50,
        slots=(
            _wslot(
                3,
                9,
                14,
                campus="CS1",
                room="A4-504",
                weeks=(8, 10, 12, 14) if pre_parsed_weeks else (),
                weeks_raw=even_mask,
            ),
            _wslot(
                4,
                5,
                6,
                campus="CS1",
                room="A5-103",
                weeks=parse_week_mask(full_mask) if pre_parsed_weeks else (),
                weeks_raw=full_mask,
            ),
        ),
    )
    co2017_sec = WorkspaceSection(
        code="CO2017",
        group="A02_A02",
        registered=28,
        capacity=50,
        slots=(
            _wslot(
                3,
                9,
                12,
                campus="CS1",
                room="A4-504",
                weeks=(7, 9, 11, 13) if pre_parsed_weeks else (),
                weeks_raw=odd_mask,
            ),
            _wslot(
                4,
                9,
                11,
                campus="CS1",
                room="A5-103",
                weeks=parse_week_mask(full_mask) if pre_parsed_weeks else (),
                weeks_raw=full_mask,
            ),
        ),
    )
    ws = WorkspaceData(
        term="HK262",
        program_name="Khoa học Máy tính (ĐHNB)",
        detected_prefix="A",
        target_semester=4,
        earned_credits=60,
        courses=(
            WorkspaceCourse(code="CO2039", name="Lập trình nâng cao", credits=3, mandatory_term=4),
            WorkspaceCourse(code="CO2017", name="Hệ điều hành", credits=3, mandatory_term=4),
        ),
        registered_d1={"CO2039": "A04_A04"},
        sections=(co2039_sec, co2017_sec),
    )
    res = solve_interactive(
        ws,
        InteractiveFilter(
            min_credits=6,
            max_credits=12,
            allowed_prefixes=("A",),
            allow_d1_edits=False,
            max_d1_edits=0,
            max_workload=5,
        ),
    )
    assert res["status"] == "OPTIMAL"
    assert res["clusters"]
    top = res["clusters"][0]
    assert top["total_credits"] == 6
    assert any(c["code"] == "CO2017" for c in top["added_courses"])
    assert top["d1_edits_count"] == 0
    assert res["pairwise_conflicts"] == []

    # CO2017 does not clash with D1 CO2039, so Trợ lý ĐKMH puts it in safe "Giữ chỗ trước" step
    add_step = next(st for st in top["steps"] if st["code"] == "CO2017")
    assert add_step["action"] == "ĐĂNG KÝ MỚI Đ2"
    assert "không đụng Đ1" in add_step["note"]

    tue_items = top["day_schedule"]["3"]
    by_code = {it["code"]: it for it in tue_items}
    assert set(by_code) == {"CO2039", "CO2017"}
    assert by_code["CO2039"]["week_list"] == [8, 10, 12, 14]
    assert by_code["CO2017"]["week_list"] == [7, 9, 11, 13]


# ---------------------------------------------------------------------------
# 3. School-wide generalization across CK, EE, CH, XD & multiple tracks
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("faculty_case", "prefix", "code_a", "name_a", "weeks_a", "code_b", "name_b", "weeks_b"),
    (
        (
            "CK_CQ_half_semester_workshop_vs_politics",
            "L",
            "ME2015",
            "Thực tập xưởng Cơ khí",
            "1-7",
            "SP1033",
            "Kinh tế chính trị Mác - Lênin",
            "8-15",
        ),
        (
            "EE_CTQT_alternating_labs",
            "CN",
            "EE2005",
            "Thí nghiệm Tín hiệu và Hệ thống",
            "1-3-5-7-9-1-3--",
            "EE2009",
            "Thí nghiệm Mạch điện tử",
            "-2-4-6-8-0-2-4-",
        ),
        (
            "CH_PFIEV_split_chemistry_lab_vs_seminar",
            "VP",
            "CH2013",
            "Thí nghiệm Hóa hữu cơ",
            "1-6",
            "CH2021",
            "Chuyên đề Kỹ thuật Hóa học",
            "7-14",
        ),
        (
            "XD_CNTN_biweekly_structural_lab_vs_skills",
            "TN",
            "CI2019",
            "Thí nghiệm Cơ học kết cấu",
            "1,3,5,7,9",
            "CI2025",
            "Đồ án Thiết kế Kết cấu",
            "2,4,6,8,10",
        ),
    ),
)
def test_school_wide_disjoint_week_co_scheduling_across_faculties_and_tracks(
    faculty_case: str,
    prefix: str,
    code_a: str,
    name_a: str,
    weeks_a: str,
    code_b: str,
    name_b: str,
    weeks_b: str,
) -> None:
    """Disjoint-week courses co-schedule cleanly across CK/EE/CH/XD and CQ/CTQT/PFIEV/CNTN."""
    ws = WorkspaceData(
        term="HK262",
        detected_prefix=prefix,
        target_semester=4,
        earned_credits=55,
        grades=(
            Grade(code="PH1003", letter="B", score=7.5),
            Grade(code="PH1005", letter="B", score=7.5),
            Grade(code="SP1031", letter="B", score=7.5),
        ),
        courses=(
            WorkspaceCourse(code=code_a, name=name_a, credits=3, mandatory_term=4),
            WorkspaceCourse(code=code_b, name=name_b, credits=3, mandatory_term=4),
        ),
        sections=(
            WorkspaceSection(
                code=code_a,
                group=f"{prefix}01",
                registered=15,
                capacity=60,
                slots=(_wslot(5, 2, 5, campus="CS2", room="H6-201", weeks_raw=weeks_a),),
            ),
            WorkspaceSection(
                code=code_b,
                group=f"{prefix}01",
                registered=18,
                capacity=60,
                slots=(_wslot(5, 2, 5, campus="CS2", room="H3-104", weeks_raw=weeks_b),),
            ),
        ),
    )
    res = solve_interactive(
        ws,
        InteractiveFilter(
            min_credits=6,
            max_credits=9,
            allowed_prefixes=(prefix,),
            exclude_projects=False,
            exclude_political_skip=False,
            max_workload=5,
        ),
    )
    assert res["status"] == "OPTIMAL", faculty_case
    assert res["clusters"], faculty_case
    top = res["clusters"][0]
    assert {c["code"] for c in top["added_courses"]} == {code_a, code_b}
    assert top["idle_periods"] == 0
    assert top["campus_switches"] == 0


def test_zero_credit_half_term_gdqp_co_schedules_with_disjoint_major_course() -> None:
    """0-TC GDQP (MI1003, weeks 1-4) co-schedules with a disjoint-week major course (weeks 5-15)."""
    ws = WorkspaceData(
        term="HK262",
        detected_prefix="L",
        target_semester=2,
        earned_credits=20,
        courses=(
            WorkspaceCourse(code="MI1003", name="Giáo dục quốc phòng", credits=0, mandatory_term=2),
            WorkspaceCourse(code="GE1013", name="Khoa học Trái đất", credits=3, mandatory_term=2),
        ),
        sections=(
            WorkspaceSection(
                code="MI1003",
                group="L01",
                registered=10,
                capacity=60,
                slots=(_wslot(6, 2, 5, campus="CS2", room="H1-102", weeks_raw="1-4"),),
            ),
            WorkspaceSection(
                code="GE1013",
                group="L01",
                registered=12,
                capacity=60,
                slots=(_wslot(6, 2, 5, campus="CS2", room="H6-204", weeks_raw="5-15"),),
            ),
        ),
    )
    res = solve_interactive(
        ws,
        InteractiveFilter(
            min_credits=3,
            max_credits=6,
            allowed_prefixes=("L",),
            zero_credit_mode="include",
            max_workload=5,
        ),
    )
    assert res["status"] == "OPTIMAL"
    assert res["clusters"]
    assert {c["code"] for c in res["clusters"][0]["added_courses"]} == {"MI1003", "GE1013"}


# ---------------------------------------------------------------------------
# 4. Cross-campus CS1 <-> CS2 travel, gap, forbid_switch, and switch counting
# ---------------------------------------------------------------------------


def test_cross_campus_switch_and_travel_gap_disjoint_vs_shared_weeks() -> None:
    """CS1<->CS2 on same weekday is free on disjoint weeks, blocked/counted on shared weeks."""
    base_courses = (
        WorkspaceCourse(code="ME2001", name="Cơ học lý thuyết", credits=3, mandatory_term=3),
        WorkspaceCourse(code="EE2001", name="Mạch điện", credits=3, mandatory_term=3),
    )

    # Disjoint weeks (1-7 CS1 P2-4 vs 8-15 CS2 P5-6): gap=0, forbid_same_day_switch=True -> OPTIMAL & 0 switches!
    ws_disjoint = WorkspaceData(
        term="HK262",
        detected_prefix="L",
        target_semester=3,
        earned_credits=40,
        courses=base_courses,
        sections=(
            WorkspaceSection(
                code="ME2001",
                group="L01",
                slots=(_wslot(3, 2, 4, campus="CS1", room="B4-201", weeks_raw="1-7"),),
            ),
            WorkspaceSection(
                code="EE2001",
                group="L01",
                slots=(_wslot(3, 5, 6, campus="CS2", room="H1-101", weeks_raw="8-15"),),
            ),
        ),
    )
    res_disjoint = solve_interactive(
        ws_disjoint,
        InteractiveFilter(
            min_credits=6,
            max_credits=9,
            allowed_prefixes=("L",),
            min_gap_periods=3,
            forbid_same_day_switch=True,
            max_workload=5,
        ),
    )
    assert res_disjoint["status"] == "OPTIMAL"
    top_d = res_disjoint["clusters"][0]
    assert {c["code"] for c in top_d["added_courses"]} == {"ME2001", "EE2001"}
    assert top_d["campus_switches"] == 0
    assert top_d["idle_periods"] == 0

    # Shared week 8 (1-8 CS1 P2-4 vs 8-15 CS2 P5-6):
    ws_shared = ws_disjoint.model_copy(
        update={
            "sections": (
                WorkspaceSection(
                    code="ME2001",
                    group="L01",
                    slots=(_wslot(3, 2, 4, campus="CS1", room="B4-201", weeks_raw="1-8"),),
                ),
                WorkspaceSection(
                    code="EE2001",
                    group="L01",
                    slots=(_wslot(3, 5, 6, campus="CS2", room="H1-101", weeks_raw="8-15"),),
                ),
            )
        }
    )
    # Blocked by forbid_same_day_switch=True
    res_forbid = solve_interactive(
        ws_shared,
        InteractiveFilter(
            min_credits=6,
            max_credits=9,
            allowed_prefixes=("L",),
            min_gap_periods=0,
            forbid_same_day_switch=True,
            max_workload=5,
        ),
    )
    assert not res_forbid["clusters"]

    # Blocked by min_gap_periods=2 (gap=0 < 2)
    res_gap = solve_interactive(
        ws_shared,
        InteractiveFilter(
            min_credits=6,
            max_credits=9,
            allowed_prefixes=("L",),
            min_gap_periods=2,
            forbid_same_day_switch=False,
            max_workload=5,
        ),
    )
    assert not res_gap["clusters"]

    # Allowed when min_gap_periods=0 and forbid_same_day_switch=False, and counts 1 real switch
    res_ok = solve_interactive(
        ws_shared,
        InteractiveFilter(
            min_credits=6,
            max_credits=9,
            allowed_prefixes=("L",),
            min_gap_periods=0,
            forbid_same_day_switch=False,
            max_workload=5,
        ),
    )
    assert res_ok["status"] == "OPTIMAL"
    assert res_ok["clusters"][0]["campus_switches"] == 1


# ---------------------------------------------------------------------------
# 5. Dedup preserves alternating Lab subgroups & Variants enumerates both pairings
# ---------------------------------------------------------------------------


def test_dedup_and_variants_preserve_even_odd_lab_subgroups() -> None:
    """_dedup_identical_sections and enumerate_cluster_variants keep A01_A01 vs A01_A02 distinct."""
    even_w = (8, 10, 12, 14)
    odd_w = (7, 9, 11, 13)
    s_a_even = WorkspaceSection(
        code="CO2039",
        group="A01_A01",
        registered=10,
        capacity=40,
        slots=(_wslot(3, 9, 12, weeks=even_w, weeks_raw="-------8-0-2-4-----"),),
    )
    s_a_odd = WorkspaceSection(
        code="CO2039",
        group="A01_A02",
        registered=12,
        capacity=40,
        slots=(_wslot(3, 9, 12, weeks=odd_w, weeks_raw="------7-9-1-3------"),),
    )
    s_b_even = WorkspaceSection(
        code="CO2017",
        group="A02_A01",
        registered=10,
        capacity=40,
        slots=(_wslot(3, 9, 12, weeks=even_w, weeks_raw="-------8-0-2-4-----"),),
    )
    s_b_odd = WorkspaceSection(
        code="CO2017",
        group="A02_A02",
        registered=14,
        capacity=40,
        slots=(_wslot(3, 9, 12, weeks=odd_w, weeks_raw="------7-9-1-3------"),),
    )

    deduped = _dedup_identical_sections("CO2039", [s_a_even, s_a_odd], None)
    assert {s.group for s in deduped} == {"A01_A01", "A01_A02"}

    ws = WorkspaceData(
        term="HK262",
        detected_prefix="A",
        target_semester=4,
        earned_credits=60,
        courses=(
            WorkspaceCourse(code="CO2039", name="Lập trình nâng cao", credits=3, mandatory_term=4),
            WorkspaceCourse(code="CO2017", name="Hệ điều hành", credits=3, mandatory_term=4),
        ),
        sections=(s_a_even, s_a_odd, s_b_even, s_b_odd),
    )
    flt = InteractiveFilter(
        min_credits=6,
        max_credits=9,
        allowed_prefixes=("A",),
        max_workload=5,
    )
    res = solve_interactive(ws, flt)
    assert res["status"] == "OPTIMAL"
    top = res["clusters"][0]
    assert top["variant_count"] == 2

    variants = enumerate_cluster_variants(ws, flt, top, max_variants=10)
    assert len(variants) == 2
    pairings = {
        tuple(sorted((c["code"], c["group"]) for c in v["added_courses"])) for v in variants
    }
    assert pairings == {
        (("CO2017", "A02_A02"), ("CO2039", "A01_A01")),
        (("CO2017", "A02_A01"), ("CO2039", "A01_A02")),
    }


# ---------------------------------------------------------------------------
# 6. Conservative safety when weeks are missing/unparsed
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("weeks_raw_b", "label"),
    (
        ("", "empty_weeks"),
        ("Chưa xếp", "unrecognized_text"),
        ("------", "dashes_only"),
    ),
)
def test_missing_or_unparsed_weeks_conservatively_blocks_overlap(
    weeks_raw_b: str, label: str
) -> None:
    """If either slot lacks parsed weeks, CP-SAT conservatively blocks same-cell overlap."""
    ws = WorkspaceData(
        term="HK262",
        detected_prefix="L",
        target_semester=4,
        earned_credits=55,
        courses=(
            WorkspaceCourse(code="CH2001", name="Hóa lý", credits=3, mandatory_term=4),
            WorkspaceCourse(
                code="CH2003", name="Quá trình và thiết bị", credits=3, mandatory_term=4
            ),
        ),
        sections=(
            WorkspaceSection(
                code="CH2001",
                group="L01",
                slots=(_wslot(3, 9, 12, weeks=(8, 10, 12, 14), weeks_raw="-------8-0-2-4-----"),),
            ),
            WorkspaceSection(
                code="CH2003",
                group="L01",
                slots=(_wslot(3, 9, 12, weeks=(), weeks_raw=weeks_raw_b),),
            ),
        ),
    )
    res = solve_interactive(
        ws,
        InteractiveFilter(min_credits=6, max_credits=9, allowed_prefixes=("L",), max_workload=5),
    )
    assert not res["clusters"], label
    assert any(
        {cf["code_a"], cf["code_b"]} == {"CH2001", "CH2003"} and cf["kind"] == "direct_overlap"
        for cf in res["pairwise_conflicts"]
    )


# ---------------------------------------------------------------------------
# 7. Lunch break check & pairwise diagnostics week-awareness
# ---------------------------------------------------------------------------


def test_lunch_break_check_and_pairwise_conflict_diagnostics_week_aware() -> None:
    """_lunch_break_check ignores disjoint-week P6+P7 and flags shared-week P6+P7 with disjoint alt."""
    c_a = WorkspaceCourse(code="MA2001", name="Khoa học vật liệu", credits=3)
    c_b = WorkspaceCourse(code="MA2003", name="Thí nghiệm vật liệu", credits=3)

    sec_a = WorkspaceSection(code="MA2001", group="L01", slots=(_wslot(2, 5, 6, weeks_raw="1-7"),))
    sec_b_disjoint = WorkspaceSection(
        code="MA2003", group="L01", slots=(_wslot(2, 7, 8, weeks_raw="8-15"),)
    )
    sec_b_shared = WorkspaceSection(
        code="MA2003", group="L02", slots=(_wslot(2, 7, 8, weeks_raw="1-15"),)
    )

    # Disjoint weeks -> no lunch warning
    tips_disjoint = _lunch_break_check(
        [(c_a, sec_a), (c_b, sec_b_disjoint)],
        {"MA2001": [sec_a], "MA2003": [sec_b_disjoint, sec_b_shared]},
        min_gap=2,
        forbid_switch=False,
    )
    assert tips_disjoint == []

    # Shared weeks -> flags Thứ 2 and recommends switching MA2003 -> L01 (disjoint weeks!)
    tips_shared = _lunch_break_check(
        [(c_a, sec_a), (c_b, sec_b_shared)],
        {"MA2001": [sec_a], "MA2003": [sec_b_shared, sec_b_disjoint]},
        min_gap=2,
        forbid_switch=False,
    )
    assert len(tips_shared) == 1
    assert "Thứ 2 liền P6–P7" in tips_shared[0]
    assert "MA2003 → L01" in tips_shared[0]

    # _diagnose_pair_conflict: disjoint Tue labs + shared D1 clash -> d1_limit (not direct_overlap!)
    ws_diag = WorkspaceData(
        term="HK262",
        detected_prefix="A",
        target_semester=4,
        earned_credits=60,
        courses=(
            WorkspaceCourse(code="CO2003", name="CTDL", credits=4, mandatory_term=4),
            WorkspaceCourse(code="CO2039", name="LTNC", credits=3, mandatory_term=4),
            WorkspaceCourse(code="CO2017", name="HĐH", credits=3, mandatory_term=4),
        ),
        registered_d1={"CO2003": "A01"},
        sections=(
            WorkspaceSection(
                code="CO2003", group="A01", slots=(_wslot(4, 2, 4, weeks_raw="1-15"),)
            ),
            WorkspaceSection(
                code="CO2039",
                group="A04_A04",
                slots=(
                    _wslot(3, 9, 12, weeks_raw="-------8-0-2-4-----"),
                    _wslot(4, 2, 4, weeks_raw="1-15"),
                ),
            ),
            WorkspaceSection(
                code="CO2017",
                group="A02_A02",
                slots=(_wslot(3, 9, 12, weeks_raw="------7-9-1-3------"),),
            ),
        ),
    )
    res_diag = solve_interactive(
        ws_diag,
        InteractiveFilter(
            min_credits=4,
            max_credits=12,
            allowed_prefixes=("A",),
            allow_d1_edits=False,
            max_d1_edits=0,
            max_workload=5,
        ),
    )
    pair_cf = [
        cf
        for cf in res_diag["pairwise_conflicts"]
        if {cf["code_a"], cf["code_b"]} == {"CO2039", "CO2017"}
    ]
    assert pair_cf
    assert pair_cf[0]["kind"] == "d1_limit"


# ---------------------------------------------------------------------------
# 8. Harness & scripts/refresh_graphify.py checks
# ---------------------------------------------------------------------------


def test_graphify_harness_gitignore_and_check_fresh(tmp_path: Path) -> None:
    """Verify .graphify/ is gitignored and refresh_graphify.py check-fresh detects stale/fresh."""
    gi = subprocess.run(
        ["git", "check-ignore", ".graphify/", "graphify-out/"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert gi.returncode == 0, f".graphify/ must be gitignored: {gi.stderr}"

    mod = _load_refresh_graphify_module()
    env = mod.offline_graphify_env()
    assert env["GRAPHIFY_BACKEND"] == "none"
    assert env["GRAPHIFY_NO_AUTO_REFRESH"] == "1"
    assert env["GRAPHIFY_QUERY_LOG_DISABLE"] == "1"

    src_dir = tmp_path / "src_sample"
    src_dir.mkdir()
    sample_py = src_dir / "mod.py"
    sample_py.write_text("def hello():\n    return 1\n", encoding="utf-8")

    graph_file = tmp_path / "graph.json"
    # Missing graph -> stale (exit 1)
    assert mod.main(["check-fresh", "--source", str(src_dir), "--graph", str(graph_file)]) == 1

    # Write graph newer than source -> fresh (exit 0)
    graph_file.write_text(
        json.dumps({"nodes": [{"id": "n1"}], "links": []}),
        encoding="utf-8",
    )
    newer_ts = sample_py.stat().st_mtime + 10.0
    os.utime(graph_file, (newer_ts, newer_ts))
    assert mod.main(["check-fresh", "--source", str(src_dir), "--graph", str(graph_file)]) == 0

    # Touch source newer than graph -> stale (exit 1)
    stale_ts = newer_ts + 10.0
    os.utime(sample_py, (stale_ts, stale_ts))
    assert mod.main(["check-fresh", "--source", str(src_dir), "--graph", str(graph_file)]) == 1


# ---------------------------------------------------------------------------
# 9. Playwright E2E: Timetable .is-overlap-cell renders compact week badges
# ---------------------------------------------------------------------------


def test_playwright_disjoint_week_overlap_cell_ui(tmp_path: Path) -> None:
    """Live browser E2E: CO2039 + CO2017 disjoint-week Tue overlap cell shows compact week tags."""
    playwright_sync = pytest.importorskip("playwright.sync_api")

    ws = WorkspaceData(
        term="HK262",
        program_name="Khoa học Máy tính (ĐHNB)",
        detected_prefix="A",
        target_semester=4,
        earned_credits=60,
        courses=(
            WorkspaceCourse(code="CO2039", name="Lập trình nâng cao", credits=3, mandatory_term=4),
            WorkspaceCourse(code="CO2017", name="Hệ điều hành", credits=3, mandatory_term=4),
        ),
        registered_d1={"CO2039": "A04_A04"},
        sections=(
            WorkspaceSection(
                code="CO2039",
                group="A04_A04",
                registered=30,
                capacity=50,
                slots=(
                    _wslot(3, 9, 12, campus="CS1", room="A4-504", weeks_raw="-------8-0-2-4-----"),
                    _wslot(4, 5, 6, campus="CS1", room="A5-103", weeks_raw="1-15"),
                ),
            ),
            WorkspaceSection(
                code="CO2039",
                group="A04_A05",
                registered=25,
                capacity=50,
                slots=(
                    _wslot(3, 9, 12, campus="CS1", room="A4-504", weeks_raw="------7-9-1-3------"),
                    _wslot(4, 5, 6, campus="CS1", room="A5-103", weeks_raw="1-15"),
                ),
            ),
            WorkspaceSection(
                code="CO2039",
                group="A04_A06",
                registered=22,
                capacity=50,
                slots=(
                    _wslot(3, 9, 12, campus="CS1", room="A4-504", weeks_raw="-------8-0-2-4-----"),
                    _wslot(4, 5, 6, campus="CS1", room="A5-103", weeks_raw="1-15"),
                ),
            ),
            WorkspaceSection(
                code="CO2017",
                group="A02_A02",
                registered=28,
                capacity=50,
                slots=(
                    _wslot(3, 9, 12, campus="CS1", room="A4-504", weeks_raw="------7-9-1-3------"),
                    _wslot(4, 9, 11, campus="CS1", room="A5-103", weeks_raw="1-15"),
                ),
            ),
        ),
    )

    server, state = webapp.create_server(host="127.0.0.1", port=0, root_dir=tmp_path)
    base = f"http://127.0.0.1:{server.server_address[1]}"
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:
        req = Request(
            f"{base}/api/workspace/load",
            data=json.dumps({"source": "json", "workspace": ws.model_dump(mode="json")}).encode(
                "utf-8"
            ),
            headers={"Content-Type": "application/json", "X-CSRF-Token": state.csrf_token},
            method="POST",
        )
        with urlopen(req, timeout=5) as resp:
            assert json.loads(resp.read().decode("utf-8"))["ok"] is True

        req_solve = Request(
            f"{base}/api/solve",
            data=json.dumps(
                {
                    "min_credits": 6,
                    "max_credits": 12,
                    "allowed_prefixes": ["A"],
                    "allow_d1_edits": False,
                    "max_d1_edits": 0,
                    "max_workload": 5,
                }
            ).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-CSRF-Token": state.csrf_token},
            method="POST",
        )
        with urlopen(req_solve, timeout=5) as resp:
            solved = json.loads(resp.read().decode("utf-8"))
            assert solved["ok"] is True and solved["result"]["clusters"]

        with playwright_sync.sync_playwright() as p:
            browser = None
            launch_errors: list[str] = []
            for launch_kwargs in (
                {"channel": "msedge", "headless": True},
                {"channel": "chrome", "headless": True},
                {"headless": True},
            ):
                try:
                    browser = p.chromium.launch(**launch_kwargs)
                    break
                except (playwright_sync.Error, OSError) as exc:
                    launch_errors.append(str(exc))
            if browser is None:
                pytest.skip(
                    f"No Chromium/Edge executable available for Playwright E2E: {launch_errors[:1]}"
                )

            page = browser.new_page(viewport={"width": 1366, "height": 768})
            console_errors: list[str] = []
            page_errors: list[str] = []
            page.on(
                "console",
                lambda msg: console_errors.append(msg.text) if msg.type == "error" else None,
            )
            page.on("pageerror", lambda err: page_errors.append(str(err)))

            page.goto(base, wait_until="networkidle")
            page.wait_for_selector("#timetableGrid .is-overlap-cell .slot-block", timeout=10000)

            overlap_cards = page.locator(
                "#timetableGrid .is-overlap-cell .slot-block[data-week-disjoint='1']"
            )
            assert overlap_cards.count() == 2

            texts = [overlap_cards.nth(i).inner_text() for i in range(2)]
            titles = [overlap_cards.nth(i).get_attribute("title") or "" for i in range(2)]
            week_tags = [
                overlap_cards.nth(i).locator(".week-tag.is-disjoint-week").inner_text()
                for i in range(2)
            ]

            assert any("CO2039" in t for t in texts)
            assert any("CO2017" in t for t in texts)
            assert set(week_tags) == {"T8,10…14", "T7,9…13"}
            assert all("Khác tuần — không trùng lịch" in ti for ti in titles)

            # Check zero horizontal overflow at 1366x768 desktop
            overflow = page.evaluate(
                "() => document.documentElement.scrollWidth > document.documentElement.clientWidth"
            )
            assert overflow is False

            # Click CO2039 card on desktop to verify week-aware #coursePopover clash badges & subgroup week labels
            co2039_card = page.locator(
                "#timetableGrid .is-overlap-cell .slot-block[data-course-code='CO2039']"
            ).first
            co2039_card.click()
            page.wait_for_selector("#coursePopover:not([hidden])", timeout=5000)
            sec_rows = page.locator("#cpSectionsList .cp-sec-row")
            assert sec_rows.count() == 3
            row_by_group = {
                (sec_rows.nth(i).get_attribute("data-lock-group") or ""): sec_rows.nth(
                    i
                ).inner_text()
                for i in range(sec_rows.count())
            }
            assert "Đang chọn" in row_by_group["A04_A04"]
            assert "T8,10…14" in row_by_group["A04_A04"]
            assert "Trùng CO2017" in row_by_group["A04_A05"]
            assert "T7,9…13" in row_by_group["A04_A05"]
            assert "Khớp lịch" in row_by_group["A04_A06"]
            assert "T8,10…14" in row_by_group["A04_A06"]
            page.keyboard.press("Escape")

            # Check mobile agenda (390x844) also renders disjoint-week compact tags cleanly
            page.set_viewport_size({"width": 390, "height": 844})
            page.wait_for_selector("#mobileAgendaList .agenda-card", timeout=5000)
            mob_tags = page.locator("#mobileAgendaList .week-tag.is-disjoint-week")
            assert mob_tags.count() == 2
            mob_tag_texts = {mob_tags.nth(i).inner_text() for i in range(2)}
            assert mob_tag_texts == {"T8,10…14", "T7,9…13"}
            mob_overflow = page.evaluate(
                "() => document.documentElement.scrollWidth > document.documentElement.clientWidth"
            )
            assert mob_overflow is False

            assert console_errors == []
            assert page_errors == []
            browser.close()
    finally:
        server.shutdown()
        server.server_close()


def test_intra_section_self_switch_consistency_and_staggered_3way_disjoint() -> None:
    """CP-SAT, variants, and TCTD fit agree on self-switching sections; 3-way staggered disjoint solves."""
    sec_clean = WorkspaceSection(
        code="ME2001",
        group="L01",
        slots=(
            _wslot(3, 2, 4, campus="CS1", weeks_raw="1-7"),
            _wslot(3, 8, 10, campus="CS1", weeks_raw="1-7"),
        ),
    )
    sec_self_shared = WorkspaceSection(
        code="ME2001",
        group="L02",
        slots=(
            _wslot(3, 2, 4, campus="CS1", weeks_raw="1-7"),
            _wslot(3, 8, 10, campus="CS2", weeks_raw="1-7"),
        ),
    )
    sec_self_disjoint = WorkspaceSection(
        code="ME2001",
        group="L03",
        slots=(
            _wslot(3, 2, 4, campus="CS1", weeks_raw="1-7"),
            _wslot(3, 5, 7, campus="CS2", weeks_raw="8-15"),
        ),
    )
    assert not section_has_campus_switch(sec_clean)
    assert section_has_campus_switch(sec_self_shared)
    assert not section_has_campus_switch(sec_self_disjoint)

    ws = WorkspaceData(
        term="HK262",
        detected_prefix="L",
        target_semester=4,
        earned_credits=60,
        courses=(WorkspaceCourse(code="ME2001", name="Cơ lý thuyết", credits=3, mandatory_term=4),),
        sections=(sec_clean, sec_self_shared, sec_self_disjoint),
    )
    flt = InteractiveFilter(
        min_credits=3,
        max_credits=6,
        allowed_prefixes=("L",),
        forbid_same_day_switch=True,
        max_workload=5,
    )
    res = solve_interactive(ws, flt)
    assert res["status"] == "OPTIMAL"
    top = res["clusters"][0]
    assert top["variant_count"] == 2
    variants = enumerate_cluster_variants(ws, flt, top, max_variants=10)
    groups = {v["added_courses"][0]["group"] for v in variants}
    assert groups == {"L01", "L03"}
    assert all(v["campus_switches"] == 0 for v in variants)

    # 3-way staggered partial-period disjoint overlap: A (P9-14 even) + B (P9-11 odd) + C (P12-14 odd)
    ws_stag = WorkspaceData(
        term="HK262",
        detected_prefix="A",
        target_semester=4,
        earned_credits=60,
        courses=(
            WorkspaceCourse(code="CO2039", name="LTNC", credits=3, mandatory_term=4),
            WorkspaceCourse(code="CO2017", name="HĐH", credits=3, mandatory_term=4),
            WorkspaceCourse(code="CO2007", name="KTMT", credits=3, mandatory_term=4),
        ),
        sections=(
            WorkspaceSection(
                code="CO2039",
                group="A01",
                slots=(_wslot(3, 9, 14, campus="CS1", weeks_raw="-------8-0-2-4-----"),),
            ),
            WorkspaceSection(
                code="CO2017",
                group="A01",
                slots=(_wslot(3, 9, 11, campus="CS1", weeks_raw="------7-9-1-3------"),),
            ),
            WorkspaceSection(
                code="CO2007",
                group="A01",
                slots=(_wslot(3, 12, 14, campus="CS1", weeks_raw="------7-9-1-3------"),),
            ),
        ),
    )
    res_stag = solve_interactive(
        ws_stag,
        InteractiveFilter(min_credits=9, max_credits=12, allowed_prefixes=("A",), max_workload=5),
    )
    assert res_stag["status"] == "OPTIMAL"
    top_stag = res_stag["clusters"][0]
    assert {c["code"] for c in top_stag["added_courses"]} == {"CO2039", "CO2017", "CO2007"}
    assert top_stag["idle_periods"] == 0
    assert top_stag["campus_switches"] == 0


def test_frontend_js_week_aware_clashes_friend_pin_format_share_compare_and_canvas() -> None:
    """Node VM tests for findSectionClashes, slotsOverlapRanges, formatCompactWeekRange, Share, Compare & PNG."""
    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("Node.js not available in PATH")

    app_js = REPO_ROOT / "src" / "hcmut_planner" / "web" / "app.js"
    script = r"""
const assert = require("assert");
const fs = require("fs");
const vm = require("vm");
const src = fs.readFileSync(process.argv[1], "utf8");

function sliceBetween(startMarker, endMarker) {
  const s = src.indexOf(startMarker);
  assert(s !== -1, `Start marker not found: ${startMarker}`);
  const e = src.indexOf(endMarker, s);
  assert(e !== -1, `End marker not found: ${endMarker}`);
  return src.slice(s, e);
}

const code = [
  sliceBetween("function normalizeSlotWeekList(", "function renderMobileAgenda("),
  sliceBetween("function assignOverlapLanes(", "function renderMergedTimetable("),
  sliceBetween("function findSectionClashes(", "function renderSectionSeatTag("),
  sliceBetween("function normalizeGroupKey(", "function bytesToBase64Url("),
  sliceBetween("const SHARE_MAX_INPUT_LEN =", "function classifySharedCourses("),
  sliceBetween("function getShareCourseToneClass(", "function syncShareViewModeUi("),
  sliceBetween("function slotsOverlapRanges(", "function applyFriendMatchFromDecoded("),
  sliceBetween("function extractPlanCourseGroupsList(", "function openComparePlansModal("),
  sliceBetween("function canvasRoundRect(", "function refreshExportPngPreview("),
].join("\n\n");

const dom = {
  sharePreviewGrid: { style: {}, innerHTML: "" },
  sharePreviewMeta: { textContent: "" },
  sharePreviewDetail: { hidden: true, innerHTML: "" },
  cmpSelectA: { value: "1" },
  cmpSelectB: { value: "2" },
  cmpMetricsBody: { innerHTML: "" },
  cmpCourseDiff: { innerHTML: "" },
  cmpDiffGrid: { style: {}, innerHTML: "" },
};

const sandbox = {
  TextEncoder,
  TextDecoder,
  btoa: (s) => Buffer.from(s, "binary").toString("base64"),
  atob: (s) => Buffer.from(s, "base64").toString("binary"),
  Uint8Array,
  PERIOD_TIMES: {
    1: ["06:00", "06:50"],
    2: ["07:00", "07:50"],
    9: ["14:00", "14:50"],
    10: ["15:00", "15:50"],
    11: ["16:00", "16:50"],
    12: ["17:00", "17:50"],
    13: ["18:00", "18:50"],
    14: ["19:00", "19:50"],
  },
  CUSTOM_BLOCK_COLORS: new Set(["violet", "emerald", "amber", "rose", "cobalt", "slate"]),
  CUSTOM_THEME_ID: "custom",
  getActiveThemeId: () => "pure-black",
  THEME_MAP: { "pure-black": { scheme: "dark" } },
  document: { documentElement: { dataset: { theme: "pure-black", scheme: "dark" } } },
  $: (id) => dom[id] || null,
  escapeHtml: (s) => String(s ?? ""),
  getPlanByRankOrVariant: (rank) =>
    (sandbox.state.result.clusters || []).find((c) => c.rank === Number(rank)) || null,
  state: {
    activeTerm: "HK262",
    workspaceMeta: { dot_dk_name: "HK262_D2", term: "HK262" },
    filter: { min_gap_periods: 2, forbid_same_day_switch: false },
    customBlocks: [],
    activeVariantByRank: {},
    compareModal: { rankA: 1, rankB: 2 },
    shareModal: { selectedCodes: new Set(["CO2039", "CO2017"]), focusedCode: "", viewMode: "grid" },
    result: { clusters: [], candidates: [], d1_courses: [] },
  },
};

const ctx = vm.createContext(sandbox);
vm.runInContext(
  code +
    "\nglobalThis.__api = { formatCompactWeekRange, buildDayOverlapClusters, findSectionClashes, slotsOverlapRanges, buildShareCourseTuplesFromPlan, encodeShareScheduleCode, decodeShareScheduleCode, renderSharePreviewGrid, renderComparePlansContent, renderTimetableToCanvas };",
  ctx
);
const api = ctx.__api;

(async () => {
  const eqJson = (a, b) => assert.strictEqual(JSON.stringify(a), JSON.stringify(b));

  // 1. formatCompactWeekRange: handles Tet holiday skips & long gapped masks without lying Tstart-end
  assert.strictEqual(api.formatCompactWeekRange([8, 10, 12, 14]), "T8,10…14");
  assert.strictEqual(api.formatCompactWeekRange([2, 4, 8, 10, 12]), "T2,4…12");
  assert.strictEqual(api.formatCompactWeekRange([7, 9, 13, 15]), "T7,9…15");
  assert.strictEqual(api.formatCompactWeekRange([1, 2, 3, 6, 7, 8, 9, 11, 12, 13, 14, 15]), "T1–3…15");
  assert.strictEqual(api.formatCompactWeekRange([4, 5, 10]), "T4–5,10");
  assert.strictEqual(api.formatCompactWeekRange([1, 2, 3, 4, 5, 6, 7]), "T1–7");

  // 2. findSectionClashes: disjoint weeks -> no clash; shared/missing weeks -> clash; CS1<->CS2 disjoint -> no travel clash
  const planDisjoint = {
    day_schedule: {
      "3": [
        { code: "CO2017", day: 3, start: 9, end: 12, campus: "CS1", week_list: [7, 9, 11, 13] },
        { code: "ME2001", day: 3, start: 2, end: 4, campus: "CS1", week_list: [1, 2, 3, 4, 5, 6, 7] },
      ],
    },
  };
  eqJson(
    api.findSectionClashes(
      { slots: [{ day: 3, start: 9, end: 12, campus: "CS1", weeks: [8, 10, 12, 14] }] },
      "CO2039",
      planDisjoint
    ),
    []
  );
  eqJson(
    api.findSectionClashes(
      { slots: [{ day: 3, start: 9, end: 12, campus: "CS1", weeks: [7, 9, 11, 13] }] },
      "CO2039",
      planDisjoint
    ),
    ["CO2017"]
  );
  eqJson(
    api.findSectionClashes(
      { slots: [{ day: 3, start: 9, end: 12, campus: "CS1", weeks: [] }] },
      "CO2039",
      planDisjoint
    ),
    ["CO2017"]
  );
  eqJson(
    api.findSectionClashes(
      { slots: [{ day: 3, start: 5, end: 6, campus: "CS2", weeks: [8, 9, 10, 11, 12, 13, 14, 15] }] },
      "EE2001",
      planDisjoint,
      { forbidSameDaySwitch: true, minGapPeriods: 3, ignoreCodes: ["CO2017"] }
    ),
    []
  );
  eqJson(
    api.findSectionClashes(
      { slots: [{ day: 3, start: 5, end: 6, campus: "CS2", weeks: [7, 8, 9] }] },
      "EE2001",
      planDisjoint,
      { forbidSameDaySwitch: true, minGapPeriods: 3, ignoreCodes: ["CO2017"] }
    ),
    ["ME2001 (CS1↔CS2)"]
  );

  // 3. slotsOverlapRanges: disjoint weeks -> false; shared/missing weeks -> true
  assert.strictEqual(
    api.slotsOverlapRanges(
      [{ day: 3, start: 9, end: 12, weeks: [8, 10, 12, 14] }],
      [{ day: 3, start: 9, end: 12, weeks: [7, 9, 11, 13] }]
    ),
    false
  );
  assert.strictEqual(
    api.slotsOverlapRanges(
      [{ day: 3, start: 9, end: 12, weeks: [8, 9] }],
      [{ day: 3, start: 9, end: 12, weeks: [7, 9, 11, 13] }]
    ),
    true
  );
  assert.strictEqual(
    api.slotsOverlapRanges(
      [{ day: 3, start: 9, end: 12 }],
      [{ day: 3, start: 9, end: 12, weeks: [7, 9, 11, 13] }]
    ),
    true
  );

  // 4. Staggered 3-way clustering: A(9-14) in lane 0, B(9-11) & C(12-14) share lane 1 -> 2 lanes
  const stagClusters = api.buildDayOverlapClusters(
    [
      { code: "CO2039", start: 9, end: 14 },
      { code: "CO2017", start: 9, end: 11 },
      { code: "CO2007", start: 12, end: 14 },
    ],
    (x) => x.start,
    (x) => x.end
  );
  assert.strictEqual(stagClusters.length, 1);
  assert.strictEqual(stagClusters[0].laneCount, 2);

  // 5. Share roundtrip preserves week_list & renderSharePreviewGrid uses side-by-side .spg-overlap-cell
  const sharePlan = {
    rank: 1,
    total_credits: 6,
    day_schedule: {
      "3": [
        { code: "CO2039", group: "A04_A04", name: "LTNC", start: 9, end: 12, room: "A4-504", campus: "CS1", week_list: [8, 10, 12, 14], start_week: 8, role: "d1_keep" },
        { code: "CO2017", group: "A02_A02", name: "HĐH", start: 9, end: 12, room: "A4-504", campus: "CS1", week_list: [7, 9, 11, 13], start_week: 7, role: "focus" },
      ],
    },
    steps: [],
    added_courses: [{ code: "CO2017", name: "HĐH", group: "A02_A02", credits: 3 }],
  };
  const enc = await api.encodeShareScheduleCode(sharePlan);
  const dec = await api.decodeShareScheduleCode(enc.code);
  eqJson(dec.courses[0].slots[0].week_list, [8, 10, 12, 14]);
  eqJson(dec.courses[1].slots[0].week_list, [7, 9, 11, 13]);
  api.renderSharePreviewGrid(dec, { items: [] }, new Map([["CO2039", 0], ["CO2017", 1]]));
  assert(dom.sharePreviewGrid.innerHTML.includes("spg-overlap-cell"), "Share preview must use .spg-overlap-cell");
  assert(dom.sharePreviewGrid.innerHTML.includes("grid-template-columns:repeat(2, minmax(0, 1fr))"));
  assert(dom.sharePreviewGrid.innerHTML.includes("T8,10…14"));
  assert(dom.sharePreviewGrid.innerHTML.includes("T7,9…13"));

  // 6. Compare Plans Grid places overlapping disjoint-week slots side-by-side
  sandbox.state.result.clusters = [
    { ...sharePlan, rank: 1, rubric_score: 90, d1_edits_count: 0, campus_switches: 0, idle_periods: 0, study_days: 1, free_weekdays: 4, term_avg_workload: 3, tight_warnings: [] },
    { ...sharePlan, rank: 2, rubric_score: 88, d1_edits_count: 0, campus_switches: 0, idle_periods: 0, study_days: 1, free_weekdays: 4, term_avg_workload: 3, tight_warnings: [] },
  ];
  api.renderComparePlansContent();
  assert(dom.cmpDiffGrid.innerHTML.includes("spg-overlap-cell"), "Compare grid must use .spg-overlap-cell");

  // 7. Wallpaper PNG Canvas draws disjoint-week cards side-by-side at non-overlapping X coordinates
  const drawnTexts = [];
  const dashCalls = [];
  const mockCtx = {
    createLinearGradient: () => ({ addColorStop() {} }),
    createRadialGradient: () => ({ addColorStop() {} }),
    fillRect() {},
    save() {},
    restore() {},
    clip() {},
    beginPath() {},
    moveTo() {},
    lineTo() {},
    quadraticCurveTo() {},
    closePath() {},
    arc() {},
    fill() {},
    stroke() {},
    setLineDash(arr) { dashCalls.push(arr.slice()); },
    measureText: (txt) => ({ width: String(txt).length * 7 }),
    fillText(txt, x, y) { drawnTexts.push({ txt: String(txt), x, y }); },
  };
  const mockCanvas = { width: 0, height: 0, getContext: () => mockCtx };
  api.renderTimetableToCanvas(mockCanvas, sharePlan, { ratio: "16:9", theme: "dark" });
  const c1 = drawnTexts.find((d) => d.txt.includes("CO2039"));
  const c2 = drawnTexts.find((d) => d.txt.includes("CO2017"));
  assert(c1 && c2, "Both CO2039 and CO2017 must be drawn on wallpaper canvas");
  assert(Math.abs(c1.x - c2.x) > 40, `Disjoint-week cards must sit in separate horizontal lanes, got x=${c1.x} vs x=${c2.x}`);
  assert(c1.txt.includes("T8,10…14") || c2.txt.includes("T8,10…14"), "Canvas card must show compact week tag");
  assert(c1.txt.includes("T7,9…13") || c2.txt.includes("T7,9…13"), "Canvas card must show compact week tag");
  assert(dashCalls.some((a) => a.length === 2), "Disjoint-week canvas card must use dashed border");

  console.log("WEEK_AWARE_JS_ALL_OK");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    proc = subprocess.run(
        [node_bin, "-e", script, str(app_js)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, (
        f"Node VM test failed:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    )
    assert "WEEK_AWARE_JS_ALL_OK" in proc.stdout

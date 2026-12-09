"""School-wide functional & week-aware tests for BK Seat Radar & Smart Rubric-Upgrade Discovery."""

from __future__ import annotations

from hcmut_planner.domain.models import (
    InteractiveFilter,
    PublicSectionSeat,
    SeatSnapshotEvent,
    SeatWatchRule,
    SmartRubricWatchConfig,
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
    WorkspaceSlot,
)
from hcmut_planner.planner.solver import solve_interactive
from hcmut_planner.planner.upgrade_radar import (
    discover_rubric_upgrade_targets,
    evaluate_seat_event_for_session,
)


def _make_base_plan(ws: WorkspaceData, flt: InteractiveFilter) -> dict:
    res = solve_interactive(ws, flt)
    assert res["clusters"], f"Expected feasible baseline plan, got error={res.get('error')}"
    return res["clusters"][0]


def test_discover_swap_section_week_packed_and_free_day_gain():
    """Shape 1 (swap_section): FULL alt section packs disjoint-week + frees a full weekday."""
    ws = WorkspaceData(
        term="HK262",
        earned_credits=60,
        gpa_4=3.1,
        gpa_10=7.8,
        target_semester=5,
        courses=(
            WorkspaceCourse(
                code="CO2911",
                name="Hệ thống số mẫu",
                credits=3,
                groups=("C",),
                mandatory_term=5,
                is_mandatory=True,
            ),
            WorkspaceCourse(
                code="CO2912",
                name="Lập trình hệ thống mẫu",
                credits=3,
                groups=("C",),
                mandatory_term=5,
                is_mandatory=True,
            ),
            WorkspaceCourse(
                code="CO2913",
                name="Kiến trúc phần mềm mẫu",
                credits=3,
                groups=("C",),
                mandatory_term=5,
                is_mandatory=True,
            ),
            WorkspaceCourse(
                code="CO2914",
                name="Mạng máy tính mẫu",
                credits=3,
                groups=("C",),
                mandatory_term=5,
                is_mandatory=True,
            ),
            WorkspaceCourse(
                code="CO2915",
                name="Hệ phân tán mẫu",
                credits=3,
                groups=("C",),
                mandatory_term=5,
                is_mandatory=True,
            ),
        ),
        sections=(
            # CO2911: odd-week Lab on T2 p2-4 CS2
            WorkspaceSection(
                code="CO2911",
                group="A01",
                registered=30,
                capacity=60,
                slots=(
                    WorkspaceSlot(
                        day=2, start=2, end=4, room="H6-101", campus="CS2", weeks=(1, 3, 5, 7)
                    ),
                ),
            ),
            # CO2912: open section sits on T6 p7-9 CS1 (occupies 5th weekday -> 0 free weekdays)
            WorkspaceSection(
                code="CO2912",
                group="A01",
                registered=30,
                capacity=60,
                slots=(
                    WorkspaceSlot(
                        day=6, start=7, end=9, room="B4-201", campus="CS1", weeks=(1, 2, 3, 4)
                    ),
                ),
            ),
            # CO2912: FULL alternative section on T2 p2-4 CS2 on EVEN weeks (disjoint-week pack with CO2911, frees T6!)
            WorkspaceSection(
                code="CO2912",
                group="A02",
                registered=50,
                capacity=50,
                slots=(
                    WorkspaceSlot(
                        day=2, start=2, end=4, room="H6-102", campus="CS2", weeks=(2, 4, 6, 8)
                    ),
                ),
            ),
            # CO2913, CO2914, CO2915 fill T3, T4, T5 so baseline has 0 free weekdays
            WorkspaceSection(
                code="CO2913",
                group="A01",
                registered=25,
                capacity=60,
                slots=(
                    WorkspaceSlot(
                        day=3, start=2, end=4, room="H6-201", campus="CS2", weeks=(1, 2, 3, 4)
                    ),
                ),
            ),
            WorkspaceSection(
                code="CO2914",
                group="A01",
                registered=25,
                capacity=60,
                slots=(
                    WorkspaceSlot(
                        day=4, start=2, end=4, room="H6-202", campus="CS2", weeks=(1, 2, 3, 4)
                    ),
                ),
            ),
            WorkspaceSection(
                code="CO2915",
                group="A01",
                registered=25,
                capacity=60,
                slots=(
                    WorkspaceSlot(
                        day=5, start=2, end=4, room="H6-203", campus="CS2", weeks=(1, 2, 3, 4)
                    ),
                ),
            ),
        ),
    )
    flt = InteractiveFilter(
        min_credits=15,
        max_credits=18,
        rank_mode="free_days",
        exclude_full=True,
        allowed_prefixes=("A",),
    )
    base_plan = _make_base_plan(ws, flt)
    # Baseline must use CO2912 A01 (since A02 is full) -> 0 full free weekdays
    base_steps = {st["code"]: st["to_group"] for st in base_plan["steps"]}
    assert base_steps["CO2912"] == "A01"
    assert base_plan["free_weekdays"] == 0

    opps = discover_rubric_upgrade_targets(ws, flt, base_plan, min_score_gain=1.0)
    swap_opps = [o for o in opps if o.shape == "swap_section" and o.target_code == "CO2912"]
    assert swap_opps, f"Expected swap_section opportunity for FULL CO2912 A02, got {opps}"
    best = swap_opps[0]
    assert best.target_group == "A02"
    assert best.is_currently_full is True
    assert best.score_delta >= 1.0
    assert best.week_packed_gain >= 1
    assert best.preview_cluster["free_weekdays"] == 1
    assert any(st["code"] == "CO2912" and st["to_group"] == "A02" for st in best.safe_steps)


def test_discover_add_course_respects_headroom_and_disjoint_week_lab():
    """Shape 2 (add_course): EE student adds FULL odd-week Lab on same slot as even-week Lab, skips same-week clash."""
    ws = WorkspaceData(
        term="HK262",
        earned_credits=45,
        gpa_4=3.2,
        gpa_10=8.0,
        target_semester=4,
        courses=(
            WorkspaceCourse(
                code="EE2901",
                name="Mạch điện tử mẫu",
                credits=4,
                groups=("C",),
                mandatory_term=4,
                is_mandatory=True,
            ),
            WorkspaceCourse(
                code="EE2902",
                name="Trường điện từ mẫu",
                credits=4,
                groups=("C",),
                mandatory_term=4,
                is_mandatory=True,
            ),
            WorkspaceCourse(
                code="EE2903",
                name="Tín hiệu và Hệ thống mẫu",
                credits=4,
                groups=("C",),
                mandatory_term=4,
                is_mandatory=True,
            ),
            WorkspaceCourse(
                code="EE2904",
                name="Thí nghiệm Mạch mẫu",
                credits=3,
                groups=("C",),
                mandatory_term=4,
                is_mandatory=True,
            ),
        ),
        sections=(
            WorkspaceSection(
                code="EE2901",
                group="L01",
                registered=30,
                capacity=60,
                slots=(
                    WorkspaceSlot(
                        day=2, start=2, end=4, room="B1-101", campus="CS1", weeks=(2, 4, 6, 8)
                    ),
                ),
            ),
            WorkspaceSection(
                code="EE2902",
                group="L01",
                registered=30,
                capacity=60,
                slots=(
                    WorkspaceSlot(
                        day=3, start=2, end=4, room="B1-102", campus="CS1", weeks=(1, 2, 3, 4)
                    ),
                ),
            ),
            WorkspaceSection(
                code="EE2903",
                group="L01",
                registered=30,
                capacity=60,
                slots=(
                    WorkspaceSlot(
                        day=4, start=2, end=4, room="B1-103", campus="CS1", weeks=(1, 2, 3, 4)
                    ),
                ),
            ),
            # FULL L01 clashes on EVEN weeks with EE2901 -> MUST BE REJECTED
            WorkspaceSection(
                code="EE2904",
                group="L01",
                registered=40,
                capacity=40,
                slots=(
                    WorkspaceSlot(
                        day=2, start=2, end=4, room="B1-201", campus="CS1", weeks=(2, 4, 6, 8)
                    ),
                ),
            ),
            # FULL L02 sits on ODD weeks at exact same T2 p2-4 -> MUST BE ACCEPTED as add_course
            WorkspaceSection(
                code="EE2904",
                group="L02",
                registered=40,
                capacity=40,
                slots=(
                    WorkspaceSlot(
                        day=2, start=2, end=4, room="B1-202", campus="CS1", weeks=(1, 3, 5, 7)
                    ),
                ),
            ),
        ),
    )
    flt = InteractiveFilter(
        min_credits=12,
        max_credits=16,
        rank_mode="max_credits",
        exclude_full=True,
        allowed_prefixes=("L",),
    )
    base_plan = _make_base_plan(ws, flt)
    assert base_plan["total_credits"] == 12

    opps = discover_rubric_upgrade_targets(ws, flt, base_plan, min_score_gain=0.5)
    add_opps = [o for o in opps if o.shape == "add_course" and o.target_code == "EE2904"]
    assert len(add_opps) == 1
    assert add_opps[0].target_group == "L02"  # Disjoint odd-week section only; L01 clash rejected
    assert add_opps[0].preview_cluster["total_credits"] == 15
    assert add_opps[0].score_delta > 0.5


def test_discover_swap_course_pfiev_5year_and_pin_protection():
    """Shape 3 (swap_course): PFIEV 5-year student swaps unpinned elective for FULL mandatory course; pins protected."""
    ws = WorkspaceData(
        term="HK262",
        program_id="pfiev_me_2024",
        program_name="Kỹ thuật Cơ khí PFIEV (Việt - Pháp)",
        total_credits_required=158,
        earned_credits=92,
        gpa_4=3.0,
        gpa_10=7.6,
        target_semester=7,
        courses=(
            WorkspaceCourse(
                code="ME3901",
                name="Động lực học PFIEV mẫu",
                credits=4,
                groups=("C",),
                mandatory_term=7,
                is_mandatory=True,
            ),
            WorkspaceCourse(
                code="ME3902",
                name="Thiết kế máy PFIEV mẫu",
                credits=4,
                groups=("C",),
                mandatory_term=7,
                is_mandatory=True,
            ),
            WorkspaceCourse(
                code="ME3903",
                name="Điều khiển tự động PFIEV mẫu",
                credits=4,
                groups=("C",),
                mandatory_term=7,
                is_mandatory=True,
            ),
            # Unpinned elective currently filling credit cap
            WorkspaceCourse(
                code="IM2901",
                name="Tự chọn quản lý mẫu",
                credits=4,
                groups=("B.2",),
                is_mandatory=False,
            ),
            # FULL high-priority overdue mandatory course on capstone runway
            WorkspaceCourse(
                code="ME3909",
                name="Cơ học vật liệu nâng cao mẫu",
                credits=4,
                groups=("C",),
                mandatory_term=6,
                is_mandatory=True,
            ),
        ),
        sections=(
            WorkspaceSection(
                code="ME3901",
                group="VP01",
                registered=20,
                capacity=40,
                slots=(WorkspaceSlot(day=2, start=2, end=4, room="B1-101", campus="CS1"),),
            ),
            WorkspaceSection(
                code="ME3902",
                group="VP01",
                registered=20,
                capacity=40,
                slots=(WorkspaceSlot(day=3, start=2, end=4, room="B1-102", campus="CS1"),),
            ),
            WorkspaceSection(
                code="ME3903",
                group="VP01",
                registered=20,
                capacity=40,
                slots=(WorkspaceSlot(day=4, start=2, end=4, room="B1-103", campus="CS1"),),
            ),
            WorkspaceSection(
                code="IM2901",
                group="VP01",
                registered=20,
                capacity=40,
                slots=(WorkspaceSlot(day=5, start=2, end=4, room="B1-104", campus="CS1"),),
            ),
            # FULL mandatory course ME3909 on exact same slot as IM2901 -> swap_course!
            WorkspaceSection(
                code="ME3909",
                group="VP01",
                registered=35,
                capacity=35,
                slots=(WorkspaceSlot(day=5, start=2, end=4, room="B1-105", campus="CS1"),),
            ),
        ),
    )
    flt = InteractiveFilter(
        min_credits=16,
        max_credits=16,
        rank_mode="capstone_prep",
        exclude_full=True,
        allowed_prefixes=("VP",),
    )
    base_plan = _make_base_plan(ws, flt)
    assert any(c["code"] == "IM2901" for c in base_plan["added_courses"])

    opps = discover_rubric_upgrade_targets(ws, flt, base_plan, min_score_gain=0.5)
    swap_c = [o for o in opps if o.shape == "swap_course" and o.target_code == "ME3909"]
    assert swap_c, f"Expected swap_course replacing IM2901 with ME3909, got {opps}"
    assert swap_c[0].replaced_code == "IM2901"
    assert swap_c[0].score_delta > 0.5

    # Pin IM2901 -> swap_course MUST NOT replace a pinned course
    flt_pinned = flt.model_copy(update={"pinned_codes": ("IM2901",)})
    opps_pinned = discover_rubric_upgrade_targets(ws, flt_pinned, base_plan, min_score_gain=0.5)
    assert not any(o.shape == "swap_course" and o.replaced_code == "IM2901" for o in opps_pinned)


def test_evaluate_seat_event_mode_a_explicit_filters_and_week_awareness():
    """Mode A: min_seats, campus_pref, prefix boundary, week-aware fit, and protect_free_weekdays."""
    ws = WorkspaceData(
        term="HK262",
        earned_credits=60,
        gpa_4=3.0,
        gpa_10=7.5,
        target_semester=5,
        courses=(
            WorkspaceCourse(code="CO2921", name="Môn nền mẫu", credits=4, groups=("C",)),
            WorkspaceCourse(code="CO2922", name="Môn hai mẫu", credits=4, groups=("C",)),
            WorkspaceCourse(code="CO2923", name="Môn ba mẫu", credits=4, groups=("C",)),
            WorkspaceCourse(code="CO2924", name="Môn săn mẫu", credits=3, groups=("C",)),
        ),
        sections=(
            # Baseline occupies T2 p2-4 (ODD weeks), T3 p2-4 (all weeks), T5 p2-4 (all weeks); T4 & T6 are FREE!
            WorkspaceSection(
                code="CO2921",
                group="VP01",
                registered=20,
                capacity=40,
                slots=(
                    WorkspaceSlot(
                        day=2, start=2, end=4, room="B1-101", campus="CS1", weeks=(1, 3, 5, 7)
                    ),
                ),
            ),
            WorkspaceSection(
                code="CO2922",
                group="VP01",
                registered=20,
                capacity=40,
                slots=(WorkspaceSlot(day=3, start=2, end=4, room="B1-102", campus="CS1"),),
            ),
            WorkspaceSection(
                code="CO2923",
                group="VP01",
                registered=20,
                capacity=40,
                slots=(WorkspaceSlot(day=5, start=2, end=4, room="B1-103", campus="CS1"),),
            ),
        ),
    )
    flt = InteractiveFilter(min_credits=12, max_credits=16, allowed_prefixes=("VP",))
    base_plan = _make_base_plan(ws, flt)
    assert base_plan["free_weekdays"] == 2  # T4 and T6 free

    event = SeatSnapshotEvent(
        dot_id="DOT1",
        term="HK262",
        course_code="CO2924",
        source="crowd",
        observed_at="2026-12-09T10:00:00+07:00",
        sections=(
            # Wrong prefix L01 -> skipped by VP prefix filter
            PublicSectionSeat(
                course_code="CO2924",
                group="L01",
                registered=30,
                capacity=50,
                slots=(WorkspaceSlot(day=2, start=7, end=9, room="B1-201", campus="CS1"),),
            ),
            # Only 1 seat -> skipped when min_seats=2
            PublicSectionSeat(
                course_code="CO2924",
                group="VP01",
                registered=49,
                capacity=50,
                slots=(WorkspaceSlot(day=2, start=7, end=9, room="B1-201", campus="CS1"),),
            ),
            # CS2 campus -> skipped when campus_pref="CS1"
            PublicSectionSeat(
                course_code="CO2924",
                group="VP02",
                registered=40,
                capacity=50,
                slots=(WorkspaceSlot(day=2, start=7, end=9, room="H6-201", campus="CS2"),),
            ),
            # Same-week clash with CO2921 (T2 p2-4 ODD weeks) -> skipped by fit_current_schedule
            PublicSectionSeat(
                course_code="CO2924",
                group="VP03",
                registered=40,
                capacity=50,
                slots=(
                    WorkspaceSlot(
                        day=2, start=2, end=4, room="B1-203", campus="CS1", weeks=(1, 3, 5, 7)
                    ),
                ),
            ),
            # Eats free weekday T4 -> skipped when protect_free_weekdays=True
            PublicSectionSeat(
                course_code="CO2924",
                group="VP04",
                registered=40,
                capacity=50,
                slots=(WorkspaceSlot(day=4, start=2, end=4, room="B1-204", campus="CS1"),),
            ),
            # Disjoint EVEN weeks on T2 p2-4 CS1, >= 2 seats, preserves T4 & T6 free -> MUST TRIGGER!
            PublicSectionSeat(
                course_code="CO2924",
                group="VP05",
                registered=45,
                capacity=50,
                slots=(
                    WorkspaceSlot(
                        day=2, start=2, end=4, room="B1-205", campus="CS1", weeks=(2, 4, 6, 8)
                    ),
                ),
            ),
        ),
    )

    rule = SeatWatchRule(
        rule_id="rw_test1",
        course_code="CO2924",
        allowed_prefixes=("VP",),
        min_seats=2,
        campus_pref="CS1",
        fit_current_schedule=True,
        protect_free_weekdays=True,
    )
    alerts = evaluate_seat_event_for_session(
        event,
        workspace=ws,
        flt=flt,
        baseline_cluster=base_plan,
        explicit_rules=(rule,),
        smart_config=SmartRubricWatchConfig(enabled=False),
    )
    assert len(alerts) == 1
    assert alerts[0].kind == "explicit_watch"
    assert alerts[0].group == "VP05"
    assert alerts[0].remaining == 5


def test_evaluate_seat_event_mode_b_live_rubric_upgrade_fires_with_delta():
    """Mode B: When previously FULL upgrade section opens 1 seat (49/50), live Rubric v2 alert fires with +Δ & steps."""
    ws = WorkspaceData(
        term="HK262",
        earned_credits=60,
        gpa_4=3.1,
        gpa_10=7.8,
        target_semester=5,
        courses=(
            WorkspaceCourse(
                code="CO2931",
                name="Môn A",
                credits=3,
                groups=("C",),
                mandatory_term=5,
                is_mandatory=True,
            ),
            WorkspaceCourse(
                code="CO2932",
                name="Môn B",
                credits=3,
                groups=("C",),
                mandatory_term=5,
                is_mandatory=True,
            ),
            WorkspaceCourse(
                code="CO2933",
                name="Môn C",
                credits=3,
                groups=("C",),
                mandatory_term=5,
                is_mandatory=True,
            ),
            WorkspaceCourse(
                code="CO2934",
                name="Môn D",
                credits=3,
                groups=("C",),
                mandatory_term=5,
                is_mandatory=True,
            ),
            WorkspaceCourse(
                code="CO2935",
                name="Môn E",
                credits=3,
                groups=("C",),
                mandatory_term=5,
                is_mandatory=True,
            ),
        ),
        sections=(
            WorkspaceSection(
                code="CO2931",
                group="L01",
                registered=30,
                capacity=60,
                slots=(
                    WorkspaceSlot(
                        day=2, start=2, end=4, room="H6-101", campus="CS2", weeks=(1, 3, 5)
                    ),
                ),
            ),
            WorkspaceSection(
                code="CO2932",
                group="L01",
                registered=30,
                capacity=60,
                slots=(
                    WorkspaceSlot(
                        day=6, start=7, end=9, room="B4-201", campus="CS1", weeks=(1, 2, 3, 4)
                    ),
                ),
            ),
            WorkspaceSection(
                code="CO2932",
                group="L02",
                registered=50,
                capacity=50,  # Currently FULL in workspace
                slots=(
                    WorkspaceSlot(
                        day=2, start=2, end=4, room="H6-102", campus="CS2", weeks=(2, 4, 6)
                    ),
                ),
            ),
            WorkspaceSection(
                code="CO2933",
                group="L01",
                registered=30,
                capacity=60,
                slots=(
                    WorkspaceSlot(
                        day=3, start=2, end=4, room="H6-103", campus="CS2", weeks=(1, 2, 3, 4)
                    ),
                ),
            ),
            WorkspaceSection(
                code="CO2934",
                group="L01",
                registered=30,
                capacity=60,
                slots=(
                    WorkspaceSlot(
                        day=4, start=2, end=4, room="H6-104", campus="CS2", weeks=(1, 2, 3, 4)
                    ),
                ),
            ),
            WorkspaceSection(
                code="CO2935",
                group="L01",
                registered=30,
                capacity=60,
                slots=(
                    WorkspaceSlot(
                        day=5, start=2, end=4, room="H6-105", campus="CS2", weeks=(1, 2, 3, 4)
                    ),
                ),
            ),
        ),
    )
    flt = InteractiveFilter(
        min_credits=15,
        max_credits=18,
        rank_mode="free_days",
        exclude_full=True,
        allowed_prefixes=("L",),
    )
    base_plan = _make_base_plan(ws, flt)

    live_event = SeatSnapshotEvent(
        dot_id="DOT1",
        term="HK262",
        course_code="CO2932",
        source="observer",
        observed_at="2026-12-09T10:15:00+07:00",
        sections=(
            PublicSectionSeat(
                course_code="CO2932",
                group="L01",
                registered=30,
                capacity=60,
                slots=(
                    WorkspaceSlot(
                        day=6, start=7, end=9, room="B4-201", campus="CS1", weeks=(1, 2, 3, 4)
                    ),
                ),
            ),
            PublicSectionSeat(
                course_code="CO2932",
                group="L02",
                registered=49,
                capacity=50,  # Just opened 1 seat!
                slots=(
                    WorkspaceSlot(
                        day=2, start=2, end=4, room="H6-102", campus="CS2", weeks=(2, 4, 6)
                    ),
                ),
            ),
        ),
    )

    alerts = evaluate_seat_event_for_session(
        live_event,
        workspace=ws,
        flt=flt,
        baseline_cluster=base_plan,
        explicit_rules=(),
        smart_config=SmartRubricWatchConfig(
            enabled=True, min_score_gain=1.0, focus_pillar="schedule"
        ),
    )
    assert len(alerts) == 1
    al = alerts[0]
    assert al.kind == "rubric_upgrade"
    assert al.course_code == "CO2932"
    assert al.group == "L02"
    assert al.remaining == 1
    assert al.base_score is not None and al.new_score is not None
    assert al.score_delta is not None and al.score_delta >= 1.0
    assert al.preview_cluster.get("free_weekdays", 0) > base_plan["free_weekdays"]
    assert any(st["code"] == "CO2932" and st["to_group"] == "L02" for st in al.safe_steps)

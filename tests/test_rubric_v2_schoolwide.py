"""School-wide regression suite for Rubric v2 (4 Pillars · 12 Criteria · 9 Modes + CP-SAT alignment).

Covers all 13 HCMUT faculties, 4-year vs 5-year (PFIEV / Architecture) curricula,
3-layer week-aware weekday free-time geometry, graduation critical paths,
zero-credit auto-redistribution, and CP-SAT objective alignment.
"""

from __future__ import annotations

import pytest

from hcmut_planner.domain.models import (
    Grade,
    InteractiveFilter,
    RankMode,
    Rule,
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
    WorkspaceSlot,
)
from hcmut_planner.domain.schedule import compute_weekday_free_metrics
from hcmut_planner.planner.scoring import score_plan_rubric
from hcmut_planner.planner.solver import solve_interactive
from hcmut_planner.planner.variants import enumerate_cluster_variants
from hcmut_planner.rules.academic import (
    PLAN_RANKING_LABELS,
    PLAN_RANKING_PILLARS,
    PLAN_RANKING_WEIGHTS,
    build_plan_ranking_rubric,
    compute_graduation_critical_path,
    compute_transitive_unlocks,
    effective_plan_ranking_weights,
    infer_program_total_terms,
)

ALL_NINE_MODES: tuple[RankMode, ...] = (
    "balanced",
    "on_track",
    "capstone_prep",
    "free_days",
    "max_credits",
    "keep_d1",
    "light_load",
    "gpa_boost",
    "exam_safe",
)


def test_rubric_v2_weight_matrix_and_generalized_auto_redistribution() -> None:
    """Every (rank_mode, has_d1, has_zero_credit_pending) tuple sums to EXACTLY 100 across 4 pillars."""
    valid_pillars = {p["id"] for p in PLAN_RANKING_PILLARS}
    assert valid_pillars == {"progress", "capstone", "schedule", "safety"}
    assert set(PLAN_RANKING_WEIGHTS.keys()) == set(ALL_NINE_MODES)
    assert set(PLAN_RANKING_LABELS.keys()) == set(ALL_NINE_MODES)

    for mode in ALL_NINE_MODES:
        assert sum(PLAN_RANKING_WEIGHTS[mode].values()) == 100
        assert len(PLAN_RANKING_WEIGHTS[mode]) == 12
        for has_d1 in (True, False):
            for has_zc in (True, False):
                w = effective_plan_ranking_weights(
                    mode, has_d1=has_d1, has_zero_credit_pending=has_zc
                )
                assert sum(w.values()) == 100
                assert (w["d1_stability"] == 0) is (not has_d1)
                assert (w["zero_credit_compliance"] == 0) is (not has_zc)
                rubric = build_plan_ranking_rubric(
                    mode, has_d1=has_d1, has_zero_credit_pending=has_zc
                )
                assert len(rubric) == 12
                assert sum(item["max_score"] for item in rubric) == 100
                for item in rubric:
                    assert item["pillar"] in valid_pillars
                    assert item["pillar_label"]
                    if item["key"] == "d1_stability":
                        assert item["active"] is has_d1
                    elif item["key"] == "zero_credit_compliance":
                        assert item["active"] is has_zc
                    else:
                        assert item["active"] is True


def test_infer_program_total_terms_4yr_vs_5yr_schoolwide() -> None:
    """Distinguishes 4-year (8 HK) vs 5-year PFIEV / Architecture / 150+ TC (10 HK)."""
    cse_4yr = {
        "CO1005": WorkspaceCourse(code="CO1005", name="Nhap mon", credits=3, mandatory_term=1),
        "CO4029": WorkspaceCourse(code="CO4029", name="DATN", credits=4, mandatory_term=8),
    }
    assert (
        infer_program_total_terms(
            {"id": "cse__khoa_hoc_may_tinh__2024", "total_credits": 128}, cse_4yr, 128
        )
        == 8
    )

    # PFIEV 5-year via mandatory_term == 10
    pfiev_courses = {
        "VP1001": WorkspaceCourse(code="VP1001", name="Toan VP", credits=4, mandatory_term=1),
        "VP5099": WorkspaceCourse(
            code="VP5099", name="Luan van PFIEV", credits=10, mandatory_term=10
        ),
    }
    assert (
        infer_program_total_terms(
            {"id": "vp__he_thong_nang_luong__2024", "total_credits": 160}, pfiev_courses, 160
        )
        == 10
    )

    # PFIEV / Architecture via metadata marker even when snapshot only has terms 1..8
    assert (
        infer_program_total_terms(
            {"id": "vp__hang_khong__2024", "name": "Ky su Viet Phap PFIEV", "total_credits": 152},
            cse_4yr,
            152,
        )
        == 10
    )
    assert (
        infer_program_total_terms(
            {"id": "xd__kien_truc__2024", "major": "Kien truc", "total_credits": 155},
            {},
            155,
        )
        == 10
    )

    # Explicit override respected & clamped
    assert infer_program_total_terms({"duration_years": 5}, {}, 128) == 10
    assert infer_program_total_terms({"total_semesters": 9}, {}, 128) == 9


def test_compute_graduation_critical_path_multifaculty() -> None:
    """Identifies graduation courses and multi-hop prerequisite ancestors across faculties."""
    courses = {
        "EE2001": WorkspaceCourse(
            code="EE2001", name="Mach dien 1", credits=3, canonical_category="major_foundation"
        ),
        "EE3001": WorkspaceCourse(
            code="EE3001", name="Dieu khien tu dong", credits=3, canonical_category="major_core"
        ),
        "EE4099": WorkspaceCourse(
            code="EE4099", name="Do an tot nghiep", credits=4, canonical_category="graduation"
        ),
        "EE3555": WorkspaceCourse(
            code="EE3555", name="Mon tu chon la", credits=3, canonical_category="major_elective"
        ),
        "IM4001": WorkspaceCourse(
            code="IM4001", name="Thuc tap ngoai truong", credits=2, canonical_category="major_core"
        ),
        "IM3001": WorkspaceCourse(
            code="IM3001", name="Quan tri san xuat", credits=3, canonical_category="major_core"
        ),
    }
    trans = compute_transitive_unlocks(
        {
            "EE2001": ("EE3001",),
            "EE3001": ("EE4099",),
            "IM3001": ("IM4001",),
        }
    )
    crit = compute_graduation_critical_path(courses, trans)
    assert {"EE2001", "EE3001", "EE4099", "IM3001", "IM4001"}.issubset(crit)
    assert "EE3555" not in crit

    # Earned graduation targets are excluded from critical path
    crit_done = compute_graduation_critical_path(courses, trans, earned_codes={"EE4099"})
    assert "EE2001" not in crit_done
    assert "IM3001" in crit_done


def test_weekday_free_metrics_3layer_and_conservative_fallback() -> None:
    """Morning-packed, consecutive free days, alternating-week Labs, and empty-week safety."""
    # 1. Morning-packed (5 days AM only -> 0 full free days, 5 free afternoons)
    morning_slots = {
        d: [WorkspaceSlot(day=d, start=2, end=4, room="H1-101", campus="CS2", weeks=(1, 2, 3, 4))]
        for d in range(2, 7)
    }
    m_morning = compute_weekday_free_metrics(morning_slots)
    assert m_morning.free_weekdays == 0
    assert m_morning.free_half_days == 5
    assert m_morning.effective_avg_free_half_days == 5.0

    # 2. Scattered all-day (AM + PM every weekday -> 0 full free days, 0 free half-days)
    scattered_slots = {
        d: [
            WorkspaceSlot(day=d, start=2, end=3, room="H1-101", campus="CS2", weeks=(1, 2, 3, 4)),
            WorkspaceSlot(day=d, start=8, end=9, room="H1-102", campus="CS2", weeks=(1, 2, 3, 4)),
        ]
        for d in range(2, 7)
    }
    m_scattered = compute_weekday_free_metrics(scattered_slots)
    assert m_scattered.free_weekdays == 0
    assert m_scattered.free_half_days == 0

    flt_free = InteractiveFilter(rank_mode="free_days", min_credits=12, max_credits=18)
    base = {
        "total_credits": 15,
        "added_courses": [
            {"code": "CO2003", "credits": 3, "tier": 1, "workload": 2, "is_retake": False}
        ],
        "d1_edits_count": 0,
        "idle_periods": 0,
        "campus_switches": 0,
        "has_saturday": False,
        "early_late_count": 0,
        "max_daily_periods": 4,
    }
    s_morning, _, bd_m, _ = score_plan_rubric(
        {
            **base,
            "study_days": m_morning.study_days,
            "free_weekdays": m_morning.free_weekdays,
            "consecutive_free_weekday_pairs": m_morning.consecutive_free_weekday_pairs,
            "free_half_days": m_morning.free_half_days,
            "effective_avg_free_weekdays": m_morning.effective_avg_free_weekdays,
            "effective_avg_free_half_days": m_morning.effective_avg_free_half_days,
        },
        flt_free,
        has_d1=False,
        max_possible_credits=15,
        has_zero_credit_pending=False,
    )
    s_scattered, _, bd_s, _ = score_plan_rubric(
        {
            **base,
            "study_days": m_scattered.study_days,
            "free_weekdays": m_scattered.free_weekdays,
            "consecutive_free_weekday_pairs": m_scattered.consecutive_free_weekday_pairs,
            "free_half_days": m_scattered.free_half_days,
            "effective_avg_free_weekdays": m_scattered.effective_avg_free_weekdays,
            "effective_avg_free_half_days": m_scattered.effective_avg_free_half_days,
        },
        flt_free,
        has_d1=False,
        max_possible_credits=15,
        has_zero_credit_pending=False,
    )
    wr_m = next(b["score"] for b in bd_m if b["key"] == "weekly_rhythm")
    wr_s = next(b["score"] for b in bd_s if b["key"] == "weekly_rhythm")
    assert wr_m > wr_s + 5.0
    assert s_morning > s_scattered

    # 3. Consecutive free weekdays (T5+T6 free) outscore split free weekdays (T2+T5 free)
    consec_slots = {
        d: [WorkspaceSlot(day=d, start=2, end=5, room="H1-101", campus="CS2", weeks=(1, 2, 3, 4))]
        for d in (2, 3, 4)
    }
    split_slots = {
        d: [WorkspaceSlot(day=d, start=2, end=5, room="H1-101", campus="CS2", weeks=(1, 2, 3, 4))]
        for d in (3, 4, 6)
    }
    m_consec = compute_weekday_free_metrics(consec_slots)
    m_split = compute_weekday_free_metrics(split_slots)
    assert m_consec.free_weekdays == m_split.free_weekdays == 2
    assert m_consec.consecutive_free_weekday_pairs == 1
    assert m_split.consecutive_free_weekday_pairs == 0

    # 4. Alternating-week Labs (CO2039 + CO2017 on disjoint weeks) -> week_packed_pairs == 1
    #    and T3 biweekly lab -> effective_avg_free_weekdays > free_weekdays
    alt_slots = {
        2: [
            WorkspaceSlot(day=2, start=2, end=4, room="H6-201", campus="CS2", weeks=(2, 4, 6, 8)),
            WorkspaceSlot(day=2, start=2, end=4, room="H6-202", campus="CS2", weeks=(1, 3, 5, 7)),
        ],
        3: [WorkspaceSlot(day=3, start=7, end=9, room="H6-203", campus="CS2", weeks=(2, 4, 6, 8))],
    }
    m_alt = compute_weekday_free_metrics(
        alt_slots,
        course_codes_by_day={2: ["CO2039", "CO2017"], 3: ["CO2039"]},
    )
    assert m_alt.week_packed_pairs == 1
    assert m_alt.free_weekdays == 3  # T4, T5, T6 completely free
    assert m_alt.effective_avg_free_weekdays == pytest.approx(3.5, abs=0.01)

    # 5. Conservative unknown-week fallback: empty weeks=() occupies ALL active weeks (never inflates)
    unknown_wk_slots = {
        2: [WorkspaceSlot(day=2, start=2, end=4, room="H1-101", campus="CS2", weeks=(1, 2, 3, 4))],
        3: [WorkspaceSlot(day=3, start=7, end=9, room="H1-102", campus="CS2", weeks=())],
    }
    m_unk = compute_weekday_free_metrics(unknown_wk_slots)
    assert m_unk.free_weekdays == 3
    assert m_unk.effective_avg_free_weekdays == 3.0


def test_capstone_runway_5yr_pfiev_vs_4yr_cse_and_zero_credit_compliance() -> None:
    """PFIEV HK6 stays in early/mid phase (total_terms=10), switches to senior at HK8-10."""
    flt_cap = InteractiveFilter(rank_mode="capstone_prep", min_credits=10, max_credits=18)

    # PFIEV HK6 (10-term program): 6 <= 10 - 3 -> Early/Mid phase!
    cl_pfiev_hk6 = {
        "total_credits": 16,
        "term_new_credits": 16,
        "total_terms": 10,
        "target_semester": 6,
        "total_credits_required": 160,
        "projected_tctl": 88,
        "frontload_clear_count": 3,
        "new_course_count": 4,
        "added_courses": [
            {"code": "VP3001", "credits": 4, "tier": 1, "workload": 3, "is_retake": False},
        ],
    }
    _, _, bd_hk6, _ = score_plan_rubric(
        cl_pfiev_hk6,
        flt_cap,
        has_d1=False,
        max_possible_credits=16,
        has_zero_credit_pending=True,
        rubric_context={
            "has_zero_credit_pending": True,
            "total_terms": 10,
            "target_semester": 6,
            "total_credits_required": 160,
            "projected_tctl": 88,
        },
    )
    cap_hk6 = next(b for b in bd_hk6 if b["key"] == "capstone_runway")
    assert "Dự kiến giai đoạn Đồ án" in cap_hk6["detail"]

    # PFIEV HK9 (senior phase: 9 >= 8): prefers graduation block + light load
    cl_pfiev_hk9_good = {
        **cl_pfiev_hk6,
        "total_credits": 12,
        "total_courses_count": 3,
        "target_semester": 9,
        "graduation_block_taken_count": 1,
    }
    cl_pfiev_hk9_bloated = {
        **cl_pfiev_hk6,
        "total_credits": 18,
        "total_courses_count": 7,
        "target_semester": 9,
        "graduation_block_taken_count": 0,
    }
    rc_hk9 = {
        "has_zero_credit_pending": False,
        "total_terms": 10,
        "target_semester": 9,
        "total_credits_required": 160,
        "projected_tctl": 140,
        "eligible_graduation_course_count": 1,
    }
    s_good, _, bd_good, _ = score_plan_rubric(
        cl_pfiev_hk9_good,
        flt_cap,
        has_d1=False,
        max_possible_credits=18,
        has_zero_credit_pending=False,
        rubric_context=rc_hk9,
    )
    s_bad, _, bd_bad, _ = score_plan_rubric(
        cl_pfiev_hk9_bloated,
        flt_cap,
        has_d1=False,
        max_possible_credits=18,
        has_zero_credit_pending=False,
        rubric_context=rc_hk9,
    )
    cap_good = next(b for b in bd_good if b["key"] == "capstone_runway")
    cap_bad = next(b for b in bd_bad if b["key"] == "capstone_runway")
    assert "Giai đoạn Đồ án/Thực tập (HK 9/10)" in cap_good["detail"]
    assert cap_good["score"] > cap_bad["score"]
    assert s_good > s_bad

    # Zero-credit compliance boosts plans taking pending PE/SK and auto-redistributes when done
    cl_with_zc = {
        **cl_pfiev_hk6,
        "zero_credit_pending_taken": 1.0,
        "zero_credit_pending_count": 1,
        "zero_credit_pending_buckets_hit": ["GDTC"],
    }
    cl_no_zc = {
        **cl_pfiev_hk6,
        "zero_credit_pending_taken": 0.0,
        "zero_credit_pending_count": 0,
        "zero_credit_pending_buckets_hit": [],
    }
    rc_zc = {
        "has_zero_credit_pending": True,
        "eligible_pending_zc_count": 1,
        "total_terms": 8,
        "target_semester": 5,
    }
    _, _, bd_with_zc, _ = score_plan_rubric(
        cl_with_zc, flt_cap, has_d1=False, max_possible_credits=16, rubric_context=rc_zc
    )
    _, _, bd_no_zc, _ = score_plan_rubric(
        cl_no_zc, flt_cap, has_d1=False, max_possible_credits=16, rubric_context=rc_zc
    )
    zc_taken_score = next(b["score"] for b in bd_with_zc if b["key"] == "zero_credit_compliance")
    zc_skip_score = next(b["score"] for b in bd_no_zc if b["key"] == "zero_credit_compliance")
    assert zc_taken_score > zc_skip_score + 4.0


def test_cp_sat_alignment_for_free_days_and_capstone_prep_and_variant_parity() -> None:
    """CP-SAT actively optimizes morning-packing / consecutive-free in free_days and grad path in capstone_prep."""
    # 1. free_days CP-SAT test: choose morning-packed / consecutive free sections over scattered sections
    c1 = WorkspaceCourse(
        code="ME2901",
        name="Co ly thuyet A",
        credits=3,
        mandatory_term=4,
        canonical_category="major_foundation",
        is_mandatory=True,
    )
    c2 = WorkspaceCourse(
        code="ME2903",
        name="Suc ben vat lieu A",
        credits=3,
        mandatory_term=4,
        canonical_category="major_foundation",
        is_mandatory=True,
    )
    c3 = WorkspaceCourse(
        code="ME2905",
        name="Nguyen ly may A",
        credits=3,
        mandatory_term=4,
        canonical_category="major_foundation",
        is_mandatory=True,
    )
    c4 = WorkspaceCourse(
        code="ME2907",
        name="Nhiet dong luc A",
        credits=3,
        mandatory_term=4,
        canonical_category="major_foundation",
        is_mandatory=True,
    )
    ws_free = WorkspaceData(
        term="HK262",
        program_name="Ky thuat Co khi - CQ 2024",
        detected_prefix="L",
        target_semester=4,
        earned_credits=45,
        courses=(c1, c2, c3, c4),
        sections=(
            # Compact T2/T3/T4 morning sections (leaving T5+T6 consecutively free!)
            WorkspaceSection(
                code="ME2901",
                group="L01",
                registered=20,
                capacity=60,
                slots=(
                    WorkspaceSlot(
                        day=2, start=2, end=4, room="H1-101", campus="CS2", weeks=(1, 2, 3, 4)
                    ),
                ),
            ),
            WorkspaceSection(
                code="ME2901",
                group="L02",
                registered=20,
                capacity=60,
                slots=(
                    WorkspaceSlot(
                        day=5, start=8, end=10, room="H1-101", campus="CS2", weeks=(1, 2, 3, 4)
                    ),
                ),
            ),
            WorkspaceSection(
                code="ME2903",
                group="L01",
                registered=20,
                capacity=60,
                slots=(
                    WorkspaceSlot(
                        day=3, start=2, end=4, room="H1-102", campus="CS2", weeks=(1, 2, 3, 4)
                    ),
                ),
            ),
            WorkspaceSection(
                code="ME2903",
                group="L02",
                registered=20,
                capacity=60,
                slots=(
                    WorkspaceSlot(
                        day=6, start=8, end=10, room="H1-102", campus="CS2", weeks=(1, 2, 3, 4)
                    ),
                ),
            ),
            WorkspaceSection(
                code="ME2905",
                group="L01",
                registered=20,
                capacity=60,
                slots=(
                    WorkspaceSlot(
                        day=4, start=2, end=4, room="H1-103", campus="CS2", weeks=(1, 2, 3, 4)
                    ),
                ),
            ),
            WorkspaceSection(
                code="ME2907",
                group="L01",
                registered=20,
                capacity=60,
                slots=(
                    WorkspaceSlot(
                        day=2, start=5, end=6, room="H1-104", campus="CS2", weeks=(1, 2, 3, 4)
                    ),
                ),
            ),
            WorkspaceSection(
                code="ME2907",
                group="L02",
                registered=20,
                capacity=60,
                slots=(
                    WorkspaceSlot(
                        day=5, start=2, end=4, room="H1-104", campus="CS2", weeks=(1, 2, 3, 4)
                    ),
                ),
            ),
        ),
    )
    flt_fd = InteractiveFilter(
        min_credits=12,
        max_credits=12,
        allowed_prefixes=("L",),
        rank_mode="free_days",
        max_workload=5,
    )
    res_fd = solve_interactive(ws_free, flt_fd)
    assert res_fd["clusters"]
    top_fd = res_fd["clusters"][0]
    assert top_fd["free_weekdays"] == 2
    assert top_fd["consecutive_free_weekday_pairs"] == 1
    assert top_fd["free_half_days"] >= 7

    # Variant scoring parity: variant #1 matches cluster #1 rubric_score identically
    variants = enumerate_cluster_variants(ws_free, flt_fd, top_fd, max_variants=8)
    assert variants
    assert variants[0]["rubric_score"] == top_fd["rubric_score"]
    assert len(variants[0]["rubric_breakdown"]) == 12

    # 2. capstone_prep CP-SAT test (EE faculty): graduation critical-path chain beats leaf elective
    ee_core = WorkspaceCourse(
        code="EE2911",
        name="Mach dien tu",
        credits=3,
        mandatory_term=4,
        canonical_category="major_foundation",
    )
    ee_mid = WorkspaceCourse(
        code="EE3911",
        name="Thiet ke he thong dien",
        credits=3,
        mandatory_term=6,
        canonical_category="major_core",
        rules=(Rule(code="EE2911", kind="prerequisite"),),
    )
    ee_grad = WorkspaceCourse(
        code="EE4999",
        name="Do an tot nghiep Dien",
        credits=4,
        mandatory_term=8,
        canonical_category="graduation",
        rules=(Rule(code="EE3911", kind="prerequisite"),),
    )
    ee_leaf = WorkspaceCourse(
        code="EE3951",
        name="Chuyen de tu chon tu do",
        credits=3,
        mandatory_term=6,
        canonical_category="major_elective",
    )
    ws_cap = WorkspaceData(
        term="HK262",
        program_name="Ky thuat Dien - CQ 2024",
        detected_prefix="L",
        target_semester=4,
        earned_credits=60,
        courses=(ee_core, ee_mid, ee_grad, ee_leaf),
        grades=(Grade(code="MT1003", letter="B", score=7.5),),
        sections=(
            WorkspaceSection(
                code="EE2911",
                group="L01",
                registered=20,
                capacity=60,
                slots=(
                    WorkspaceSlot(
                        day=2, start=2, end=4, room="B1-101", campus="CS1", weeks=(1, 2, 3, 4)
                    ),
                ),
            ),
            WorkspaceSection(
                code="EE3951",
                group="L01",
                registered=20,
                capacity=60,
                slots=(
                    WorkspaceSlot(
                        day=2, start=2, end=4, room="B1-102", campus="CS1", weeks=(1, 2, 3, 4)
                    ),
                ),
            ),
        ),
    )
    flt_cp = InteractiveFilter(
        min_credits=3,
        max_credits=3,
        allowed_prefixes=("L",),
        rank_mode="capstone_prep",
        max_workload=5,
        enforce_tctl_gate=False,
    )
    res_cp = solve_interactive(ws_cap, flt_cp)
    assert res_cp["clusters"]
    top_cp = res_cp["clusters"][0]
    top_codes = {c["code"] for c in top_cp["added_courses"]}
    assert "EE2911" in top_codes
    assert top_cp["graduation_path_hits"] >= 1
    assert top_cp["max_chain_depth"] >= 2


def test_weekly_rhythm_no_saturday_arbitrage_across_modes() -> None:
    """Shifting a weekday class onto Saturday must NEVER beat keeping the same study_days on T2-T6."""
    base = {
        "total_credits": 15,
        "added_courses": [
            {"code": "EE2001", "credits": 3, "tier": 1, "workload": 2, "is_retake": False},
        ],
        "d1_edits_count": 0,
        "idle_periods": 0,
        "campus_switches": 0,
        "early_late_count": 0,
        "max_daily_periods": 6,
    }
    # 4 study days on T2-T5 (1 free weekday T6, 5 free half-days, NO Saturday)
    weekday_only = {
        **base,
        "study_days": 4,
        "free_weekdays": 1,
        "consecutive_free_weekday_pairs": 0,
        "free_half_days": 5,
        "effective_avg_free_weekdays": 1.0,
        "effective_avg_free_half_days": 5.0,
        "has_saturday": False,
    }
    # Same 4 study days, but Friday shifted to Saturday (2 free weekdays T5+T6, 6 free half-days, HAS Saturday)
    shifted_to_sat = {
        **base,
        "study_days": 4,
        "free_weekdays": 2,
        "consecutive_free_weekday_pairs": 1,
        "free_half_days": 6,
        "effective_avg_free_weekdays": 2.0,
        "effective_avg_free_half_days": 6.0,
        "has_saturday": True,
    }
    for mode in ("balanced", "free_days", "on_track", "capstone_prep", "light_load"):
        flt = InteractiveFilter(rank_mode=mode, min_credits=12, max_credits=18)
        s_wd, _, bd_wd, _ = score_plan_rubric(
            weekday_only, flt, has_d1=False, max_possible_credits=15, has_zero_credit_pending=False
        )
        s_sat, _, bd_sat, _ = score_plan_rubric(
            shifted_to_sat,
            flt,
            has_d1=False,
            max_possible_credits=15,
            has_zero_credit_pending=False,
        )
        wr_wd = next(b["score"] for b in bd_wd if b["key"] == "weekly_rhythm")
        wr_sat = next(b["score"] for b in bd_sat if b["key"] == "weekly_rhythm")
        assert wr_wd >= wr_sat, f"Saturday arbitrage detected in mode={mode}: {wr_sat} > {wr_wd}"
        assert s_wd >= s_sat, f"Saturday total beat weekday-only in mode={mode}: {s_sat} > {s_wd}"


def test_credit_tier1_mandatory_takes_precedence_over_clashing_zero_credit_multifaculty() -> None:
    """Across faculties (ME/EE), direct slot clash between mandatory credit Tier-1 and pending 0-TC favors credit Tier-1."""
    ws_me = WorkspaceData(
        term="HK252",
        program_name="Ky thuat Co khi (2025)",
        student_class="CK25L01",
        detected_prefix="L",
        target_semester=4,
        earned_credits=45,
        courses=(
            WorkspaceCourse(
                code="ME2001",
                name="Co ly thuyet",
                credits=4,
                mandatory_term=3,
                canonical_category="major_foundation",
                is_mandatory=True,
            ),
            WorkspaceCourse(
                code="ME2003",
                name="Suc ben vat lieu",
                credits=4,
                mandatory_term=4,
                canonical_category="major_foundation",
                is_mandatory=True,
            ),
            WorkspaceCourse(
                code="ME2005",
                name="Nhiet dong luc",
                credits=3,
                mandatory_term=4,
                canonical_category="major_core",
                is_mandatory=True,
            ),
            WorkspaceCourse(
                code="ME2007",
                name="Chi tiet may",
                credits=3,
                mandatory_term=4,
                canonical_category="major_core",
                is_mandatory=True,
            ),
            WorkspaceCourse(
                code="PE1003",
                name="Giao duc the chat 1",
                credits=0,
                canonical_category="pe",
                is_mandatory=True,
            ),
        ),
        sections=(
            WorkspaceSection(
                code="ME2001",
                group="L01",
                registered=20,
                capacity=60,
                slots=(WorkspaceSlot(day=2, start=2, end=4, room="B1-101", campus="CS1"),),
            ),
            WorkspaceSection(
                code="PE1003",
                group="L01",
                registered=20,
                capacity=60,
                slots=(WorkspaceSlot(day=2, start=2, end=4, room="SAN1", campus="CS2"),),
            ),
            WorkspaceSection(
                code="ME2003",
                group="L01",
                registered=20,
                capacity=60,
                slots=(WorkspaceSlot(day=3, start=2, end=4, room="B1-102", campus="CS1"),),
            ),
            WorkspaceSection(
                code="ME2005",
                group="L01",
                registered=20,
                capacity=60,
                slots=(WorkspaceSlot(day=4, start=2, end=4, room="B1-103", campus="CS1"),),
            ),
            WorkspaceSection(
                code="ME2007",
                group="L01",
                registered=20,
                capacity=60,
                slots=(WorkspaceSlot(day=5, start=2, end=4, room="B1-104", campus="CS1"),),
            ),
        ),
    )
    res = solve_interactive(
        ws_me,
        InteractiveFilter(min_credits=10, max_credits=16, allowed_prefixes=("L",)),
    )
    assert res["clusters"]
    top_codes = {c["code"] for c in res["clusters"][0]["added_courses"]}
    assert "ME2001" in top_codes, (
        f"Mandatory 4-TC ME2001 must beat clashing 0-TC PE1003; got {top_codes}"
    )

"""Wave 4.1 tests: SolveContext, CourseConstraintSpec SSOT parity, scoring split, solver components & L3 DAG."""

from __future__ import annotations

import ast
from collections.abc import Mapping
from dataclasses import FrozenInstanceError, fields
from pathlib import Path

import pytest
from ortools.sat.python import cp_model

from hcmut_planner import planner
from hcmut_planner.domain.models import (
    BlockedSection,
    Grade,
    InteractiveFilter,
    Rule,
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
    WorkspaceSlot,
)
from hcmut_planner.planner import (
    BuiltCpModel,
    ClusterSearchRunner,
    CourseConstraintSpec,
    CpSatModelBuilder,
    ScoringCounts,
    SolveContext,
    SolveResponseAssembler,
    build_cluster_from_context,
    solve_interactive,
)
from hcmut_planner.planner import (
    cluster as cluster_mod,
)
from hcmut_planner.planner import (
    constraints as constraints_mod,
)
from hcmut_planner.planner import (
    context as context_mod,
)
from hcmut_planner.planner import (
    rubric as rubric_mod,
)
from hcmut_planner.planner import (
    scoring as scoring_mod,
)
from hcmut_planner.planner import (
    steps as steps_mod,
)
from hcmut_planner.planner.eligibility import _prepare_solve_context
from hcmut_planner.planner.upgrade_radar import (
    _check_course_set_constraints,
    discover_rubric_upgrade_targets,
)
from hcmut_planner.planner.variants import (
    _enumerate_section_assignments,
    enumerate_cluster_variants,
)
from hcmut_planner.rules.config import JP_DHNB_K25_PAIRS

REPO_ROOT = Path(__file__).resolve().parent.parent
PLANNER_DIR = REPO_ROOT / "src" / "hcmut_planner" / "planner"


def _make_multi_faculty_workspace() -> WorkspaceData:
    """Build an EE + general-ed workspace with D1, SH coreq, B.2.3, alternating-week Labs, and a clash."""
    return WorkspaceData(
        term="HK262",
        dot_dk_name="HK262_D2",
        program_name="Kỹ thuật Điện — Điện tử (CQ)",
        faculty_name="Khoa Điện - Điện tử",
        student_class="DD24KTD01",
        detected_prefix="L",
        target_semester=4,
        earned_credits=48,
        gpa_4=3.15,
        gpa_10=7.8,
        registered_d1={"EE2003": "L01"},
        grades=(
            Grade(code="EE1005", score=6.0, letter="C"),
            Grade(code="MT1007", score=3.0, letter="F"),
        ),
        courses=(
            WorkspaceCourse(
                code="EE2003",
                name="Mạch điện tử",
                credits=3,
                mandatory_term=4,
                is_mandatory=True,
                canonical_category="major_core",
            ),
            WorkspaceCourse(
                code="EE2007",
                name="Tín hiệu và Hệ thống",
                credits=4,
                mandatory_term=4,
                is_mandatory=True,
                canonical_category="major_core",
            ),
            WorkspaceCourse(
                code="EE2009",
                name="Thí nghiệm Tín hiệu",
                credits=1,
                mandatory_term=4,
                is_mandatory=True,
                canonical_category="major_core",
                rules=(Rule(kind="corequisite", code="EE2007"),),
            ),
            WorkspaceCourse(
                code="EE1005",
                name="Nhập môn Điện - Điện tử",
                credits=3,
                mandatory_term=2,
                is_mandatory=True,
                canonical_category="major_foundation",
            ),
            WorkspaceCourse(
                code="MT1007",
                name="Đại số tuyến tính",
                credits=3,
                mandatory_term=1,
                is_mandatory=True,
                canonical_category="math_science",
            ),
            WorkspaceCourse(
                code="IM1013",
                name="Kinh tế học đại cương",
                credits=3,
                groups=("B.2.3",),
                canonical_category="management",
            ),
            WorkspaceCourse(
                code="IM1023",
                name="Quản trị kinh doanh cho Kỹ sư",
                credits=3,
                groups=("B.2.3",),
                canonical_category="management",
            ),
            WorkspaceCourse(
                code="EE2011",
                name="Trường điện từ (Trùng lịch MT1007)",
                credits=3,
                mandatory_term=4,
                is_mandatory=True,
                canonical_category="major_core",
            ),
        ),
        sections=(
            # D1 course EE2003 with L01 and alt L02
            WorkspaceSection(
                code="EE2003",
                group="L01",
                registered=30,
                capacity=60,
                slots=(
                    WorkspaceSlot(
                        day=2, start=2, end=4, room="B1-101", campus="CS1", weeks=(1, 2, 3, 4)
                    ),
                ),
            ),
            WorkspaceSection(
                code="EE2003",
                group="L02",
                registered=20,
                capacity=60,
                slots=(
                    WorkspaceSlot(
                        day=5, start=2, end=4, room="B1-102", campus="CS1", weeks=(1, 2, 3, 4)
                    ),
                ),
            ),
            # EE2007 odd-week lecture + EE2009 even-week lab on same T3 P2-4 slot (disjoint weeks!)
            WorkspaceSection(
                code="EE2007",
                group="L01",
                registered=25,
                capacity=60,
                slots=(
                    WorkspaceSlot(
                        day=3, start=2, end=4, room="B1-201", campus="CS1", weeks=(1, 3, 5, 7)
                    ),
                ),
            ),
            WorkspaceSection(
                code="EE2009",
                group="L01",
                registered=20,
                capacity=40,
                slots=(
                    WorkspaceSlot(
                        day=3, start=2, end=4, room="B1-LAB", campus="CS1", weeks=(2, 4, 6, 8)
                    ),
                ),
            ),
            # Improvable retake EE1005
            WorkspaceSection(
                code="EE1005",
                group="L01",
                registered=15,
                capacity=50,
                slots=(
                    WorkspaceSlot(
                        day=4, start=7, end=9, room="B1-301", campus="CS1", weeks=(1, 2, 3, 4)
                    ),
                ),
            ),
            # Failed retake MT1007 on T4 P2-4
            WorkspaceSection(
                code="MT1007",
                group="L01",
                registered=25,
                capacity=60,
                slots=(
                    WorkspaceSlot(
                        day=4, start=2, end=4, room="B4-101", campus="CS1", weeks=(1, 2, 3, 4)
                    ),
                ),
            ),
            # EE2011 clashes directly with MT1007 on T4 P2-4
            WorkspaceSection(
                code="EE2011",
                group="L01",
                registered=25,
                capacity=60,
                slots=(
                    WorkspaceSlot(
                        day=4, start=2, end=4, room="B1-401", campus="CS1", weeks=(1, 2, 3, 4)
                    ),
                ),
            ),
            # Two B.2.3 courses (IM1013 & IM1023) on non-clashing days
            WorkspaceSection(
                code="IM1013",
                group="L01",
                registered=20,
                capacity=60,
                slots=(
                    WorkspaceSlot(
                        day=6, start=2, end=4, room="C4-101", campus="CS1", weeks=(1, 2, 3, 4)
                    ),
                ),
            ),
            WorkspaceSection(
                code="IM1023",
                group="L01",
                registered=20,
                capacity=60,
                slots=(
                    WorkspaceSlot(
                        day=6, start=7, end=9, room="C4-102", campus="CS1", weeks=(1, 2, 3, 4)
                    ),
                ),
            ),
        ),
    )


def test_solve_context_immutability_mapping_compat_and_scoring_counts() -> None:
    """_prepare_solve_context returns a frozen SolveContext supporting both typed access and Mapping API."""
    ws = _make_multi_faculty_workspace()
    flt = InteractiveFilter(min_credits=9, max_credits=18, allowed_prefixes=("L",))
    ctx = _prepare_solve_context(ws, flt)

    assert isinstance(ctx, SolveContext)
    assert isinstance(ctx, Mapping)

    # Immutability guarantees (both attribute and Mapping item mutation rejected)
    with pytest.raises(FrozenInstanceError):
        ctx.d1_credits = 999  # type: ignore[misc]
    with pytest.raises(TypeError):
        ctx["d1_credits"] = 999  # type: ignore[index]
    with pytest.raises(KeyError):
        _ = ctx["does_not_exist"]
    assert ctx.get("does_not_exist", "fallback") == "fallback"

    # Every context field must also be accessible through the read-only Mapping.
    ctx_dict = ctx.as_dict()
    expected_keys = {field.name for field in fields(SolveContext)}
    assert len(ctx) == len(expected_keys)
    assert set(ctx) == set(ctx_dict) == expected_keys
    for key in (
        "courses_by_code",
        "d1_map",
        "eligible_new_codes",
        "corequisite_pairs",
        "zero_credit_policies",
        "rubric_context",
        "policy",
        "planning_state",
        "section_fees",
        "unlock_requirements",
    ):
        assert ctx[key] is getattr(ctx, key)

    # Typed helpers & ScoringCounts parity
    assert ctx.has_d1 is True
    assert "EE2003" in ctx.solvable_codes
    counts = ctx.scoring_counts(ws.target_semester)
    assert isinstance(counts, ScoringCounts)
    assert counts.eligible_on_term_count >= 2  # EE2007, EE2009, EE2011
    assert counts.eligible_tier1_count >= 3  # includes failed retake MT1007


def test_course_constraint_spec_parity_across_solver_and_upgrade_radar() -> None:
    """CourseConstraintSpec enforces identical SH, B.2.3, TCTD conflict, max_retakes, 0-TC & K25 JP rules."""
    ws = _make_multi_faculty_workspace()
    flt = InteractiveFilter(
        min_credits=6,
        max_credits=20,
        allowed_prefixes=("L",),
        max_retakes=0,
        tier2_mode="balanced",
    )
    ctx = _prepare_solve_context(ws, flt)
    spec = CourseConstraintSpec.from_context(ctx, flt)

    def _cp_feasible(target_added: set[str]) -> bool:
        m = cp_model.CpModel()
        tv = {c: m.new_bool_var(f"t_{c}") for c in spec.candidate_codes}
        spec.apply_to_cp_model(
            m,
            tv,
            include_credit_bounds=False,
            include_max_retakes=True,
            include_disallowed_zc=True,
        )
        for c in spec.candidate_codes:
            m.add(tv[c] == (1 if c in target_added else 0))
        sol = cp_model.CpSolver()
        return sol.solve(m) in (cp_model.OPTIMAL, cp_model.FEASIBLE)

    d1_set = set(ctx.d1_map)

    # 1. SH corequisite: EE2009 requires EE2007 -> standalone EE2009 invalid, pair valid, partner-only valid
    for subset, expected_ok, expected_tag in (
        ({"EE2009"}, False, "missing_corequisite:EE2009->EE2007"),
        ({"EE2007"}, True, ""),
        ({"EE2007", "EE2009"}, True, ""),
    ):
        ok_val, reason = spec.validate_course_set(subset, d1_set)
        assert ok_val is expected_ok
        assert reason == expected_tag
        assert _cp_feasible(subset) is expected_ok
        assert _check_course_set_constraints(subset, d1_set, ctx, flt=flt) is expected_ok

    # 2. B.2.3 cap <= 1: IM1013 + IM1023 rejected by CP-SAT, spec validator, and upgrade_radar alike
    ok_b23, reason_b23 = spec.validate_course_set({"IM1013", "IM1023"}, d1_set)
    assert ok_b23 is False and reason_b23 == "b23_limit_exceeded"
    assert _cp_feasible({"IM1013", "IM1023"}) is False
    assert _check_course_set_constraints({"IM1013", "IM1023"}, d1_set, ctx, flt=flt) is False
    assert spec.course_set_is_valid({"IM1013"}, d1_set) is True
    assert _cp_feasible({"IM1013"}) is True

    # 3. max_retakes=0: improvement retake EE1005 rejected, failed retake MT1007 allowed
    ok_imp, reason_imp = spec.validate_course_set({"EE1005"}, d1_set)
    assert ok_imp is False and reason_imp == "max_retakes_exceeded"
    assert _cp_feasible({"EE1005"}) is False
    assert _check_course_set_constraints({"EE1005"}, d1_set, ctx, flt=flt) is False

    ok_fail, reason_fail = spec.validate_course_set({"MT1007"}, d1_set)
    assert ok_fail is True and reason_fail == ""
    assert _cp_feasible({"MT1007"}) is True
    assert _check_course_set_constraints({"MT1007"}, d1_set, ctx, flt=flt) is True


def test_course_constraint_spec_tctd_conflict_dhnb_k25_jp_and_zero_credit_caps() -> None:
    """Verify TCTD content-conflict, ĐHNB K25+ KT/KN pairing, and 0-TC PE cap parity across CP-SAT & validator."""
    kt_code, kn_code = JP_DHNB_K25_PAIRS[0]
    ws = WorkspaceData(
        term="HK262",
        program_name="Khoa học Máy tính - Chương trình Định hướng Nhật Bản (K2025)",
        faculty_name="Khoa Khoa học và Kỹ thuật Máy tính",
        student_class="MT25KHNB01",
        cohort_year=2025,
        detected_prefix="A",
        target_semester=2,
        earned_credits=45,
        courses=(
            WorkspaceCourse(
                code="CO1007",
                name="Cấu trúc rời rạc",
                credits=4,
                mandatory_term=2,
                is_mandatory=True,
            ),
            WorkspaceCourse(
                code=kt_code,
                name="Tiếng Nhật 1 - Kiến thức",
                credits=0,
                mandatory_term=2,
                is_mandatory=True,
            ),
            WorkspaceCourse(
                code=kn_code,
                name="Tiếng Nhật 1 - Kỹ năng",
                credits=0,
                mandatory_term=2,
                is_mandatory=True,
            ),
            WorkspaceCourse(
                code="PE1003", name="Bóng đá (HP1)", credits=0, canonical_category="pe"
            ),
            WorkspaceCourse(
                code="PE1005", name="Bóng chuyền (HP1)", credits=0, canonical_category="pe"
            ),
            WorkspaceCourse(
                code="GE1013",
                name="Môi trường và con người",
                credits=3,
                outside_ctdt=True,
                canonical_category="free_elective",
            ),
            WorkspaceCourse(
                code="CI1069",
                name="Kỹ thuật môi trường đại cương",
                credits=3,
                outside_ctdt=True,
                canonical_category="free_elective",
            ),
        ),
        sections=(
            WorkspaceSection(
                code="CO1007",
                group="A01",
                registered=20,
                capacity=60,
                slots=(
                    WorkspaceSlot(
                        day=2, start=2, end=5, room="H6-101", campus="CS2", weeks=(1, 2, 3, 4)
                    ),
                ),
            ),
            WorkspaceSection(
                code=kt_code,
                group="A01",
                registered=20,
                capacity=40,
                slots=(
                    WorkspaceSlot(
                        day=3, start=2, end=4, room="H6-201", campus="CS2", weeks=(1, 2, 3, 4)
                    ),
                ),
            ),
            WorkspaceSection(
                code=kn_code,
                group="A01",
                registered=20,
                capacity=40,
                slots=(
                    WorkspaceSlot(
                        day=4, start=2, end=4, room="H6-202", campus="CS2", weeks=(1, 2, 3, 4)
                    ),
                ),
            ),
            WorkspaceSection(
                code="PE1003",
                group="A01",
                registered=20,
                capacity=40,
                slots=(
                    WorkspaceSlot(
                        day=5, start=2, end=3, room="SAN", campus="CS2", weeks=(1, 2, 3, 4)
                    ),
                ),
            ),
            WorkspaceSection(
                code="PE1005",
                group="A01",
                registered=20,
                capacity=40,
                slots=(
                    WorkspaceSlot(
                        day=5, start=7, end=8, room="SAN", campus="CS2", weeks=(1, 2, 3, 4)
                    ),
                ),
            ),
            WorkspaceSection(
                code="GE1013",
                group="A01",
                registered=20,
                capacity=60,
                slots=(
                    WorkspaceSlot(
                        day=6, start=2, end=4, room="H1-101", campus="CS2", weeks=(1, 2, 3, 4)
                    ),
                ),
            ),
            WorkspaceSection(
                code="CI1069",
                group="A01",
                registered=20,
                capacity=60,
                slots=(
                    WorkspaceSlot(
                        day=6, start=7, end=9, room="H1-102", campus="CS2", weeks=(1, 2, 3, 4)
                    ),
                ),
            ),
        ),
    )
    flt = InteractiveFilter(
        min_credits=4,
        max_credits=16,
        allowed_prefixes=("A",),
        zero_credit_mode="include",
        zero_credit_buckets=("pe", "jp_lang"),
    )
    ctx = _prepare_solve_context(ws, flt)
    spec = CourseConstraintSpec.from_context(ctx, flt)

    def _cp_feasible(target_added: set[str]) -> bool:
        m = cp_model.CpModel()
        tv = {c: m.new_bool_var(f"t_{c}") for c in spec.candidate_codes}
        spec.apply_to_cp_model(
            m,
            tv,
            include_credit_bounds=False,
            include_max_retakes=True,
            include_disallowed_zc=True,
        )
        for c in spec.candidate_codes:
            m.add(tv[c] == (1 if c in target_added else 0))
        sol = cp_model.CpSolver()
        return sol.solve(m) in (cp_model.OPTIMAL, cp_model.FEASIBLE)

    # 1. ĐHNB K25+ KT/KN pairing: single half rejected, both halves accepted
    assert (kt_code, kn_code) in spec.dhnb_k25_jp_pairs
    ok_half, reason_half = spec.validate_course_set({"CO1007", kt_code}, set())
    assert ok_half is False and reason_half.startswith("dhnb_k25_jp_pair:")
    assert _cp_feasible({"CO1007", kt_code}) is False
    assert spec.course_set_is_valid({"CO1007", kt_code, kn_code}, set()) is True
    assert _cp_feasible({"CO1007", kt_code, kn_code}) is True

    # 2. PE cap_group_limit=1: taking 2 PE courses rejected, 1 PE course accepted
    ok_2pe, reason_2pe = spec.validate_course_set({"CO1007", "PE1003", "PE1005"}, set())
    assert ok_2pe is False and reason_2pe.startswith("zero_credit_group_cap:")
    assert _cp_feasible({"CO1007", "PE1003", "PE1005"}) is False
    assert spec.course_set_is_valid({"CO1007", "PE1003"}, set()) is True
    assert _cp_feasible({"CO1007", "PE1003"}) is True

    # 3. TCTD content conflict (GE1013 <-> CI1069): taking both rejected, either alone accepted
    assert "GE1013" in spec.candidate_codes and "CI1069" in spec.candidate_codes
    ok_conf, reason_conf = spec.validate_course_set({"CO1007", "GE1013", "CI1069"}, set())
    assert ok_conf is False and reason_conf.startswith("tctd_conflict:")
    assert _cp_feasible({"CO1007", "GE1013", "CI1069"}) is False
    assert spec.course_set_is_valid({"CO1007", "GE1013"}, set()) is True
    assert _cp_feasible({"CO1007", "GE1013"}) is True


def test_course_constraint_spec_d1_edit_and_internal_campus_parity_with_variants_and_radar() -> (
    None
):
    """D1 edit exemptions (blocked-orig uncounted D1, locked swap, max_d1_edits=0 internal switch) stay aligned."""
    # Case A: D1 course has an existing internal CS1->CS2 switch with 0 gap, and allow_d1_edits=True, max_d1_edits=0.
    # Both solver & variants must keep the original D1 section rather than rejecting it as INFEASIBLE.
    ws_fixed = WorkspaceData(
        term="HK262",
        detected_prefix="L",
        target_semester=4,
        earned_credits=45,
        registered_d1={"ME2901": "L01"},
        courses=(
            WorkspaceCourse(
                code="ME2901",
                name="Cơ học kỹ thuật mẫu",
                credits=3,
                mandatory_term=4,
                is_mandatory=True,
            ),
            WorkspaceCourse(
                code="ME2903",
                name="Sức bền vật liệu mẫu",
                credits=3,
                mandatory_term=4,
                is_mandatory=True,
            ),
        ),
        sections=(
            WorkspaceSection(
                code="ME2901",
                group="L01",
                registered=30,
                capacity=60,
                slots=(
                    WorkspaceSlot(
                        day=2, start=2, end=3, room="B4-101", campus="CS1", weeks=(1, 2, 3, 4)
                    ),
                    WorkspaceSlot(
                        day=2, start=4, end=5, room="H6-201", campus="CS2", weeks=(1, 2, 3, 4)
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
                        day=3, start=2, end=4, room="H6-301", campus="CS2", weeks=(1, 2, 3, 4)
                    ),
                ),
            ),
        ),
    )
    flt_zero = InteractiveFilter(
        min_credits=6,
        max_credits=9,
        allowed_prefixes=("L",),
        allow_d1_edits=True,
        max_d1_edits=0,
        min_gap_periods=2,
        forbid_same_day_switch=True,
    )
    ctx = _prepare_solve_context(ws_fixed, flt_zero)
    spec = CourseConstraintSpec.from_context(ctx, flt_zero)
    assert spec.max_d1_edits_allowed == 0
    assert spec.is_section_internally_allowed("ME2901", ws_fixed.sections[0]) is True

    res = solve_interactive(ws_fixed, flt_zero)
    assert res["status"] == "OPTIMAL"
    assert len(res["clusters"]) == 1
    variants = enumerate_cluster_variants(ws_fixed, flt_zero, res["clusters"][0])
    assert len(variants) == 1
    raw_assigns, cnt = _enumerate_section_assignments(
        ["ME2901", "ME2903"],
        ctx.usable_sections,
        constraint_spec=spec,
    )
    assert cnt == 1 and len(raw_assigns) == 1

    # Conversely, a non-exempt added course on Day 2 CS1 must STILL be forbidden alongside a Day 2 CS2 course
    ws_cross = WorkspaceData(
        term="HK262",
        detected_prefix="L",
        target_semester=4,
        earned_credits=45,
        courses=(
            WorkspaceCourse(
                code="ME2901",
                name="Cơ học kỹ thuật mẫu",
                credits=3,
                mandatory_term=4,
                is_mandatory=True,
            ),
            WorkspaceCourse(
                code="ME2903",
                name="Sức bền vật liệu mẫu",
                credits=3,
                mandatory_term=4,
                is_mandatory=True,
            ),
        ),
        sections=(
            WorkspaceSection(
                code="ME2901",
                group="L01",
                registered=20,
                capacity=60,
                slots=(
                    WorkspaceSlot(
                        day=2, start=2, end=3, room="B4-101", campus="CS1", weeks=(1, 2, 3, 4)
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
                        day=2, start=7, end=8, room="H6-301", campus="CS2", weeks=(1, 2, 3, 4)
                    ),
                ),
            ),
        ),
    )
    res_cross = solve_interactive(ws_cross, flt_zero)
    assert res_cross["status"] == "INFEASIBLE" and res_cross["clusters"] == []

    # Case B: Blocked original D1 section becomes uncounted_d1_codes -> replacement does not consume max_d1_edits
    ws_blocked = WorkspaceData(
        term="HK262",
        detected_prefix="L",
        target_semester=4,
        earned_credits=45,
        registered_d1={"ME2901": "L01"},
        courses=(
            WorkspaceCourse(
                code="ME2901",
                name="Cơ học kỹ thuật mẫu",
                credits=3,
                mandatory_term=4,
                is_mandatory=True,
            ),
            WorkspaceCourse(
                code="ME2903",
                name="Sức bền vật liệu mẫu",
                credits=3,
                mandatory_term=4,
                is_mandatory=True,
            ),
        ),
        sections=(
            WorkspaceSection(
                code="ME2901",
                group="L01",
                registered=30,
                capacity=60,
                slots=(
                    WorkspaceSlot(
                        day=2, start=2, end=4, room="H6-101", campus="CS2", weeks=(1, 2, 3, 4)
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
                        day=4, start=2, end=4, room="H6-102", campus="CS2", weeks=(1, 2, 3, 4)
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
                        day=3, start=2, end=4, room="H6-301", campus="CS2", weeks=(1, 2, 3, 4)
                    ),
                ),
            ),
        ),
    )
    flt_blk = InteractiveFilter(
        min_credits=6,
        max_credits=9,
        allowed_prefixes=("L",),
        allow_d1_edits=False,
        max_d1_edits=0,
        blocked_sections=(BlockedSection(code="ME2901", group="L01"),),
    )
    ctx_blk = _prepare_solve_context(ws_blocked, flt_blk)
    spec_blk = CourseConstraintSpec.from_context(ctx_blk, flt_blk)
    assert "ME2901" in spec_blk.uncounted_d1_codes
    assert spec_blk.is_counted_d1_edit("ME2901", ws_blocked.sections[1]) is False
    assert spec_blk.count_d1_edits({"ME2901": ws_blocked.sections[1]}) == 0


def test_solver_components_match_solve_interactive_and_all_clusters_satisfy_spec() -> None:
    """CpSatModelBuilder -> ClusterSearchRunner -> SolveResponseAssembler matches solve_interactive() exactly."""
    ws = _make_multi_faculty_workspace()
    flt = InteractiveFilter(
        min_credits=9,
        max_credits=16,
        allowed_prefixes=("L",),
        rank_mode="balanced",
        max_retakes=0,
    )

    direct = solve_interactive(ws, flt)
    assert direct["status"] == "OPTIMAL"
    assert direct["clusters"]

    # Step through the 3 cohesive solver components manually
    ctx = _prepare_solve_context(ws, flt)
    spec = CourseConstraintSpec.from_context(ctx, flt)
    assembler = SolveResponseAssembler(ws, flt, ctx)
    tctd_recs = assembler.compute_tctd_recommendations()
    builder = CpSatModelBuilder(ws, flt, ctx, spec, tctd_recs_by_code=tctd_recs)
    base_built = builder.build_base_model(ctx.eligible_new_codes, track_days=True)
    assert isinstance(base_built, BuiltCpModel)

    runner = ClusterSearchRunner(ws, flt, ctx, spec, builder, tctd_recs_by_code=tctd_recs)
    clusters_out, status_label = runner.run_search()
    runner.score_and_rank_clusters(clusters_out)
    conflicts = runner.diagnose_pairwise_conflicts()
    assembled = assembler.assemble(
        clusters_out=clusters_out,
        status_label=status_label,
        pairwise_conflicts=conflicts,
        tctd_recs_by_code=tctd_recs,
    )

    # Exact parity between composed pipeline and solve_interactive façade
    assert assembled["status"] == direct["status"]
    assert [c["cluster_id"] for c in assembled["clusters"]] == [
        c["cluster_id"] for c in direct["clusters"]
    ]
    assert [c["rubric_score"] for c in assembled["clusters"]] == [
        c["rubric_score"] for c in direct["clusters"]
    ]
    assert assembled["pairwise_conflicts"] == direct["pairwise_conflicts"]
    assert any(
        {cf["code_a"], cf["code_b"]} == {"MT1007", "EE2011"}
        for cf in assembled["pairwise_conflicts"]
    )

    # Every solved cluster must satisfy the shared CourseConstraintSpec SSOT (including credits & pins)
    d1_set = set(ctx.d1_map)
    for cl in direct["clusters"]:
        added = {item["code"] for item in cl["added_courses"]}
        ok, reason = spec.validate_course_set(
            added,
            d1_set,
            check_credit_bounds=True,
            check_elective_caps=True,
            check_pins=True,
        )
        assert ok is True, f"Cluster {cl['cluster_id']} violated CourseConstraintSpec: {reason}"

    # Upgrade radar runs cleanly against top cluster without mutating SolveContext.assessments
    assessments_before = dict(ctx.assessments)
    _ = discover_rubric_upgrade_targets(ws, flt, direct["clusters"][0], include_open_sections=True)
    assert ctx.assessments == assessments_before

    # build_cluster_from_context produces a structurally valid cluster dict
    chosen_d1 = {"EE2003": ws.sections[0]}
    chosen_add = [(ctx.courses_by_code["EE2007"], ws.sections[2], ctx.assessments["EE2007"])]
    built_cl = build_cluster_from_context(
        rank_idx=1,
        chosen_d1=chosen_d1,
        chosen_add=chosen_add,
        flt=flt,
        workspace=ws,
        ctx=ctx,
    )
    assert built_cl["cluster_id"] == "EE2007"
    assert built_cl["total_credits"] == 7


def test_scoring_facade_reexports_and_layer3_internal_acyclic_dag() -> None:
    """scoring.py stays a thin backwards-compatible facade and planner/ preserves the strict 6-layer acyclic DAG."""
    # 1. Every re-exported symbol in scoring.py points identically to its owning submodule
    assert len(scoring_mod.__all__) >= 35
    owning_mods = (rubric_mod, steps_mod, cluster_mod)
    for sym in scoring_mod.__all__:
        facade_obj = getattr(scoring_mod, sym)
        owners = [m for m in owning_mods if hasattr(m, sym) and getattr(m, sym) is facade_obj]
        assert owners, f"scoring.{sym} is not re-exported identically from rubric/steps/cluster"

    # 2. scoring.py is a clean thin facade (< 150 lines)
    scoring_lines = (PLANNER_DIR / "scoring.py").read_text(encoding="utf-8").splitlines()
    assert len(scoring_lines) < 150

    # 3. planner/__init__.py preserves all public re-exports directly from L3 submodules
    assert planner.SolveContext is context_mod.SolveContext
    assert planner.CourseConstraintSpec is constraints_mod.CourseConstraintSpec
    assert planner.CpSatModelBuilder is CpSatModelBuilder
    assert planner.ClusterSearchRunner is ClusterSearchRunner
    assert planner.SolveResponseAssembler is SolveResponseAssembler
    assert planner.solve_interactive is solve_interactive
    assert planner.score_plan_rubric is rubric_mod.score_plan_rubric
    assert planner._compute_safe_steps is steps_mod._compute_safe_steps
    assert planner._dedup_identical_sections is cluster_mod._dedup_identical_sections
    assert planner._prepare_solve_context is _prepare_solve_context

    # 4. Empty candidate pool (D1-only plan) + legacy dict mapping adapter edge cases
    ws_d1_only = WorkspaceData(
        term="HK262",
        detected_prefix="L",
        target_semester=4,
        earned_credits=45,
        registered_d1={"ME2901": "L01"},
        courses=(
            WorkspaceCourse(
                code="ME2901", name="Cơ học mẫu", credits=3, mandatory_term=4, is_mandatory=True
            ),
        ),
        sections=(
            WorkspaceSection(
                code="ME2901",
                group="L01",
                registered=20,
                capacity=60,
                slots=(
                    WorkspaceSlot(
                        day=2, start=2, end=4, room="H6-101", campus="CS2", weeks=(1, 2, 3, 4)
                    ),
                ),
            ),
        ),
    )
    flt_d1_only = InteractiveFilter(min_credits=3, max_credits=6, allowed_prefixes=("L",))
    res_d1_only = solve_interactive(ws_d1_only, flt_d1_only)
    assert res_d1_only["status"] == "OPTIMAL"
    assert len(res_d1_only["clusters"]) == 1
    assert res_d1_only["clusters"][0]["cluster_id"] == "D1_ONLY"

    ctx_d1_only = _prepare_solve_context(ws_d1_only, flt_d1_only)
    assert ctx_d1_only.scoring_counts(4) == ScoringCounts(0, 0, 0, 0, 0)
    assert _check_course_set_constraints(set(), {"ME2901"}, ctx_d1_only.as_dict()) is True

    # 5. Internal Layer 3 module graph is strictly acyclic and never imports L4 (mybk) or L5 (app)
    l3_graph: dict[str, set[str]] = {}
    for py_file in sorted(PLANNER_DIR.glob("*.py")):
        mod_name = (
            "hcmut_planner.planner"
            if py_file.name == "__init__.py"
            else f"hcmut_planner.planner.{py_file.stem}"
        )
        deps: set[str] = set()
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                if node.level > 0:
                    base = mod_name.split(".")
                    if py_file.name != "__init__.py":
                        base = base[:-1]
                    if node.level > 1:
                        base = base[: -(node.level - 1)]
                    target = ".".join([*base, *(node.module.split(".") if node.module else [])])
                elif node.module and node.module.startswith("hcmut_planner"):
                    target = node.module
                else:
                    continue
                parts = target.split(".")
                assert not (len(parts) >= 2 and parts[1] in {"mybk", "app"}), (
                    f"Upward layer import forbidden in L3: {mod_name} -> {target}"
                )
                if target.startswith("hcmut_planner.planner"):
                    deps.add(target)
        l3_graph[mod_name] = deps

    visiting: set[str] = set()
    visited: set[str] = set()

    def _dfs(u: str) -> None:
        visiting.add(u)
        for v in l3_graph.get(u, ()):
            assert v not in visiting, f"Circular import inside planner/: {u} -> {v}"
            if v not in visited and v in l3_graph:
                _dfs(v)
        visiting.remove(u)
        visited.add(u)

    for m in l3_graph:
        if m not in visited:
            _dfs(m)


def test_course_constraint_spec_d1_and_override_parity_b23_tctd_k25_and_credits() -> None:
    """CP-SAT & validate_course_set agree on D1+pinned B.2.3, D1+cand K25 JP, D1+cand TCTD conflict, & credits."""

    def _cp_ok(spec: CourseConstraintSpec, chosen_added: set[str]) -> bool:
        m = cp_model.CpModel()
        tv = {c: m.new_bool_var(f"t_{c}") for c in spec.candidate_codes}
        spec.apply_to_cp_model(
            m,
            tv,
            include_credit_bounds=False,
            include_max_retakes=True,
            include_disallowed_zc=True,
        )
        for c in spec.candidate_codes:
            m.add(tv[c] == (1 if c in chosen_added else 0))
        return cp_model.CpSolver().solve(m) in (cp_model.OPTIMAL, cp_model.FEASIBLE)

    # 1. B.2.3 override parity: D1 IM1013 + pinned IM1023 allowed; 3rd non-overridden IM1025 blocked
    ws_b23 = WorkspaceData(
        term="HK262",
        detected_prefix="L",
        target_semester=4,
        earned_credits=45,
        registered_d1={"IM1013": "L01"},
        courses=(
            WorkspaceCourse(
                code="IM1013",
                name="Kinh tế học đại cương",
                credits=3,
                groups=("B.2.3",),
                canonical_category="management",
            ),
            WorkspaceCourse(
                code="IM1023",
                name="Quản trị kinh doanh cho Kỹ sư",
                credits=3,
                groups=("B.2.3",),
                canonical_category="management",
            ),
            WorkspaceCourse(
                code="IM1025",
                name="Quản lý dự án cho Kỹ sư",
                credits=3,
                groups=("B.2.3",),
                canonical_category="management",
            ),
            WorkspaceCourse(
                code="EE2003",
                name="Mạch điện tử",
                credits=3,
                mandatory_term=4,
                is_mandatory=True,
            ),
        ),
        sections=(
            WorkspaceSection(
                code="IM1013",
                group="L01",
                registered=10,
                capacity=50,
                slots=(WorkspaceSlot(day=2, start=2, end=4, campus="CS1"),),
            ),
            WorkspaceSection(
                code="IM1023",
                group="L01",
                registered=10,
                capacity=50,
                slots=(WorkspaceSlot(day=3, start=2, end=4, campus="CS1"),),
            ),
            WorkspaceSection(
                code="IM1025",
                group="L01",
                registered=10,
                capacity=50,
                slots=(WorkspaceSlot(day=5, start=2, end=4, campus="CS1"),),
            ),
            WorkspaceSection(
                code="EE2003",
                group="L01",
                registered=10,
                capacity=50,
                slots=(WorkspaceSlot(day=4, start=2, end=4, campus="CS1"),),
            ),
        ),
    )
    flt_d1_pin = InteractiveFilter(
        min_credits=6, max_credits=12, allowed_prefixes=("L",), pinned_codes=("IM1023",)
    )
    ctx_d1_pin = _prepare_solve_context(ws_b23, flt_d1_pin)
    spec_d1_pin = CourseConstraintSpec.from_context(
        ctx_d1_pin, flt_d1_pin, extra_codes=("IM1023", "IM1025", "EE2003")
    )
    assert _cp_ok(spec_d1_pin, {"IM1023", "EE2003"}) is True
    assert spec_d1_pin.validate_course_set({"IM1023", "EE2003"}, {"IM1013"}) == (True, "")
    assert _cp_ok(spec_d1_pin, {"IM1023", "IM1025"}) is False
    assert spec_d1_pin.validate_course_set({"IM1023", "IM1025"}, {"IM1013"}) == (
        False,
        "b23_limit_exceeded",
    )

    # 2. Two explicitly pinned B.2.3 courses (0 in D1) allowed; 3rd unpinned B.2.3 blocked
    ws_two_pins = ws_b23.model_copy(update={"registered_d1": {}})
    flt_two_pins = InteractiveFilter(
        min_credits=6,
        max_credits=12,
        allowed_prefixes=("L",),
        pinned_codes=("IM1013", "IM1023"),
    )
    ctx_two_pins = _prepare_solve_context(ws_two_pins, flt_two_pins)
    spec_two_pins = CourseConstraintSpec.from_context(ctx_two_pins, flt_two_pins)
    assert "IM1025" in spec_two_pins.candidate_codes
    assert _cp_ok(spec_two_pins, {"IM1013", "IM1023"}) is True
    assert spec_two_pins.validate_course_set({"IM1013", "IM1023"}, set()) == (True, "")
    assert _cp_ok(spec_two_pins, {"IM1013", "IM1023", "IM1025"}) is False
    assert spec_two_pins.validate_course_set({"IM1013", "IM1023", "IM1025"}, set()) == (
        False,
        "b23_limit_exceeded",
    )

    # 3. ĐHNB K25+ KT already in D1 + KN in eligible_new_codes -> omitting KN rejected by BOTH CP-SAT & validator
    kt_code, kn_code = JP_DHNB_K25_PAIRS[0]
    ws_jp_d1 = WorkspaceData(
        term="HK262",
        program_name="Khoa học Máy tính - Chương trình Định hướng Nhật Bản (K2025)",
        faculty_name="Khoa Khoa học và Kỹ thuật Máy tính",
        student_class="MT25KHNB01",
        cohort_year=2025,
        detected_prefix="A",
        target_semester=2,
        earned_credits=45,
        registered_d1={kt_code: "A01"},
        courses=(
            WorkspaceCourse(
                code="CO1007",
                name="Cấu trúc rời rạc",
                credits=4,
                mandatory_term=2,
                is_mandatory=True,
            ),
            WorkspaceCourse(
                code=kt_code,
                name="Tiếng Nhật 1 - Kiến thức",
                credits=0,
                mandatory_term=2,
                is_mandatory=True,
            ),
            WorkspaceCourse(
                code=kn_code,
                name="Tiếng Nhật 1 - Kỹ năng",
                credits=0,
                mandatory_term=2,
                is_mandatory=True,
            ),
        ),
        sections=(
            WorkspaceSection(
                code="CO1007",
                group="A01",
                registered=10,
                capacity=50,
                slots=(WorkspaceSlot(day=2, start=2, end=5, campus="CS2"),),
            ),
            WorkspaceSection(
                code=kt_code,
                group="A01",
                registered=10,
                capacity=50,
                slots=(WorkspaceSlot(day=3, start=2, end=4, campus="CS2"),),
            ),
            WorkspaceSection(
                code=kn_code,
                group="A01",
                registered=10,
                capacity=50,
                slots=(WorkspaceSlot(day=4, start=2, end=4, campus="CS2"),),
            ),
        ),
    )
    flt_jp = InteractiveFilter(
        min_credits=4,
        max_credits=12,
        allowed_prefixes=("A",),
        zero_credit_mode="include",
        zero_credit_buckets=("jp_lang",),
    )
    ctx_jp = _prepare_solve_context(ws_jp_d1, flt_jp)
    spec_jp = CourseConstraintSpec.from_context(ctx_jp, flt_jp)
    assert _cp_ok(spec_jp, {"CO1007"}) is False
    assert spec_jp.validate_course_set({"CO1007"}, {kt_code}) == (
        False,
        f"dhnb_k25_jp_pair:{kt_code}<->{kn_code}",
    )
    assert _cp_ok(spec_jp, {"CO1007", kn_code}) is True
    assert spec_jp.validate_course_set({"CO1007", kn_code}, {kt_code}) == (True, "")

    # 4. TCTD conflict against D1 (GE1013 in D1 + CI1069 in candidates)
    ws_tctd = WorkspaceData(
        term="HK262",
        detected_prefix="L",
        target_semester=4,
        earned_credits=45,
        registered_d1={"GE1013": "L01"},
        courses=(
            WorkspaceCourse(
                code="EE2003", name="Mạch điện tử", credits=3, mandatory_term=4, is_mandatory=True
            ),
            WorkspaceCourse(
                code="GE1013",
                name="Môi trường và con người",
                credits=3,
                outside_ctdt=True,
                canonical_category="free_elective",
            ),
            WorkspaceCourse(
                code="CI1069",
                name="Kỹ thuật môi trường đại cương",
                credits=3,
                outside_ctdt=True,
                canonical_category="free_elective",
            ),
        ),
        sections=(
            WorkspaceSection(
                code="EE2003",
                group="L01",
                registered=10,
                capacity=50,
                slots=(WorkspaceSlot(day=2, start=2, end=4, campus="CS1"),),
            ),
            WorkspaceSection(
                code="GE1013",
                group="L01",
                registered=10,
                capacity=50,
                slots=(WorkspaceSlot(day=3, start=2, end=4, campus="CS1"),),
            ),
            WorkspaceSection(
                code="CI1069",
                group="L01",
                registered=10,
                capacity=50,
                slots=(WorkspaceSlot(day=4, start=2, end=4, campus="CS1"),),
            ),
        ),
    )
    flt_tctd = InteractiveFilter(min_credits=6, max_credits=12, allowed_prefixes=("L",))
    ctx_tctd = _prepare_solve_context(ws_tctd, flt_tctd)
    spec_tctd = CourseConstraintSpec.from_context(ctx_tctd, flt_tctd)
    assert _cp_ok(spec_tctd, {"EE2003", "CI1069"}) is False
    ok_tc, reason_tc = spec_tctd.validate_course_set({"EE2003", "CI1069"}, {"GE1013"})
    assert ok_tc is False and reason_tc.startswith("tctd_conflict:")
    assert _cp_ok(spec_tctd, {"EE2003"}) is True

    # Explicitly pinning CI1069 overrides the D1 TCTD conflict consistently in both CP-SAT & validator
    flt_tctd_pin = flt_tctd.model_copy(update={"pinned_codes": ("CI1069",)})
    ctx_tctd_pin = _prepare_solve_context(ws_tctd, flt_tctd_pin)
    spec_tctd_pin = CourseConstraintSpec.from_context(ctx_tctd_pin, flt_tctd_pin)
    assert _cp_ok(spec_tctd_pin, {"EE2003", "CI1069"}) is True
    assert spec_tctd_pin.validate_course_set({"EE2003", "CI1069"}, {"GE1013"}) == (True, "")

    # 5. Credit-bound validation respects subset d1_codes and deduplicates overlapping added/d1 sets
    assert spec_d1_pin.validate_course_set({"EE2003"}, set(), check_credit_bounds=True) == (
        False,
        "below_min_credits",
    )
    flt_exact6 = InteractiveFilter(min_credits=6, max_credits=6, allowed_prefixes=("L",))
    ctx_exact6 = _prepare_solve_context(ws_b23, flt_exact6)
    spec_exact6 = CourseConstraintSpec.from_context(ctx_exact6, flt_exact6)
    assert spec_exact6.validate_course_set(
        {"IM1013", "EE2003"}, {"IM1013"}, check_credit_bounds=True
    ) == (True, "")


def test_assembler_section_fits_and_forbid_same_day_switch_cross_course_parity() -> None:
    """SolveResponseAssembler reuses CourseConstraintSpec (blocked D1 & internal campus) and fixed-D1 switch parity."""
    # Case 1: Blocked original D1 L01 -> alt L02 on Day 4 (uncounted edit) lets Day 2 TCTD GE1013 fit
    ws_blk = WorkspaceData(
        term="HK262",
        detected_prefix="L",
        target_semester=4,
        earned_credits=45,
        registered_d1={"EE2003": "L01"},
        courses=(
            WorkspaceCourse(
                code="EE2003", name="Mạch điện tử", credits=3, mandatory_term=4, is_mandatory=True
            ),
            WorkspaceCourse(
                code="GE1013",
                name="Môi trường và con người",
                credits=3,
                outside_ctdt=True,
                canonical_category="free_elective",
            ),
        ),
        sections=(
            WorkspaceSection(
                code="EE2003",
                group="L01",
                registered=10,
                capacity=50,
                slots=(WorkspaceSlot(day=2, start=2, end=4, campus="CS1"),),
            ),
            WorkspaceSection(
                code="EE2003",
                group="L02",
                registered=10,
                capacity=50,
                slots=(WorkspaceSlot(day=4, start=2, end=4, campus="CS1"),),
            ),
            WorkspaceSection(
                code="GE1013",
                group="L01",
                registered=10,
                capacity=50,
                slots=(WorkspaceSlot(day=2, start=2, end=4, campus="CS1"),),
            ),
        ),
    )
    flt_blk = InteractiveFilter(
        min_credits=6,
        max_credits=9,
        allowed_prefixes=("L",),
        allow_d1_edits=False,
        max_d1_edits=0,
        blocked_sections=(BlockedSection(code="EE2003", group="L01"),),
    )
    res_blk = solve_interactive(ws_blk, flt_blk)
    assert res_blk["status"] == "OPTIMAL"
    ge_cand = next(c for c in res_blk["candidates"] if c["code"] == "GE1013")
    assert ge_cand["tctd_schedule_fits"] is True

    # Case 2: Alt D1 L02 violates internal CS1->CS2 gap=0 under forbid_same_day_switch=True -> must NOT fit
    ws_bad_alt = WorkspaceData(
        term="HK262",
        detected_prefix="L",
        target_semester=4,
        earned_credits=45,
        registered_d1={"EE2003": "L01"},
        courses=ws_blk.courses,
        sections=(
            WorkspaceSection(
                code="EE2003",
                group="L01",
                registered=10,
                capacity=50,
                slots=(WorkspaceSlot(day=2, start=2, end=4, campus="CS1"),),
            ),
            WorkspaceSection(
                code="EE2003",
                group="L02",
                registered=10,
                capacity=50,
                slots=(
                    WorkspaceSlot(day=4, start=2, end=3, campus="CS1"),
                    WorkspaceSlot(day=4, start=4, end=5, campus="CS2"),
                ),
            ),
            WorkspaceSection(
                code="GE1013",
                group="L01",
                registered=10,
                capacity=50,
                slots=(WorkspaceSlot(day=2, start=2, end=4, campus="CS1"),),
            ),
        ),
    )
    flt_strict = InteractiveFilter(
        min_credits=6,
        max_credits=9,
        allowed_prefixes=("L",),
        allow_d1_edits=True,
        max_d1_edits=1,
        min_gap_periods=2,
        forbid_same_day_switch=True,
    )
    res_bad = solve_interactive(ws_bad_alt, flt_strict)
    assert res_bad["status"] == "INFEASIBLE"
    ge_bad = next(c for c in res_bad["candidates"] if c["code"] == "GE1013")
    assert ge_bad["tctd_schedule_fits"] is False

    # Case 3: Exempted fixed-D1 intra-section CS1+CS2 on Day 2 keeps D1_ONLY while rejecting a Day 2 CS2 candidate
    ws_fixed_cross = WorkspaceData(
        term="HK262",
        detected_prefix="L",
        target_semester=4,
        earned_credits=45,
        registered_d1={"ME2901": "L01"},
        courses=(
            WorkspaceCourse(
                code="ME2901",
                name="Cơ học kỹ thuật mẫu",
                credits=3,
                mandatory_term=4,
                is_mandatory=True,
            ),
            WorkspaceCourse(
                code="ME2903",
                name="Sức bền vật liệu mẫu",
                credits=3,
                mandatory_term=4,
                is_mandatory=True,
            ),
        ),
        sections=(
            WorkspaceSection(
                code="ME2901",
                group="L01",
                registered=20,
                capacity=60,
                slots=(
                    WorkspaceSlot(day=2, start=2, end=3, campus="CS1", weeks=(1, 2, 3, 4)),
                    WorkspaceSlot(day=2, start=4, end=5, campus="CS2", weeks=(1, 2, 3, 4)),
                ),
            ),
            WorkspaceSection(
                code="ME2903",
                group="L01",
                registered=20,
                capacity=60,
                slots=(WorkspaceSlot(day=2, start=8, end=9, campus="CS2", weeks=(1, 2, 3, 4)),),
            ),
        ),
    )
    flt_fixed_cross = InteractiveFilter(
        min_credits=3,
        max_credits=9,
        allowed_prefixes=("L",),
        allow_d1_edits=True,
        max_d1_edits=0,
        min_gap_periods=2,
        forbid_same_day_switch=True,
    )
    res_fc = solve_interactive(ws_fixed_cross, flt_fixed_cross)
    assert res_fc["status"] == "OPTIMAL"
    assert [c["cluster_id"] for c in res_fc["clusters"]] == ["D1_ONLY"]


@pytest.mark.parametrize(
    "program_id, last_credits",
    [("ee__ky_thuat_dien__2024", 3), ("as__co_ky_thuat__2024", 2)],
)
def test_upgrade_radar_respects_elective_credit_cap_ssot(
    program_id: str, last_credits: int
) -> None:
    """Seat Radar must reject FULL over-quota free_elective upgrades via CourseConstraintSpec."""
    ws = WorkspaceData(
        term="HK262",
        program_id=program_id,
        detected_prefix="L",
        target_semester=5,
        earned_credits=60,
        grades=(
            Grade(code="FE1001", score=8.0, letter="A"),
            Grade(code="FE1002", score=8.0, letter="A"),
            Grade(code="FE1003", score=8.0, letter="A"),
        ),
        courses=(
            WorkspaceCourse(
                code="FE1001",
                name="Tự chọn tự do 1",
                credits=3,
                outside_ctdt=True,
                canonical_category="free_elective",
            ),
            WorkspaceCourse(
                code="FE1002",
                name="Tự chọn tự do 2",
                credits=last_credits,
                outside_ctdt=True,
                canonical_category="free_elective",
            ),
            WorkspaceCourse(
                code="FE1003",
                name="Tự chọn tự do 3",
                credits=3,
                outside_ctdt=True,
                canonical_category="free_elective",
            ),
            WorkspaceCourse(
                code="EE3901",
                name="Hệ thống điện mẫu",
                credits=4,
                mandatory_term=5,
                is_mandatory=True,
                canonical_category="major_core",
            ),
            WorkspaceCourse(
                code="EE3902",
                name="Điện tử công suất mẫu",
                credits=4,
                mandatory_term=5,
                is_mandatory=True,
                canonical_category="major_core",
            ),
            WorkspaceCourse(
                code="EE3903",
                name="Điều khiển tự động mẫu",
                credits=4,
                mandatory_term=5,
                is_mandatory=True,
                canonical_category="major_core",
            ),
            WorkspaceCourse(
                code="FE1004",
                name="Tự chọn tự do dư định mức",
                credits=3,
                outside_ctdt=True,
                canonical_category="free_elective",
            ),
        ),
        sections=(
            WorkspaceSection(
                code="EE3901",
                group="L01",
                registered=20,
                capacity=60,
                slots=(WorkspaceSlot(day=2, start=2, end=4, campus="CS1"),),
            ),
            WorkspaceSection(
                code="EE3902",
                group="L01",
                registered=20,
                capacity=60,
                slots=(WorkspaceSlot(day=3, start=2, end=4, campus="CS1"),),
            ),
            WorkspaceSection(
                code="EE3903",
                group="L01",
                registered=20,
                capacity=60,
                slots=(WorkspaceSlot(day=4, start=2, end=4, campus="CS1"),),
            ),
            WorkspaceSection(
                code="FE1004",
                group="L01",
                registered=50,
                capacity=50,
                slots=(WorkspaceSlot(day=5, start=2, end=4, campus="CS1"),),
            ),
        ),
    )
    flt = InteractiveFilter(
        min_credits=12,
        max_credits=18,
        rank_mode="max_credits",
        exclude_full=True,
        allowed_prefixes=("L",),
    )
    base_res = solve_interactive(ws, flt)
    assert base_res["status"] == "OPTIMAL"
    base_plan = base_res["clusters"][0]
    assert base_plan["total_credits"] == 12
    # At 8/9 credits the course is still eligible, but 3 TC exceeds the 1 TC tolerance.
    ctx = _prepare_solve_context(ws, flt.model_copy(update={"exclude_full": False}))
    assert ctx.block_quotas["free_elective"] == 9
    assert ctx.block_done_credits["free_elective"] == 6 + last_credits
    if last_credits == 2:
        assert "FE1004" in ctx.eligible_new_codes

    opps = discover_rubric_upgrade_targets(ws, flt, base_plan, min_score_gain=0.1)
    assert not any(o.target_code == "FE1004" for o in opps), (
        f"Over-quota free_elective FE1004 should be rejected by elective credit cap, got: {opps}"
    )

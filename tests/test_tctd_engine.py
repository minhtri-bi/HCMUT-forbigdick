"""Comprehensive unit and integration tests for the unified TCTD Advisor Framework."""

from __future__ import annotations

from typing import Any

from hcmut_planner.catalog.matcher import search_tctd_catalog_courses
from hcmut_planner.catalog.store import load_shared_courses
from hcmut_planner.domain.models import (
    Grade,
    InteractiveFilter,
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
    WorkspaceSlot,
)
from hcmut_planner.mybk import enrichment as mybk_enrichment
from hcmut_planner.planner.solver import solve_interactive
from hcmut_planner.rules.tctd import (
    TctdStudentContext,
    audit_tctd_progress,
    evaluate_tctd_eligibility,
    recommend_tctd_courses,
)


def test_tctd_hk251_exemptions_disallowed_and_conflict_pairs() -> None:
    """Verify GE1013/IM1021/IM1019/CI3289 unblocked, EN1003/IM3051 blocked, and overlap guards."""
    cse_ctx = TctdStudentContext(
        program_id="cse__khoa_hoc_may_tinh__2024",
        ctdt_codes=frozenset({"CO1005", "CO2003", "MT1003", "IM1025"}),
        taken_codes=frozenset({"MT1003", "CO1005"}),
        effective_passed_codes=frozenset({"MT1003", "CO1005"}),
        projected_tctl=60,
        free_elective_quota=9,
        free_elective_remaining=9,
    )

    # 1. Previously false-blocked courses are now eligible for CSE students
    ge = evaluate_tctd_eligibility("GE1013", "Khoa học trái đất", 4, "math_science", ctx=cse_ctx)
    assert ge.eligible is True
    assert ge.eligibility_kind == "exempt"
    assert ge.tctd_status == "needs_approval"

    im1021 = evaluate_tctd_eligibility("IM1021", "Khởi nghiệp", 3, "management", ctx=cse_ctx)
    assert im1021.eligible is True
    assert im1021.eligibility_kind == "exempt"
    assert im1021.recommended_group == "qlcn_im"

    im1019 = evaluate_tctd_eligibility("IM1019", "Tiếp thị căn bản", 3, "intro", ctx=cse_ctx)
    assert im1019.eligible is True
    assert im1019.eligibility_kind == "qlcn"

    ci3289 = evaluate_tctd_eligibility("CI3289", "Lãnh đạo và khởi nghiệp", 3, "intro", ctx=cse_ctx)
    assert ci3289.eligible is True
    assert ci3289.eligibility_kind == "major_elective"

    # 2. GE1013 blocked for Geology, QLCN, and Construction curricula containing CI1069
    ge_student = TctdStudentContext(program_id="ge__ky_thuat_dia_chat__2024")
    assert (
        evaluate_tctd_eligibility(
            "GE1013", "Khoa học trái đất", 4, "math_science", ctx=ge_student
        ).eligible
        is False
    )

    qlcn_student = TctdStudentContext(program_id="im__quan_ly_cong_nghiep__2024")
    assert (
        evaluate_tctd_eligibility(
            "GE1013", "Khoa học trái đất", 4, "math_science", ctx=qlcn_student
        ).eligible
        is False
    )
    assert (
        evaluate_tctd_eligibility(
            "IM1021", "Khởi nghiệp", 3, "management", ctx=qlcn_student
        ).eligible
        is False
    )

    xd_ctx = TctdStudentContext(
        program_id="xd__ky_thuat_xay_dung__2024",
        ctdt_codes=frozenset({"CI1069"}),
    )
    assert (
        evaluate_tctd_eligibility(
            "GE1013", "Khoa học trái đất", 4, "math_science", ctx=xd_ctx
        ).eligible
        is False
    )

    # 3. Conflict pair detection against taken_codes
    ctx_with_ci1069 = TctdStudentContext(
        program_id="cse__khoa_hoc_may_tinh__2024",
        taken_codes=frozenset({"CI1069"}),
    )
    ge_conf = evaluate_tctd_eligibility(
        "GE1013", "Khoa học trái đất", 4, "math_science", ctx=ctx_with_ci1069
    )
    assert ge_conf.eligible is False
    assert ge_conf.eligibility_kind == "conflict"
    assert ge_conf.conflict_with == "CI1069"

    ctx_with_im1021 = TctdStudentContext(
        program_id="cse__khoa_hoc_may_tinh__2024",
        taken_codes=frozenset({"IM1021"}),
    )
    ci_conf = evaluate_tctd_eligibility(
        "CI3289", "Lãnh đạo và khởi nghiệp", 3, "intro", ctx=ctx_with_im1021
    )
    assert ci_conf.eligible is False
    assert ci_conf.eligibility_kind == "conflict"
    assert ci_conf.conflict_with == "IM1021"

    ctx_with_im1031 = TctdStudentContext(
        program_id="cse__khoa_hoc_may_tinh__2024",
        taken_codes=frozenset({"IM1031"}),
    )
    im21_conf = evaluate_tctd_eligibility(
        "IM1021", "Khởi nghiệp", 3, "management", ctx=ctx_with_im1031
    )
    assert im21_conf.eligible is False
    assert im21_conf.conflict_with == "IM1031"

    # 4. Term-specific disallowed courses remain blocked
    assert (
        evaluate_tctd_eligibility(
            "IM3051", "Đạo đức kinh doanh", 3, "major_core", ctx=cse_ctx
        ).eligible
        is False
    )
    assert (
        evaluate_tctd_eligibility(
            "EN1003", "Con người và môi trường", 3, "soft_skills_env", ctx=cse_ctx
        ).eligible
        is False
    )

    # 5. Non-QLCN major_foundation is marked caution_foundation (visible in all, excluded in recommended)
    ee_found = evaluate_tctd_eligibility(
        "EE2003", "Mạch điện 1", 3, "major_foundation", ctx=cse_ctx
    )
    assert ee_found.eligible is True
    assert ee_found.eligibility_kind == "caution_foundation"


def test_tctd_audit_counts_outside_grades_and_major_elective_overflow() -> None:
    """Audit must count passed outside-CTĐT grades and major_elective overflow credits."""
    shared = load_shared_courses()
    courses_by_code = {
        "CO3027": WorkspaceCourse(
            code="CO3027",
            name="Thương mại điện tử",
            credits=3,
            canonical_category="major_elective",
            is_mandatory=False,
        ),
        "CO3029": WorkspaceCourse(
            code="CO3029",
            name="Khai phá dữ liệu",
            credits=3,
            canonical_category="major_elective",
            is_mandatory=False,
        ),
        "CO3061": WorkspaceCourse(
            code="CO3061",
            name="Nhập môn Trí tuệ Nhân tạo",
            credits=3,
            canonical_category="major_elective",
            is_mandatory=False,
        ),
    }
    # Major elective quota = 6 TC, student passed 9 TC -> 3 TC overflow!
    # Plus student passed outside-CTĐT IM1021 (3 TC) not even present in courses_by_code!
    # Plus student passed outside-CTĐT EN1003 (3 TC) which is ineligible -> must NOT be counted!
    grades = [
        Grade(code="CO3027", letter="A", score=9.0),
        Grade(code="CO3029", letter="B+", score=8.0),
        Grade(code="CO3061", letter="A", score=8.7),
        Grade(code="IM1021", letter="A", score=8.8),
        Grade(code="EN1003", letter="A", score=9.0),
    ]

    audit = audit_tctd_progress(
        block_quotas={"free_elective": 9, "major_elective": 6},
        courses_by_code=courses_by_code,
        grades=grades,
        active_codes=(),
        d1_codes=(),
        shared_courses=shared,
        program_id="cse__khoa_hoc_may_tinh__2024",
        projected_tctl=70,
        has_open_major_electives=True,
    )

    assert audit["quota"] == 9
    assert audit["breakdown"]["earned_direct"] == 3  # IM1021
    assert audit["breakdown"]["earned_overflow"] == 3  # 9 - 6 major_elective overflow
    assert audit["done"] == 6
    assert audit["remaining"] == 3
    assert audit["status"] == "almost_done"
    assert any(c["code"] == "IM1021" and c["source"] == "grade" for c in audit["counted_courses"])
    assert any(c["source"] == "overflow" and c["credits"] == 3 for c in audit["counted_courses"])
    assert any(c["code"] == "EN1003" for c in audit["ineligible_outside_courses"])
    combo_ids = {cb["id"] for cb in audit["combos"]}
    assert {"exact_3tc", "major_overflow", "earth_science_mix"} <= combo_ids


def test_tctd_recommender_tctl_gates_credit_fit_and_custom_code_fallback() -> None:
    """Recommender hides non-QLCN foundation in recommended mode, flags gates, and supports custom codes."""
    shared = load_shared_courses()
    # Sophomore (40 TCTL): 3xxx/4xxx courses get gate_warning and rank below 1xxx/2xxx
    ctx_n2 = TctdStudentContext(
        program_id="cse__khoa_hoc_may_tinh__2024",
        effective_passed_codes=frozenset({"MT1003", "CO1005"}),
        projected_tctl=40,
        free_elective_quota=9,
        free_elective_remaining=9,
    )
    rec_n2 = recommend_tctd_courses(shared, ctx=ctx_n2, mode="recommended", limit=30)
    assert rec_n2["mode"] == "recommended"
    assert rec_n2["program_known"] is True
    assert rec_n2["student_faculty_id"] == "cse"
    assert rec_n2["is_qlcn_student"] is False
    assert rec_n2["items"]
    # Zero caution_foundation items in recommended browse mode
    assert all(it["eligibility_kind"] != "caution_foundation" for it in rec_n2["items"])
    # Top item for 40-TCTL student must have no TCTL gate warning
    assert rec_n2["items"][0]["gate_warning"] == ""
    assert rec_n2["items"][0]["prefix"] == "IM"

    # GE1013 (4 TC) gets "Dư +1 TC" when remaining=9 (9 % 3 == 0)
    ge_res = recommend_tctd_courses(shared, ctx=ctx_n2, query="GE1013", mode="all")
    assert len(ge_res["items"]) == 1
    assert ge_res["items"][0]["eligible"] is True
    assert ge_res["items"][0]["credit_delta_note"] == "Dư +1 TC"

    # CH4125 (4xxx + CH1003 prereq) gets both TCTL and CH1003 gate warning for N2 student without CH1003
    ch_res = recommend_tctd_courses(shared, ctx=ctx_n2, query="CH4125", mode="all")
    assert len(ch_res["items"]) == 1
    assert "85 TCTL" in ch_res["items"][0]["gate_warning"]
    assert "CH1003" in ch_res["items"][0]["gate_warning"]

    # Custom code outside local catalog (e.g. ME4625) returns custom_code_candidate
    custom_res = recommend_tctd_courses(shared, ctx=ctx_n2, query="ME4625", mode="all")
    assert custom_res["items"] == []
    cand = custom_res["custom_code_candidate"]
    assert cand is not None
    assert cand["code"] == "ME4625"
    assert cand["in_catalog"] is False
    assert cand["eligible"] is True
    assert "85 TCTL" in cand["gate_warning"]

    # Disallowed custom prefix (e.g. SP9999) does NOT produce a custom fallback card
    bad_custom = recommend_tctd_courses(shared, ctx=ctx_n2, query="SP9999", mode="all")
    assert bad_custom["custom_code_candidate"] is None


def test_solve_interactive_populates_rich_free_elective_audit_and_conflict_warning() -> None:
    """solve_interactive integrates TCTD audit (including outside grades) and conflict warnings."""
    ws = WorkspaceData(
        term="HK262",
        program_id="cse__khoa_hoc_may_tinh__2024",
        program_name="Khoa học Máy tính",
        faculty_name="Khoa Khoa học và Kỹ thuật Máy tính",
        earned_credits=60,
        grades=(
            Grade(code="IM1021", letter="A", score=9.0),
            Grade(code="CI1069", letter="B+", score=8.0),
        ),
        courses=(
            WorkspaceCourse(
                code="CO3027",
                name="Thương mại điện tử",
                credits=3,
                canonical_category="major_elective",
                is_mandatory=False,
            ),
            WorkspaceCourse(
                code="GE1013",
                name="Khoa học trái đất",
                credits=4,
                canonical_category="free_elective",
                is_mandatory=False,
                outside_ctdt=True,
            ),
        ),
        sections=(
            WorkspaceSection(
                code="CO3027",
                group="L01",
                registered=10,
                capacity=60,
                slots=(WorkspaceSlot(day=2, start=2, end=4, room="H1-101", campus="CS2"),),
            ),
            WorkspaceSection(
                code="GE1013",
                group="L01",
                registered=10,
                capacity=60,
                slots=(WorkspaceSlot(day=4, start=2, end=5, room="B4-201", campus="CS1"),),
            ),
        ),
    )

    res = solve_interactive(
        ws, InteractiveFilter(min_credits=3, max_credits=15, allowed_prefixes=("L",))
    )
    fe = res["free_elective_summary"]
    assert fe["quota"] == 9
    assert fe["done"] >= 3  # IM1021 passed outside CTĐT counted!
    assert fe["status"] in {"almost_done", "needs_plan"}
    assert any(c["code"] == "IM1021" for c in fe["counted_courses"])

    # GE1013 candidate must carry a warning because CI1069 was already taken
    ge_cands = [c for c in res["candidates"] if c["code"] == "GE1013"]
    assert ge_cands
    assert ge_cands[0]["tctd_warning"]["severity"] == "warning"
    assert "CI1069" in ge_cands[0]["tctd_warning"]["message"]

    # Backward-compatible catalog wrapper also unblocks GE1013 and IM1021
    assert search_tctd_catalog_courses(query="GE1013")["items"][0]["eligible"] is True
    assert search_tctd_catalog_courses(query="IM1021")["items"][0]["eligible"] is True
    assert search_tctd_catalog_courses(query="IM1019")["items"][0]["eligible"] is True
    assert search_tctd_catalog_courses(query="CI3289")["items"][0]["eligible"] is True


def test_tctd_schedule_fit_auto_recommend_and_quick_picks() -> None:
    """High-priority schedule-fitting TCTD courses are auto-recommended and prioritized by solver."""
    shared = load_shared_courses()
    ctx = TctdStudentContext(
        program_id="cse__khoa_hoc_may_tinh__2024",
        projected_tctl=60,
        free_elective_quota=9,
        free_elective_remaining=9,
    )
    rec = recommend_tctd_courses(shared, ctx=ctx, mode="recommended", limit=20)
    picks = rec["quick_picks"]
    assert len(picks) == 3
    # Every quick pick for remaining=9 should be a 3-TC course and mutually conflict-free
    assert all(p["credits"] == 3 for p in picks)
    pick_codes = {p["code"] for p in picks}
    assert not ({"IM1021", "CI3289"} <= pick_codes)

    # Solver test: D1 occupies Tue P2-4. IM1021 fits Thu P2-4 -> recommended & chosen;
    # IM1019 clashes Tue P2-4 -> NOT schedule-fit, NOT recommended.
    ws = WorkspaceData(
        term="HK262",
        program_id="cse__khoa_hoc_may_tinh__2024",
        program_name="Khoa học Máy tính",
        faculty_name="Khoa Khoa học và Kỹ thuật Máy tính",
        earned_credits=60,
        registered_d1={"CO2013": "L01"},
        courses=(
            WorkspaceCourse(
                code="CO2013",
                name="Hệ cơ sở dữ liệu",
                credits=4,
                canonical_category="major_foundation",
                is_mandatory=True,
            ),
            WorkspaceCourse(
                code="IM1021",
                name="Khởi nghiệp",
                credits=3,
                canonical_category="free_elective",
                is_mandatory=False,
                outside_ctdt=True,
            ),
            WorkspaceCourse(
                code="IM1019",
                name="Tiếp thị căn bản",
                credits=3,
                canonical_category="free_elective",
                is_mandatory=False,
                outside_ctdt=True,
            ),
            WorkspaceCourse(
                code="CO3999",
                name="Chuyên đề tự chọn kiểm thử",
                credits=3,
                canonical_category="major_elective",
                is_mandatory=False,
            ),
        ),
        sections=(
            WorkspaceSection(
                code="CO2013",
                group="L01",
                registered=30,
                capacity=60,
                slots=(WorkspaceSlot(day=3, start=2, end=4, room="H1-101", campus="CS2"),),
            ),
            WorkspaceSection(
                code="IM1021",
                group="A01",
                registered=15,
                capacity=60,
                slots=(WorkspaceSlot(day=5, start=2, end=4, room="B4-201", campus="CS1"),),
            ),
            WorkspaceSection(
                code="IM1019",
                group="A01",
                registered=15,
                capacity=60,
                slots=(WorkspaceSlot(day=3, start=2, end=4, room="B4-202", campus="CS1"),),
            ),
            WorkspaceSection(
                code="CO3999",
                group="A01",
                registered=15,
                capacity=60,
                slots=(WorkspaceSlot(day=6, start=2, end=4, room="H6-201", campus="CS2"),),
            ),
        ),
    )

    # Constrain max_credits=7 so solver must choose ONE 3-TC course alongside 4-TC D1 CO2013
    res = solve_interactive(
        ws,
        InteractiveFilter(min_credits=4, max_credits=7, allow_d1_edits=False),
    )
    cand_map = {c["code"]: c for c in res["candidates"]}
    assert cand_map["IM1021"]["tctd_schedule_fits"] is True
    assert cand_map["IM1021"]["tctd_recommended"] is True
    assert cand_map["IM1019"]["tctd_schedule_fits"] is False
    assert cand_map["IM1019"]["tctd_recommended"] is False

    # IM1021 must appear before CO3999 in Tier-2 candidates and be selected in the top plan
    tier2_codes = [c["code"] for c in res["candidates"] if c["tier"] == 2]
    assert tier2_codes.index("IM1021") < tier2_codes.index("CO3999")
    top_added = {c["code"] for c in res["clusters"][0]["added_courses"]}
    assert "IM1021" in top_added


def test_im1021_not_excluded_when_b23_done_and_no_conflict() -> None:
    """IM1021 (exempt whole-school) stays eligible & schedulable even when B.2.3 is already done."""
    base_courses = (
        WorkspaceCourse(
            code="IM1013",
            name="Kinh tế học đại cương",
            credits=3,
            groups=("B.2.3",),
            canonical_category="management",
        ),
        WorkspaceCourse(
            code="IM1021",
            name="Khởi nghiệp",
            credits=3,
            canonical_category="free_elective",
            is_mandatory=False,
            outside_ctdt=True,
        ),
        WorkspaceCourse(
            code="IM1025",
            name="Quản lý dự án cho kỹ sư",
            credits=3,
            canonical_category="free_elective",
            is_mandatory=False,
            outside_ctdt=True,
        ),
    )
    secs = (
        WorkspaceSection(
            code="IM1021",
            group="A01",
            registered=10,
            capacity=60,
            slots=(WorkspaceSlot(day=5, start=2, end=4, room="B4-201", campus="CS1"),),
        ),
        WorkspaceSection(
            code="IM1025",
            group="A01",
            registered=10,
            capacity=60,
            slots=(WorkspaceSlot(day=6, start=2, end=4, room="B4-202", campus="CS1"),),
        ),
    )
    ws_ok = WorkspaceData(
        term="HK262",
        program_id="cse__khoa_hoc_may_tinh__2024",
        program_name="Khoa học Máy tính",
        faculty_name="Khoa Khoa học và Kỹ thuật Máy tính",
        earned_credits=60,
        grades=(Grade(code="IM1013", letter="A", score=9.0),),
        courses=base_courses,
        sections=secs,
    )
    res_ok = solve_interactive(ws_ok, InteractiveFilter(min_credits=0, max_credits=18))
    cand_codes = {c["code"] for c in res_ok["candidates"]}
    excl_codes = {e["code"] for e in res_ok["excluded"]}
    assert "IM1021" in cand_codes
    assert "IM1025" in excl_codes
    assert any(
        any(ac["code"] == "IM1021" for ac in cl["added_courses"]) for cl in res_ok["clusters"]
    )

    # Conflict check: if IM1031 was also passed, IM1021 surfaces warning and is not auto-picked
    ws_conf = ws_ok.model_copy(
        update={
            "grades": (
                Grade(code="IM1013", letter="A", score=9.0),
                Grade(code="IM1031", letter="B+", score=8.0),
            ),
            "courses": (
                *base_courses,
                WorkspaceCourse(
                    code="IM1031",
                    name="Quản trị khởi nghiệp",
                    credits=3,
                    groups=("B.2.3",),
                    canonical_category="management",
                ),
            ),
        }
    )
    res_conf = solve_interactive(ws_conf, InteractiveFilter(min_credits=0, max_credits=18))
    im21_cand = next(c for c in res_conf["candidates"] if c["code"] == "IM1021")
    assert im21_cand["tctd_warning"] is not None
    assert im21_cand["tctd_warning"]["severity"] == "warning"
    assert "IM1031" in im21_cand["tctd_warning"]["message"]
    assert im21_cand["tctd_recommended"] is False


def test_tctd_excluded_only_when_full_quota_satisfied_and_overridable() -> None:
    """TCTD remains eligible at 6/9 TC, is excluded cleanly at 9/9 TC, and honors pin/force overrides."""
    tctd_courses = (
        WorkspaceCourse(
            code="IM1003",
            name="Kinh tế học vi mô",
            credits=3,
            canonical_category="free_elective",
            is_mandatory=False,
            outside_ctdt=True,
        ),
        WorkspaceCourse(
            code="IM1007",
            name="Quản trị đại cương",
            credits=3,
            canonical_category="free_elective",
            is_mandatory=False,
            outside_ctdt=True,
        ),
        WorkspaceCourse(
            code="IM1009",
            name="Kinh tế học vĩ mô",
            credits=3,
            canonical_category="free_elective",
            is_mandatory=False,
            outside_ctdt=True,
        ),
        WorkspaceCourse(
            code="IM1015",
            name="Kế toán tài chính",
            credits=3,
            canonical_category="free_elective",
            is_mandatory=False,
            outside_ctdt=True,
        ),
    )
    sec_im1015 = WorkspaceSection(
        code="IM1015",
        group="A01",
        registered=15,
        capacity=60,
        slots=(WorkspaceSlot(day=4, start=2, end=4, room="B4-205", campus="CS1"),),
    )
    ws_6_of_9 = WorkspaceData(
        term="HK262",
        program_id="cse__khoa_hoc_may_tinh__2024",
        earned_credits=60,
        grades=(
            Grade(code="IM1003", letter="A", score=9.0),
            Grade(code="IM1007", letter="B+", score=8.0),
        ),
        courses=tctd_courses,
        sections=(sec_im1015,),
    )
    res_6 = solve_interactive(ws_6_of_9, InteractiveFilter(min_credits=0, max_credits=18))
    assert any(c["code"] == "IM1015" for c in res_6["candidates"])
    assert any(
        any(ac["code"] == "IM1015" for ac in cl["added_courses"]) for cl in res_6["clusters"]
    )

    ws_9_of_9 = ws_6_of_9.model_copy(
        update={
            "grades": (
                Grade(code="IM1003", letter="A", score=9.0),
                Grade(code="IM1007", letter="B+", score=8.0),
                Grade(code="IM1009", letter="A", score=9.0),
            )
        }
    )
    res_9 = solve_interactive(ws_9_of_9, InteractiveFilter(min_credits=0, max_credits=18))
    excl_15 = next(e for e in res_9["excluded"] if e["code"] == "IM1015")
    assert excl_15["category"] == "completed"
    assert "9/9" in excl_15["reason"]

    res_pinned = solve_interactive(
        ws_9_of_9,
        InteractiveFilter(min_credits=3, max_credits=18, pinned_codes=("IM1015",)),
    )
    assert any(c["code"] == "IM1015" for c in res_pinned["candidates"])
    assert any(ac["code"] == "IM1015" for ac in res_pinned["clusters"][0]["added_courses"])

    res_forced = solve_interactive(
        ws_9_of_9,
        InteractiveFilter(min_credits=3, max_credits=18, force_include_codes=("IM1015",)),
    )
    assert any(c["code"] == "IM1015" for c in res_forced["candidates"])
    assert any(ac["code"] == "IM1015" for ac in res_forced["clusters"][0]["added_courses"])


def test_solver_guarantees_1_and_2_tctd_clusters_even_with_plenty_tier1() -> None:
    """Solver seeds both 1-TCTD & 2-TCTD clusters despite Tier-1 saturation and enforces caps/conflicts."""
    # 6 mandatory Tier-1 courses (18 TC total -> saturate 18 TC on their own!)
    t1_courses = tuple(
        WorkspaceCourse(
            code=f"CO20{10 + i}",
            name=f"Môn bắt buộc {i}",
            credits=3,
            canonical_category="major_foundation",
            is_mandatory=True,
            mandatory_term=4,
        )
        for i in range(6)
    )
    t1_sections = tuple(
        WorkspaceSection(
            code=f"CO20{10 + i}",
            group="A01",
            registered=20,
            capacity=60,
            slots=(
                WorkspaceSlot(
                    day=2 + (i % 5),
                    start=2 + 3 * (i // 5),
                    end=4 + 3 * (i // 5),
                    room=f"H6-10{i}",
                    campus="CS2",
                ),
            ),
        )
        for i in range(6)
    )
    tctd_courses = (
        WorkspaceCourse(
            code="IM1003",
            name="Kinh tế học vi mô",
            credits=3,
            canonical_category="free_elective",
            is_mandatory=False,
            outside_ctdt=True,
        ),
        WorkspaceCourse(
            code="IM1021",
            name="Khởi nghiệp",
            credits=3,
            canonical_category="free_elective",
            is_mandatory=False,
            outside_ctdt=True,
        ),
        WorkspaceCourse(
            code="CI3289",
            name="Lãnh đạo và khởi nghiệp",
            credits=3,
            canonical_category="free_elective",
            is_mandatory=False,
            outside_ctdt=True,
        ),
        WorkspaceCourse(
            code="IM1007",
            name="Quản trị đại cương",
            credits=3,
            canonical_category="free_elective",
            is_mandatory=False,
            outside_ctdt=True,
        ),
    )
    # Schedule TCTD courses in afternoon/late non-overlapping slots so they don't clash with Tier-1
    tctd_sections = (
        WorkspaceSection(
            code="IM1003",
            group="A01",
            registered=10,
            capacity=60,
            slots=(WorkspaceSlot(day=2, start=10, end=12, room="B4-101", campus="CS1"),),
        ),
        WorkspaceSection(
            code="IM1021",
            group="A01",
            registered=10,
            capacity=60,
            slots=(WorkspaceSlot(day=3, start=10, end=12, room="B4-102", campus="CS1"),),
        ),
        WorkspaceSection(
            code="CI3289",
            group="A01",
            registered=10,
            capacity=60,
            slots=(WorkspaceSlot(day=4, start=10, end=12, room="B4-103", campus="CS1"),),
        ),
        WorkspaceSection(
            code="IM1007",
            group="A01",
            registered=10,
            capacity=60,
            slots=(WorkspaceSlot(day=5, start=10, end=12, room="B4-104", campus="CS1"),),
        ),
    )
    ws = WorkspaceData(
        term="HK262",
        program_id="cse__khoa_hoc_may_tinh__2024",
        program_name="Khoa học Máy tính",
        faculty_name="Khoa Khoa học và Kỹ thuật Máy tính",
        target_semester=4,
        earned_credits=60,
        courses=(*t1_courses, *tctd_courses),
        sections=(*t1_sections, *tctd_sections),
    )
    res = solve_interactive(
        ws,
        InteractiveFilter(min_credits=12, max_credits=18, max_clusters=40),
    )
    clusters = res["clusters"]
    assert any(cl["tctd_count"] == 1 for cl in clusters)
    assert any(cl["tctd_count"] >= 2 for cl in clusters)
    # Conflict guard: IM1021 & CI3289 must NEVER appear together in any cluster
    for cl in clusters:
        codes = {ac["code"] for ac in cl["added_courses"]}
        assert not ({"IM1021", "CI3289"} <= codes)

    # Cap check: when student already passed 3/9 TCTD (remaining=6), max 2 TCTD (6 TC) per cluster
    ws_6rem = ws.model_copy(
        update={
            "courses": (
                *t1_courses,
                *tctd_courses,
                WorkspaceCourse(
                    code="IM1015",
                    name="Kế toán tài chính",
                    credits=3,
                    canonical_category="free_elective",
                    is_mandatory=False,
                    outside_ctdt=True,
                ),
            ),
            "grades": (Grade(code="IM1015", letter="A", score=9.0),),
        }
    )
    res_6rem = solve_interactive(
        ws_6rem,
        InteractiveFilter(min_credits=12, max_credits=18, max_clusters=30),
    )
    assert all(cl["tctd_credits"] <= 7 for cl in res_6rem["clusters"])


def test_tctd_strict_class_prefix_blocks_cross_prefix_for_all_classes() -> None:
    """Strict class prefix filtering: outside_ctdt TCTD NEVER falls back across prefixes or partial tokens."""
    from hcmut_planner.domain.models import CustomBusySlot

    ws = WorkspaceData(
        term="HK262",
        program_id="cse__khoa_hoc_may_tinh__2024",
        detected_prefix="A",
        earned_credits=60,
        courses=(
            WorkspaceCourse(
                code="IM1003",
                name="Kinh tế học vi mô",
                credits=3,
                canonical_category="free_elective",
                is_mandatory=False,
                outside_ctdt=True,
            ),
            WorkspaceCourse(
                code="IM1007",
                name="Quản trị đại cương",
                credits=3,
                canonical_category="free_elective",
                is_mandatory=False,
                outside_ctdt=True,
            ),
            WorkspaceCourse(
                code="IM1009",
                name="Kinh tế học vĩ mô",
                credits=3,
                canonical_category="free_elective",
                is_mandatory=False,
                outside_ctdt=True,
            ),
            WorkspaceCourse(
                code="IM1021",
                name="Khởi nghiệp",
                credits=3,
                canonical_category="free_elective",
                is_mandatory=False,
                outside_ctdt=True,
            ),
            WorkspaceCourse(
                code="IM1023",
                name="Quản lý sản xuất cho kỹ sư",
                credits=3,
                canonical_category="free_elective",
                is_mandatory=False,
                outside_ctdt=True,
            ),
        ),
        sections=(
            # IM1003: A01 full, L01 open -> must exclude as Hết chỗ under A, never rescue L01
            WorkspaceSection(
                code="IM1003",
                group="A01",
                registered=40,
                capacity=40,
                slots=(WorkspaceSlot(day=2, start=2, end=4, room="H1-101", campus="CS2"),),
            ),
            WorkspaceSection(
                code="IM1003",
                group="L01",
                registered=15,
                capacity=60,
                slots=(WorkspaceSlot(day=4, start=2, end=4, room="B4-201", campus="CS1"),),
            ),
            # IM1007: L01 and CC01 only -> Ngoài khoa / nhóm under A
            WorkspaceSection(
                code="IM1007",
                group="L01",
                registered=10,
                capacity=60,
                slots=(WorkspaceSlot(day=3, start=2, end=4, room="B4-202", campus="CS1"),),
            ),
            WorkspaceSection(
                code="IM1007",
                group="CC01",
                registered=10,
                capacity=60,
                slots=(WorkspaceSlot(day=3, start=7, end=9, room="C4-101", campus="CS1"),),
            ),
            # IM1009: A02 hits busy slot Day 5 p2-4; L02 free -> must exclude as Trùng giờ bận
            WorkspaceSection(
                code="IM1009",
                group="A02",
                registered=10,
                capacity=60,
                slots=(WorkspaceSlot(day=5, start=2, end=4, room="H1-102", campus="CS2"),),
            ),
            WorkspaceSection(
                code="IM1009",
                group="L02",
                registered=10,
                capacity=60,
                slots=(WorkspaceSlot(day=5, start=7, end=9, room="B4-203", campus="CS1"),),
            ),
            # IM1021: A03 open and L03 open -> A03 only under A, L03 only under L
            WorkspaceSection(
                code="IM1021",
                group="A03",
                registered=12,
                capacity=60,
                slots=(WorkspaceSlot(day=6, start=2, end=4, room="H6-201", campus="CS2"),),
            ),
            WorkspaceSection(
                code="IM1021",
                group="L03",
                registered=12,
                capacity=60,
                slots=(WorkspaceSlot(day=6, start=7, end=9, room="B1-301", campus="CS1"),),
            ),
            # IM1023: AP01 and DTQ01 -> must NOT match allowed_prefixes=("A",) or ("DT",)
            WorkspaceSection(
                code="IM1023",
                group="AP01",
                registered=12,
                capacity=60,
                slots=(WorkspaceSlot(day=4, start=7, end=9, room="B1-302", campus="CS1"),),
            ),
            WorkspaceSection(
                code="IM1023",
                group="DTQ01",
                registered=12,
                capacity=60,
                slots=(WorkspaceSlot(day=4, start=10, end=12, room="B1-303", campus="CS1"),),
            ),
            WorkspaceSection(
                code="IM1023",
                group="DT01",
                registered=12,
                capacity=60,
                slots=(WorkspaceSlot(day=2, start=7, end=9, room="B1-304", campus="CS1"),),
            ),
        ),
    )

    # 1. Class A: only A* allowed, zero fallback to L*/CC*/AP*
    res_a = solve_interactive(
        ws,
        InteractiveFilter(
            min_credits=3,
            max_credits=18,
            allowed_prefixes=("A",),
            exclude_full=True,
            custom_busy_slots=(CustomBusySlot(day=5, start_period=2, end_period=4),),
        ),
    )
    cand_a = {c["code"]: c for c in res_a["candidates"]}
    excl_a = {e["code"]: e for e in res_a["excluded"]}
    assert excl_a["IM1003"]["reason_tag"] == "Hết chỗ"
    assert excl_a["IM1007"]["reason_tag"] == "Ngoài khoa / nhóm"
    assert "Không có lớp thuộc nhóm A" in excl_a["IM1007"]["reason"]
    assert "CC, L" in excl_a["IM1007"]["reason"]
    assert excl_a["IM1009"]["reason_tag"] == "Trùng giờ bận"
    assert excl_a["IM1023"]["reason_tag"] == "Ngoài khoa / nhóm"
    assert [s["group"] for s in cand_a["IM1021"]["open_sections"]] == ["A03"]
    assert any(
        any(ac["code"] == "IM1021" and ac["group"] == "A03" for ac in cl["added_courses"])
        for cl in res_a["clusters"]
    )
    assert all(
        not any(ac["group"].startswith(("L", "CC", "AP", "DT")) for ac in cl["added_courses"])
        for cl in res_a["clusters"]
    )

    # 2. Class L: only L* allowed, blocks A*-only/CC*-only/DT*-only
    res_l = solve_interactive(
        ws,
        InteractiveFilter(
            min_credits=3, max_credits=18, allowed_prefixes=("L",), exclude_full=True
        ),
    )
    cand_l = {c["code"]: c for c in res_l["candidates"]}
    excl_l = {e["code"]: e for e in res_l["excluded"]}
    assert [s["group"] for s in cand_l["IM1003"]["open_sections"]] == ["L01"]
    assert [s["group"] for s in cand_l["IM1021"]["open_sections"]] == ["L03"]
    assert excl_l["IM1023"]["reason_tag"] == "Ngoài khoa / nhóm"

    # 3. Exact alpha boundary: DT matches DT01 only, never DTQ01
    res_dt = solve_interactive(
        ws,
        InteractiveFilter(
            min_credits=3, max_credits=18, allowed_prefixes=("DT",), exclude_full=True
        ),
    )
    cand_dt = {c["code"]: c for c in res_dt["candidates"]}
    excl_dt = {e["code"]: e for e in res_dt["excluded"]}
    assert [s["group"] for s in cand_dt["IM1023"]["open_sections"]] == ["DT01"]
    assert excl_dt["IM1003"]["reason_tag"] == "Ngoài khoa / nhóm"

    # 4. Open prefix filter () allows any section
    res_all = solve_interactive(
        ws,
        InteractiveFilter(min_credits=3, max_credits=18, allowed_prefixes=(), exclude_full=True),
    )
    cand_all = {c["code"]: c for c in res_all["candidates"]}
    assert {s["group"] for s in cand_all["IM1023"]["open_sections"]} == {"AP01", "DT01", "DTQ01"}


def test_demo_extra_course_sections_match_active_class_prefix() -> None:
    """build_demo_extra_course_and_sections generates sections matching the active class_prefix."""
    from hcmut_planner.catalog.demo import build_demo_extra_course_and_sections

    built_a = build_demo_extra_course_and_sections("IM1003", class_prefix="A")
    assert built_a is not None
    _course_a, secs_a = built_a
    assert [s["group"] for s in secs_a] == ["A01", "A02"]

    built_cc = build_demo_extra_course_and_sections("IM1003", class_prefix="CC")
    assert built_cc is not None
    _course_cc, secs_cc = built_cc
    assert [s["group"] for s in secs_cc] == ["CC01", "CC02"]


def test_auto_scan_tctd_codes_in_prepare_course_enrichment() -> None:
    """_prepare_course_enrichment computes auto_tctd_codes when needed without polluting wanted_codes."""
    # 1. KHMT 2024 with 0/9 TCTD -> gets IM* featured auto_tctd_codes, NOT in wanted_codes
    ctdt_khmt = {
        "program_name": "Khoa học Máy tính - DH_MT_7480101_2024",
        "student_class": "MT24KH01",
        "earned_credits": 55,
        "gpa_4": 3.4,
        "gpa_10": 8.2,
        "courses": {
            "CO1005": WorkspaceCourse(code="CO1005", name="Nhập môn điện toán", credits=3),
            "CO2013": WorkspaceCourse(code="CO2013", name="Hệ cơ sở dữ liệu", credits=4),
            "CO2017": WorkspaceCourse(code="CO2017", name="Hệ điều hành", credits=3),
        },
        "grades": {
            "CO1005": Grade(code="CO1005", letter="A", score=9.0),
        },
    }
    tkb_empty = {
        "active_term": "20261",
        "student_class": "MT24KH01",
        "active": [],
        "active_courses": {},
        "detected_prefix": "L",
        "tkb_rows": [],
    }
    enr_need = mybk_enrichment._prepare_course_enrichment(
        ctdt_data=ctdt_khmt,
        tkb_data=tkb_empty,
        registered_d1={},
        enrichment={},
    )
    auto_need = enr_need["auto_tctd_codes"]
    assert auto_need
    assert len(auto_need) <= 8
    assert any(c.startswith("IM") for c in auto_need)
    assert not (set(auto_need) & enr_need["wanted_codes"])

    # 2. KHMT 2024 with 9/9 TCTD already passed -> auto_tctd_codes == ()
    ctdt_done = {
        **ctdt_khmt,
        "grades": {
            **ctdt_khmt["grades"],
            "IM1003": Grade(code="IM1003", letter="A", score=9.0),
            "IM1007": Grade(code="IM1007", letter="A", score=9.0),
            "IM1009": Grade(code="IM1009", letter="A", score=9.0),
        },
    }
    enr_done = mybk_enrichment._prepare_course_enrichment(
        ctdt_data=ctdt_done,
        tkb_data=tkb_empty,
        registered_d1={},
        enrichment={},
    )
    assert enr_done["auto_tctd_codes"] == ()

    # 3. QLCN student with 0 TCTD -> never gets IM* codes in auto_tctd_codes
    ctdt_qlcn = {
        "program_name": "Quản lý Công nghiệp - DH_CQ_IM_7510601_2024",
        "student_class": "QL2401",
        "earned_credits": 65,
        "gpa_4": 3.3,
        "gpa_10": 8.0,
        "courses": {
            "IM2001": WorkspaceCourse(code="IM2001", name="Quản trị sản xuất", credits=3),
            "IM2003": WorkspaceCourse(code="IM2003", name="Nghiên cứu tác nghiệp", credits=3),
            "IM2039": WorkspaceCourse(code="IM2039", name="Thương mại điện tử", credits=3),
        },
        "grades": {
            "IM2001": Grade(code="IM2001", letter="A", score=9.0),
        },
    }
    enr_qlcn = mybk_enrichment._prepare_course_enrichment(
        ctdt_data=ctdt_qlcn,
        tkb_data={**tkb_empty, "student_class": "QL2401"},
        registered_d1={},
        enrichment={},
    )
    auto_qlcn = enr_qlcn["auto_tctd_codes"]
    assert auto_qlcn
    assert all(not c.startswith("IM") for c in auto_qlcn)


def test_auto_scan_tctd_covers_zero_quota_normal_programs_skips_song_nganh(
    monkeypatch: Any,
) -> None:
    """Zero-fe normal curricula (e.g. KHMT K26) and unmatched >=15-course CTĐT still auto-scan TCTD; song_nganh skips."""
    tkb_empty = {
        "active_term": "20261",
        "student_class": "MT26KH01",
        "active": [],
        "active_courses": {},
        "detected_prefix": "L",
        "tkb_rows": [],
    }
    ctdt_k26 = {
        "program_name": "Khoa học Máy tính",
        "cohort_year": 2026,
        "student_class": "MT26KH01",
        "earned_credits": 40,
        "gpa_4": 3.4,
        "gpa_10": 8.2,
        "courses": {
            "CO1005": WorkspaceCourse(code="CO1005", name="Nhập môn điện toán", credits=3),
            "CO2003": WorkspaceCourse(code="CO2003", name="CTDL & GT", credits=4),
            "CO2013": WorkspaceCourse(code="CO2013", name="Hệ cơ sở dữ liệu", credits=4),
        },
        "grades": {
            "CO1005": Grade(code="CO1005", letter="A", score=9.0),
        },
    }
    enr_k26_need = mybk_enrichment._prepare_course_enrichment(
        ctdt_data=ctdt_k26,
        tkb_data=tkb_empty,
        registered_d1={},
        enrichment={},
    )
    assert enr_k26_need["matched_program_id"] == "cse__khoa_hoc_may_tinh__2026"
    assert enr_k26_need["auto_tctd_codes"]
    assert len(enr_k26_need["auto_tctd_codes"]) <= 8

    ctdt_k26_done = {
        **ctdt_k26,
        "grades": {
            **ctdt_k26["grades"],
            "IM1003": Grade(code="IM1003", letter="A", score=9.0),
            "IM1007": Grade(code="IM1007", letter="A", score=9.0),
            "IM1009": Grade(code="IM1009", letter="A", score=9.0),
        },
    }
    enr_k26_done = mybk_enrichment._prepare_course_enrichment(
        ctdt_data=ctdt_k26_done,
        tkb_data=tkb_empty,
        registered_d1={},
        enrichment={},
    )
    assert enr_k26_done["auto_tctd_codes"] == ()

    ctdt_song_nganh = {
        "program_name": "Song ngành: Kỹ thuật Điện - Kỹ thuật Điện tử - Viễn thông",
        "cohort_year": 2024,
        "student_class": "DD2401",
        "earned_credits": 50,
        "gpa_4": 3.2,
        "gpa_10": 7.8,
        "courses": {
            "EE1001": WorkspaceCourse(code="EE1001", name="Nhập môn Điện", credits=3),
            "EE2001": WorkspaceCourse(code="EE2001", name="Mạch điện", credits=4),
        },
        "grades": {},
    }
    enr_sn = mybk_enrichment._prepare_course_enrichment(
        ctdt_data=ctdt_song_nganh,
        tkb_data={**tkb_empty, "student_class": "DD2401"},
        registered_d1={},
        enrichment={},
    )
    assert "song_nganh" in enr_sn["matched_program_id"]
    assert enr_sn["auto_tctd_codes"] == ()

    monkeypatch.setattr(mybk_enrichment, "match_program_for_workspace", lambda *_a, **_kw: None)
    unmatched_full_courses = {
        f"ZZ{1000 + i}": WorkspaceCourse(code=f"ZZ{1000 + i}", name=f"Môn {i}", credits=3)
        for i in range(16)
    }
    enr_unmatched = mybk_enrichment._prepare_course_enrichment(
        ctdt_data={
            "program_name": "Chưa nhận diện tên CTĐT",
            "student_class": "",
            "earned_credits": 45,
            "gpa_4": 3.2,
            "gpa_10": 8.0,
            "courses": unmatched_full_courses,
            "grades": {},
        },
        tkb_data={**tkb_empty, "student_class": ""},
        registered_d1={},
        enrichment={},
    )
    assert enr_unmatched["matched_program_id"] == ""
    assert enr_unmatched["auto_tctd_codes"]
    assert not (set(enr_unmatched["auto_tctd_codes"]) & enr_unmatched["wanted_codes"])

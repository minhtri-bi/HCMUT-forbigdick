"""Multi-faculty regression suite for HCMUT 5-year curriculum horizon (L0 -> L5 + Web/Docs).

Verifies all 318 real HCMUT curricula across 13 faculties / 68 majors / 8 tracks:
- 69 five-year programs (34 PFIEV `vp`, 30 EE Song ngành, 5 GT Song ngành) -> 10 terms (HK 9-10)
- 249 four-year programs (including all 6 `xd__kien_truc__2020..2026` 132-TC curricula) -> 8 terms
- End-to-end L0..L5 invariants, Rubric v2 senior/final branch, Tier-0 index parity,
  live MyBK scan inference, HTTP API validation, and frontend/docs/DESIGN/changelog contracts.
"""

from __future__ import annotations

import json
import re
import subprocess
import threading
from datetime import datetime
from http.client import HTTPConnection
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest
from pydantic import ValidationError

from hcmut_planner import webapp
from hcmut_planner.app.schemas import WorkspaceLoadRequest
from hcmut_planner.catalog import store as catalog_store
from hcmut_planner.catalog.demo import build_demo_workspace_for_program
from hcmut_planner.catalog.store import (
    clear_catalog_caches,
    list_faculties_and_programs,
    load_hcmut_catalog,
)
from hcmut_planner.domain.models import (
    InteractiveFilter,
    WorkspaceCourse,
)
from hcmut_planner.domain.text import infer_target_semester_for_intake
from hcmut_planner.mybk.enrichment import (
    _finalize_workspace_from_scan,
    _prepare_course_enrichment,
)
from hcmut_planner.mybk.http_client import ScanProgress
from hcmut_planner.planner.scoring import score_plan_rubric
from hcmut_planner.planner.solver import solve_interactive
from hcmut_planner.rules.academic import (
    evaluate_standing,
    infer_program_total_terms,
    infer_student_registration_profile,
    infer_student_semesters,
)
from hcmut_planner.rules.tracks import resolve_student_track_profile
from hcmut_planner.rules.zero_credit import audit_student_requirements

REPO_ROOT = Path(__file__).resolve().parent.parent
WEB_DIR = REPO_ROOT / "src" / "hcmut_planner" / "web"


def test_l0_infer_target_semester_for_intake_five_year_and_clamp_safety() -> None:
    """L0: K2021 at HK251/HK252 -> 9/10 with max_terms=10; default max_terms=8 stays clamped at 8."""
    # 5-year horizon (PFIEV / Song nganh)
    assert infer_target_semester_for_intake("HK251", 2021, max_terms=10) == 9
    assert infer_target_semester_for_intake("HK252", 2021, max_terms=10) == 10
    assert infer_target_semester_for_intake("HK20251", 2021, max_terms=10) == 9
    assert infer_target_semester_for_intake("HK20252", 2021, max_terms=10) == 10
    assert infer_target_semester_for_intake("HK261", 2021, max_terms=10) == 10

    # 4-year delayed student safety: default max_terms=8 stays clamped at 8
    assert infer_target_semester_for_intake("HK251", 2021) == 8
    assert infer_target_semester_for_intake("HK252", 2021) == 8
    assert infer_target_semester_for_intake("HK262", 2020) == 8

    # Clamp bounds: max_terms < 8 floors cap at 8; max_terms > 12 caps at 12
    assert infer_target_semester_for_intake("HK252", 2021, max_terms=4) == 8
    assert infer_target_semester_for_intake("HK252", 2020, max_terms=15) == 12
    assert infer_target_semester_for_intake("HK252", 2018, max_terms=15) == 12

    # Early-term & malformed-term safety
    assert infer_target_semester_for_intake("HK251", 2025, max_terms=10) == 1
    assert infer_target_semester_for_intake("HK252", 2024, max_terms=10) == 4
    assert infer_target_semester_for_intake("INVALID", 2021, max_terms=10) == 4


def test_l1_infer_program_total_terms_all_318_curricula_and_synthetic_cases() -> None:
    """L1: Exact 69 five-year (34 vp + 30 ee SN + 5 gt SN) and 249 four-year across all 318 HCMUT curricula."""
    cat = load_hcmut_catalog()
    programs: dict[str, dict[str, Any]] = cat["programs"]
    assert len(programs) == 318

    terms_by_pid: dict[str, int] = {}
    for pid, prog in programs.items():
        mapped = {code: {"mandatory_term": info.get("t")} for code, info in prog["courses"].items()}
        terms_by_pid[pid] = infer_program_total_terms(
            prog,
            mapped,
            int(prog.get("total_credits") or 0),
            program_name=str(prog.get("major") or ""),
            program_id=pid,
        )

    ten_term_pids = sorted(pid for pid, tt in terms_by_pid.items() if tt == 10)
    eight_term_pids = sorted(pid for pid, tt in terms_by_pid.items() if tt == 8)
    assert len(ten_term_pids) == 69
    assert len(eight_term_pids) == 249
    assert len(ten_term_pids) + len(eight_term_pids) == 318

    vp_ten = [pid for pid in ten_term_pids if pid.startswith("vp__")]
    ee_sn_ten = [pid for pid in ten_term_pids if pid.startswith("ee__song_nganh")]
    gt_sn_ten = [pid for pid in ten_term_pids if pid.startswith("gt__song_nganh")]
    assert len(vp_ten) == 34
    assert len(ee_sn_ten) == 30
    assert len(gt_sn_ten) == 5
    assert "vp__hang_khong__2020" in vp_ten

    # Real HCMUT Architecture curricula (132 TC, max_mandatory_term=8) MUST stay 8 terms
    arch_pids = sorted(pid for pid in programs if pid.startswith("xd__kien_truc__"))
    assert arch_pids == [
        "xd__kien_truc__2020",
        "xd__kien_truc__2021",
        "xd__kien_truc__2022",
        "xd__kien_truc__2023",
        "xd__kien_truc__2024",
        "xd__kien_truc__2026",
    ]
    for arch_pid in arch_pids:
        assert terms_by_pid[arch_pid] == 8, f"{arch_pid} must classify as 8 terms"

    # Synthetic 155-TC architecture -> 10 terms
    assert (
        infer_program_total_terms(
            {"id": "xd__kien_truc__2024", "major": "Kien truc", "total_credits": 155},
            {},
            155,
        )
        == 10
    )
    # Metadata-only Song nganh -> 10 terms
    assert (
        infer_program_total_terms(
            None,
            {},
            0,
            program_name="Song ngành Kỹ thuật Điện - Kỹ thuật Điện tử Viễn thông",
        )
        == 10
    )
    # Metadata-only PFIEV -> 10 terms
    assert (
        infer_program_total_terms(
            None,
            {},
            0,
            program_name="Kỹ sư Việt Pháp PFIEV",
        )
        == 10
    )
    # Higher mandatory_term clamp raised to 12
    assert (
        infer_program_total_terms(
            None,
            {
                "XX6001": WorkspaceCourse(
                    code="XX6001", name="Capstone 11", credits=4, mandatory_term=11
                )
            },
            0,
        )
        == 11
    )
    assert (
        infer_program_total_terms(
            None,
            {
                "XX6002": WorkspaceCourse(
                    code="XX6002", name="Capstone 14", credits=4, mandatory_term=14
                )
            },
            0,
        )
        == 12
    )


def test_l1_infer_student_semesters_all_five_branches_and_registration_profile() -> None:
    """L1: All 5 branches of infer_student_semesters (5-yr vs 4-yr) + progress_summary['total_terms']."""
    courses_5yr = {
        "TR5001": WorkspaceCourse(
            code="TR5001", name="Đồ án chuyên ngành HK9", credits=3, mandatory_term=9
        ),
        "TR5017": WorkspaceCourse(
            code="TR5017", name="Luận văn tốt nghiệp HK10", credits=10, mandatory_term=10
        ),
    }

    # Branch 1: verified_intake
    assert infer_student_semesters(
        courses_by_code=courses_5yr,
        active_codes=(),
        registered_d1={},
        earned_credits=130,
        active_credits=0,
        term="HK251",
        active_term="HK242",
        target_semester=None,
        program_name="Kỹ thuật Hàng không - PFIEV",
        student_class="VP21HK01",
    ) == (8, 9)
    assert infer_student_semesters(
        courses_by_code=courses_5yr,
        active_codes=(),
        registered_d1={},
        earned_credits=145,
        active_credits=0,
        term="HK252",
        active_term="HK251",
        target_semester=None,
        program_name="Kỹ thuật Hàng không - PFIEV",
        student_class="VP21HK01",
    ) == (9, 10)
    # 4-year delayed student stays clamped at (8, 8)
    assert infer_student_semesters(
        courses_by_code={},
        active_codes=(),
        registered_d1={},
        earned_credits=110,
        active_credits=0,
        term="HK252",
        active_term="HK251",
        target_semester=None,
        program_name="Khoa học Máy tính",
        student_class="MT21KH01",
    ) == (8, 8)

    # Branch 2: active_sem (no verified intake)
    assert infer_student_semesters(
        courses_by_code=courses_5yr,
        active_codes=("TR5001",),
        registered_d1={},
        earned_credits=135,
        active_credits=12,
        term="HK252",
        active_term="HK251",
        target_semester=None,
        max_terms=10,
    ) == (9, 10)
    assert infer_student_semesters(
        courses_by_code=courses_5yr,
        active_codes=("TR5001",),
        registered_d1={},
        earned_credits=135,
        active_credits=12,
        term="HK252",
        active_term="HK251",
        target_semester=None,
        max_terms=8,
    ) == (8, 8)

    # Branch 3: explicit target_semester
    assert infer_student_semesters(
        courses_by_code={},
        active_codes=(),
        registered_d1={},
        earned_credits=130,
        active_credits=0,
        target_semester=9,
        max_terms=10,
    ) == (None, 9)
    assert infer_student_semesters(
        courses_by_code={},
        active_codes=(),
        registered_d1={},
        earned_credits=145,
        active_credits=0,
        target_semester=10,
        max_terms=10,
    ) == (None, 10)
    # 4-year ignores out-of-range target_semester=10 and clamps fallback to 8
    assert infer_student_semesters(
        courses_by_code={},
        active_codes=(),
        registered_d1={},
        earned_credits=145,
        active_credits=0,
        target_semester=10,
        max_terms=8,
    ) == (None, 8)

    # Branch 4: d1_sem (target_semester=None)
    assert infer_student_semesters(
        courses_by_code=courses_5yr,
        active_codes=(),
        registered_d1={"TR5017": "VP01"},
        earned_credits=140,
        active_credits=0,
        target_semester=None,
        max_terms=10,
    ) == (None, 10)
    assert infer_student_semesters(
        courses_by_code=courses_5yr,
        active_codes=(),
        registered_d1={"TR5017": "L01"},
        earned_credits=140,
        active_credits=0,
        target_semester=None,
        max_terms=8,
    ) == (None, 8)

    # Branch 5: earned_credits + active_credits fallback
    assert infer_student_semesters(
        courses_by_code={},
        active_codes=(),
        registered_d1={},
        earned_credits=140,
        active_credits=15,
        target_semester=None,
        max_terms=10,
    ) == (None, 10)
    assert infer_student_semesters(
        courses_by_code={},
        active_codes=(),
        registered_d1={},
        earned_credits=140,
        active_credits=15,
        target_semester=None,
        max_terms=8,
    ) == (None, 8)

    # infer_student_registration_profile exposes progress_summary["total_terms"]
    standing_5yr = evaluate_standing(earned_credits=148, active_credits=0, gpa_4=3.3)
    prof_5yr = infer_student_registration_profile(
        program={
            "id": "vp__hang_khong__2024",
            "faculty_id": "vp",
            "major": "Hàng không",
            "total_credits": 163,
        },
        courses_by_code=courses_5yr,
        assessments={},
        standing=standing_5yr,
        curriculum_health={"total_credits_required": 163, "overdue_courses": [], "bottlenecks": []},
        earned_codes=set(),
        active_codes=set(),
        failed_codes=set(),
        improvable={},
        registered_d1={},
        section_groups=("VP01",),
        term="HK252",
        active_term="HK251",
        target_semester=10,
        program_name="Kỹ thuật Hàng không - PFIEV",
        student_class="VP21HK01",
    )
    assert prof_5yr["progress_summary"]["total_terms"] == 10
    assert prof_5yr["progress_summary"]["effective_semester"] == 10

    standing_4yr = evaluate_standing(earned_credits=115, active_credits=0, gpa_4=3.3)
    prof_4yr = infer_student_registration_profile(
        program={
            "id": "xd__kien_truc__2024",
            "faculty_id": "xd",
            "major": "Kiến trúc",
            "total_credits": 132,
        },
        courses_by_code={
            "CI4487": WorkspaceCourse(
                code="CI4487", name="ĐATN Kiến trúc", credits=8, mandatory_term=8
            )
        },
        assessments={},
        standing=standing_4yr,
        curriculum_health={"total_credits_required": 132, "overdue_courses": [], "bottlenecks": []},
        earned_codes=set(),
        active_codes=set(),
        failed_codes=set(),
        improvable={},
        registered_d1={},
        section_groups=("L01",),
        term="HK252",
        active_term="HK251",
        target_semester=8,
        program_name="Kiến trúc (2024)",
        student_class="XD21KT01",
    )
    assert prof_4yr["progress_summary"]["total_terms"] == 8
    assert prof_4yr["progress_summary"]["effective_semester"] == 8


def test_l1_track_profile_year_5_ctxh_and_sk_k25_safety() -> None:
    """L1: PFIEV & SN reach academic_year==5 + 'Năm 5/ĐATN'; 4-yr capped at 4; SK K25+ never emits 'Năm 6'."""
    for track_name, prog_id, prog_name, s_cls, prefix in (
        ("PFIEV", "vp__hang_khong__2024", "Hàng không (2024)", "VP21HK01", "VP"),
        (
            "SN",
            "ee__song_nganh_ky_thuat_dien_ky_thuat_dien_tu_vien_thong__2023",
            "Song ngành Kỹ thuật Điện - Kỹ thuật Điện tử Viễn thông (2023)",
            "DD21SN01",
            "K",
        ),
    ):
        for sem in (9, 10):
            prof = resolve_student_track_profile(
                program_id=prog_id,
                program_name=prog_name,
                student_class=s_cls,
                detected_prefix=prefix,
                target_semester=sem,
                projected_tctl=142,
                total_terms=10,
            )
            assert prof.track == track_name
            assert prof.academic_year == 5

            audit = audit_student_requirements(profile=prof, courses_by_code={}, earned_codes=set())
            ms_map = {m["id"]: m for m in audit["milestones"]}
            assert "Năm 5/ĐATN" in ms_map["ctxh_sa4001"]["target_stage"]
            assert ms_map["ctxh_sa4001"]["required_now"] == 12
            assert ms_map["ctxh_sa4001"]["upcoming_target"] == 15

    # TCTL fallback at target_semester<=1 reaches Year 5 for 5-year track (>=120 TC) but stays 4 for 4-year
    prof_sn_tctl = resolve_student_track_profile(
        program_id="gt__song_nganh_ky_thuat_tau_thuy_hang_khong__2024",
        program_name="Song ngành Kỹ thuật Tàu thủy - Hàng không",
        target_semester=1,
        projected_tctl=125,
        total_terms=10,
    )
    assert prof_sn_tctl.academic_year == 5

    # 4-year tracks remain strictly capped at academic_year == 4 even if target_semester=10
    for prog_id, prog_name, s_cls, prefix in (
        ("cse__khoa_hoc_may_tinh__2024", "Khoa học Máy tính (2024)", "MT21KH01", "L"),
        ("ck__ky_thuat_co_khi__2024", "Kỹ thuật Cơ khí (2024)", "CK21CD01", "L"),
        ("xd__kien_truc__2024", "Kiến trúc (2024)", "XD21KT01", "L"),
        ("cse__khoa_hoc_may_tinh__2024", "Khoa học Máy tính (Chất lượng cao)", "MT21CC01", "CC"),
    ):
        prof_4yr = resolve_student_track_profile(
            program_id=prog_id,
            program_name=prog_name,
            student_class=s_cls,
            detected_prefix=prefix,
            target_semester=10,
            projected_tctl=125,
            total_terms=8,
        )
        assert prof_4yr.academic_year == 4
        audit_4yr = audit_student_requirements(
            profile=prof_4yr, courses_by_code={}, earned_codes=set()
        )
        ms_4yr = {m["id"]: m for m in audit_4yr["milestones"]}
        assert "Năm 4/ĐATN" in ms_4yr["ctxh_sa4001"]["target_stage"]

    # SK K25+ at Year 5 (PFIEV / SN cohort 2025, HK 10) MUST NEVER emit "Năm 6"
    for prog_id, prog_name, s_cls, prefix in (
        ("vp__hang_khong__2025", "Hàng không PFIEV (2025)", "VP25HK01", "VP"),
        ("ee__song_nganh_ky_thuat_dien__2025", "Song ngành Kỹ thuật Điện (2025)", "DD25SN01", "K"),
    ):
        prof_k25_y5 = resolve_student_track_profile(
            program_id=prog_id,
            program_name=prog_name,
            student_class=s_cls,
            detected_prefix=prefix,
            cohort_year=2025,
            target_semester=10,
            projected_tctl=145,
            total_terms=10,
        )
        assert prof_k25_y5.academic_year == 5
        assert prof_k25_y5.sk_quota > 0
        audit_k25 = audit_student_requirements(
            profile=prof_k25_y5, courses_by_code={}, earned_codes=set()
        )
        serialized = json.dumps(audit_k25, ensure_ascii=False)
        assert "Năm 6" not in serialized, f"Found forbidden 'Năm 6' in Year 5 audit: {serialized}"


def test_l2_tier0_index_total_terms_parity_and_zero_shard_reads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """L2: Tier-0 list_faculties_and_programs() matches full catalog across all 318 programs with 0 shard reads."""
    full_cat = load_hcmut_catalog()
    expected_by_pid: dict[str, int] = {}
    for pid, prog in full_cat["programs"].items():
        mapped = {code: {"mandatory_term": info.get("t")} for code, info in prog["courses"].items()}
        expected_by_pid[pid] = infer_program_total_terms(
            prog,
            mapped,
            int(prog.get("total_credits") or 0),
            program_name=str(prog.get("major") or ""),
            program_id=pid,
        )

    clear_catalog_caches()

    def _forbid_shard_read(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError(
            "Tier-0 list_faculties_and_programs() MUST NOT decompress Tier-2 shards!"
        )

    monkeypatch.setattr(catalog_store, "_load_tier2_faculty_cached", _forbid_shard_read)
    monkeypatch.setattr(catalog_store, "_load_legacy_monolith_cached", _forbid_shard_read)

    tier0 = list_faculties_and_programs()
    tier0_by_pid: dict[str, int] = {}
    for fac in tier0["faculties"]:
        for maj in fac["majors"]:
            for coh in maj["cohorts"]:
                assert "total_terms" in coh, (
                    f"Missing total_terms on Tier-0 cohort {coh['program_id']}"
                )
                assert isinstance(coh["total_terms"], int)
                tier0_by_pid[coh["program_id"]] = coh["total_terms"]

    assert len(tier0_by_pid) == 318
    assert tier0_by_pid == expected_by_pid
    assert sum(1 for v in tier0_by_pid.values() if v == 10) == 69
    assert sum(1 for v in tier0_by_pid.values() if v == 8) == 249


def test_l2_l3_pfiev_and_song_nganh_hk9_hk10_rubric_v2_and_capstone_unblocked() -> None:
    """L2+L3: PFIEV & Song ngành HK 9/10 demo + solve, Rubric v2 senior/final branch, HK 1 & 4-yr clamp."""
    # 1. Direct Rubric v2 verification of ideal_cap==10 at HK 10 and expected_tctl 90%/100%
    flt_cap = InteractiveFilter(rank_mode="capstone_prep", min_credits=6, max_credits=18)
    base_cl = {
        "total_terms": 10,
        "total_credits_required": 160,
        "projected_tctl": 144,
        "graduation_block_taken_count": 1,
        "total_courses_count": 3,
        "added_courses": [
            {"code": "TR5017", "credits": 10, "tier": 1, "workload": 4, "is_retake": False}
        ],
    }
    rc_hk10 = {
        "has_zero_credit_pending": False,
        "total_terms": 10,
        "target_semester": 10,
        "total_credits_required": 160,
        "projected_tctl": 144,
        "eligible_graduation_course_count": 1,
    }
    _, _, bd_10tc, _ = score_plan_rubric(
        {**base_cl, "target_semester": 10, "total_credits": 10, "term_new_credits": 10},
        flt_cap,
        has_d1=False,
        max_possible_credits=16,
        has_zero_credit_pending=False,
        rubric_context=rc_hk10,
    )
    _, _, bd_14tc, _ = score_plan_rubric(
        {**base_cl, "target_semester": 10, "total_credits": 14, "term_new_credits": 14},
        flt_cap,
        has_d1=False,
        max_possible_credits=16,
        has_zero_credit_pending=False,
        rubric_context=rc_hk10,
    )
    cap_10 = next(b for b in bd_10tc if b["key"] == "capstone_runway")
    cap_14 = next(b for b in bd_14tc if b["key"] == "capstone_runway")
    assert "Giai đoạn Đồ án/Thực tập (HK 10/10)" in cap_10["detail"]
    # At HK 10, ideal_cap == 10 so 10 TC achieves strictly higher capstone_runway than 14 TC
    assert cap_10["score"] > cap_14["score"]

    # Check expected_tctl == 90% at HK 9 (144 TC) and 100% at HK 10 (160 TC)
    _, _, bd_hk9_def, _ = score_plan_rubric(
        {
            **base_cl,
            "target_semester": 9,
            "total_credits": 10,
            "term_new_credits": 10,
            "projected_tctl": 120,
        },
        flt_cap,
        has_d1=False,
        max_possible_credits=16,
        has_zero_credit_pending=False,
        rubric_context={**rc_hk10, "target_semester": 9, "projected_tctl": 120},
    )
    _, _, bd_hk10_def, _ = score_plan_rubric(
        {
            **base_cl,
            "target_semester": 10,
            "total_credits": 10,
            "term_new_credits": 10,
            "projected_tctl": 135,
        },
        flt_cap,
        has_d1=False,
        max_possible_credits=16,
        has_zero_credit_pending=False,
        rubric_context={**rc_hk10, "target_semester": 10, "projected_tctl": 135},
    )
    rm_hk9 = next(b for b in bd_hk9_def if b["key"] == "roadmap_timing")
    rm_hk10 = next(b for b in bd_hk10_def if b["key"] == "roadmap_timing")
    assert "/144 TC" in rm_hk9["detail"]  # 90% of 160
    assert "/160 TC" in rm_hk10["detail"]  # 100% of 160

    # 2. PFIEV end-to-end (vp__hang_khong__2024, vp__he_thong_nang_luong_dien__2024) at HK 9 & HK 10
    pfiev_cases = (
        ("vp__hang_khong__2024", "TR5017"),
        ("vp__he_thong_nang_luong_dien__2024", "EE5027"),
    )
    for pid, capstone_code in pfiev_cases:
        for sem in (9, 10):
            ws = build_demo_workspace_for_program(pid, target_semester=sem)
            assert ws.target_semester == sem
            assert ws.total_credits_required >= 150
            res = solve_interactive(
                ws,
                InteractiveFilter(
                    min_credits=6,
                    max_credits=18,
                    allowed_prefixes=("L",),
                    rank_mode="capstone_prep",
                    max_workload=5,
                ),
            )
            assert res["clusters"], f"Expected valid plans for {pid} HK {sem}"
            assert res["requirements_audit"]["profile"]["academic_year"] == 5
            assert res["student_profile"]["progress_summary"]["total_terms"] == 10
            assert res["student_profile"]["progress_summary"]["effective_semester"] == sem
            top_bd = {b["key"]: b for b in res["clusters"][0]["rubric_breakdown"]}
            assert f"Giai đoạn Đồ án/Thực tập (HK {sem}/10)" in top_bd["capstone_runway"]["detail"]
            if sem == 10:
                excluded_codes = {e["code"] for e in res["excluded"]}
                assert capstone_code not in excluded_codes, (
                    f"Capstone {capstone_code} must be unblocked at HK 10 for {pid}; excluded={res['excluded']}"
                )
                assert capstone_code in res["course_sections"]

    # 3. Song ngành Điện-Điện tử (2021, 2023, partial-KHGD 2024) & Song ngành Giao thông (2024)
    sn_cases = (
        ("ee__song_nganh_ky_thuat_dien_ky_thuat_dien_tu_vien_thong__2021", "EE4201"),
        ("ee__song_nganh_ky_thuat_dien_ky_thuat_dien_tu_vien_thong__2023", "EE4201"),
        ("ee__song_nganh_ky_thuat_dien_ky_thuat_dien_tu_vien_thong__2024", None),
        ("gt__song_nganh_ky_thuat_tau_thuy_hang_khong__2024", "TR4377"),
    )
    for pid, capstone_code in sn_cases:
        for sem in (9, 10):
            ws = build_demo_workspace_for_program(pid, target_semester=sem)
            assert ws.target_semester == sem
            res = solve_interactive(
                ws,
                InteractiveFilter(
                    min_credits=6,
                    max_credits=18,
                    allowed_prefixes=("L",),
                    rank_mode="capstone_prep",
                    max_workload=5,
                ),
            )
            assert res["clusters"], f"Expected valid plans for Song ngành {pid} HK {sem}"
            assert res["requirements_audit"]["profile"]["academic_year"] == 5
            assert res["student_profile"]["progress_summary"]["total_terms"] == 10
            if sem == 10 and capstone_code is not None:
                excluded_codes = {e["code"] for e in res["excluded"]}
                assert capstone_code not in excluded_codes, (
                    f"Capstone {capstone_code} must be unblocked at HK 10 for {pid}"
                )
                assert capstone_code in res["course_sections"]

    # 4. Demo HK 1 loads target_semester == 1 cleanly and solves without error
    for pid in ("cse__khoa_hoc_may_tinh__2024", "vp__hang_khong__2024"):
        ws_hk1 = build_demo_workspace_for_program(pid, target_semester=1)
        assert ws_hk1.target_semester == 1
        assert ws_hk1.earned_credits == 0
        assert ws_hk1.grades == ()
        res_hk1 = solve_interactive(
            ws_hk1,
            InteractiveFilter(
                min_credits=6, max_credits=18, allowed_prefixes=("L",), max_workload=5
            ),
        )
        assert res_hk1["clusters"], f"Expected valid plans for {pid} HK 1"

    # 5. 4-year controls clamp target_semester=10 safely down to 8
    for pid_4yr in (
        "cse__khoa_hoc_may_tinh__2024",
        "ck__ky_thuat_co_khi__2024",
        "xd__kien_truc__2024",
    ):
        ws_clamped = build_demo_workspace_for_program(pid_4yr, target_semester=10)
        assert ws_clamped.target_semester == 8
        res_4yr = solve_interactive(
            ws_clamped,
            InteractiveFilter(
                min_credits=6, max_credits=18, allowed_prefixes=("L",), max_workload=5
            ),
        )
        assert res_4yr["clusters"]
        assert res_4yr["requirements_audit"]["profile"]["academic_year"] == 4
        assert res_4yr["student_profile"]["progress_summary"]["total_terms"] == 8


def test_l4_live_mybk_scan_enrichment_and_finalize_five_year_vs_four_year() -> None:
    """L4: K2021 PFIEV & Song ngành students at HK251/HK252 infer HK 9/10; K2021 CSE stays HK 8."""
    cases = (
        (
            "Kỹ thuật Hàng không - PFIEV (2021)",
            "VP21HK01",
            "VP",
            163,
            {
                "TR5001": WorkspaceCourse(
                    code="TR5001", name="ĐACN HK9", credits=3, mandatory_term=9
                )
            },
            10,
            9,
            10,
        ),
        (
            "Song ngành Kỹ thuật Điện - Kỹ thuật Điện tử Viễn thông (2021)",
            "DD21SN01",
            "K",
            163,
            {
                "EE4113": WorkspaceCourse(
                    code="EE4113", name="ĐACN Song ngành", credits=3, mandatory_term=9
                )
            },
            10,
            9,
            10,
        ),
        (
            "Khoa học Máy tính (2021)",
            "MT21KH01",
            "L",
            128,
            {
                "CO4029": WorkspaceCourse(
                    code="CO4029", name="ĐATN KHMT", credits=4, mandatory_term=8
                )
            },
            8,
            8,
            8,
        ),
    )

    for (
        prog_name,
        s_class,
        prefix,
        total_req,
        courses_dict,
        exp_total_terms,
        exp_251,
        exp_252,
    ) in cases:
        ctdt_data: dict[str, Any] = {
            "program_name": prog_name,
            "student_class": s_class,
            "earned_credits": 125 if exp_total_terms == 10 else 108,
            "total_credits_required": total_req,
            "gpa_4": 3.3,
            "gpa_10": 8.0,
            "courses": dict(courses_dict),
            "grades": {},
        }
        tkb_251: dict[str, Any] = {
            "active_term": "HK242",
            "student_class": s_class,
            "active": [],
            "active_courses": {},
            "detected_prefix": prefix,
            "tkb_rows": [],
        }
        enriched = _prepare_course_enrichment(
            ctdt_data=ctdt_data,
            tkb_data=tkb_251,
            registered_d1={},
            enrichment={},
        )
        assert enriched["program_total_terms"] == exp_total_terms

        ws_251 = _finalize_workspace_from_scan(
            ctdt_data=ctdt_data,
            tkb_data=tkb_251,
            enriched=enriched,
            registered_d1={},
            all_sections=[],
            to_fetch_count=0,
            term_code="HK251",
            dot_dk_name="HK251 · Đợt 1",
            available_dots=("HK251 · Đợt 1",),
            dot_start="",
            dot_end="",
            dot_is_open=True,
            dot_status_note="",
            prog=ScanProgress(allowed_requests=3),
            audit_mode="live_http",
        )
        assert ws_251.target_semester == exp_251

        tkb_252 = {**tkb_251, "active_term": "HK251"}
        ws_252 = _finalize_workspace_from_scan(
            ctdt_data=ctdt_data,
            tkb_data=tkb_252,
            enriched=enriched,
            registered_d1={},
            all_sections=[],
            to_fetch_count=0,
            term_code="HK252",
            dot_dk_name="HK252 · Đợt 1",
            available_dots=("HK252 · Đợt 1",),
            dot_start="",
            dot_end="",
            dot_is_open=True,
            dot_status_note="",
            prog=ScanProgress(allowed_requests=3),
            audit_mode="live_http",
        )
        assert ws_252.target_semester == exp_252


def test_l5_http_api_five_year_horizon_and_cloud_zero_session_contract(tmp_path: Path) -> None:
    """L5: /api/catalog/programs total_terms (0 cloud sessions), /api/workspace/load 1..12, /api/state target_semester."""
    # Schema DTO boundary checks
    req_9 = WorkspaceLoadRequest.model_validate(
        {"source": "program_demo", "program_id": "vp__hang_khong__2024", "target_semester": 9}
    )
    assert req_9.target_semester == 9
    req_12 = WorkspaceLoadRequest.model_validate(
        {"source": "program_demo", "program_id": "vp__hang_khong__2024", "target_semester": 12}
    )
    assert req_12.target_semester == 12
    for invalid_sem in (0, 13):
        with pytest.raises(ValidationError):
            WorkspaceLoadRequest.model_validate(
                {
                    "source": "program_demo",
                    "program_id": "vp__hang_khong__2024",
                    "target_semester": invalid_sem,
                }
            )

    # 1. Cloud mode: GET /api/catalog/programs emits total_terms with 0 cloud sessions & 0 Set-Cookie
    cloud_server, _ = webapp.create_server(
        host="127.0.0.1", port=0, root_dir=tmp_path / "cloud", cloud_mode=True
    )
    cloud_port = cloud_server.server_address[1]
    cloud_th = threading.Thread(target=cloud_server.serve_forever, daemon=True)
    cloud_th.start()
    try:
        conn = HTTPConnection("127.0.0.1", cloud_port, timeout=5)
        try:
            conn.request("GET", "/api/catalog/programs")
            resp = conn.getresponse()
            hdrs = {k.lower(): v for k, v in resp.getheaders()}
            body = json.loads(resp.read().decode("utf-8"))
        finally:
            conn.close()
        assert resp.status == 200
        assert "set-cookie" not in hdrs
        assert body["ok"] is True

        terms_map: dict[str, int] = {
            coh["program_id"]: coh["total_terms"]
            for fac in body["faculties"]
            for maj in fac["majors"]
            for coh in maj["cohorts"]
        }
        assert len(terms_map) == 318
        assert terms_map["vp__hang_khong__2024"] == 10
        assert terms_map["ee__song_nganh_ky_thuat_dien_ky_thuat_dien_tu_vien_thong__2023"] == 10
        assert terms_map["gt__song_nganh_ky_thuat_tau_thuy_hang_khong__2024"] == 10
        assert terms_map["cse__khoa_hoc_may_tinh__2024"] == 8
        assert terms_map["ck__ky_thuat_co_khi__2024"] == 8
        assert terms_map["xd__kien_truc__2024"] == 8

        with urlopen(f"http://127.0.0.1:{cloud_port}/health", timeout=5) as hresp:
            health = json.loads(hresp.read().decode("utf-8"))
        assert health["active_sessions"] == 0
    finally:
        cloud_server.shutdown()
        cloud_th.join()
        cloud_server.server_close()

    # 2. Local mode: POST /api/workspace/load & GET /api/state target_semester contracts
    server, state = webapp.create_server(host="127.0.0.1", port=0, root_dir=tmp_path / "local")
    base = f"http://127.0.0.1:{server.server_address[1]}"
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:
        csrf = state.csrf_token

        def _post_load(payload: dict[str, Any]) -> dict[str, Any]:
            req = Request(
                f"{base}/api/workspace/load",
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
                method="POST",
            )
            with urlopen(req, timeout=10) as resp:
                assert resp.status == 200
                return json.loads(resp.read().decode("utf-8"))

        def _get_state() -> dict[str, Any]:
            with urlopen(f"{base}/api/state", timeout=5) as resp:
                assert resp.status == 200
                return json.loads(resp.read().decode("utf-8"))

        # PFIEV accepts HK 9 & HK 10 cleanly and reflects target_semester in /api/state workspace_meta
        for sem in (9, 10):
            loaded = _post_load(
                {
                    "source": "program_demo",
                    "program_id": "vp__hang_khong__2024",
                    "target_semester": sem,
                }
            )
            assert loaded["ok"] is True
            st = _get_state()
            assert st["workspace_meta"]["target_semester"] == sem

        # 4-year programs accept request (HTTP 200) and clamp target_semester down to 8
        for pid_4yr in ("cse__khoa_hoc_may_tinh__2024", "xd__kien_truc__2024"):
            loaded_4yr = _post_load(
                {
                    "source": "program_demo",
                    "program_id": pid_4yr,
                    "target_semester": 10,
                }
            )
            assert loaded_4yr["ok"] is True
            st_4yr = _get_state()
            assert st_4yr["workspace_meta"]["target_semester"] == 8

        # Out-of-bounds target_semester (0 and 13) rejected by API
        for bad_sem in (0, 13):
            req_bad = Request(
                f"{base}/api/workspace/load",
                data=json.dumps(
                    {
                        "source": "program_demo",
                        "program_id": "vp__hang_khong__2024",
                        "target_semester": bad_sem,
                    }
                ).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
                method="POST",
            )
            with pytest.raises(HTTPError) as exc_bad:
                urlopen(req_bad, timeout=5)
            assert exc_bad.value.code in (400, 422)
    finally:
        server.shutdown()
        th.join()
        server.server_close()


def test_web_docs_design_userscript_and_changelog_five_year_contracts() -> None:
    """Web/Docs/DESIGN/Userscript/Changelog contracts for 5-year horizon and structural integrity."""
    explorer_js = (WEB_DIR / "js" / "08_events_and_program_explorer.js").read_text(encoding="utf-8")
    app_js = (WEB_DIR / "app.js").read_text(encoding="utf-8")
    index_html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
    docs_html = (WEB_DIR / "docs.html").read_text(encoding="utf-8")
    userscript = (WEB_DIR / "bkplan-dkmh-highlighter.user.js").read_text(encoding="utf-8")
    design_md = (REPO_ROOT / "DESIGN.md").read_text(encoding="utf-8")
    changelog = json.loads((WEB_DIR / "changelog.json").read_text(encoding="utf-8"))

    # 1. Explorer JS functions present & synced in app.js
    for sym in (
        "function normalizeCatalogTotalTerms(",
        "function renderCatalogSemesterOptions(",
        "function suggestedSemesterForCohortYear(",
    ):
        assert sym in explorer_js, f"Missing {sym} in 08_events_and_program_explorer.js"
        assert sym in app_js, f"Missing {sym} in bundled app.js"

    # Execute Node VM behavioral checks on real bundled app.js helpers
    node_check = r"""
const fs = require("fs");
const vm = require("vm");
const src = fs.readFileSync(process.argv[1], "utf8");
const start = src.indexOf("function normalizeCatalogTotalTerms(");
const end = src.indexOf("function applySuggestedSemesterForCohort(");
if (start < 0 || end < 0 || end <= start) throw new Error("Helper slice not found");
const semSel = {
  value: "9",
  innerHTML: "",
  options: [],
};
const sandbox = {
  $: (id) => (id === "selCatalogSemester" ? semSel : null),
  Math, Number, String, Array,
};
vm.createContext(sandbox);
vm.runInContext(
  src.slice(start, end) +
    "\nglobalThis.__h = { normalizeCatalogTotalTerms, renderCatalogSemesterOptions, suggestedSemesterForCohortYear };",
  sandbox
);
const h = sandbox.__h;
if (h.normalizeCatalogTotalTerms({ total_terms: 10 }) !== 10) throw new Error("10-term norm failed");
if (h.normalizeCatalogTotalTerms({}) !== 8) throw new Error("default 8-term norm failed");
if (h.normalizeCatalogTotalTerms({ total_terms: 99 }) !== 12) throw new Error("12-term clamp failed");

h.renderCatalogSemesterOptions(10);
if (!semSel.innerHTML.includes('value="9">HK 9 (Năm 5 · Kỳ 1)</option>')) throw new Error("HK 9 option missing");
if (!semSel.innerHTML.includes('value="10">HK 10 (Năm 5 · Kỳ 2)</option>')) throw new Error("HK 10 option missing");
if (semSel.value !== "9") throw new Error("HK 9 preservation failed: " + semSel.value);

// Switching from 5-year HK 10 to 4-year clamps down to "8"
semSel.value = "10";
h.renderCatalogSemesterOptions(8);
if (semSel.value !== "8") throw new Error("5yr->4yr clamp failed: " + semSel.value);
if (semSel.innerHTML.includes('value="9"')) throw new Error("HK 9 leaked into 4yr select");

// Suggested semesters for 5-year vs 4-year cohorts
if (h.suggestedSemesterForCohortYear(2021, 10) !== 9) throw new Error("K2021 5yr suggestion != 9");
if (h.suggestedSemesterForCohortYear(2022, 10) !== 8) throw new Error("K2022 5yr suggestion != 8");
if (h.suggestedSemesterForCohortYear(2021, 8) !== 7) throw new Error("K2021 4yr suggestion != 7");
"""
    proc = subprocess.run(
        ["node", "-e", node_check, str(WEB_DIR / "app.js")],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Node catalog explorer check failed: {proc.stderr}"

    # 2. Identical ?v= across all 3 static assets in index.html
    m_css = re.search(r"/static/styles\.css\?v=([A-Za-z0-9._-]+)", index_html)
    m_sfx = re.search(r"/static/sfx\.js\?v=([A-Za-z0-9._-]+)", index_html)
    m_app = re.search(r"/static/app\.js\?v=([A-Za-z0-9._-]+)", index_html)
    assert m_css and m_sfx and m_app
    assert m_css.group(1) == m_sfx.group(1) == m_app.group(1)

    # 3. Userscript version 1.2.7 synced & exactly one .click( inside safeReadOnlyInteract
    m_meta_ver = re.search(r"@version\s+(\S+)", userscript)
    m_script_ver = re.search(r'SCRIPT_VERSION\s*=\s*["\']([^"\']+)["\']', userscript)
    m_expected_ver = re.search(r'TM_EXPECTED_VERSION\s*=\s*["\']([^"\']+)["\']', app_js)
    assert m_meta_ver and m_script_ver and m_expected_ver
    assert m_meta_ver.group(1) == m_script_ver.group(1) == m_expected_ver.group(1) == "1.2.7"
    assert userscript.count(".click(") == 1

    # 4. DESIGN.md has 0 dead slash-paths (every file-like path exists relative to repo root)
    dead_paths: list[str] = []
    for m in re.finditer(
        r"`([A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)+\.(?:py|js|json|html|css|md))`", design_md
    ):
        rel_path = m.group(1)
        if not (REPO_ROOT / rel_path).exists():
            dead_paths.append(rel_path)
    assert dead_paths == [], f"Dead file slash-paths in DESIGN.md: {dead_paths}"
    assert "PFIEV/Kiến trúc" not in docs_html
    assert "PFIEV / Song ngành (10 HK)" in docs_html

    # 5. changelog.json preserves the 5-year horizon entry and keeps newest-first +07:00 timestamps
    newest = changelog[0]
    assert newest["deployed_at"].endswith("+07:00")
    datetime.fromisoformat(newest["deployed_at"])
    five_yr_entry = next(
        (
            e
            for e in changelog
            if "5 năm" in str(e.get("title", "")).lower()
            and "pfiev" in str(e.get("title", "")).lower()
        ),
        None,
    )
    assert five_yr_entry is not None
    assert five_yr_entry["updates_tm_script"] is False
    assert five_yr_entry["deployed_at"].endswith("+07:00")
    datetime.fromisoformat(five_yr_entry["deployed_at"])
    assert len(five_yr_entry.get("bullets", [])) >= 3

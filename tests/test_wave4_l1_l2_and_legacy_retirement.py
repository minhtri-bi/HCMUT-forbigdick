"""Wave 4.3 regression tests: L0-L4 calendar split, L1 decomposition, neutral defaults & legacy retirement."""

from __future__ import annotations

import ast
import importlib
import tomllib
from pathlib import Path

import pytest
from typer.testing import CliRunner

from hcmut_planner import cli as cli_mod
from hcmut_planner import webapp
from hcmut_planner.app import server as app_server
from hcmut_planner.catalog.store import get_program_by_id
from hcmut_planner.domain import text as domain_text
from hcmut_planner.domain.calendar_math import (
    date_of_index,
    parse_semester_number,
    parse_week_pipe_string,
    period_to_hm,
    resolve_start_monday_utc,
)
from hcmut_planner.domain.models import (
    InteractiveFilter,
    TkbCalendarRow,
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
    WorkspaceSlot,
)
from hcmut_planner.mybk.tkb_paste_parser import (
    extract_tkb_rows_from_json,
    parse_bkalendar_paste,
    parse_tkb_rows_from_tables,
)
from hcmut_planner.planner.calendar_ics import (
    build_calendar_export_bundle,
    format_ical_calendar,
    rows_from_selected_plan,
)
from hcmut_planner.planner.eligibility import build_workspace_from_d2_capture
from hcmut_planner.planner.solver import solve_interactive
from hcmut_planner.rules import (
    academic as academic_mod,
)
from hcmut_planner.rules import (
    quotas as quotas_mod,
)
from hcmut_planner.rules import (
    registration_profile as reg_profile_mod,
)
from hcmut_planner.rules import (
    roadmap as roadmap_mod,
)
from hcmut_planner.rules import (
    standing as standing_mod,
)
from hcmut_planner.rules.academic import (
    compute_canonical_block_quotas,
    evaluate_curriculum_health,
    evaluate_standing,
    infer_student_registration_profile,
)
from hcmut_planner.rules.tracks import resolve_student_track_profile
from hcmut_planner.rules.zero_credit import audit_student_requirements

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_ROOT = REPO_ROOT / "src" / "hcmut_planner"


def _max_ast_nesting(func_node: ast.AST) -> int:
    """Return maximum nested control-flow block depth inside a function AST."""
    branch_types = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.Try, ast.With, ast.Match)

    def _walk(node: ast.AST, depth: int) -> int:
        best = depth
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            next_depth = depth + 1 if isinstance(child, branch_types) else depth
            best = max(best, _walk(child, next_depth))
        return best

    return _walk(func_node, 0)


# ---------------------------------------------------------------------------
# 1. Calendar export 6-layer split (L0 calendar_math, L3 calendar_ics, L4 tkb_paste_parser)
# ---------------------------------------------------------------------------


def test_calendar_layer_split_rollover_ics_and_tkb_paste_parser() -> None:
    """Verify L0 ISO week rollover, L3 ICS + EXDATE generation, and L4 MyBK TKB paste parsing."""
    # L0 domain/calendar_math.py: HK1 rollover across 53-week year (2026) & period bounds
    assert parse_semester_number("20261") == 261
    assert parse_semester_number("HK262") == 262
    assert period_to_hm(2, 4) == ((7, 0), (9, 50))
    assert parse_week_pipe_string("--|35|36|--|38|") == (None, 35, 36, None, 38)
    hk1_sample_row = TkbCalendarRow(
        semester="20261",
        code="CO2039",
        name="Lập trình nâng cao",
        group="L01",
        weekday=2,
        start_hm=(7, 0),
        end_hm=(9, 50),
        room="H6-201",
        campus="CS2",
        weeks=(35, 36, 38, 1, 2),
    )
    start_hk1 = resolve_start_monday_utc(261, (hk1_sample_row,))
    assert start_hk1.weekday() == 0
    assert date_of_index(0, (7, 0), start_hk1, 2).weekday() == 0

    # L4 mybk/tkb_paste_parser.py: parse authentic 12-col MyBK 2024+ tabular paste + JSON + HTML table rows
    paste = (
        "Học kỳ\tMã MH\tTên môn học\tTín chỉ\tTC HP\tNhóm-Tổ\tThứ\tTiết\tGiờ học\tPhòng\tCơ sở\tTuần học\n"
        "20262\tCO2039\tLập trình nâng cao\t3\t3\tL01\t2\t2-4\t07:00 - 09:50\tH6-201\tCS2\t--|--|3|4|--|6|\n"
        "20262\tEE2003\tTrường điện từ\t3\t3\tCC01\t4\t7-9\t12:00 - 14:50\tB1-204\tCS1\t--|--|3|4|--|6|\n"
    )
    sem_num, rows = parse_bkalendar_paste(paste, semester_hint="262")
    assert sem_num == 262
    assert len(rows) == 2
    assert {r.code for r in rows} == {"CO2039", "EE2003"}
    assert any(r.campus == "CS1" and r.code == "EE2003" for r in rows)

    json_rows = extract_tkb_rows_from_json(
        [
            [
                {
                    "maMonHoc": "ME2001",
                    "tenMonHoc": "Cơ học kỹ thuật",
                    "nhomLop": "L02",
                    "thu": 5,
                    "tietHoc": "2-4",
                    "phong": "C4-101",
                    "coSo": "CS1",
                    "tuanHoc": "--|3|4|5|",
                }
            ]
        ],
        active_term_hint="20262",
    )
    assert len(json_rows) == 1 and json_rows[0].code == "ME2001"

    table_rows = parse_tkb_rows_from_tables(
        "Học kỳ 262",
        [
            [
                ["Mã MH", "Tên môn học", "Nhóm", "Thứ", "Tiết", "Phòng", "CS", "Tuần học"],
                ["CH2003", "Hóa lý", "L01", "3", "2-4", "B2-102", "CS1", "--|3|4|--|6|"],
            ]
        ],
        semester_hint="262",
    )
    assert len(table_rows) == 1 and table_rows[0].code == "CH2003"

    # L3 planner/calendar_ics.py: bundle + RFC5545 EXDATE for holiday gap week 5
    bundle = build_calendar_export_bundle(rows=rows, semester=262)
    assert bundle["event_count"] == 2
    assert bundle["excluded_holiday_weeks"] >= 1
    ics_text = format_ical_calendar(bundle["events"]).decode("utf-8")
    assert "BEGIN:VCALENDAR" in ics_text
    assert "EXDATE;TZID=Asia/Ho_Chi_Minh:" in ics_text
    assert "CO2039" in ics_text and "EE2003" in ics_text

    # rows_from_selected_plan handles plans with and without explicit week lists
    plan_rows = rows_from_selected_plan(
        {
            "day_schedule": {
                "2": [
                    {
                        "code": "IM1013",
                        "name": "Kinh tế học Đại cương",
                        "group": "L01",
                        "start": 2,
                        "end": 4,
                        "room": "H1-201",
                        "campus": "CS2",
                        "week_list": [3, 4, 6],
                    }
                ]
            }
        },
        term="HK262",
    )
    assert len(plan_rows) == 1
    assert isinstance(plan_rows[0], TkbCalendarRow)
    assert plan_rows[0].code == "IM1013"


# ---------------------------------------------------------------------------
# 2. L1 rules/academic.py decomposition & multi-faculty parity
# ---------------------------------------------------------------------------


def test_rules_academic_split_reexport_identity_and_multifaculty_parity() -> None:
    """Verify academic.py re-exports match submodules identically and work across 6 HCMUT faculties."""
    assert academic_mod.evaluate_standing is standing_mod.evaluate_standing
    assert academic_mod.check_tctl_gate_with_tag is standing_mod.check_tctl_gate_with_tag
    assert academic_mod.reconcile_earned_credits is standing_mod.reconcile_earned_credits
    assert academic_mod.compute_canonical_block_quotas is quotas_mod.compute_canonical_block_quotas
    assert (
        academic_mod.infer_student_registration_profile
        is reg_profile_mod.infer_student_registration_profile
    )
    assert academic_mod.evaluate_curriculum_health is roadmap_mod.evaluate_curriculum_health
    assert academic_mod.infer_program_total_terms is roadmap_mod.infer_program_total_terms

    # Spot-check canonical quotas across 6 representative HCMUT faculties/tracks
    sample_program_ids = (
        "cse__khoa_hoc_may_tinh__2024",
        "ee__ky_thuat_dien__2024",
        "ck__ky_thuat_co_khi__2024",
        "im__quan_ly_cong_nghiep__2024",
        "vp__co_dien_tu_pfiev__2024",
        "tt__ky_thuat_dien_dien_tu_chuong_trinh_tien_tien__2024",
    )
    checked = 0
    for pid in sample_program_ids:
        prog = get_program_by_id(pid)
        if prog is None:
            continue
        checked += 1
        quotas = compute_canonical_block_quotas(prog, {})
        assert isinstance(quotas, dict)
        standing = evaluate_standing(earned_credits=60, active_credits=15)
        assert standing.projected_tctl == 75
        health = evaluate_curriculum_health(
            prog,
            {},
            earned_codes=set(),
            active_codes=set(),
            planned_codes=set(),
            standing=standing,
            target_semester=4,
        )
        assert "blocks" in health and isinstance(health["blocks"], list)
    assert checked >= 4


# ---------------------------------------------------------------------------
# 3. rules/tracks.py flattened nesting & all 8 HCMUT tracks coverage
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("student_class", "program_name", "detected_prefix", "expected_track", "expected_pe"),
    [
        ("MT24KH01", "Khoa học Máy tính", "L", "CQ", "L"),
        ("MT24KHTN01", "Khoa học Máy tính (CNTN)", "TN", "CNTN", "L"),
        ("DD24CC01", "Kỹ thuật Điện (CTTA)", "CC", "CTTA", "CC"),
        ("MT24NB01", "Khoa học Máy tính (ĐHNB)", "A", "DHNB", "CC"),
        ("DD24TT01", "Kỹ thuật Điện (CTTT)", "TT", "CTTT", "CC"),
        ("CK24DT01", "Kỹ thuật Cơ khí (CTQT)", "DT", "CTQT", "CC"),
        ("VP24CD01", "Cơ điện tử (PFIEV)", "VP", "PFIEV", "CC"),
        ("MT24SN01", "Khoa học Máy tính - Song ngành", "L", "SN", "L"),
    ],
)
def test_tracks_resolve_all_eight_tracks_and_flattened_nesting(
    student_class: str,
    program_name: str,
    detected_prefix: str,
    expected_track: str,
    expected_pe: str,
) -> None:
    """All 8 HCMUT tracks resolve cleanly and resolve_student_track_profile stays flat."""
    prof = resolve_student_track_profile(
        student_class=student_class,
        program_name=program_name,
        detected_prefix=detected_prefix,
        cohort_year=2024,
    )
    assert prof.track == expected_track
    assert prof.expected_pe_prefix == expected_pe
    assert prof.cohort_year == 2024


def test_tracks_ast_nesting_depth_is_flattened() -> None:
    """Confirm resolve_student_track_profile no longer has deep 15-level nesting."""
    tree = ast.parse((SRC_ROOT / "rules" / "tracks.py").read_text(encoding="utf-8"))
    fn = next(
        n
        for n in tree.body
        if isinstance(n, ast.FunctionDef) and n.name == "resolve_student_track_profile"
    )
    assert _max_ast_nesting(fn) <= 5


# ---------------------------------------------------------------------------
# 4. rules/zero_credit.py declarative bucket/milestone evaluation across tracks
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("track_cls", "prog_name", "cohort", "prefix", "expected_buckets_present"),
    [
        ("MT24KH01", "Khoa học Máy tính", 2024, "L", {"pe", "defense", "shcd"}),
        ("DD24CC01", "Kỹ thuật Điện (CTTA)", 2024, "CC", {"pe", "defense", "sp_oisp"}),
        ("DD25CC01", "Kỹ thuật Điện (CTTA)", 2025, "CC", {"pe", "defense", "sk_skills"}),
        ("MT25NB01", "Khoa học Máy tính (ĐHNB)", 2025, "A", {"pe", "jp_lang", "jp_culture"}),
        ("MT24KHTN01", "Khoa học Máy tính (CNTN)", 2024, "TN", {"pe", "defense", "cntn_d3"}),
    ],
)
def test_zero_credit_declarative_audit_across_tracks_and_cohorts(
    track_cls: str,
    prog_name: str,
    cohort: int,
    prefix: str,
    expected_buckets_present: set[str],
) -> None:
    """Declarative bucket & milestone evaluators produce stable schemas across tracks & cohorts."""
    profile = resolve_student_track_profile(
        student_class=track_cls,
        program_name=prog_name,
        detected_prefix=prefix,
        cohort_year=cohort,
    )
    audit = audit_student_requirements(
        profile=profile,
        courses_by_code={
            "PE1003": WorkspaceCourse(code="PE1003", name="Bóng đá (Học phần 1)", credits=0),
            "MI1003": WorkspaceCourse(code="MI1003", name="Giáo dục quốc phòng", credits=0),
            "SA0001": WorkspaceCourse(code="SA0001", name="Sinh hoạt công dân đầu khóa", credits=0),
        },
        earned_codes={"PE1003"},
        active_codes=set(),
        d1_codes=set(),
    )
    assert "buckets" in audit and "milestones" in audit
    applicable_ids = {b["id"] for b in audit["buckets"] if b.get("applicable")}
    assert expected_buckets_present <= applicable_ids
    assert len(audit["milestones"]) >= 5


# ---------------------------------------------------------------------------
# 5. Neutral "" / () defaults in domain/models.py (zero legacy ĐHNB "A" bias)
# ---------------------------------------------------------------------------


def test_neutral_prefix_defaults_remove_legacy_dhnb_bias() -> None:
    """WorkspaceData & InteractiveFilter default to neutral '' / () without breaking real ĐHNB."""
    ws_empty = WorkspaceData()
    assert ws_empty.detected_prefix == ""
    flt_empty = InteractiveFilter()
    assert flt_empty.allowed_prefixes == ()

    ws_d2 = build_workspace_from_d2_capture(
        {},
        catalog_enrichment={},
        grades=[],
        active=[],
        registered_d1={},
        earned_credits=0,
    )
    assert ws_d2.detected_prefix == ""

    # Neutral workspace must not default registration profile to "A"
    standing_neutral = evaluate_standing(earned_credits=0, active_credits=0)
    reg_neutral = infer_student_registration_profile(
        program=None,
        courses_by_code={},
        assessments={},
        standing=standing_neutral,
        curriculum_health={},
        earned_codes=set(),
        active_codes=set(),
        failed_codes=set(),
        improvable={},
        registered_d1={},
        section_groups=(),
        detected_prefix=ws_empty.detected_prefix,
    )
    assert reg_neutral["class_detection"]["recommended_prefixes"] == []

    # Solving a CQ (L01) or CTTA (CC01) workspace with default InteractiveFilter() includes them
    for code, grp in (("ZZ2001", "L01"), ("ZZ2002", "CC01")):
        ws = WorkspaceData(
            term="HK262",
            target_semester=4,
            earned_credits=45,
            courses=(WorkspaceCourse(code=code, name=code, credits=3),),
            sections=(
                WorkspaceSection(
                    code=code,
                    group=grp,
                    registered=10,
                    capacity=40,
                    slots=(WorkspaceSlot(day=2, start=2, end=4, room="H6-201", campus="CS2"),),
                ),
            ),
        )
        res = solve_interactive(ws, InteractiveFilter(min_credits=3, max_credits=6))
        assert res["status"] == "OPTIMAL"
        assert res["clusters"], f"Default filter wrongly excluded {grp} section"
        assert res["clusters"][0]["added_courses"][0]["code"] == code

    # Authentic ĐHNB student with detected_prefix="A" still resolves DHNB cleanly
    reg_dhnb = infer_student_registration_profile(
        program=None,
        courses_by_code={},
        assessments={},
        standing=standing_neutral,
        curriculum_health={},
        earned_codes=set(),
        active_codes=set(),
        failed_codes=set(),
        improvable={},
        registered_d1={},
        section_groups=("A01",),
        student_class="MT24NB01",
        detected_prefix="A",
    )
    assert reg_dhnb["class_detection"]["recommended_prefixes"] == ["A"]


# ---------------------------------------------------------------------------
# 6. Legacy Snapshot, facade_override & root shim retirement + preserved entrypoints
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "retired_mod",
    [
        "hcmut_planner.solver",
        "hcmut_planner.engine",
        "hcmut_planner.browser",
        "hcmut_planner.assemble",
        "hcmut_planner.exporter",
        "hcmut_planner.tables",
        "hcmut_planner.catalog.legacy_reader",
        "hcmut_planner.calendar_export",
        "hcmut_planner.curriculum_catalog",
        "hcmut_planner.gpa_engine",
        "hcmut_planner.hcmut_rules",
        "hcmut_planner.models",
        "hcmut_planner.mybk_monitor",
        "hcmut_planner.mybk_scanner",
        "hcmut_planner.planner_advanced",
        "hcmut_planner.requirements_engine",
        "hcmut_planner.tctd_engine",
    ],
)
def test_retired_legacy_and_root_shim_modules_are_removed(retired_mod: str) -> None:
    """All 17 retired legacy Snapshot and root compatibility shim modules cannot be imported."""
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module(retired_mod)


def test_facade_override_deleted_and_live_entrypoints_preserved() -> None:
    """facade_override is gone; live web/lemmecum/webapp/demo entrypoints stay intact."""
    assert not hasattr(domain_text, "facade_override")

    # Thin webapp.py exports match app.server directly
    assert webapp.create_server is app_server.create_server
    assert webapp.make_handler is app_server.make_handler
    assert webapp.run_web_server is app_server.run_web_server

    # CLI preserves web + quick_web (lemmecum), and retires legacy Snapshot subcommands
    runner = CliRunner()
    res_help = runner.invoke(cli_mod.app, ["--help"])
    assert res_help.exit_code == 0
    assert "web" in res_help.output
    assert callable(cli_mod.quick_web)

    # Packaging & user-facing launchers intact
    pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    scripts = pyproject["project"]["scripts"]
    assert scripts["hcmut-plan"] == "hcmut_planner.cli:app"
    assert scripts["lemmecum"] == "hcmut_planner.cli:quick_web"
    assert (REPO_ROOT / "lemmecum.cmd").is_file()
    assert (REPO_ROOT / "Chay-Lich-Bach-Khoa.bat").is_file()
    assert (REPO_ROOT / ".github" / "workflows" / "release.yml").is_file()
    assert (SRC_ROOT / "demo.json").is_file()

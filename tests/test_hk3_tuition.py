from __future__ import annotations

import pytest

from hcmut_planner.domain.models import (
    Grade,
    TkbCalendarRow,
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
    WorkspaceSlot,
)
from hcmut_planner.domain.schedule import Campus
from hcmut_planner.rules.tuition import quote_tuition, section_fee, tuition_policy_id

ME = WorkspaceCourse(code="ME2031", name="Cơ học máy", credits=3)
EE = WorkspaceCourse(code="EE2033", name="Mạch điện", credits=3)


def workspace(program="CQ", **attrs):
    return WorkspaceData(term="HK263", billing_program=program, **attrs)


def section(course=ME, campus: Campus = "CS1", group="L01", **attrs):
    slot = WorkspaceSlot(day=2, start=1, end=3, campus=campus)
    return WorkspaceSection(code=course.code, group=group, slots=(slot,), **attrs)


def tkb_row(term, group, credits):
    return TkbCalendarRow(
        semester=term,
        code=ME.code,
        name=ME.name,
        group=group,
        billable_credits=credits,
        weekday=2,
        start_hm=(7, 0),
        end_hm=(9, 0),
    )


@pytest.mark.parametrize(
    ("program", "campus", "kind", "rate"),
    [
        ("CQ", "CS1", "lecture", 1_670_000),
        ("CQ", "CS2", "Lý thuyết", 1_300_000),
        ("CQ", "ONLINE", "", 1_300_000),
        ("CQ", "UNKNOWN", "trực tuyến", 1_300_000),
        ("CQ", "CS1", "Thí nghiệm", 1_300_000),
        ("CQ", "CS1", "workshop", 1_300_000),
        ("CTTA", "CS2", "lab", 3_370_000),
        ("CTTT", "CS1", "lecture", 3_370_000),
        ("CTQT", "UNKNOWN", "", 3_370_000),
        ("CTNB", "CS1", "lecture", 2_270_000),
        ("CTHNB", "CS2", "project", 2_270_000),
        ("VLVH", "CS1", "lecture", 1_690_000),
        ("ĐTTXa", "CS2", "lecture", 1_410_000),
        ("VLVH", "CS1", "Luận văn tốt nghiệp", 1_410_000),
    ],
)
def test_audit_rates_apply_to_offering_not_group_prefix(program, campus, kind, rate):
    item = section_fee(workspace(program), ME, section(campus=campus, offering_type=kind))
    assert (item.billable_credits, item.lower_bound, item.upper_bound) == (3, 3 * rate, 3 * rate)


def test_group_program_and_tc_hp_override_student_defaults_not_academic_or_earned_credits():
    ws = workspace(grades=(Grade(code=ME.code, letter="B"),))
    cheap = section_fee(ws, ME, section(campus="CS2", subgroup="L02"))
    dear = section_fee(ws, ME, section(billing_program="CTTA", billable_credits=2))
    assert (cheap.group, cheap.upper_bound) == ("L01/L02", 3_900_000)
    assert (dear.billable_credits, dear.upper_bound) == (2, 6_740_000)
    assert ME.credits == 3


@pytest.mark.parametrize(
    ("metadata", "amount"),
    [
        ({"program_name": "Điện (Chương trình định hướng Nhật Bản)"}, 6_810_000),
        ({"program_name": "Kỹ thuật hóa học - Chương trình tiêu chuẩn"}, 5_010_000),
        ({"program_code": "CTTA"}, 10_110_000),
        ({"program_id": "ck__co_khi__2026", "detected_prefix": "CC"}, None),
        ({"program_name": "Chương trình tiên tiến", "program_code": "CQ"}, None),
        ({"program_name": "Cao học CTTA"}, None),
        ({"program_name": "Kỹ sư chất lượng cao Việt-Pháp"}, None),
    ],
)
def test_only_clear_undergraduate_billing_metadata_is_evidence(metadata, amount):
    assert section_fee(workspace("", **metadata), ME, section(group="CC01")).upper_bound == amount


@pytest.mark.parametrize(
    ("groups", "bounds"),
    [
        (("N1--",), (5_010_000, 5_010_000)),
        (("N2--",), (3_900_000, 3_900_000)),
        (("N12-",), (3_900_000, 5_010_000)),
        (("N21-",), (3_900_000, 5_010_000)),
        (("N1--", "N2--"), (3_900_000, 5_010_000)),
        (("N2--", "N21X"), (3_900_000, 5_010_000)),
        ((), (3_900_000, 5_010_000)),
    ],
)
def test_demand_preserves_sites_and_fallbacks_without_making_a_timetable(groups, bounds):
    ws = workspace(demand_groups={ME.code: groups})
    item = section_fee(ws, ME, None)
    assert (item.lower_bound, item.upper_bound) == bounds
    assert all(label in item.group for label in groups)
    assert not ws.sections


@pytest.mark.parametrize(
    "term", ["HK253", "HK261", "HK262", "HK262_D3", "HK273", "HK3", "", "HK2630"]
)
def test_no_projection_into_unsupported_or_ambiguous_term(term):
    ws = WorkspaceData(term=term, billing_program="CQ")
    quote = quote_tuition(ws, [section_fee(ws, ME, section())])
    assert quote["status"] == "unknown" and quote["upper_bound"] is None
    assert quote["missing_codes"] == [ME.code]
    assert tuition_policy_id(term) != tuition_policy_id("20263") == tuition_policy_id("HK263")


def test_hk263_exact_row_only_and_conflicting_billable_credits_are_not_guessed():
    rows = (
        tkb_row("HK262", "L01/L02", 7),
        tkb_row("263", "L01/L03", 8),
        tkb_row("HK263", "L01/L02", 2),
    )
    guessed = ME.model_copy(update={"credits_estimated": True})
    group = section(subgroup="L02")
    assert section_fee(workspace(current_tkb_rows=rows), guessed, group).upper_bound == 3_340_000
    assert section_fee(workspace(current_tkb_rows=rows[:2]), guessed, group).upper_bound is None
    conflict = workspace(current_tkb_rows=(*rows, tkb_row("HK263", "L01_L02", 1)))
    assert section_fee(conflict, guessed, group).upper_bound is None


def test_internship_performed_in_summer_is_not_billed_twice():
    course = WorkspaceCourse(code="CI3001", name="Thực tập ngoài trường", credits=2)
    ws = workspace(active_term="HK262", active=(course.code,))
    previous = section_fee(ws, course, section(course))
    assert (previous.lower_bound, previous.upper_bound) == (0, 0)
    assert "HK262" in previous.reason
    assert section_fee(workspace(), course, section(course)).upper_bound is None
    assert (
        section_fee(ws, course, section(course, billing_term="HK263", campus="CS2")).upper_bound
        == 2_600_000
    )
    assert section_fee(ws, EE, section(EE, billing_term="HK273")).upper_bound is None


def test_proposal_remedial_english_and_seminar_do_not_use_academic_zero():
    proposal = WorkspaceCourse(code="CH4001", name="Đề cương luận văn", credits=0)
    english = WorkspaceCourse(code="LA0001", name="Anh văn theo nhu cầu 5A", credits=0)
    seminar = WorkspaceCourse(code="SP1041", name="Chuyên đề kỹ năng mềm cơ bản", credits=0)
    for ws, course, tc, amount in (
        (workspace(), proposal, 2, 2_600_000),
        (workspace("CTTA"), english, 1, 1_670_000),
        (workspace("CTTA"), seminar, None, 4_080_000),
    ):
        item = section_fee(ws, course, section(course))
        assert (item.billable_credits, item.lower_bound, item.upper_bound) == (tc, amount, amount)
    bad = section_fee(workspace(), proposal, section(proposal, billable_credits=0))
    assert bad.upper_bound is None and bad.reason


@pytest.mark.parametrize(
    ("code", "name"),
    [
        ("MI1003", "Giáo dục quốc phòng"),
        ("LA1051", "Tiếng Nhật 1 - Kỹ năng"),
        ("SA0002", "Sinh hoạt công dân"),
        ("SK1003", "Kỹ năng bổ trợ"),
    ],
)
def test_missing_special_fee_evidence_never_claims_free(code, name):
    course = WorkspaceCourse(code=code, name=name, credits=0)
    fee = section_fee(workspace("CTHNB"), course, section(course))
    assert fee.upper_bound is None and fee.reason


def test_pe_is_tentative_per_course_with_no_strict_budget_ceiling():
    pe = WorkspaceCourse(code="PE1003", name="Giáo dục thể chất 1", credits=0)
    item = section_fee(workspace(), pe, section(pe, campus="CS1", billable_credits=0))
    assert item.upper_bound is None and item.billable_credits is None
    assert "810.000" in item.reason and "phụ thu" in item.reason


def test_quote_keeps_exact_subtotal_and_never_budgets_missing_items_as_zero():
    ws = workspace(demand_groups={ME.code: ("N12-",)})
    ranged = section_fee(ws, ME, None)
    fixed = section_fee(ws, EE, section(EE, campus="CS2"))
    unknown = section_fee(ws, ME, section(billing_program="PFIEV"))
    quote = quote_tuition(ws, iter((ranged, fixed)))
    assert (quote["status"], quote["known_amount"], quote["lower_bound"], quote["upper_bound"]) == (
        "range",
        3_900_000,
        7_800_000,
        8_910_000,
    )
    assert quote["source_url"].startswith("https://hcmut.edu.vn/")
    assert quote["items"][0]["code"] == ME.code and not quote["missing_codes"]
    assert quote_tuition(ws, (fixed,))["status"] == "estimated"
    partial = quote_tuition(ws, (fixed, unknown))
    assert partial["status"] == "unknown" and partial["upper_bound"] is None
    assert partial["missing_codes"] == [ME.code] and partial["known_amount"] == 3_900_000


def test_venue_evidence_and_group_conflicts():
    ws = workspace()
    direct = WorkspaceSection(code=EE.code, group="A01", offering_type="Lớp trực tiếp tại Cơ sở 1")
    assert (
        section_fee(ws, EE, direct).upper_bound
        == section_fee(ws, EE, direct).lower_bound
        == 5_010_000
    )
    mixed = section(EE).model_copy(
        update={"slots": section(EE).slots + section(EE, campus="CS2").slots}
    )
    assert section_fee(ws, EE, mixed).upper_bound is None
    # "Project management" is a subject, not evidence that this group is a project.
    management = WorkspaceCourse(code="IM2011", name="Project management", credits=3)
    assert section_fee(ws, management, section(management)).upper_bound == 5_010_000


def test_conditional_fee_needs_actual_prior_attendance():
    culture = WorkspaceCourse(code="SP1043", name="Văn hóa Nhật", credits=0)
    for letter, expected in (("F", 3_780_000), ("MT", None), ("RT", None)):
        ws = workspace("CTHNB", grades=(Grade(code=culture.code, letter=letter),))
        assert section_fee(ws, culture, section(culture)).upper_bound == expected


def test_conflicting_published_unit_rates_do_not_authorize_budget(monkeypatch):
    from hcmut_planner.rules import tuition

    policy = tuition._CATALOG.policies[0]
    original = policy.per_billable_credit[0]
    conflict = original.model_copy(update={"direct_cs1": original.direct_cs1 + 1})
    revised = policy.model_copy(
        update={"per_billable_credit": (*policy.per_billable_credit, conflict)}
    )
    monkeypatch.setattr(tuition, "_policy", lambda term: revised)
    item = section_fee(workspace(), ME, section())
    assert item.upper_bound is None
    assert quote_tuition(workspace(), [item])["missing_codes"] == [ME.code]

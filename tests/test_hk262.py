from hcmut_planner.engine import audit
from hcmut_planner.models import Course, Grade, Profile, Section, Slot, Snapshot
from hcmut_planner.solver import solve


def _snapshot() -> Snapshot:
    courses = (
        Course(code="SP1035", name="Chủ nghĩa Xã hội Khoa học", credits=2, mandatory_term=5),
        Course(code="CO3001", name="Công nghệ Phần mềm", credits=3, mandatory_term=5),
        Course(code="SP1039", name="Lịch sử Đảng", credits=2, mandatory_term=6),
        Course(code="CO2001", name="Kỹ năng Chuyên nghiệp", credits=3, mandatory_term=6),
        Course(code="CO3005", name="Nguyên lý Ngôn ngữ Lập trình", credits=4, mandatory_term=6),
    )
    return Snapshot(
        schema_version=1,
        term="262",
        courses=courses,
        grades=(
            Grade(code="SP1035", letter="B"),
            Grade(code="CO1005", letter="A"),
            Grade(code="CO1027", letter="B+"),
        ),
        active=("CO2001",),
        blocks={},
        sections=(
            Section(code="SP1039", group="L01", slots=(Slot(day=2, start=1, end=2),)),
            Section(code="CO3005", group="L01", slots=(Slot(day=3, start=1, end=4),)),
        ),
    )


def test_hk262_alias_is_separate_from_curriculum_semester():
    snapshot = _snapshot()
    profile = Profile(offering_term="HK-262", target_semester=6, grade_improvement=False)

    assert snapshot.term == "HK262"
    audit_result = audit(snapshot, profile)
    candidates = {item.course.code: item for item in audit_result.candidates}

    assert "SP1035" not in candidates
    assert "CO2001" not in candidates
    assert "SP1039" in candidates
    assert "CO3005" in candidates
    assert audit_result.excluded["SP1035"] == "passed at B or higher (B)"
    assert audit_result.excluded["CO2001"] == "currently enrolled"


def test_hk262_mandatory_courses_keep_real_sections_only():
    snapshot = _snapshot()
    profile = Profile(offering_term="262", target_semester=6, credits={"min": 2, "max": 4})
    audit_result = audit(snapshot, profile)

    result = solve(snapshot, profile, audit_result)

    assert {section.code for section in snapshot.sections} == {"SP1039", "CO3005"}
    assert result.excluded["CO3001"] == "No section is offered in this snapshot."
    assert result.plans
    assert all(section.code != "CO2001" for plan in result.plans for section in plan.sections)

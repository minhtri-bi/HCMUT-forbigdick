import pytest

from hcmut_planner.engine import AmbiguousPinError, AuditError, audit, search
from hcmut_planner.models import Candidate, Course, Grade, Pin, Profile, Rule, Snapshot

TERM = "261"


def _snapshot(
    *courses: Course,
    grades: tuple[Grade, ...] = (),
    active: tuple[str, ...] = (),
    blocks: dict[str, int] | None = None,
) -> Snapshot:
    return Snapshot(
        schema_version=1,
        term=TERM,
        courses=courses,
        grades=grades,
        active=active,
        blocks={} if blocks is None else blocks,
        sections=(),
    )


def _course(code: str, *rules: Rule, block: str | None = None, term: int | None = None) -> Course:
    return Course(code=code, name=code, credits=3, rules=rules, block=block, mandatory_term=term)


def _candidates(candidates: tuple[Candidate, ...]) -> dict[str, Candidate]:
    return {candidate.course.code: candidate for candidate in candidates}


def test_search_prefers_exact_codes_and_returns_every_accentless_match() -> None:
    japanese1 = Course(code="LA1001", name="Tiếng Nhật 1", credits=3)
    japanese2 = Course(code="LA1002", name="Tiếng Nhật 2", credits=3)
    misleading = Course(code="CO1001", name="Đồ án LA1002", credits=3)
    snapshot = _snapshot(japanese2, misleading, japanese1)

    assert search(snapshot, " la1002 ") == [japanese2]
    assert search(snapshot, "TIENG   NHAT") == [japanese1, japanese2]
    assert search(snapshot, "do an") == [misleading]
    assert search(snapshot, " khong tim thay ") == []
    assert search(snapshot, "  ") == []


def test_ambiguous_pin_exposes_all_choices_even_if_one_is_already_passed() -> None:
    japanese1 = Course(code="LA1001", name="Tiếng Nhật 1", credits=3)
    japanese2 = Course(code="LA1002", name="Tiếng Nhật 2", credits=3)
    snapshot = _snapshot(japanese2, japanese1, grades=(Grade(code="LA1001", letter="A"),))
    profile = Profile(offering_term=TERM, custom_mandatory_courses=(Pin(query="Tiếng Nhật"),))

    with pytest.raises(AmbiguousPinError) as error:
        audit(snapshot, profile)

    assert error.value.matches == (japanese1, japanese2)
    assert "LA1001 — Tiếng Nhật 1" in str(error.value)
    assert "LA1002 — Tiếng Nhật 2" in str(error.value)


def test_missing_soft_pin_does_not_disappear_silently() -> None:
    profile = Profile(offering_term=TERM, custom_mandatory_courses=(Pin(query="LA9999"),))
    with pytest.raises(AuditError, match="No course matches pin.*LA9999"):
        audit(_snapshot(_course("CO1001")), profile)


def test_curriculum_arrears_current_and_pins_share_tier_one() -> None:
    snapshot = _snapshot(
        _course("CO1001", term=4),
        _course("CO1002", term=5),
        _course("CO1003", term=6),
        _course("CO1004", term=4),
        Course(code="LA1001", name="Tiếng Nhật 1", credits=3),
        grades=(Grade(code="CO1001", letter="F"), Grade(code="CO1004", letter="C+")),
    )
    profile = Profile(
        offering_term=TERM,
        target_semester=5,
        custom_regex="^L",
        per_course_prefix_override={"CO1002": ("A",), "LA1001": ("CC",)},
        custom_mandatory_courses=(
            Pin(query="tieng nhat", prefix_override=("TN",)),
            Pin(query="LA1001", hard_required=True),
        ),
    )

    candidates = _candidates(audit(snapshot, profile).candidates)

    assert {code: candidate.tier for code, candidate in candidates.items()} == {
        "CO1001": 1,
        "CO1002": 1,
        "CO1003": 2,
        "CO1004": 3,
        "LA1001": 1,
    }
    assert candidates["CO1001"].prefixes is None
    assert candidates["CO1002"].prefixes == ("A",)
    assert candidates["LA1001"].prefixes == ("TN",)
    assert candidates["LA1001"].hard
    assert candidates["CO1004"].improvement


def test_conflicting_duplicate_pin_prefixes_require_one_explicit_override() -> None:
    snapshot = _snapshot(Course(code="LA1001", name="Tiếng Nhật 1", credits=3))
    profile = Profile(
        offering_term=TERM,
        custom_mandatory_courses=(
            Pin(query="tieng nhat", prefix_override=("TN",)),
            Pin(query="LA1001", prefix_override=("L",)),
        ),
    )
    with pytest.raises(AuditError, match="Conflicting prefix overrides.*LA1001"):
        audit(snapshot, profile)


@pytest.mark.parametrize(
    ("letter", "score", "tier", "passes", "status"),
    [
        ("C+", 9.0, 3, True, "passed below B"),
        ("B", 1.0, None, True, "passed at B or higher"),
        ("B+", None, None, True, "passed at B or higher"),
        ("A", None, None, True, "passed at B or higher"),
        ("A+", None, None, True, "passed at B or higher"),
        ("MT", 0.0, None, True, "exempt or transferred"),
        ("DT", None, None, True, "exempt or transferred"),
        ("F", 9.0, 2, False, "failed"),
        ("RT", 9.0, 2, False, "not completed"),
        ("CH", 9.0, 2, False, "not completed"),
        ("VT", 9.0, 2, False, "not completed"),
        ("?", 9.0, None, False, "unrecognized letter grade"),
        (None, 3.999, 2, False, "failed"),
        (None, 4.0, 3, True, "passed below B"),
        (None, 6.999, 3, True, "passed below B"),
        (None, 7.0, None, True, "passed at B or higher"),
        (None, None, 2, False, "no final grade"),
    ],
)
def test_grade_precedence_and_cutoffs(
    letter: str | None, score: float | None, tier: int | None, passes: bool, status: str
) -> None:
    snapshot = _snapshot(
        _course("CO1001"),
        _course("CO2001", Rule(kind="prerequisite", code="CO1001")),
        grades=(Grade(code="CO1001", letter=letter, score=score),),
    )

    result = audit(snapshot, Profile(offering_term=TERM))
    candidates = _candidates(result.candidates)

    if tier is None:
        assert status in result.excluded["CO1001"]
    else:
        assert candidates["CO1001"].tier == tier
        assert candidates["CO1001"].improvement == (tier == 3)
    assert ("CO2001" in candidates) == passes
    if not passes:
        assert status in result.excluded["CO2001"]


def test_lower_grade_improvements_rank_higher_and_can_be_disabled() -> None:
    snapshot = _snapshot(
        *(_course(f"CO100{i}") for i in range(1, 5)),
        grades=tuple(
            Grade(code=f"CO100{i}", letter=letter)
            for i, letter in enumerate(("D", "D+", "C", "C+"), 1)
        ),
    )
    pin = Pin(query="CO1004")
    result = audit(snapshot, Profile(offering_term=TERM, custom_mandatory_courses=(pin,)))
    candidates = _candidates(result.candidates)
    assert (
        candidates["CO1001"].bonus
        > candidates["CO1002"].bonus
        > candidates["CO1003"].bonus
        > candidates["CO1004"].bonus
    )
    assert candidates["CO1004"].tier == 1
    assert candidates["CO1004"].improvement

    disabled = audit(snapshot, Profile(offering_term=TERM, grade_improvement=False))
    assert "grade improvement is disabled" in disabled.excluded["CO1001"]
    assert not disabled.candidates


@pytest.mark.parametrize("assume", [False, True])
def test_active_courses_are_excluded_and_projected_passes_are_annotated(assume: bool) -> None:
    snapshot = _snapshot(
        _course("CO1001"),
        _course("CO1002"),
        _course("CO2001", Rule(kind="prerequisite", code="CO1001")),
        _course("CO2002", Rule(kind="corequisite", code="CO1001")),
        _course("CO2003", Rule(kind="prior", code="CO1001")),
        _course("CO2004", Rule(kind="prerequisite", code="CO1002")),
        active=("CO1001", "CO1002"),
        grades=(Grade(code="CO1002", letter="DT"),),
    )
    profile = Profile(
        offering_term=TERM,
        assume_current_term_passed=assume,
        custom_mandatory_courses=(Pin(query="CO1001"),),
    )

    result = audit(snapshot, profile)
    candidates = _candidates(result.candidates)

    assert "currently enrolled" in result.excluded["CO1001"]
    assert "confirmed prior study" in result.excluded["CO2003"]
    assert not candidates["CO2004"].warnings  # An active retake already has an earned pass.
    if assume:
        assert any(
            "prerequisite CO1001 provisionally" in warning
            for warning in candidates["CO2001"].warnings
        )
        assert any(
            "corequisite CO1001 provisionally" in warning
            for warning in candidates["CO2002"].warnings
        )
        assert candidates["CO2002"].coreqs == ()
    else:
        assert "prerequisite CO1001" in result.excluded["CO2001"]
        assert "corequisite CO1001" in result.excluded["CO2002"]


def test_confirmed_failed_study_satisfies_only_prior_and_kn_is_nonblocking() -> None:
    snapshot = _snapshot(
        _course("CO1001"),
        _course("CO1002"),
        _course("CO2001", Rule(kind="prior", code="CO1001")),
        _course("CO2002", Rule(kind="prerequisite", code="CO1001")),
        _course("CO2003", Rule(kind="prior", code="CO1002")),
        _course("CO2004", Rule(kind="recommended", code="CO9999")),
        _course("CO2005", Rule(kind="unresolved", code="CO1003")),
        _course("CO2006", Rule(kind="prerequisite", code="CO1003")),
        _course("CO2007", Rule(kind="corequisite", code="CO9999")),
        grades=(
            Grade(code="CO1001", letter="F", attempted=True),
            Grade(code="CO1002", letter="F"),
            Grade(code="CO1003", letter="A"),
        ),
    )

    result = audit(snapshot, Profile(offering_term=TERM))
    candidates = _candidates(result.candidates)

    assert "CO2001" in candidates
    assert "failed (F); prior study confirmed" in candidates["CO1001"].warnings[0]
    assert "passing grade" in result.excluded["CO2002"]
    assert "confirmed prior study" in result.excluded["CO2003"]
    assert any("recommended course CO9999" in warning for warning in candidates["CO2004"].warnings)
    assert "unresolved academic rule for CO1003" in result.excluded["CO2005"]
    assert "CO2006" in candidates  # Confirmed records can refer to catalog-external courses.
    assert "corequisite CO9999" in result.excluded["CO2007"]
    assert "missing from the catalog" in result.excluded["CO2007"]


def test_cycles_identify_strict_components_and_leave_reciprocal_coreqs() -> None:
    snapshot = _snapshot(
        _course("CO1001", Rule(kind="prerequisite", code="CO1002")),
        _course("CO1002", Rule(kind="prior", code="CO1001")),
        _course("CO1003", Rule(kind="prerequisite", code="CO1003")),
        _course("CO1004", Rule(kind="prerequisite", code="CO1001")),
        _course("CO1005", Rule(kind="corequisite", code="CO1006")),
        _course("CO1006", Rule(kind="corequisite", code="CO1005")),
        _course("CO1007", Rule(kind="corequisite", code="CO1008")),
        _course("CO1008", Rule(kind="corequisite", code="CO1003")),
        _course("CO1009"),
    )

    result = audit(snapshot, Profile(offering_term=TERM))
    candidates = _candidates(result.candidates)

    assert "cycle: CO1001, CO1002" in result.excluded["CO1001"]
    assert "cycle: CO1001, CO1002" in result.excluded["CO1002"]
    assert "cycle: CO1003" in result.excluded["CO1003"]
    assert "cycle" not in result.excluded["CO1004"]
    assert "prerequisite CO1001" in result.excluded["CO1004"]
    assert "corequisite CO1008" in result.excluded["CO1007"]
    assert "corequisite CO1003" in result.excluded["CO1008"]
    assert candidates["CO1005"].coreqs == ("CO1006",)
    assert candidates["CO1006"].coreqs == ("CO1005",)
    assert "CO1009" in candidates


def test_confirmed_pass_breaks_historical_prerequisite_cycle() -> None:
    snapshot = _snapshot(
        _course("CO1001", Rule(kind="prerequisite", code="CO1002")),
        _course("CO1002", Rule(kind="prerequisite", code="CO1001")),
        grades=(Grade(code="CO1001", letter="DT"),),
    )
    result = audit(snapshot, Profile(offering_term=TERM))
    assert "cycle" not in result.excluded["CO1001"]
    assert {candidate.course.code for candidate in result.candidates} == {"CO1002"}


@pytest.mark.parametrize("assume", [False, True])
def test_elective_progress_counts_each_earned_or_provisional_course_once(assume: bool) -> None:
    snapshot = _snapshot(
        _course("CO1001", block="technical"),
        _course("CO1002", block="technical"),
        _course("CO1003", block="technical"),
        _course("CO1004", block="technical"),
        _course("CO1005", block="language"),
        _course("CO1006", block="language"),
        _course("CO1007", block="language", term=5),
        grades=(
            Grade(code="CO1001", letter="C"),
            Grade(code="CO1004", letter="F", attempted=True),
            Grade(code="CO1005", letter="MT"),
        ),
        active=("CO1001", "CO1002"),
        blocks={"technical": 9, "language": 3},
    )

    result = audit(snapshot, Profile(offering_term=TERM, assume_current_term_passed=assume))
    candidates = _candidates(result.candidates)

    assert result.remaining == {"technical": 3 if assume else 6, "language": 0}
    assert candidates["CO1003"].bonus == 100
    assert candidates["CO1004"].tier == 2
    assert candidates["CO1007"].tier == 1
    assert "elective block language is satisfied" in result.excluded["CO1006"]
    assert (
        any("provisional active credits" in warning for warning in candidates["CO1003"].warnings)
        == assume
    )


def test_provisionally_satisfied_block_rejects_new_electives_but_not_improvement() -> None:
    snapshot = _snapshot(
        _course("CO1001", block="technical"),
        _course("CO1002", block="technical"),
        _course("CO1003", block="technical"),
        grades=(Grade(code="CO1001", letter="C+"),),
        active=("CO1002",),
        blocks={"technical": 6},
    )
    profile = Profile(offering_term=TERM, custom_mandatory_courses=(Pin(query="CO1003"),))

    result = audit(snapshot, profile)
    candidates = _candidates(result.candidates)

    assert result.remaining["technical"] == 0
    assert candidates["CO1001"].improvement
    assert "satisfied with 3 provisional active credits" in result.excluded["CO1003"]


@pytest.mark.parametrize(
    ("code", "reason"),
    [
        ("CO1001", "currently enrolled"),
        ("CO1002", "prerequisite CO9999"),
        ("CO1003", "corequisite CO1002"),
    ],
)
def test_ineligible_hard_pins_raise_instead_of_silently_disappearing(
    code: str, reason: str
) -> None:
    snapshot = _snapshot(
        _course("CO1001"),
        _course("CO1002", Rule(kind="prerequisite", code="CO9999")),
        _course("CO1003", Rule(kind="corequisite", code="CO1002")),
        active=("CO1001",),
    )
    profile = Profile(
        offering_term=TERM, custom_mandatory_courses=(Pin(query=code, hard_required=True),)
    )

    with pytest.raises(AuditError, match=f"hard course pin.*{code}.*{reason}"):
        audit(snapshot, profile)


def test_offering_term_mismatch_names_both_terms() -> None:
    with pytest.raises(AuditError, match="term mismatch.*261.*262"):
        audit(_snapshot(_course("CO1001")), Profile(offering_term="262"))

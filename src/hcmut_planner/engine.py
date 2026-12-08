"""Resolve course pins and audit academic eligibility before section filtering."""

from collections import defaultdict, deque
from enum import StrEnum
from unicodedata import combining, normalize

from .hcmut_rules import is_retake_eligible_course
from .models import Audit, Candidate, Course, Grade, Pin, Profile, Rule, Snapshot


class AuditError(ValueError):
    """The inputs do not describe a usable planning request."""


class AmbiguousPinError(AuditError):
    """A name matched multiple courses; the caller must request an exact code."""

    def __init__(self, query: str, matches: list[Course]) -> None:
        self.query = query
        self.matches = tuple(matches)
        choices = "; ".join(f"{course.code} — {course.name}" for course in matches)
        super().__init__(f"Ambiguous course pin {query!r}; choose an exact code: {choices}")


def _fold_name(text: str) -> str:
    decomposed = normalize("NFKD", text.casefold()).replace("đ", "d")
    return " ".join("".join(char for char in decomposed if not combining(char)).split())


def search(snapshot: Snapshot, query: str) -> list[Course]:
    """Find an exact course code, otherwise return all accent-insensitive name matches."""
    code = query.strip().upper()
    for course in snapshot.courses:
        if course.code == code:
            return [course]
    name = _fold_name(query)
    if not name:
        return []
    return sorted(
        (course for course in snapshot.courses if name in _fold_name(course.name)),
        key=lambda course: course.code,
    )


def _resolve_pins(snapshot: Snapshot, pins: tuple[Pin, ...]) -> dict[str, Pin]:
    resolved: dict[str, Pin] = {}
    for pin in pins:
        matches = search(snapshot, pin.query)
        if not matches:
            raise AuditError(f"No course matches pin {pin.query!r}")
        if len(matches) > 1:
            raise AmbiguousPinError(pin.query, matches)
        code = matches[0].code
        previous = resolved.get(code)
        if previous is None:
            resolved[code] = pin
            continue
        old_override, new_override = previous.prefix_override, pin.prefix_override
        if old_override is not None and new_override is not None and old_override != new_override:
            raise AuditError(f"Conflicting prefix overrides for course pin {code}")
        resolved[code] = Pin(
            query=code,
            hard_required=previous.hard_required or pin.hard_required,
            prefix_override=old_override if new_override is None else new_override,
        )
    return resolved


class _GradeStatus(StrEnum):
    UNGRADED = "no final grade"
    INCOMPLETE = "not completed"
    FAILED = "failed"
    UNKNOWN = "unrecognized letter grade"
    IMPROVABLE = "passed below B"
    PASSED = "passed at B or higher"
    EXEMPT = "exempt or transferred"


_IMPROVEMENT_BONUS = {"C+": 10, "C": 20, "D+": 30, "D": 40}
_EXEMPT_LETTERS = frozenset({"MT", "DT", "M", "MIỄN", "MIEN", "Đ", "ĐẠT", "DAT"})
_EARNED = {_GradeStatus.PASSED, _GradeStatus.IMPROVABLE, _GradeStatus.EXEMPT}


def _grade_status(grade: Grade) -> _GradeStatus:
    if grade.letter is not None:
        letter = normalize("NFC", grade.letter.strip()).upper()
        if letter in _IMPROVEMENT_BONUS:
            return _GradeStatus.IMPROVABLE
        if letter in {"B", "B+", "A", "A+"}:
            return _GradeStatus.PASSED
        if letter in _EXEMPT_LETTERS:
            return _GradeStatus.EXEMPT
        if letter in {"RT", "CH", "VT"}:
            return _GradeStatus.INCOMPLETE
        return _GradeStatus.FAILED if letter == "F" else _GradeStatus.UNKNOWN
    if grade.score is None:
        return _GradeStatus.UNGRADED
    if grade.score < 4:
        return _GradeStatus.FAILED
    return _GradeStatus.IMPROVABLE if grade.score < 7 else _GradeStatus.PASSED


def _grade_detail(grade: Grade, status: _GradeStatus) -> str:
    detail = status.value
    if grade.letter is not None:
        detail += f" ({grade.letter.upper()})"
    elif grade.score is not None:
        detail += f" ({grade.score:g}/10)"
    if grade.attempted:
        detail += "; prior study confirmed"
    return detail


def _improvement_bonus(grade: Grade) -> int:
    if grade.letter is not None:
        return _IMPROVEMENT_BONUS[grade.letter.upper()]
    assert grade.score is not None
    # Rank numeric fallback by distance from B without inventing letter bands.
    return max(1, round(40 * (7 - grade.score) / 3))


def _missing_strict_rule(rule: Rule, passing: set[str], studied: set[str]) -> bool:
    return (rule.kind == "prerequisite" and rule.code not in passing) or (
        rule.kind == "prior" and rule.code not in studied
    )


def _strict_cycles(edges: dict[str, tuple[str, ...]]) -> dict[str, str]:
    """Find cyclic components without marking their downstream dependents as members."""
    # Iterative Kosaraju: long prerequisite chains cannot exhaust Python's call stack.
    reverse: dict[str, list[str]] = {code: [] for code in edges}
    for code, targets in edges.items():
        for target in targets:
            if target in reverse:
                reverse[target].append(code)

    seen: set[str] = set()
    finished: list[str] = []
    for start, dependencies in edges.items():
        if start in seen:
            continue
        seen.add(start)
        stack = [(start, iter(dependencies))]
        while stack:
            code, targets = stack[-1]
            target = next(targets, None)
            if target is None:
                finished.append(code)
                stack.pop()
            elif target in edges and target not in seen:
                seen.add(target)
                stack.append((target, iter(edges[target])))

    cycles: dict[str, str] = {}
    seen.clear()
    for start in reversed(finished):
        if start in seen:
            continue
        seen.add(start)
        component = [start]
        for code in component:
            for dependent in reverse[code]:
                if dependent not in seen:
                    seen.add(dependent)
                    component.append(dependent)
        if len(component) > 1 or start in edges[start]:
            reason = f"strict prerequisite/prior cycle: {', '.join(sorted(component))}"
            cycles.update((code, reason) for code in component)
    return cycles


def _elective_balances(
    snapshot: Snapshot, earned: set[str], provisional: set[str]
) -> tuple[dict[str, int], dict[str, int]]:
    remaining = dict(snapshot.blocks)
    active_credits: dict[str, int] = defaultdict(int)
    for course in snapshot.courses:
        if course.block is None:
            continue
        if course.code in earned:
            remaining[course.block] -= course.credits
        elif course.code in provisional:
            active_credits[course.block] += course.credits
    provisional_change: dict[str, int] = {}
    for block, credits in remaining.items():
        deficit = max(0, credits)
        used = min(deficit, active_credits.get(block, 0))
        remaining[block] = deficit - used
        if used:
            provisional_change[block] = used
    return remaining, provisional_change


def audit(snapshot: Snapshot, profile: Profile) -> Audit:
    """Apply academic rules; leave section availability and schedule feasibility to the solver."""
    if snapshot.term != profile.offering_term:
        raise AuditError(
            f"Offering term mismatch: snapshot {snapshot.term!r}, requested {profile.offering_term!r}"
        )
    pins = _resolve_pins(snapshot, profile.custom_mandatory_courses)
    active = set(snapshot.active)
    grades = {grade.code: grade for grade in snapshot.grades}
    statuses = {code: _grade_status(grade) for code, grade in grades.items()}
    earned = {code for code, status in statuses.items() if status in _EARNED}
    provisional = active - earned if profile.assume_current_term_passed else set()
    passing = earned | provisional
    studied = earned | {code for code, grade in grades.items() if grade.attempted}
    remaining, provisional_change = _elective_balances(snapshot, earned, provisional)

    strict_edges: dict[str, tuple[str, ...]] = {}
    for course in snapshot.courses:
        targets = tuple(
            rule.code for rule in course.rules if _missing_strict_rule(rule, passing, studied)
        )
        if targets:
            strict_edges[course.code] = targets
    cycles = _strict_cycles(strict_edges)

    candidates: dict[str, Candidate] = {}
    excluded: dict[str, str] = {}
    dependents: dict[str, list[str]] = defaultdict(list)
    for course in snapshot.courses:
        code = course.code
        pin = pins.get(code)
        status = statuses.get(code, _GradeStatus.UNGRADED)
        grade = grades.get(code)
        retake_allowed = is_retake_eligible_course(
            code, course.name, course.credits, (course.block,) if course.block else ()
        )
        improvement = status is _GradeStatus.IMPROVABLE and retake_allowed
        block = course.block
        provisional_credits = provisional_change.get(block, 0) if block is not None else 0
        if code in active:
            excluded[code] = "currently enrolled"
        elif grade is not None and status in {
            _GradeStatus.PASSED,
            _GradeStatus.EXEMPT,
            _GradeStatus.UNKNOWN,
        }:
            excluded[code] = _grade_detail(grade, status)
        elif grade is not None and status is _GradeStatus.IMPROVABLE and not retake_allowed:
            excluded[code] = (
                f"{_grade_detail(grade, status)}; 0-credit or non-GPA course is not eligible for grade improvement"
            )
        elif grade is not None and improvement and not profile.grade_improvement:
            excluded[code] = f"{_grade_detail(grade, status)}; grade improvement is disabled"
        elif (
            not improvement
            and course.mandatory_term is None
            and block is not None
            and not remaining[block]
        ):
            suffix = (
                f" with {provisional_credits} provisional active credits"
                if provisional_credits
                else ""
            )
            excluded[code] = f"elective block {block} is satisfied{suffix}"
        if code in cycles:
            if code in excluded:
                excluded[code] += f"; {cycles[code]}"
            else:
                excluded[code] = cycles[code]
        if code in excluded:
            continue

        warnings: list[str] = []
        if grade is not None and (status is not _GradeStatus.UNGRADED or grade.attempted):
            warnings.append(f"{code}: {_grade_detail(grade, status)}")
        if provisional_credits and not improvement:
            warnings.append(
                f"{code}: elective block {block} includes {provisional_credits} provisional active credits"
            )
        blockers: list[str] = []
        coreqs: dict[str, None] = {}
        for rule in course.rules:
            target = rule.code
            kind = rule.kind
            if kind == "unresolved":
                blockers.append(f"unresolved academic rule for {target}")
            elif _missing_strict_rule(rule, passing, studied):
                target_grade = grades.get(target)
                evidence = (
                    _grade_detail(target_grade, statuses[target])
                    if target_grade is not None
                    else "no confirmed transcript record"
                )
                requirement = (
                    "a passing grade" if kind == "prerequisite" else "confirmed prior study"
                )
                blockers.append(f"{kind} {target} requires {requirement} ({evidence})")
            elif kind in {"prerequisite", "corequisite"} and target in provisional:
                warnings.append(
                    f"{code}: {kind} {target} provisionally satisfied by active enrollment"
                )
            elif kind == "corequisite" and target not in passing:
                coreqs[target] = None
            elif kind == "recommended" and target not in earned:
                warnings.append(f"{code}: recommended course {target} has no confirmed pass")
        if blockers:
            excluded[code] = "; ".join(dict.fromkeys(blockers))
            continue

        mandatory = (
            course.mandatory_term is not None and course.mandatory_term <= profile.target_semester
        )
        if pin is not None or (mandatory and not improvement):
            tier = 1
        elif improvement:
            tier = 3
        else:
            tier = 2
        if improvement and grade is not None:
            bonus = _improvement_bonus(grade)
        else:
            bonus = 100 if tier == 2 and block is not None and remaining[block] else 0
        prefixes = profile.per_course_prefix_override.get(code)
        if pin is not None and pin.prefix_override is not None:
            prefixes = pin.prefix_override
        candidates[code] = Candidate(
            course=course,
            tier=tier,
            improvement=improvement,
            bonus=bonus,
            hard=pin is not None and pin.hard_required,
            coreqs=tuple(coreqs),
            warnings=tuple(dict.fromkeys(warnings)),
            prefixes=prefixes,
        )
        for target in coreqs:
            dependents[target].append(code)

    # Removing only unreachable co-requisites preserves feasible mutual co-enrollment.
    unavailable = deque(code for code in dependents if code not in candidates)
    while unavailable:
        target = unavailable.popleft()
        if target in active:
            reason = "is currently enrolled without a confirmed or projected pass"
        elif target not in excluded:
            reason = "has no confirmed pass and is missing from the catalog"
        else:
            reason = "is not eligible for co-enrollment"
        for code in dependents[target]:
            if candidates.pop(code, None) is not None:
                excluded[code] = f"corequisite {target} {reason}"
                if code in dependents:
                    unavailable.append(code)

    impossible = [
        f"{code}: {excluded[code]}"
        for code, pin in pins.items()
        if pin.hard_required and code in excluded
    ]
    if impossible:
        raise AuditError(f"Ineligible hard course pin(s): {'; '.join(impossible)}")
    return Audit(candidates=tuple(candidates.values()), remaining=remaining, excluded=excluded)

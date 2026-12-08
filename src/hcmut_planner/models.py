"""Reviewed, normalized inputs. No cookies, identity fields or arbitrary request URLs."""

import re
from typing import Annotated, Any, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    field_validator,
    model_serializer,
    model_validator,
)


def canonical_term(value: str) -> str:
    """Normalize common MyBK labels without inventing an offering term."""
    if not isinstance(value, str):
        raise TypeError("term must be a string")
    compact = re.sub(r"[\s_-]+", "", value.strip().upper())
    if re.fullmatch(r"\d{3}", compact):
        return f"HK{compact}"
    if re.fullmatch(r"HK\d{3}", compact):
        return compact
    if not compact:
        raise ValueError("term must not be empty")
    return value.strip()


Code = Annotated[str, Field(pattern=r"^[A-Z][A-Z0-9_]{1,19}$")]
Text = Annotated[str, Field(min_length=1)]
Credits = Annotated[int, Field(ge=0, le=128)]
Period = Annotated[int, Field(ge=1, le=16)]
Week = Annotated[int, Field(ge=1, le=53)]
Campus = Literal["CS1", "CS2", "ONLINE", "UNKNOWN"]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


class Rule(Model):
    kind: Literal["prerequisite", "prior", "corequisite", "recommended", "unresolved"]
    code: Code


class Course(Model):
    code: Code
    name: Text
    credits: Credits
    mandatory_term: Annotated[int, Field(ge=1)] | None = None
    block: Text | None = None  # One applicable elective block after track selection.
    rules: tuple[Rule, ...] = ()


class Grade(Model):
    code: Code
    letter: Text | None = None
    score: Annotated[float, Field(ge=0, le=10)] | None = None
    attempted: bool = False  # Confirmed completion of attendance, not just enrollment.
    attempts: Annotated[int, Field(ge=1, le=20)] = 1

    @model_serializer(mode="wrap")
    def _serialize_grade(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data: dict[str, Any] = handler(self)
        if data.get("attempts") == 1:
            data.pop("attempts", None)
        return data


class Slot(Model):
    day: Annotated[int, Field(ge=2, le=8)]
    start: Period
    end: Period
    room: str = ""
    campus: Campus = "UNKNOWN"
    weeks: tuple[Week, ...] = ()  # Missing week numbers mean all weeks, never no weeks.

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if self.start > self.end:
            raise ValueError("start period exceeds end period")
        return self


class Section(Model):
    code: Code
    group: Text
    subgroup: str = ""
    slots: Annotated[tuple[Slot, ...], Field(min_length=1)]
    registered: Annotated[int, Field(ge=0)] | None = None
    capacity: Annotated[int, Field(ge=0)] | None = None


class Snapshot(Model):
    schema_version: Literal[1]
    term: Text  # Target offering term identifier, not curriculum semester number.

    @field_validator("term", mode="before")
    @classmethod
    def normalize_term(cls, value: str) -> str:
        return canonical_term(value)

    courses: tuple[Course, ...]
    grades: tuple[Grade, ...]  # Authoritative effective grade per course, not attempts.
    active: tuple[Code, ...]
    blocks: dict[str, Credits]
    sections: tuple[Section, ...]

    @model_validator(mode="after")
    def integrity(self) -> Self:
        codes = {c.code for c in self.courses}
        if len(codes) != len(self.courses):
            raise ValueError("duplicate catalog course; resolve track membership before import")
        if len({g.code for g in self.grades}) != len(self.grades):
            raise ValueError("multiple grades for one course; provide the official effective grade")
        if len({(s.code, s.group, s.subgroup) for s in self.sections}) != len(self.sections):
            raise ValueError("duplicate section; combine linked meetings before planning")
        if any(s.code not in codes for s in self.sections):
            raise ValueError("section references a course absent from the catalog")
        if any(c.block is not None and c.block not in self.blocks for c in self.courses):
            raise ValueError("missing elective block requirement")
        return self


class CreditRange(Model):
    min: Credits = 14
    max: Credits = 18

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if self.min > self.max:
            raise ValueError("minimum credits exceeds maximum credits")
        return self


class Pin(Model):
    query: Text
    hard_required: bool = False
    prefix_override: tuple[Text, ...] | None = None


class Profile(Model):
    target_semester: Annotated[int, Field(gt=0)] = 5
    offering_term: Text  # Refuse to silently use cached sections from another term.

    @field_validator("offering_term", mode="before")
    @classmethod
    def normalize_offering_term(cls, value: str) -> str:
        return canonical_term(value)

    credits: CreditRange = CreditRange()
    assume_current_term_passed: bool = True
    grade_improvement: bool = True
    allowed_prefixes: tuple[Text, ...] = ("L",)
    custom_regex: str | None = None
    per_course_prefix_override: dict[Code, tuple[Text, ...]] = Field(default_factory=dict)
    custom_mandatory_courses: tuple[Pin, ...] = ()
    min_gap_periods: Annotated[int, Field(ge=0, le=16)] = 2
    forbid_same_day_switch: bool = False
    same_day_switch_penalty: Annotated[int, Field(ge=0, le=1000)] = 40
    conflict_mode: Literal["collapsed_week", "week_aware"] = "collapsed_week"
    capacity_policy: Literal["warn_and_penalize", "exclude_full", "ignore"] = "warn_and_penalize"
    top_k: Annotated[int, Field(ge=1, le=20)] = 5
    time_limit_seconds: Annotated[float, Field(gt=0, le=600)] = 15

    @model_validator(mode="after")
    def regex_compiles(self) -> Self:
        if self.custom_regex is not None:
            try:
                re.compile(self.custom_regex)
            except re.error as exc:
                raise ValueError(f"invalid class regex: {exc}") from exc
        return self


class Candidate(Model):
    course: Course
    tier: Literal[1, 2, 3]
    improvement: bool = False
    bonus: int = 0
    hard: bool = False
    coreqs: tuple[Code, ...] = ()
    warnings: tuple[str, ...] = ()
    prefixes: tuple[str, ...] | None = None  # Override replaces global prefix/regex.


class Audit(Model):
    candidates: tuple[Candidate, ...]
    remaining: dict[str, int]
    excluded: dict[str, str]


class Plan(Model):
    sections: tuple[Section, ...]
    credits: int
    switches: int
    optimal: bool
    warnings: tuple[str, ...] = ()


class Result(Model):
    plans: tuple[Plan, ...]
    status: str
    excluded: dict[str, str]

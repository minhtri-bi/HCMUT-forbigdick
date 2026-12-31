"""Canonical Pydantic domain models and value types (Layer 0 — zero internal deps)."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Annotated, Any, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    ValidationInfo,
    field_validator,
    model_serializer,
    model_validator,
)

from .calendar_math import resolve_current_term
from .schedule import Campus, parse_week_mask, safe_parse_week_mask

Code = Annotated[str, Field(pattern=r"^[A-Z][A-Z0-9_]{1,19}$")]
Text = Annotated[str, Field(min_length=1)]
Credits = Annotated[int, Field(ge=0, le=128)]
Period = Annotated[int, Field(ge=1, le=16)]
Week = Annotated[int, Field(ge=1, le=53)]
MAX_CUSTOM_BLOCKS = 60

TrackId = Literal["CQ", "CNTN", "CTTA", "CTTT", "DHNB", "CTQT", "PFIEV", "SN"]
CohortBand = Literal["k25_plus", "k24_or_earlier", "unknown"]
ZeroCreditMode = Literal["auto", "include", "pin_only", "exclude"]
ZeroCreditBucket = Literal[
    "pe",
    "defense",
    "cntn_d3",
    "jp_lang",
    "jp_culture",
    "sk_skills",
    "sp_oisp",
    "shcd",
    "remedial_en",
]
ZERO_CREDIT_MODES: tuple[ZeroCreditMode, ...] = ("auto", "include", "pin_only", "exclude")
ZERO_CREDIT_BUCKET_IDS: tuple[ZeroCreditBucket, ...] = (
    "pe",
    "defense",
    "cntn_d3",
    "jp_lang",
    "jp_culture",
    "sk_skills",
    "sp_oisp",
    "shcd",
    "remedial_en",
)

FocusTrack = str
LEGACY_FOCUS_TRACKS: tuple[str, ...] = (
    "all",
    "no_specialty",
    "data",
    "ai",
    "se",
    "security",
    "cs",
)
_DYNAMIC_TRACK_RE = re.compile(r"^track:[A-Za-z0-9._-]{1,32}$")

Tier2Mode = Literal["balanced", "prefer_new", "prefer_retake", "new_only", "retake_only"]
RetakeThreshold = Literal["B+", "B", "C+", "C", "D+", "D"]
RankMode = Literal[
    "balanced",
    "on_track",
    "capstone_prep",
    "free_days",
    "max_credits",
    "keep_d1",
    "light_load",
    "gpa_boost",
    "exam_safe",
]
FriendMatchMode = Literal["off", "important_first", "balanced", "max_match"]
AnchorMode = Literal["auto", "none", "edit", "backup"]
EffectiveAnchorMode = Literal["none", "edit", "backup"]

# Official HCMUT class-group prefixes across programs/faculties.
HCMUT_CLASS_PREFIXES: dict[str, str] = {
    "L": "Đại trà / Chuẩn",
    "CC": "Tiếng Anh / CLC",
    "A": "Định hướng Nhật (ĐHNB)",
    "TN": "Kỹ sư Tài năng",
    "VP": "PFIEV (Việt - Pháp)",
    "CN": "Cử nhân / Quốc tế",
    "DT": "Đào tạo quốc tế",
    "TT": "Tiên tiến",
    "P": "Tăng cường / Dự bị",
    "K": "Khối đặc thù",
}

# Extended real MyBK class-group prefixes encountered across faculties/tracks.
EXTENDED_CLASS_PREFIX_LABELS: dict[str, str] = {
    "DTQ": "Đào tạo quốc tế (DTQ)",
    "CCQ": "Tiếng Anh / Quốc tế (CCQ)",
    "VL": "Vừa làm vừa học",
    "TX": "Từ xa",
    "TC": "Tăng cường",
    "QT": "Quốc tế",
    "AP": "Chương trình AP",
    "B": "Hệ B",
    "C": "Hệ C",
    "D": "Hệ D",
}

_VALID_CLASS_PREFIXES: frozenset[str] = (
    frozenset(HCMUT_CLASS_PREFIXES)
    | frozenset(EXTENDED_CLASS_PREFIX_LABELS)
    | frozenset(
        {
            "Q",
            "V",
            "G",
            "N",
            "S",
            "CT",
            "DL",
            "LK",
            "BT",
            "VN",
            "VNQ",
            "PF",
            "OISP",
            "TNQ",
            "TTQ",
            "CNQ",
            "CLC",
            "CQ",
            "NB",
        }
    )
)


def validate_focus_track(value: str) -> str:
    """Validate legacy KHMT focus tracks or dynamic `track:<block_id>` identifiers."""
    cleaned = value.strip()
    if cleaned in LEGACY_FOCUS_TRACKS or _DYNAMIC_TRACK_RE.fullmatch(cleaned):
        return cleaned
    raise ValueError(
        f"Định hướng chuyên ngành '{cleaned}' không hợp lệ (nhận các mã chuẩn hoặc dạng 'track:<mã_nhóm>')."
    )


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


class Rule(Model):
    kind: Literal["prerequisite", "prior", "corequisite", "recommended", "unresolved"]
    code: Code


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


class TkbCalendarRow(BaseModel):
    """Normalized timetable session row for BKalendar ISO-week resolution and calendar export."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    semester: str = ""
    code: str
    name: str
    credits: int = Field(default=0, ge=0, le=30)
    billable_credits: int | None = Field(default=None, ge=0, le=128)
    group: str = ""
    weekday: int = Field(ge=2, le=8)
    start_hm: tuple[int, int]
    end_hm: tuple[int, int]
    periods: str = ""
    room: str = ""
    campus: str = ""
    weeks: tuple[int | None, ...] = ()


class ExamEvent(BaseModel):
    """Normalized read-only MyBK exam event for BKalendar and Google Calendar export."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    term: str = Field(pattern=r"^HK\d{2}[123]$")
    kind: Literal["midterm", "final"]
    course_code: Code
    name: Text
    start_at: datetime
    end_at: datetime
    room: str = ""
    campus: str = ""

    @model_validator(mode="after")
    def _validate_exam_interval(self) -> Self:
        if self.start_at.tzinfo is None or self.end_at.tzinfo is None:
            raise ValueError("exam timestamps must include timezone")
        if self.end_at <= self.start_at:
            raise ValueError("exam end must be after start")
        return self


class _Base(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)


class _FrozenBase(_Base):
    model_config = ConfigDict(frozen=True)


class WorkspaceSlot(_FrozenBase):
    day: int = Field(ge=2, le=8)
    start: int = Field(ge=1, le=16)
    end: int = Field(ge=1, le=16)
    room: str = ""
    campus: Campus = "UNKNOWN"
    weeks: tuple[int, ...] = ()
    weeks_raw: str = ""

    @model_validator(mode="after")
    def _validate_period_order(self) -> Self:
        if self.start > self.end:
            raise ValueError("start period exceeds end period")
        if not self.weeks and self.weeks_raw:
            object.__setattr__(self, "weeks", safe_parse_week_mask(self.weeks_raw))
        return self


class WorkspaceSection(_FrozenBase):
    code: str
    group: str
    subgroup: str = ""
    registered: int | None = None
    capacity: int | None = None
    action: str = ""
    restriction_note: str = ""
    slots: tuple[WorkspaceSlot, ...] = ()
    has_tba: bool = False
    billable_credits: int | None = Field(default=None, ge=0, le=128)
    billing_term: str = ""
    offering_type: str = ""
    billing_program: str = ""

    @property
    def label(self) -> str:
        return f"{self.group}/{self.subgroup}" if self.subgroup else self.group

    @property
    def is_full(self) -> bool:
        if self.capacity == 0:
            return True
        if self.capacity is not None and self.registered is not None:
            return self.registered >= self.capacity
        return False

    @property
    def is_tight(self) -> bool:
        if self.capacity is None or self.registered is None or self.is_full:
            return False
        return (self.capacity - self.registered) <= 10


class WorkspaceCourse(_FrozenBase):
    code: str
    name: str
    credits: int = Field(ge=0, le=30)
    mandatory_term: int | None = None
    groups: tuple[str, ...] = ()
    rules: tuple[Rule, ...] = ()
    catalog: str = ""
    canonical_category: str = ""
    is_mandatory: bool | None = None
    outside_ctdt: bool = False
    billable_credits: int | None = Field(default=None, ge=0, le=128)
    billing_term: str = ""
    credits_estimated: bool = False


class ScanAudit(_Base):
    source_mode: str = "offline"
    read_only_verified: bool = True
    allowed_requests: int = 0
    blocked_requests: int = 0
    scanned_at: str = ""
    notes: tuple[str, ...] = ()
    cached_codes: tuple[str, ...] = ()
    failed_codes: tuple[str, ...] = ()


OfferingState = Literal["scheduled", "demand", "tba", "empty", "failed"]


class WorkspaceData(_Base):
    term: str = Field(default_factory=resolve_current_term)
    dot_dk_name: str = ""
    available_dots: tuple[str, ...] = ()
    dot_start: str = ""
    dot_end: str = ""
    dot_is_open: bool | None = None
    dot_status_note: str = ""
    active_term: str = ""
    program_name: str = ""
    program_id: str = ""
    program_code: str = ""
    faculty_name: str = ""
    cohort_year: int | None = None
    total_credits_required: int = Field(default=0, ge=0, le=300)
    manual_program_override: bool = False
    student_class: str = ""
    detected_prefix: str = ""
    target_semester: int = 4
    earned_credits: int | None = None
    gpa_4: float | None = None
    gpa_10: float | None = None
    courses: tuple[WorkspaceCourse, ...] = ()
    grades: tuple[Grade, ...] = ()
    active: tuple[str, ...] = ()
    registered_d1: dict[str, str] = Field(default_factory=dict)
    sections: tuple[WorkspaceSection, ...] = ()
    # Search evidence is not a timetable. In particular, a demand group has no slots.
    offering_states: dict[str, OfferingState] = Field(default_factory=dict)
    demand_groups: dict[str, tuple[str, ...]] = Field(default_factory=dict)
    billing_program: str = ""
    current_tkb_rows: tuple[TkbCalendarRow, ...] = ()
    scan_audit: ScanAudit = Field(default_factory=ScanAudit)


class FriendTargetCourse(_Base):
    code: str = Field(..., min_length=2, max_length=24)
    group: str = Field(default="", max_length=32)

    @field_validator("code", "group", mode="after")
    @classmethod
    def _upper_clean(cls, value: str) -> str:
        return value.strip().upper()


class BlockedSection(_Base):
    code: str = Field(..., min_length=2, max_length=24)
    group: str = Field(..., min_length=1, max_length=32)

    @field_validator("code", "group", mode="after")
    @classmethod
    def _upper_clean(cls, value: str) -> str:
        return value.strip().upper()


class CustomBusySlot(_Base):
    day: int = Field(ge=2, le=8)
    start_period: int = Field(ge=1, le=16)
    end_period: int = Field(ge=1, le=16)
    weeks: tuple[Week, ...] = ()
    weeks_raw: str = ""

    @field_validator("weeks", mode="before")
    @classmethod
    def _normalize_weeks_input(cls, value: Any) -> Any:
        if value is None or value == "":
            return ()
        if isinstance(value, str):
            return parse_week_mask(value)
        if isinstance(value, (list, tuple, set, frozenset)):
            cleaned: list[int] = []
            for raw in value:
                if type(raw) in {bool, float}:
                    raise ValueError("Tuần học phải là số nguyên từ 1 đến 53.")
                w = int(raw)
                if not 1 <= w <= 53:
                    raise ValueError("Tuần học phải nằm trong khoảng 1–53.")
                if w not in cleaned:
                    cleaned.append(w)
            return tuple(sorted(cleaned))
        return value

    @field_validator("weeks_raw", mode="before")
    @classmethod
    def _clean_weeks_raw(cls, value: Any) -> str:
        if value is None:
            return ""
        return str(value).strip()[:120]

    @model_validator(mode="after")
    def _validate_period_order(self) -> Self:
        if self.end_period < self.start_period:
            raise ValueError("Tiết kết thúc phải lớn hơn hoặc bằng tiết bắt đầu.")
        if not self.weeks and self.weeks_raw:
            parsed = parse_week_mask(self.weeks_raw)
            object.__setattr__(self, "weeks", tuple(sorted(set(parsed))))
        elif self.weeks:
            object.__setattr__(self, "weeks", tuple(sorted(set(self.weeks))))
        return self


class InteractiveFilter(_Base):
    min_credits: int = Field(default=14, ge=0, le=30)
    max_credits: int = Field(default=18, ge=1, le=30)
    budget_vnd: int | None = Field(default=None, strict=True, ge=0, le=1_000_000_000)
    allowed_prefixes: tuple[str, ...] = ()
    allow_d1_edits: bool = True
    max_d1_edits: int = Field(default=2, ge=0, le=10)
    assume_current_term_passed: bool = True
    enforce_tctl_gate: bool = True
    exclude_projects: bool = True
    exclude_full: bool = True
    tier2_mode: Tier2Mode = "prefer_new"
    retake_min_grade: RetakeThreshold = "C+"
    max_retakes: int | None = Field(default=None, ge=0, le=6)
    allow_retake: bool = True
    prefer_retake_over_hard_specialty: bool = False
    exclude_unmet_kn_specialty: bool = True
    exclude_political_skip: bool = True
    enforce_dhnb_japanese_groups: bool = True
    zero_credit_mode: ZeroCreditMode = "auto"
    zero_credit_buckets: tuple[ZeroCreditBucket, ...] = ()
    focus_track: FocusTrack = "all"
    max_workload: int = Field(default=5, ge=1, le=5)
    min_gap_periods: int = Field(default=2, ge=0, le=12)
    forbid_same_day_switch: bool = False
    pinned_codes: tuple[str, ...] = ()
    excluded_codes: tuple[str, ...] = ()
    force_include_codes: tuple[str, ...] = ()
    locked_groups: dict[str, str] = Field(default_factory=dict)
    custom_busy_slots: tuple[CustomBusySlot, ...] = Field(default=(), max_length=MAX_CUSTOM_BLOCKS)
    friend_targets: tuple[FriendTargetCourse, ...] = Field(default=(), max_length=25)
    friend_match_mode: FriendMatchMode = "off"
    blocked_sections: tuple[BlockedSection, ...] = Field(default=(), max_length=60)
    anchor_plan_courses: tuple[FriendTargetCourse, ...] = Field(default=(), max_length=25)
    anchor_mode: AnchorMode = "auto"
    rank_mode: RankMode = "balanced"
    max_clusters: int = Field(default=80, ge=5, le=200)
    time_limit_seconds: float = Field(default=8.0, gt=0.5, le=60.0)

    @field_validator("force_include_codes", mode="after")
    @classmethod
    def _validate_force_include_codes(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        cleaned: list[str] = []
        for raw in value:
            code = str(raw).strip().upper()
            if code and code not in cleaned:
                cleaned.append(code)
        return tuple(cleaned)

    @field_validator("locked_groups", mode="after")
    @classmethod
    def _validate_locked_groups(cls, value: dict[str, str]) -> dict[str, str]:
        cleaned: dict[str, str] = {}
        for raw_code, raw_grp in value.items():
            code = str(raw_code).strip().upper()
            grp = str(raw_grp).strip().upper()
            if not code or not grp:
                continue
            cleaned[code] = grp
            if len(cleaned) >= 30:
                break
        return cleaned

    @field_validator("focus_track", mode="after")
    @classmethod
    def _validate_focus_track(cls, value: str) -> str:
        return validate_focus_track(value)

    @field_validator("zero_credit_buckets", mode="before")
    @classmethod
    def _validate_zero_credit_buckets(cls, value: Any) -> tuple[str, ...]:
        if value is None:
            return ()
        if isinstance(value, str):
            raw_items: list[Any] = [value]
        elif isinstance(value, (list, tuple, set)):
            raw_items = list(value)
        else:
            raise TypeError("Danh sách nhóm môn 0 TC không hợp lệ.")
        valid_set = set(ZERO_CREDIT_BUCKET_IDS)
        cleaned: list[str] = []
        for raw in raw_items:
            if not isinstance(raw, str):
                raise TypeError("Mã nhóm môn 0 TC phải là chuỗi ký tự.")
            token = raw.strip().lower()
            if not token:
                continue
            if token not in valid_set:
                valid_str = ", ".join(ZERO_CREDIT_BUCKET_IDS)
                raise ValueError(f"Nhóm môn 0 TC '{token}' không hợp lệ (chỉ nhận: {valid_str}).")
            if token not in cleaned:
                cleaned.append(token)
        return tuple(cleaned)

    @field_validator("allowed_prefixes", mode="after")
    @classmethod
    def _validate_hcmut_prefixes(
        cls, value: tuple[str, ...], info: ValidationInfo
    ) -> tuple[str, ...]:
        ctx = info.context if isinstance(info.context, dict) else {}
        raw_ws_prefs = ctx.get("workspace_prefixes") or ()
        extra_ws_prefixes = {
            str(p).strip().upper()
            for p in raw_ws_prefs
            if isinstance(p, str) and re.fullmatch(r"[A-Za-z]{1,4}", p.strip())
        }
        cleaned: list[str] = []
        for raw in value:
            code = raw.strip().upper()
            if not code:
                continue
            if code not in _VALID_CLASS_PREFIXES and code not in extra_ws_prefixes:
                valid = ", ".join(HCMUT_CLASS_PREFIXES)
                raise ValueError(
                    f"Mã nhóm lớp '{code}' không thuộc hệ thống HCMUT (chỉ nhận các mã chuẩn: {valid} và mã mở rộng MyBK)."
                )
            if code not in cleaned:
                cleaned.append(code)
            if len(cleaned) >= 8:
                break
        return tuple(cleaned)

    @model_validator(mode="after")
    def _validate_credit_bounds(self) -> Self:
        if self.min_credits > self.max_credits:
            raise ValueError("Số tín chỉ tối thiểu không được lớn hơn tối đa.")
        return self


# ============================================================================
# Seat Radar & Smart Rubric-Upgrade Watcher Domain Models (Layer 0, Zero PII)
# ============================================================================

SeatSource = Literal["crowd", "observer", "personal"]
RadarCampusPref = Literal["ANY", "CS1", "CS2"]
RadarFocusPillar = Literal["any", "progress", "capstone", "schedule"]
UpgradeShape = Literal["add_course", "swap_course", "swap_section"]
SeatAlertKind = Literal["explicit_watch", "rubric_upgrade"]


class PublicSectionSeat(Model):
    """Strictly public, zero-PII section seat record shared via Crowd/Observer Seat Bus."""

    dot_id: str = ""
    term: str = ""
    course_code: Code
    group: str = Field(min_length=1, max_length=32)
    subgroup: str = Field(default="", max_length=32)
    registered: int = Field(ge=0)
    capacity: int = Field(ge=0)
    restriction_note: str = Field(default="", max_length=240)
    slots: tuple[WorkspaceSlot, ...] = ()
    source: SeatSource = "crowd"
    observed_at: str = ""

    @property
    def label(self) -> str:
        return f"{self.group}/{self.subgroup}" if self.subgroup else self.group

    @property
    def remaining(self) -> int:
        return max(0, self.capacity - self.registered)

    @property
    def is_full(self) -> bool:
        return self.capacity <= 0 or self.registered >= self.capacity

    def to_workspace_section(self) -> WorkspaceSection:
        return WorkspaceSection(
            code=self.course_code,
            group=self.group,
            subgroup=self.subgroup,
            registered=self.registered,
            capacity=self.capacity,
            restriction_note=self.restriction_note,
            slots=self.slots,
        )


class SeatSnapshotEvent(Model):
    """Immutable public seat snapshot event for one course emitted on the SeatFeedHub."""

    dot_id: str = ""
    term: str = ""
    course_code: Code
    sections: tuple[PublicSectionSeat, ...] = ()
    source: SeatSource = "crowd"
    observed_at: str = ""


class SeatWatchRule(Model):
    """Per-session Mode A explicit watchlist rule (RAM-only, max 12 per session)."""

    rule_id: str = Field(min_length=1, max_length=40)
    course_code: Code
    target_group: str = Field(default="", max_length=32)
    allowed_prefixes: tuple[str, ...] = ()
    min_seats: int = Field(default=1, ge=1, le=50)
    fit_current_schedule: bool = True
    campus_pref: RadarCampusPref = "ANY"
    protect_free_weekdays: bool = False
    created_at: str = ""


class SmartRubricWatchConfig(Model):
    """Per-session Mode B Smart Rubric-Upgrade Radar configuration."""

    enabled: bool = False
    min_score_gain: float = Field(default=2.0, ge=0.5, le=30.0)
    focus_pillar: RadarFocusPillar = "any"
    baseline_rank: int = Field(default=1, ge=1, le=500)
    cooldown_seconds: int = Field(default=180, ge=30, le=3600)
    max_alerts_per_hour: int = Field(default=12, ge=1, le=60)


class RubricUpgradeOpportunity(Model):
    """One transparent What-If Rubric v2 upgrade opportunity for a full or newly opened section."""

    opportunity_id: str
    shape: UpgradeShape
    target_code: Code
    target_name: str = ""
    target_group: str
    replaced_code: str = ""
    replaced_group: str = ""
    base_score: float
    new_score: float
    score_delta: float
    top_pillar_id: str = ""
    top_pillar_label: str = ""
    top_pillar_delta: float = 0.0
    registered: int = 0
    capacity: int = 0
    remaining: int = 0
    is_currently_full: bool = True
    week_packed_gain: int = 0
    summary_vi: str = ""
    safe_steps: tuple[dict[str, Any], ...] = ()
    preview_cluster: dict[str, Any] = Field(default_factory=dict)


class SeatAlertEvent(Model):
    """Per-session in-app SSE & Discord alert triggered by a live seat opening."""

    alert_id: str
    kind: SeatAlertKind
    course_code: Code
    course_name: str = ""
    group: str
    registered: int = Field(ge=0)
    capacity: int = Field(ge=0)
    remaining: int = Field(ge=0)
    source: SeatSource = "crowd"
    triggered_at: str
    title_vi: str
    detail_vi: str
    base_score: float | None = None
    new_score: float | None = None
    score_delta: float | None = None
    top_pillar_label: str = ""
    shape: str = ""
    replaced_code: str = ""
    safe_steps: tuple[dict[str, Any], ...] = ()
    preview_cluster: dict[str, Any] = Field(default_factory=dict)

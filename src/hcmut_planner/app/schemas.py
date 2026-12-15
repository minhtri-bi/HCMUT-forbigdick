"""Strict Pydantic request DTOs and payload sanitizers for HTTP API routes (Layer 5)."""

from __future__ import annotations

import re
from time import time as wall_time
from typing import Annotated, Any, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    ValidationError,
    field_validator,
    model_validator,
)

from ..domain.models import MAX_CUSTOM_BLOCKS, CustomBusySlot, InteractiveFilter, WorkspaceData
from ..domain.schedule import parse_week_mask

_COURSE_CODE_RE = re.compile(r"^[A-Z]{2}\d{3}[0-9A-Z]$")


def _sanitize_extra_course_codes(raw_codes: Any, *, max_items: int = 20) -> list[str]:
    """Normalize, validate ([A-Z]{2}\\d{3}[0-9A-Z], incl. CNTN D.3), deduplicate, and cap extra course codes."""
    cleaned: list[str] = []
    if not isinstance(raw_codes, (list, tuple)):
        return cleaned
    for raw in raw_codes:
        if not isinstance(raw, str):
            continue
        code = raw.strip().upper()
        if _COURSE_CODE_RE.fullmatch(code) and code not in cleaned:
            cleaned.append(code)
            if len(cleaned) >= max_items:
                break
    return cleaned


class _RequestDto(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ScanStartRequest(_RequestDto):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)

    mode: Literal["credentials", "interactive", "session"] = "credentials"
    username: str = ""
    password: str = ""
    headless: StrictBool = True
    target_dot_hint: str = ""
    only_codes: list[str] = Field(default_factory=list, max_length=20)
    extra_codes: list[str] = Field(default_factory=list)
    tkb_only: StrictBool = False
    custom_busy_slots: list[CustomBusySlot] = Field(
        default_factory=list, max_length=MAX_CUSTOM_BLOCKS
    )

    @field_validator("mode", "username", "target_dot_hint", mode="before")
    @classmethod
    def _strip_non_password_strings(cls, value: Any) -> Any:
        if isinstance(value, str):
            return value.strip()
        return value

    @field_validator("only_codes", "extra_codes", mode="before")
    @classmethod
    def _strip_only_codes_items(cls, value: Any) -> Any:
        if isinstance(value, list):
            return [item.strip() if isinstance(item, str) else item for item in value]
        return value

    @model_validator(mode="after")
    def _validate_credentials(self) -> Self:
        if self.mode == "credentials" and (not self.username or not self.password):
            raise ValueError("Vui lòng nhập đầy đủ tài khoản và mật khẩu MyBK.")
        cleaned: list[str] = []
        for raw in self.only_codes:
            c = raw.strip().upper()
            if c and c not in cleaned:
                cleaned.append(c)
        self.only_codes = cleaned
        self.extra_codes = _sanitize_extra_course_codes(self.extra_codes, max_items=20)
        return self


class WorkspaceLoadRequest(_RequestDto):
    source: Literal["cache", "demo", "json", "program_demo"] = "cache"
    workspace: WorkspaceData | None = None
    program_id: str = ""
    target_semester: int = Field(default=4, ge=1, le=12)

    @model_validator(mode="after")
    def _validate_workspace_payload(self) -> Self:
        if self.source == "json" and self.workspace is None:
            raise ValueError("Thiếu dữ liệu workspace khi nạp từ nguồn JSON.")
        if self.source == "program_demo" and not self.program_id:
            raise ValueError("Thiếu mã chương trình đào tạo (program_id).")
        return self


class WorkspaceProgramRequest(_RequestDto):
    program_id: str | None = ""

    @field_validator("program_id", mode="before")
    @classmethod
    def _clean_program_id(cls, value: Any) -> str:
        if value is None:
            return ""
        if not isinstance(value, str):
            raise TypeError("Mã chương trình đào tạo (program_id) không hợp lệ.")
        return value.strip()


class FetchExtraCoursesRequest(_RequestDto):
    codes: list[str] = Field(default_factory=list)
    force_include: StrictBool = False

    @field_validator("codes", mode="before")
    @classmethod
    def _strip_codes(cls, value: Any) -> Any:
        if isinstance(value, list):
            return [item.strip() if isinstance(item, str) else item for item in value]
        return value

    @model_validator(mode="after")
    def _validate_codes(self) -> Self:
        self.codes = _sanitize_extra_course_codes(self.codes, max_items=10)
        if not self.codes:
            raise ValueError("Vui lòng chọn ít nhất 1 mã môn hợp lệ (VD: IM1003).")
        return self


class SolveRequest(InteractiveFilter):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class RoadmapCheckSatRequest(_RequestDto):
    workspace_version: int | None = Field(default=None, ge=0)
    codes: list[str] = Field(default_factory=list)
    filter: dict[str, Any] | None = None

    @field_validator("codes", mode="before")
    @classmethod
    def _strip_codes(cls, value: Any) -> Any:
        if isinstance(value, list):
            return [item.strip() if isinstance(item, str) else item for item in value]
        return value

    @model_validator(mode="after")
    def _validate_codes(self) -> Self:
        cleaned: list[str] = []
        seen: set[str] = set()
        for raw in self.codes:
            code = str(raw).strip().upper()
            if not re.fullmatch(r"[A-Z][A-Z0-9]{3,11}", code):
                continue
            if code in seen:
                continue
            seen.add(code)
            cleaned.append(code)
            if len(cleaned) >= 20:
                break
        self.codes = cleaned
        if not self.codes:
            raise ValueError("Cần ít nhất 1 mã môn hợp lệ để kiểm tra SAT.")
        return self


class RepairSelectionRequest(_RequestDto):
    rank: StrictInt = Field(ge=1, le=500)
    selection_id: str = Field(pattern=r"^[a-f0-9]{32}$")


class PlanRepairRequest(RepairSelectionRequest):
    code: str = Field(min_length=1, max_length=24)
    target_group: str = Field(default="", max_length=64)
    protected_codes: tuple[Annotated[str, Field(min_length=1, max_length=24)], ...] = Field(
        default=(), max_length=50
    )


class PlanVariantsRequest(_RequestDto):
    rank: int = Field(default=1, ge=1, le=500)
    base_selection_id: str = Field(max_length=32)
    filter: dict[str, Any] | None = None
    max_variants: int = Field(default=24)

    @field_validator("max_variants", mode="after")
    @classmethod
    def _clamp_max_variants(cls, value: int) -> int:
        return max(1, min(30, int(value)))


class ExportPlanRequest(_RequestDto):
    rank: int = Field(default=1, ge=1, le=500)
    selection_id: str = Field(max_length=32)
    variant_index: StrictInt = Field(default=1, ge=1, le=30)


class CustomCalendarBlock(_RequestDto):
    id: str = Field(default="", max_length=64)
    title: str = Field(min_length=1, max_length=120)
    code: str = Field(default="", max_length=24)
    day: int = Field(ge=2, le=8)
    start_period: int = Field(ge=1, le=16)
    end_period: int = Field(ge=1, le=16)
    room: str = Field(default="", max_length=80)
    note: str = Field(default="", max_length=300)
    color: str = Field(default="violet", max_length=24)
    kind: Literal["custom", "busy"] = "custom"
    weeks: list[int] = Field(default_factory=list, max_length=53)
    weeks_raw: str = Field(default="", max_length=120)

    @field_validator("weeks", mode="before")
    @classmethod
    def _clean_weeks(cls, value: Any) -> list[int]:
        if value is None or value == "":
            return []
        if isinstance(value, str):
            return list(parse_week_mask(value))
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
            return sorted(cleaned)
        raise ValueError("Danh sách tuần học không hợp lệ.")

    @model_validator(mode="after")
    def _validate_period_order(self) -> Self:
        if self.end_period < self.start_period:
            raise ValueError("Tiết kết thúc phải lớn hơn hoặc bằng tiết bắt đầu.")
        if not self.weeks and self.weeks_raw:
            self.weeks = sorted(set(parse_week_mask(self.weeks_raw)))
        return self


class ExamScanRequest(_RequestDto):
    semester: str = Field(default="", pattern=r"^(?:HK\d{2}[123])?$")


class CalendarExportRequest(_RequestDto):
    source: Literal["current_tkb", "plan", "paste", "dkmh_window", "exam_schedule"] = "current_tkb"
    exam_kind: Literal["midterm", "final"] | None = None
    exam_revision: str = Field(default="", max_length=24)
    rank: int = Field(default=1, ge=1, le=200)
    selection_id: str = Field(default="", max_length=32)
    variant_index: StrictInt = Field(default=1, ge=1, le=30)
    raw_paste: str = Field(default="", max_length=120_000)
    semester: str = Field(default="", max_length=32)
    include_dkmh_window: StrictBool = True
    reminder_minutes: int = Field(default=15, ge=0, le=1440)
    color_mode: Literal["rainbow", "mono"] = "rainbow"
    calendar_name: str = Field(default="", max_length=120)
    custom_dkmh_start: str = Field(default="", max_length=40)
    custom_dkmh_end: str = Field(default="", max_length=40)
    plan_scope: Literal["current_week", "full_semester"] = "current_week"
    custom_blocks: list[CustomCalendarBlock] = Field(
        default_factory=list, max_length=MAX_CUSTOM_BLOCKS
    )


class EmptyRequest(_RequestDto):
    pass


class MonitorWebhookSetRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    webhook_url: str
    notify_on: Literal["green", "usable"] = "green"
    send_test: StrictBool = False


class LocalOpenDkmhHighlighterRequest(_RequestDto):
    payload: dict[str, Any]


def _sanitize_dkmh_highlighter_payload(raw: dict[str, Any]) -> dict[str, Any]:
    """Validate and sanitize a BK Plan DKMH highlighter v1 payload."""
    if not isinstance(raw, dict):
        raise TypeError("Payload cấu hình tô sáng phải là một JSON object.")
    if raw.get("app") != "bk-plan-dkmh-highlighter":
        raise ValueError("Trường payload.app không hợp lệ.")
    raw_version = raw.get("version")
    if isinstance(raw_version, bool) or raw_version != 1:
        raise ValueError("Trường payload.version phải bằng 1.")

    raw_targets = raw.get("targets")
    if not isinstance(raw_targets, list):
        raise TypeError("Trường payload.targets phải là một danh sách.")

    plan_label = str(raw.get("plan_label") or "").strip()[:200]
    dot_code = str(raw.get("dot_code") or "").strip().upper()[:40]
    dot_label = str(raw.get("dot_label") or "").strip()[:120]
    raw_updated = raw.get("updated_at")
    if (
        isinstance(raw_updated, (int, float))
        and not isinstance(raw_updated, bool)
        and raw_updated > 0
    ):
        updated_at = int(raw_updated)
    else:
        updated_at = int(wall_time() * 1000)

    valid_actions = {"new", "swap_d1", "keep_d1", "drop_d1"}
    clean_targets: list[dict[str, Any]] = []
    for item in raw_targets[:60]:
        if not isinstance(item, dict):
            continue
        code = str(item.get("code") or "").strip().upper()[:24]
        if not code:
            continue
        raw_action = str(item.get("action") or "new").strip().lower()
        action = raw_action if raw_action in valid_actions else "new"
        clean_targets.append(
            {
                "step": str(item.get("step") or "").strip()[:40],
                "action": action,
                "code": code,
                "name": str(item.get("name") or "").strip()[:140],
                "from_group": str(item.get("from_group") or "").strip()[:32],
                "to_group": str(item.get("to_group") or "").strip()[:32],
                "tight": bool(item.get("tight", False)),
                "schedule": str(item.get("schedule") or "").strip()[:180],
            }
        )

    return {
        "app": "bk-plan-dkmh-highlighter",
        "version": 1,
        "plan_label": plan_label,
        "dot_code": dot_code,
        "dot_label": dot_label,
        "updated_at": updated_at,
        "targets": clean_targets,
    }


class CatalogFetchRequest(_RequestDto):
    keys: list[str] = Field(min_length=1, max_length=8)

    @model_validator(mode="after")
    def _validate_keys(self) -> Self:
        cleaned = list(dict.fromkeys(k.strip() for k in self.keys if k.strip()))
        if not cleaned:
            raise ValueError("Danh sách mã CTĐT cần tải không được để trống.")
        self.keys = cleaned
        return self


class RadarExplicitRuleAddRequest(_RequestDto):
    course_code: str = Field(min_length=4, max_length=12)
    target_group: str = Field(default="", max_length=32)
    allowed_prefixes: list[str] = Field(default_factory=list, max_length=8)
    min_seats: StrictInt = Field(default=1, ge=1, le=50)
    fit_current_schedule: StrictBool = True
    campus_pref: Literal["ANY", "CS1", "CS2"] = "ANY"
    protect_free_weekdays: StrictBool = False

    @model_validator(mode="after")
    def _validate_course(self) -> Self:
        code = self.course_code.strip().upper()
        if not _COURSE_CODE_RE.fullmatch(code):
            raise ValueError(
                "Mã môn học phải gồm 6 ký tự chuẩn HCMUT (VD: CO2039, EE2001, PE1003)."
            )
        self.course_code = code
        self.target_group = self.target_group.strip().upper()
        cleaned_prefs: list[str] = []
        for raw in self.allowed_prefixes:
            p = str(raw).strip().upper()
            if p and re.fullmatch(r"[A-Z]{1,4}", p) and p not in cleaned_prefs:
                cleaned_prefs.append(p)
        self.allowed_prefixes = cleaned_prefs
        return self


class RadarRuleRemoveRequest(_RequestDto):
    rule_id: str = Field(min_length=1, max_length=40)


class RadarSmartConfigRequest(_RequestDto):
    enabled: StrictBool = False
    min_score_gain: float = Field(default=2.0, ge=0.5, le=30.0)
    focus_pillar: Literal["any", "progress", "capstone", "schedule"] = "any"
    baseline_rank: StrictInt = Field(default=1, ge=1, le=500)
    cooldown_seconds: StrictInt = Field(default=180, ge=30, le=3600)
    max_alerts_per_hour: StrictInt = Field(default=12, ge=1, le=60)


class RadarDiscoverRequest(_RequestDto):
    baseline_rank: StrictInt = Field(default=1, ge=1, le=500)
    min_score_gain: float = Field(default=1.0, ge=0.5, le=30.0)
    focus_pillar: Literal["any", "progress", "capstone", "schedule"] = "any"
    max_opportunities: StrictInt = Field(default=10, ge=1, le=20)


class RadarWebhookSetRequest(_RequestDto):
    webhook_url: str
    send_test: StrictBool = False


class RadarPersonalRefreshRequest(_RequestDto):
    codes: list[str] = Field(default_factory=list, max_length=10)

    @model_validator(mode="after")
    def _clean_codes(self) -> Self:
        self.codes = _sanitize_extra_course_codes(self.codes, max_items=10)
        return self


class RadarSessionWatchRequest(_RequestDto):
    active: StrictBool
    max_duration_minutes: StrictInt = Field(default=30, ge=5, le=240)
    interval_seconds: StrictInt = Field(default=35, ge=30, le=180)


class RadarCourseGroupsRequest(_RequestDto):
    course_code: str = Field(min_length=4, max_length=10)

    @model_validator(mode="after")
    def _clean_code(self) -> Self:
        code = self.course_code.strip().upper()
        if not _COURSE_CODE_RE.fullmatch(code):
            raise ValueError("Mã môn không hợp lệ (VD: CO2039, EE2003, MT1003).")
        self.course_code = code
        return self


class ObserverSessionInjectRequest(_RequestDto):
    cookies: list[dict[str, Any]] | str
    ttl_seconds: StrictInt = Field(default=7200, ge=60, le=14400)
    dot_id: str = Field(default="", max_length=40)
    hoc_ky_id: str = Field(default="", max_length=24)
    term: str = Field(default="", max_length=24)


def _format_validation_error(exc: ValidationError) -> str:
    errs = exc.errors()
    if not errs:
        return "Dữ liệu yêu cầu không hợp lệ."
    first = errs[0]
    if first["type"] == "too_long" and first["loc"][-1:] in (
        ("custom_busy_slots",),
        ("custom_blocks",),
    ):
        return f"Tối đa {MAX_CUSTOM_BLOCKS} khối lịch riêng. Hãy xóa bớt trước khi tiếp tục."
    msg = str(first.get("msg", "Dữ liệu không hợp lệ"))
    if msg.startswith("Value error, "):
        msg = msg.removeprefix("Value error, ")
    loc = ".".join(str(p) for p in first.get("loc", ()) if p != "__root__")
    return f"{loc}: {msg}" if loc else msg

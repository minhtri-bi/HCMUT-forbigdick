"""Source-bound undergraduate summer tuition estimates, not invoices or payment instructions."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from functools import lru_cache
from importlib.resources import files
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..domain.grade import is_grade_attempted
from ..domain.models import WorkspaceCourse, WorkspaceData, WorkspaceSection
from ..domain.schedule import campus
from ..domain.text import norm_alnum, norm_group_key
from .config import JP_CULTURE_CODE, OISP_SOFT_SKILL_CODE, is_japanese_language_course, pe_part


class _SourceData(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


_Positive = Annotated[int, Field(gt=0)]
_Term = Annotated[str, Field(pattern=r"^HK[0-9]{2}[123]$")]
_Program = Literal["CQ", "CTTA", "CTTT", "CTQT", "CTNB", "CTHNB", "VLVH", "DTTXA"]
_Text = Annotated[str, Field(min_length=1)]


class _Rate(_SourceData):
    programs: Annotated[tuple[_Program, ...], Field(min_length=1)]
    standard: _Positive  # Online, CS2, practical and supervised project/thesis courses
    direct_cs1: _Positive
    table: _Text


class _Special(_SourceData):
    table: _Text
    proposal_credits: _Positive
    english_1a_to_4a_credits: _Positive
    english_5a_credits: _Positive
    pe_university_facility: _Positive
    pe_sports_center_cs2: _Positive
    pe_sports_center_cs1: _Positive
    audit_soft_skill_per_topic: _Positive
    japanese_culture_repeat: _Positive


class _Policy(_SourceData):
    policy_id: _Text
    effective_from: _Term
    effective_through: _Term
    currency: Literal["VND"]
    source_url: Annotated[str, Field(pattern=r"^https://hcmut\.edu\.vn/bai-viet/[a-z0-9-]+$")]
    supersedes: _Text
    registration_source: Annotated[str, Field(pattern=r"^https://mybk\.hcmut\.edu\.vn/")]
    demand_group_source: Annotated[str, Field(pattern=r"^https://mybk\.hcmut\.edu\.vn/")]
    per_billable_credit: Annotated[tuple[_Rate, ...], Field(min_length=1)]
    special: _Special

    @model_validator(mode="after")
    def _ordered_period(self) -> Self:
        if self.effective_through < self.effective_from:
            raise ValueError("reversed tuition policy period")
        return self


class _Catalog(_SourceData):
    schema_version: Literal[1]
    policies: Annotated[tuple[_Policy, ...], Field(min_length=1)]


_CATALOG = _Catalog.model_validate_json(
    files(__package__).joinpath("data/tuition_rates.json").read_bytes()
)


@lru_cache(maxsize=128)
def _term_code(term: str) -> str:
    # A dated term is required. A round (D3), an opaque hocKyId or undated HK3 is not a year.
    m = re.fullmatch(
        r"(?:HK\s*)?(?:20)?([0-9]{2}[123])(?:[_-](?:D[0-9]+|HC|BS))?", term.strip().upper()
    )
    return f"HK{m[1]}" if m else ""


@lru_cache(maxsize=128)
def _policy(term: str) -> _Policy | None:
    code = _term_code(term)
    if not code.endswith("3"):
        return None
    matches = [p for p in _CATALOG.policies if p.effective_from <= code <= p.effective_through]
    return matches[0] if len(matches) == 1 else None


def tuition_policy_id(term: str) -> str:
    policy = _policy(term)
    return policy.policy_id if policy else "unknown"


@dataclass(frozen=True, slots=True)
class FeeItem:
    code: str
    group: str
    billable_credits: int | None
    lower_bound: int | None
    upper_bound: int | None
    reason: str


# Enrolment/group permissions are not financial metadata. In particular, OISP, A and CC
# can each describe more than one fee schedule. Do not use the academic track default (CQ).
_PROGRAM_MARKERS = {
    "CQ": r"cq|b2|bang 2|chinh quy|tieu chuan|dai tra",
    "CTTA": r"ctta|chuong trinh tieng anh|(?:day va hoc|giang day|dao tao) bang tieng anh",
    "CTTT": r"cttt|tien tien",
    "CTQT": r"ctqt|chuyen tiep quoc te",
    "CTNB": r"ctnb|chuyen tiep nhat ban",
    "CTHNB": r"cthnb|dhnb|dinh huong nhat(?: ban)?",
    "VLVH": r"vlvh|vua lam vua hoc",
    "DTTXA": r"dttxa|ddtxa|dao tao tu xa",
}
_PROGRAM_PATTERNS = {key: re.compile(rf"\b(?:{expr})\b") for key, expr in _PROGRAM_MARKERS.items()}
_UNSUPPORTED = re.compile(
    r"\b(?:pfiev|viet phap|cao hoc|thac si|tien si|sau dai hoc|ncs|cntn|tai nang|song nganh|"
    r"dao tao thuong xuyen|dttx|lien ket quoc te)\b"
)


@lru_cache(maxsize=512)
def _billing_program(*metadata: str) -> str:
    text = " ; ".join(norm_alnum(part) for part in metadata if part)
    if _UNSUPPORTED.search(text):
        return ""
    matches = [key for key, pattern in _PROGRAM_PATTERNS.items() if pattern.search(text)]
    if matches == ["CQ"] and re.search(r"\b(?:oisp|clc|chat luong cao|quoc te)\b", text):
        return ""
    return matches[0] if len(matches) == 1 else ""


_PRACTICAL_COURSE = r"thi nghiem|thuc hanh|thuc tap xuong|do an|de cuong luan van|luan van tot nghiep|khoa luan tot nghiep"
_LOWER_KINDS = re.compile(
    rf"^(?:(?:hoc phan|hinh thuc|mon hoc|lop|hoc) )?(?:lab(?:oratory)?|online|truc tuyen|"
    rf"e learning|workshop|project|thesis|practical|tn|th|{_PRACTICAL_COURSE})\b"
)
_LOWER_TITLES = re.compile(rf"^(?:{_PRACTICAL_COURSE})\b")
_PROPOSAL = re.compile(r"^(?:de cuong luan van|thesis proposal)\b")
_INTERNSHIP = re.compile(
    r"\b(?:thuc tap ngoai truong|thuc tap tot nghiep|ttnt|off campus internship)\b"
)
_AUDIT_ENGLISH = re.compile(r"^(?:anh van|tieng anh) (?:theo nhu cau |nhu cau |co ban )?([1-5])a\b")
_OISP = {"CTTA", "CTTT", "CTQT", "CTNB", "CTHNB"}


def _venues(section: WorkspaceSection | None, demand: tuple[str, ...]) -> set[str]:
    if section is not None:
        venues: set[str] = {
            slot.campus if slot.campus != "UNKNOWN" else campus("", slot.room)
            for slot in section.slots
        }
        declared = campus(section.offering_type, "") if section.offering_type else "UNKNOWN"
        if declared != "UNKNOWN":
            venues.discard("UNKNOWN")
            venues.add(declared)
        elif section.has_tba or not venues:
            venues.add("UNKNOWN")
        return venues
    # MyBK summer demand preferences: 12 and 21 permit either campus, in opposite order.
    venues = set()
    for label in demand:
        if label.upper() in {"N1--", "N1"}:
            venues.add("CS1")
        elif label.upper() in {"N2--", "N2"}:
            venues.add("CS2")
        else:
            venues.update(("CS1", "CS2"))
    return venues or {"UNKNOWN"}


def _credit_evidence(
    ws: WorkspaceData, course: WorkspaceCourse, section: WorkspaceSection | None
) -> set[int]:
    # Specific group evidence outranks a course default. Two same-term observations of
    # the same group must agree; a prior term, sibling subgroup or absent TC HP is no evidence.
    values: set[int] = set()
    if section is not None:
        if section.billable_credits is not None:
            values.add(section.billable_credits)
        if ws.current_tkb_rows:
            label = norm_group_key(section.label)
            term = _term_code(ws.term)
            values.update(
                row.billable_credits
                for row in ws.current_tkb_rows
                if row.code == course.code
                and row.billable_credits is not None
                and _term_code(row.semester) == term
                and norm_group_key(row.group) == label
            )
    if not values and course.billable_credits is not None:
        values.add(course.billable_credits)
    return values


def _pe_note(policy: _Policy, part: int | None, venues: set[str]) -> str:
    if part not in (1, 2):
        return "Chưa có đơn giá GDTC cho học phần này trong bảng 1.3."
    special = policy.special

    def vnd(amount: int) -> str:
        return f"{amount:,}".replace(",", ".")

    options = [f"{vnd(special.pe_university_facility)}đ tại sân của trường"]
    if venues != {"CS2"}:
        options.append(f"{vnd(special.pe_sports_center_cs1)}đ tại sân của trung tâm ở CS1")
    if venues != {"CS1"}:
        options.append(f"{vnd(special.pe_sports_center_cs2)}đ tại sân của trung tâm ở CS2")
    return f"GDTC dự kiến {', '.join(options)}; chưa tính phụ thu theo môn và số buổi."


def section_fee(
    ws: WorkspaceData, course: WorkspaceCourse, section: WorkspaceSection | None
) -> FeeItem:
    """Price one real group or the union of a course's actual demand options (no fake slots)."""
    demand = ws.demand_groups.get(course.code, ()) if section is None else ()
    label = section.label if section is not None else ", ".join(demand)

    def item(
        reason: str, credits: int | None = None, low: int | None = None, high: int | None = None
    ) -> FeeItem:
        return FeeItem(course.code, label, credits, low, high, reason)

    policy = _policy(ws.term)
    if policy is None:
        return item("Chưa có biểu phí hè áp dụng cho học kỳ này.")
    if section is not None and section.code != course.code:
        return item("Mã môn của nhóm không khớp với học phần.")
    name = norm_alnum(course.name)
    billing_term = (section.billing_term if section else "") or course.billing_term
    term = _term_code(ws.term)
    previous = f"{term[:-1]}2"
    if _INTERNSHIP.search(name):
        if not billing_term and _term_code(ws.active_term) == previous and course.code in ws.active:
            billing_term = previous
        if not billing_term and any(
            row.code == course.code and _term_code(row.semester) == previous
            for row in ws.current_tkb_rows
        ):
            billing_term = previous
        if _term_code(billing_term) == previous:
            return item(f"Thực tập đã tính vào {previous}, không thu lại trong kỳ hè.", 0, 0, 0)
        if not billing_term:
            return item(
                "Chưa xác nhận kỳ thu phí thực tập; học trong hè không đồng nghĩa với thu phí kỳ hè."
            )
    if billing_term and _term_code(billing_term) != term:
        return item("Kỳ thu phí chưa xác nhận hoặc không khớp kỳ đang lập kế hoạch.")

    venues = _venues(section, demand)
    part = pe_part(course.code, course.name, course.groups)
    if part is not None or course.code.startswith("PE") or "giao duc the chat" in name:
        return item(_pe_note(policy, part, venues))
    if course.code == "MI1003" or "giao duc quoc phong" in name:
        return item(
            "Học riêng GDQP-AN: cần xác nhận học phí với Trung tâm Giáo dục quốc phòng và an ninh."
        )

    explicit = (section.billing_program if section else "") or ws.billing_program
    program = (
        _billing_program(explicit)
        if explicit
        else _billing_program(ws.program_code, ws.program_name, ws.program_id)
    )
    english = _AUDIT_ENGLISH.match(name)
    if english:
        program = "CQ"  # Table 1.3, item 6: CQ audit rate regardless of the student's program.
    if not program:
        return item(
            "Chưa xác định được chương trình tính phí từ dữ liệu của nhóm hoặc chương trình đào tạo."
        )
    if program == "VLVH" and ws.cohort_year is not None and ws.cohort_year <= 2020:
        # III.3.b has a separate regime for Vietnamese-medium courses. The language
        # of instruction is not part of the workspace evidence.
        return item(
            "VLVH khóa 2020 trở về trước: cần xác nhận ngôn ngữ giảng dạy và diện thu theo mục III.3.b."
        )

    values = _credit_evidence(ws, course, section)
    special = policy.special
    if (
        program in _OISP
        and (course.code == OISP_SOFT_SKILL_CODE or "ky nang mem" in name)
        and course.credits == 0
    ):
        if "chuyen de" in name and ("co ban" in name or "nang cao" in name):
            return item(
                "Kỹ năng mềm dự thính: tính riêng theo chuyên đề (bảng 1.3).",
                None,
                special.audit_soft_skill_per_topic,
                special.audit_soft_skill_per_topic,
            )
        return item("Kỹ năng mềm thu theo chuyên đề; chưa rõ số chuyên đề đăng ký.")
    if (course.code == JP_CULTURE_CODE or "van hoa nhat" in name) and course.credits == 0:
        if program in _OISP and any(
            g.code == course.code and g.letter != "MT" and (g.attempted or is_grade_attempted(g))
            for g in ws.grades
        ):
            return item(
                "Văn hóa Nhật từ lần học thứ hai: thu theo học phần (bảng 1.3).",
                None,
                special.japanese_culture_repeat,
                special.japanese_culture_repeat,
            )
        return item("Chưa đủ dữ liệu về lần học Văn hóa Nhật để tính phí theo bảng 1.3.")
    if course.credits == 0 and is_japanese_language_course(course.code, course.name):
        return item("Học phí tiếng Nhật phụ thuộc chương trình, số lần học và học phần thành phần.")

    proposal = bool(_PROPOSAL.match(name))
    if proposal:
        values.add(special.proposal_credits)
    elif english:
        values.add(
            special.english_5a_credits if english[1] == "5" else special.english_1a_to_4a_credits
        )
    if len(values) > 1:
        return item("Các nguồn không thống nhất về số tín chỉ học phí của nhóm.")
    # I.2.d: ordinary audit classes are charged per registered credit. This is an
    # estimate, never a grade-derived TCTL count or a scraper's guessed 3-credit default.
    credits = next(iter(values), None)
    if credits is None and course.credits > 0 and not course.credits_estimated:
        credits = course.credits
    if credits is None or (credits == 0 and course.credits == 0):
        return item(
            "Chưa rõ tín chỉ học phí hoặc khoản thu riêng; 0 TC học không có nghĩa là miễn phí."
        )

    offering = norm_alnum(section.offering_type) if section else ""
    supervised = proposal or bool(
        _LOWER_KINDS.match(offering) if offering else _LOWER_TITLES.match(name)
    )
    observed_direct = (
        section is not None and "CS1" in venues and ("CS2" in venues or "ONLINE" in venues)
    )
    if observed_direct and not supervised and program in {"CQ", "VLVH", "DTTXA"}:
        return item(
            "Nhóm có buổi học ở nhiều cơ sở hoặc hình thức; chưa xác nhận được đơn giá áp dụng.",
            credits,
        )
    # Evaluate every matching row; contradictory rates with equal specificity are not a range.
    rates = set()
    for row in policy.per_billable_credit:
        if program not in row.programs:
            continue
        if supervised or venues <= {"CS2", "ONLINE"}:
            rates.add((row.standard, row.standard))
        elif venues == {"CS1"}:
            rates.add((row.direct_cs1, row.direct_cs1))
        else:
            rates.add((min(row.standard, row.direct_cs1), max(row.standard, row.direct_cs1)))
    if len(rates) != 1:
        return item("Không có đơn giá duy nhất cho chương trình và loại lớp này.", credits)
    low, high = rates.pop()
    unit_price = f"{low:,}" if low == high else f"{low:,}–{high:,}"
    detail = f"{program} · {unit_price.replace(',', '.')} đ/TC"
    if proposal or english:
        detail += " · quy đổi theo bảng 1.3"
    elif not values:
        detail += " · ước tính theo TC học phần"
    if low != high:
        detail += " · tùy cơ sở mở lớp"
    return item(detail, credits, credits * low, credits * high)


def quote_tuition(ws: WorkspaceData, items: Iterable[FeeItem]) -> dict[str, Any]:
    """Aggregate selected items once. Only exact estimates belong in the known subtotal."""
    policy = _policy(ws.term)
    rows = []
    missing: dict[str, None] = {}
    known = lower = upper = 0
    has_lower = False
    for item in items:
        lo, hi = item.lower_bound, item.upper_bound
        if lo is not None:
            lower += lo
            has_lower = True
        if hi is None:
            missing[item.code] = None
        else:
            upper += hi
            if lo == hi:
                known += hi
        rows.append(
            {
                "code": item.code,
                "group": item.group,
                "billable_credits": item.billable_credits,
                "lower_bound": lo,
                "upper_bound": hi,
                "reason": item.reason,
            }
        )
    bounded = policy is not None and not missing
    return {
        "policy_id": policy.policy_id if policy else "unknown",
        "source_url": policy.source_url if policy else "",
        "status": ("estimated" if lower == upper else "range") if bounded else "unknown",
        "known_amount": known,
        "lower_bound": lower if bounded or has_lower else None,
        "upper_bound": upper if bounded else None,
        "missing_codes": list(missing),
        "items": rows,
    }

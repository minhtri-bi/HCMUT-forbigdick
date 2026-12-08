"""Declarative HCMUT Zero-Credit Course & Non-Course Milestone Engine.

Single Source of Truth for HCMUT 0-TC mandatory/elective course buckets, program track/cohort
profiles, solver cap policies, 11-credit semester floor checks, and graduation/progression gates
across all 13 faculties and cohorts (QĐ 3538/2025, QĐ 4705/2025, QĐ 1260 & 1862/2026).
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from functools import lru_cache
from importlib.resources import files
from typing import Any, Literal
from unicodedata import combining, normalize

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

CNTN_D3_RE = re.compile(r"^[A-Z]{2}\d{3}[A-Z]$")
_PE_PART1_FALLBACK = frozenset(
    {
        "PE1001",
        "PE1009",
        "PE1011",
        "PE1013",
        "PE1015",
        "PE1017",
        "PE1019",
        "PE1021",
        "PE1023",
        "PE1025",
        "PE1027",
        "PE1053",
        "PE1057",
        "PE1061",
    }
)
_PE_PART2_FALLBACK = frozenset(
    {
        "PE1002",
        "PE1033",
        "PE1035",
        "PE1037",
        "PE1039",
        "PE1041",
        "PE1043",
        "PE1045",
        "PE1047",
        "PE1049",
        "PE1051",
        "PE1055",
        "PE1059",
        "PE1063",
    }
)
_PE_PART3_FALLBACK = frozenset({"PE1003"})

_PRIMARY_PREFIX_TO_FACULTY: dict[str, str] = {
    "CO": "cse",
    "EE": "ee",
    "ME": "ck",
    "CH": "ch",
    "CI": "xd",
    "IM": "im",
    "AS": "as",
    "EN": "mt",
    "GE": "ge",
    "TR": "gt",
    "MA": "ma",
}

_FRENCH_LANG_CODES = frozenset({"LA1011", "LA1013", "LA1015", "LA1017", "LA3021", "LA3023"})


@lru_cache(maxsize=2048)
def _fold_vi(text: str) -> str:
    decomposed = normalize("NFKD", (text or "").casefold()).replace("đ", "d")
    return " ".join("".join(ch for ch in decomposed if not combining(ch)).split())


@lru_cache(maxsize=1)
def load_requirements_config() -> dict[str, Any]:
    """Load packaged declarative HCMUT requirements & milestone configuration."""
    raw = files("hcmut_planner").joinpath("hcmut_requirements.json").read_text(encoding="utf-8")
    data = json.loads(raw)
    return data if isinstance(data, dict) else {}


_CFG = load_requirements_config()
_JP_CFG: Mapping[str, Any] = _CFG.get("japanese_language") or {}
_SK_CFG: Mapping[str, Any] = _CFG.get("supplementary_skills_k25") or {}
_OISP_CFG: Mapping[str, Any] = _CFG.get("oisp_skills_k24") or {}
_REM_CFG: Mapping[str, Any] = _CFG.get("remedial_english") or {}
_SHCD_CFG: Mapping[str, Any] = _CFG.get("shcd") or {}
_CNTN_CFG: Mapping[str, Any] = _CFG.get("cntn_d3") or {}
_FLOOR_CFG: Mapping[str, Any] = _CFG.get("credit_floor") or {}
_MILESTONE_CFG: Mapping[str, Any] = _CFG.get("milestones") or {}

CNTN_D3_FACULTIES: frozenset[str] = frozenset(_CNTN_CFG.get("faculties") or ())
JP_DHNB_K24_CODES: frozenset[str] = frozenset(_JP_CFG.get("dhnb_k24_or_earlier") or ())
JP_DHNB_K25_PAIRS: tuple[tuple[str, str], ...] = tuple(
    (str(p[0]).upper(), str(p[1]).upper())
    for p in (_JP_CFG.get("dhnb_k25_plus_pairs") or ())
    if isinstance(p, (list, tuple)) and len(p) == 2
)
JP_DHNB_K25_KT_CODES: frozenset[str] = frozenset(p[0] for p in JP_DHNB_K25_PAIRS)
JP_DHNB_K25_KN_CODES: frozenset[str] = frozenset(p[1] for p in JP_DHNB_K25_PAIRS)
JP_DHNB_K25_CODES: frozenset[str] = JP_DHNB_K25_KT_CODES | JP_DHNB_K25_KN_CODES
JP_CTQT_NUT_GENERAL_CODES: frozenset[str] = frozenset(
    _JP_CFG.get("ctqt_japan_nut_ee_general") or ()
)
JP_CTQT_NUT_EE_CODES: frozenset[str] = frozenset(_JP_CFG.get("ctqt_japan_nut_ee_specialized") or ())
JP_CTQT_NUT_ALL_CODES: frozenset[str] = JP_CTQT_NUT_GENERAL_CODES | JP_CTQT_NUT_EE_CODES
ALL_JAPANESE_LANGUAGE_CODES: frozenset[str] = (
    JP_DHNB_K24_CODES | JP_DHNB_K25_CODES | JP_CTQT_NUT_ALL_CODES
)
JP_CULTURE_CODE: str = str(_JP_CFG.get("culture_course") or "SP1043").upper()

SK_SUPPLEMENTARY_CODES: frozenset[str] = frozenset(_SK_CFG.get("codes") or ())
OISP_SOFT_SKILL_CODE: str = str(_OISP_CFG.get("soft_skill_code") or "SP1041").upper()
OISP_SOCIAL_SKILL_CODES: frozenset[str] = frozenset(_OISP_CFG.get("social_skill_codes") or ())
OISP_ALL_ZERO_SP_CODES: frozenset[str] = OISP_SOCIAL_SKILL_CODES | frozenset(
    {OISP_SOFT_SKILL_CODE, JP_CULTURE_CODE}
)
REMEDIAL_ENGLISH_CODES: frozenset[str] = frozenset(_REM_CFG.get("codes") or ())
SHCD_SCHEDULABLE_CODES: frozenset[str] = frozenset(_SHCD_CFG.get("schedulable_codes") or ())
SHCD_PERIODIC_CODES: frozenset[str] = frozenset(_SHCD_CFG.get("periodic_codes") or ())
SHCD_FINAL_YEAR_CODES: frozenset[str] = frozenset(_SHCD_CFG.get("final_year_codes") or ())
CTXH_CODE: str = str(_SHCD_CFG.get("non_schedulable_ctxh_code") or "SA4001").upper()
LAB_SAFETY_FACULTIES: frozenset[str] = frozenset(
    (_MILESTONE_CFG.get("lab_safety_lms") or {}).get("lab_faculties") or ()
)
CREDIT_FLOOR_MIN_CREDITS: int = int(_FLOOR_CFG.get("min_semester_credits") or 11)
CREDIT_FLOOR_EXCLUDED_CODES: frozenset[str] = frozenset(_FLOOR_CFG.get("excluded_codes") or ())
CREDIT_FLOOR_EXCEPTION_NOTE: str = str(_FLOOR_CFG.get("audit_exception_note") or "")

EXIT_LANGUAGE_ALIASES: dict[str, frozenset[str]] = {
    str(k).upper(): frozenset(str(v).upper() for v in vals)
    for k, vals in (_CFG.get("exit_language_codes") or {}).items()
}
NON_COURSE_CERT_PREFIXES: tuple[str, ...] = ("ENG_", "JPN_", "FRA_", "CNTT", "MOS")


_NON_CNTN_D3_PREFIXES = frozenset({"PE", "MI", "SA", "SK", "SP", "LA"})


def is_cntn_d3_code(code: str) -> bool:
    """Return True iff ``code`` matches HCMUT CNTN D.3 extension code pattern ``^[A-Z]{2}\\d{3}[A-Z]$``."""
    upper = (code or "").strip().upper()
    if len(upper) != 6 or upper[:2] in _NON_CNTN_D3_PREFIXES:
        return False
    return bool(CNTN_D3_RE.fullmatch(upper))


def is_shcd_schedulable_code(code: str) -> bool:
    """Return True iff ``code`` is a schedulable SHCD/student-activity hall course (`SA0001`–`SA0009`)."""
    upper = (code or "").strip().upper()
    return upper in SHCD_SCHEDULABLE_CODES


def is_non_schedulable_grad_condition_code(code: str) -> bool:
    """Return True iff ``code`` is a non-schedulable graduation condition/certificate (`SA4001`, `ENG_*`, etc.)."""
    upper = (code or "").strip().upper()
    if not upper:
        return False
    if upper == CTXH_CODE:
        return True
    if upper.startswith(NON_COURSE_CERT_PREFIXES):
        return True
    return upper.startswith("SA") and upper not in SHCD_SCHEDULABLE_CODES


def _detect_pe_part(code: str, name: str = "", groups: tuple[str, ...] = ()) -> int | None:
    upper = (code or "").strip().upper()
    if not upper.startswith("PE") and not any(g == "J" or g.startswith("J.") for g in groups):
        return None
    if "J.1" in groups:
        return 1
    if "J.2" in groups:
        return 2
    if "J.3" in groups:
        return 3
    m = re.search(r"(?:hoc\s+phan|hp|phan)\s*([123])\b", _fold_vi(name))
    if m:
        return int(m.group(1))
    if upper in _PE_PART1_FALLBACK:
        return 1
    if upper in _PE_PART2_FALLBACK:
        return 2
    if upper in _PE_PART3_FALLBACK:
        return 3
    return None


def _infer_verified_intake_year(student_class: str = "", program_name: str = "") -> int | None:
    sclass = (student_class or "").strip()
    if sclass:
        km = re.search(r"\bK(19|2[0-9])\b", sclass, re.IGNORECASE)
        if km:
            return 2000 + int(km.group(1))
        cm = re.search(r"(?:^|[\s_-])[A-Z]{2,4}(2[0-9])(?:[A-Z0-9]|$)", sclass.upper())
        if cm:
            return 2000 + int(cm.group(1))
    pname = (program_name or "").strip()
    if pname:
        km2 = re.search(r"\bK(19|2[0-9])\b", pname, re.IGNORECASE)
        if km2:
            return 2000 + int(km2.group(1))
    return None


def _infer_edition_year(text: str) -> int | None:
    m = re.search(r"(201\d|202\d)", text or "")
    return int(m.group(1)) if m else None


def _infer_faculty_short_id(
    *,
    faculty_id: str = "",
    program_id: str = "",
    faculty_name: str = "",
    program_name: str = "",
    primary_prefixes: Iterable[str] = (),
) -> str:
    raw_fid = (faculty_id or "").strip().lower()
    if re.fullmatch(r"[a-z]{2,4}", raw_fid):
        return raw_fid
    pid = (program_id or "").strip().lower()
    if "__" in pid:
        head = pid.split("__", 1)[0].strip()
        if re.fullmatch(r"[a-z]{2,4}", head):
            return head
    slug = _fold_vi(f"{faculty_name} {program_name}")
    if "viet phap" in slug or "pfiev" in slug:
        return "vp"
    if "tien tien" in slug or "cttt" in slug:
        return "tt"
    if "hoa hoc" in slug or "thuc pham" in slug or "sinh hoc" in slug:
        return "ch"
    if "co khi" in slug or "det may" in slug or "co dien tu" in slug:
        return "ck"
    if "dien" in slug or "vi mach" in slug or "tu dong hoa" in slug:
        return "ee"
    if "xay dung" in slug or "kien truc" in slug:
        return "xd"
    if "giao thong" in slug or "hang khong" in slug or "tau thuy" in slug or "o to" in slug:
        return "gt"
    if "vat lieu" in slug:
        return "ma"
    if "moi truong" in slug or "tai nguyen" in slug:
        return "mt"
    if "dia chat" in slug or "dau khi" in slug:
        return "ge"
    if "khoa hoc ung dung" in slug or "co ky thuat" in slug or "vat ly ky thuat" in slug:
        return "as"
    if "quan ly cong nghiep" in slug or "qlcn" in slug or "logistics" in slug:
        return "im"
    if "may tinh" in slug or "khmt" in slug or "ktmt" in slug:
        return "cse"
    for p in primary_prefixes:
        pu = str(p).strip().upper()
        if pu in _PRIMARY_PREFIX_TO_FACULTY:
            return _PRIMARY_PREFIX_TO_FACULTY[pu]
    return ""


@dataclass(frozen=True, slots=True)
class StudentTrackProfile:
    """Resolved HCMUT program track, cohort band, and applicable zero-credit policy profile."""

    track: TrackId
    track_label: str
    track_short: str
    cohort_year: int | None
    cohort_band: CohortBand
    is_oisp: bool
    faculty_id: str
    is_lab_faculty: bool
    expected_pe_prefix: str
    sk_quota: int
    sk_max_per_term: int
    sk_yearly_milestones: tuple[tuple[int, int], ...]
    requires_sp_oisp: bool
    requires_cntn_d3: bool
    requires_jp_lang: bool
    requires_jp_culture: bool
    jp_curriculum_variant: str  # dhnb_k24 | dhnb_k25 | ctqt_nut_ee | none
    exit_lang_code: str
    exit_lang_codes: tuple[str, ...]
    exit_lang_label: str
    academic_year: int
    mos_required: bool
    cnttcb_required: bool
    k24_gened_gates_applicable: bool
    confidence_note: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "track": self.track,
            "track_label": self.track_label,
            "track_short": self.track_short,
            "cohort_year": self.cohort_year,
            "cohort_band": self.cohort_band,
            "is_oisp": self.is_oisp,
            "faculty_id": self.faculty_id,
            "is_lab_faculty": self.is_lab_faculty,
            "expected_pe_prefix": self.expected_pe_prefix,
            "sk_quota": self.sk_quota,
            "sk_max_per_term": self.sk_max_per_term,
            "sk_yearly_milestones": {str(y): req for y, req in self.sk_yearly_milestones},
            "requires_sp_oisp": self.requires_sp_oisp,
            "requires_cntn_d3": self.requires_cntn_d3,
            "requires_jp_lang": self.requires_jp_lang,
            "requires_jp_culture": self.requires_jp_culture,
            "jp_curriculum_variant": self.jp_curriculum_variant,
            "exit_lang_code": self.exit_lang_code,
            "exit_lang_codes": list(self.exit_lang_codes),
            "exit_lang_label": self.exit_lang_label,
            "academic_year": self.academic_year,
            "mos_required": self.mos_required,
            "cnttcb_required": self.cnttcb_required,
            "k24_gened_gates_applicable": self.k24_gened_gates_applicable,
            "confidence_note": self.confidence_note,
        }


@dataclass(frozen=True, slots=True)
class ZeroCreditClassification:
    """Normalized classification for any course regarding zero-credit & non-GPA rules."""

    code: str
    is_zero_credit: bool
    is_non_gpa: bool
    bucket: str  # "" | pe | defense | cntn_d3 | jp_lang | jp_culture | sk_skills | sp_oisp | shcd | remedial_en | grad_condition | other_zero
    subgroup: str
    bucket_label: str
    schedulable: bool
    counts_toward_credit_floor: bool
    mandatory_for_profile: bool
    rule_ref: str = ""


@dataclass(frozen=True, slots=True)
class ZeroCreditSolverPolicy:
    """Pure solver decision for a zero-credit course (eligibility, CP-SAT bonus, and cap group)."""

    exclude: bool = False
    exclude_category: str = ""
    exclude_reason: str = ""
    exclude_tag: str = ""
    allow_in_cp_sat: bool = False
    cp_sat_bonus: int = 0
    cap_group_key: str = ""
    cap_group_limit: int = 1


def resolve_student_track_profile(
    *,
    program_name: str = "",
    program_id: str = "",
    program_code: str = "",
    faculty_id: str = "",
    faculty_name: str = "",
    student_class: str = "",
    detected_prefix: str = "",
    allowed_prefixes: Iterable[str] = (),
    cohort_year: int | None = None,
    course_codes: Iterable[str] = (),
    course_names: Iterable[str] = (),
    registered_d1: Mapping[str, str] | None = None,
    target_semester: int = 4,
    projected_tctl: int | None = None,
    primary_prefixes: Iterable[str] = (),
) -> StudentTrackProfile:
    """Resolve canonical HCMUT program track (`CQ..SN`) and cohort band (`k25_plus` vs `k24_or_earlier`)."""
    tracks_cfg: Mapping[str, Any] = _CFG.get("tracks") or {}

    upper_codes = {str(c).strip().upper() for c in course_codes if str(c).strip()}
    folded_names = " ".join(_fold_vi(str(n)) for n in course_names if n)
    folded_prog = _fold_vi(f"{program_name} {program_id} {program_code}")
    upper_prog = f"{program_name} {program_id} {program_code}".upper()
    upper_cls = (student_class or "").strip().upper()
    pref_u = (detected_prefix or "").strip().upper()
    allow_u = {str(p).strip().upper() for p in allowed_prefixes if str(p).strip()}

    d1_prefixes: set[str] = set()
    for grp in (registered_d1 or {}).values():
        m = re.match(r"^([A-Za-z]+)", str(grp).strip())
        if m:
            d1_prefixes.add(m.group(1).upper())

    eff_fid = _infer_faculty_short_id(
        faculty_id=faculty_id,
        program_id=program_id,
        faculty_name=faculty_name,
        program_name=program_name,
        primary_prefixes=primary_prefixes,
    )

    has_cntn_d3 = any(is_cntn_d3_code(c) for c in upper_codes)
    has_ctqt_nut_jp = bool(upper_codes & JP_CTQT_NUT_ALL_CODES)
    has_dhnb_jp = bool(upper_codes & (JP_DHNB_K24_CODES | JP_DHNB_K25_CODES | {JP_CULTURE_CODE}))
    has_french = bool(upper_codes & _FRENCH_LANG_CODES) or any(
        k in folded_names for k in ("phap van", "tieng phap")
    )

    def _match_class_track(cls_u: str) -> TrackId | None:
        if not cls_u:
            return None
        if re.search(r"(?:^|[\s_-]|[A-Z]{2,3}\d{2})VP\d", cls_u):
            return "PFIEV"
        if re.search(r"(?:^|[\s_-]|[A-Z]{2,3}\d{2})TN\d", cls_u):
            return "CNTN"
        if re.search(r"(?:^|[\s_-]|[A-Z]{2,3}\d{2})(?:DT|CN)\d", cls_u):
            return "CTQT"
        if re.search(r"(?:^|[\s_-]|[A-Z]{2,3}\d{2})NB(?:\d|$)", cls_u) or re.search(
            r"NB\d+[A-Z]?$", cls_u
        ):
            return "DHNB"
        if re.search(r"(?:^|[\s_-]|[A-Z]{2,3}\d{2})TT\d", cls_u):
            return "CTTT"
        if re.search(r"(?:^|[\s_-]|[A-Z]{2,3}\d{2})CC\d", cls_u):
            return "CTTA"
        return None

    cls_track = _match_class_track(upper_cls)
    explicit_cq_d1 = "L" in d1_prefixes and not (d1_prefixes - {"L"})

    # 1. Track resolution (enrolled identity signals first; transient allowed_prefixes filter only as fallback)
    track: TrackId = "CQ"
    reason = "Hệ Tiêu chuẩn / Đại trà (mặc định)"

    if (
        eff_fid == "vp"
        or cls_track == "PFIEV"
        or any(k in folded_prog for k in ("pfiev", "viet phap", "_vp_"))
        or "_VP_" in upper_prog
        or "VP" in d1_prefixes
        or pref_u == "VP"
        or (has_french and not explicit_cq_d1 and pref_u != "L")
    ):
        track = "PFIEV"
        reason = "Nhận diện hệ Việt - Pháp (PFIEV / VP)"
    elif (
        has_cntn_d3
        or cls_track == "CNTN"
        or any(k in folded_prog for k in ("tai nang", "kstn", "cntn", "_tn_"))
        or "_TN_" in upper_prog
        or "TN" in d1_prefixes
        or pref_u == "TN"
    ):
        track = "CNTN"
        reason = "Nhận diện hệ Kỹ sư Tài năng (CNTN / D.3)"
    elif (
        has_ctqt_nut_jp
        or cls_track == "CTQT"
        or any(
            k in folded_prog
            for k in ("chuyen tiep quoc te", "ctqt", "dao tao quoc te", "nagaoka", "_dt_", "_cn_")
        )
        or bool({"CN", "DT"} & d1_prefixes)
        or pref_u in {"CN", "DT"}
    ):
        track = "CTQT"
        reason = "Nhận diện hệ Chuyển tiếp Quốc tế (CTQT)"
    elif (
        cls_track == "DHNB"
        or any(k in folded_prog for k in ("dhnb", "dinh huong nhat", "nhat ban"))
        or "A" in d1_prefixes
        or (
            (has_dhnb_jp or "tieng nhat" in folded_names or "van hoa nhat" in folded_names)
            and not explicit_cq_d1
            and pref_u != "L"
        )
    ):
        track = "DHNB"
        reason = "Nhận diện hệ Định hướng Nhật Bản (ĐHNB / nhóm A)"
    elif (
        eff_fid == "tt"
        or cls_track == "CTTT"
        or any(k in folded_prog for k in ("tien tien", "cttt", "_tt_"))
        or "_TT_" in upper_prog
        or "TT" in d1_prefixes
        or pref_u == "TT"
    ):
        track = "CTTT"
        reason = "Nhận diện Chương trình Tiên tiến (CTTT / TT)"
    elif (
        cls_track == "CTTA"
        or any(
            k in folded_prog
            for k in (
                "giang day bang tieng anh",
                "ctta",
                "chat luong cao",
                "clc",
                "oisp",
                "_cc_",
                "dh_cc",
            )
        )
        or "_CC_" in upper_prog
        or "CC" in d1_prefixes
        or pref_u == "CC"
    ):
        track = "CTTA"
        reason = "Nhận diện hệ Giảng dạy bằng Tiếng Anh / CLC (CTTA / CC)"
    elif (
        any(k in folded_prog for k in ("song nganh", "_sn_")) or "K" in d1_prefixes or pref_u == "K"
    ):
        track = "SN"
        reason = "Nhận diện hệ Song ngành / Đặc thù (SN)"
    elif not upper_cls and not d1_prefixes and pref_u not in {"L", "K"} and allow_u:
        # Only fall back to transient allowed_prefixes when NO enrolled student signal exists
        if "VP" in allow_u:
            track = "PFIEV"
            reason = "Nhận diện hệ Việt - Pháp (PFIEV / VP)"
        elif "TN" in allow_u:
            track = "CNTN"
            reason = "Nhận diện hệ Kỹ sư Tài năng (CNTN / D.3)"
        elif {"CN", "DT"} & allow_u:
            track = "CTQT"
            reason = "Nhận diện hệ Chuyển tiếp Quốc tế (CTQT)"
        elif "TT" in allow_u:
            track = "CTTT"
            reason = "Nhận diện Chương trình Tiên tiến (CTTT / TT)"
        elif allow_u == {"CC"}:
            track = "CTTA"
            reason = "Nhận diện hệ Giảng dạy bằng Tiếng Anh / CLC (CTTA / CC)"
        else:
            track = "CQ"
            reason = "Hệ Tiêu chuẩn / Đại trà (CQ / L)"
    else:
        track = "CQ"
        reason = "Hệ Tiêu chuẩn / Đại trà (CQ / L)"

    # 2. Cohort year & band resolution (verified student intake > explicit cohort_year > program edition)
    verified_intake = _infer_verified_intake_year(student_class, program_name)
    resolved_cohort: int | None = None
    if verified_intake is not None:
        resolved_cohort = verified_intake
    elif cohort_year is not None and 2015 <= int(cohort_year) <= 2035:
        resolved_cohort = int(cohort_year)
    else:
        ed = _infer_edition_year(program_name) or _infer_edition_year(program_id)
        if ed is not None and 2015 <= ed <= 2035:
            resolved_cohort = ed

    has_sk_codes = bool(upper_codes & SK_SUPPLEMENTARY_CODES) or any(
        c.startswith("SK") for c in upper_codes
    )
    has_sp_oisp_codes = bool(upper_codes & (OISP_SOCIAL_SKILL_CODES | {OISP_SOFT_SKILL_CODE}))
    has_jp_k25_codes = bool(upper_codes & JP_DHNB_K25_CODES)
    has_jp_k24_codes = bool(upper_codes & JP_DHNB_K24_CODES)

    if resolved_cohort is not None:
        cohort_band: CohortBand = "k25_plus" if resolved_cohort >= 2025 else "k24_or_earlier"
    elif has_sk_codes or has_jp_k25_codes:
        cohort_band = "k25_plus"
    elif has_sp_oisp_codes or has_jp_k24_codes:
        cohort_band = "k24_or_earlier"
    else:
        cohort_band = "unknown"

    t_cfg: Mapping[str, Any] = tracks_cfg.get(track) or tracks_cfg.get("CQ") or {}
    is_oisp = bool(t_cfg.get("is_oisp", False))

    # SK K25+ quota & yearly milestones
    if cohort_band == "k25_plus" or has_sk_codes:
        sk_quota = int(t_cfg.get("sk_k25_quota") or (4 if is_oisp else 1))
        sk_max_per_term = int(t_cfg.get("sk_k25_max_per_term") or (2 if is_oisp else 1))
        raw_ms: Mapping[str, Any] = t_cfg.get("sk_k25_yearly_milestones") or {}
        sk_yearly_milestones = tuple(sorted((int(y), int(req)) for y, req in raw_ms.items()))
    else:
        sk_quota = 0
        sk_max_per_term = 1
        sk_yearly_milestones = ()

    requires_sp_oisp = bool(
        (is_oisp and cohort_band == "k24_or_earlier")
        or (is_oisp and cohort_band == "unknown" and not has_sk_codes)
        or (has_sp_oisp_codes and cohort_band != "k25_plus")
    )
    requires_cntn_d3 = track == "CNTN"

    if track == "DHNB":
        requires_jp_lang = True
        if cohort_band == "k25_plus" or (has_jp_k25_codes and not has_jp_k24_codes):
            jp_variant = "dhnb_k25"
        else:
            jp_variant = "dhnb_k24"
    elif track == "CTQT" and (
        has_ctqt_nut_jp
        or JP_CULTURE_CODE in upper_codes
        or any(k in folded_prog for k in ("nhat ban", "tieng nhat", "nagaoka", "japan"))
        or bool(re.search(r"\bnut\b", folded_prog))
    ):
        requires_jp_lang = True
        jp_variant = "ctqt_nut_ee"
    else:
        requires_jp_lang = False
        jp_variant = "none"

    requires_jp_culture = track == "DHNB" or jp_variant == "ctqt_nut_ee"

    raw_exit_codes = t_cfg.get("exit_lang_codes")
    if isinstance(raw_exit_codes, (list, tuple)) and raw_exit_codes:
        exit_lang_codes = tuple(str(c).strip().upper() for c in raw_exit_codes if str(c).strip())
    else:
        exit_lang_codes = (str(t_cfg.get("exit_lang_code") or "ENG_GC_600").strip().upper(),)
    exit_lang_code = str(t_cfg.get("exit_lang_code") or " + ".join(exit_lang_codes))
    exit_lang_label = str(t_cfg.get("exit_lang_label") or "Chuẩn đầu ra Ngoại ngữ")
    if track == "CTQT" and jp_variant == "ctqt_nut_ee":
        exit_lang_codes = ("JPN_GC",)
        exit_lang_code = "JPN_GC"
        exit_lang_label = "Chuẩn đầu ra Tiếng Nhật CTQT (JPN_GC / ENG_GE_2)"

    # Academic year (1..4) from target_semester and projected_tctl
    sem_year = max(1, min(4, (max(1, int(target_semester)) + 1) // 2))
    if projected_tctl is not None:
        tctl_year = (
            4
            if projected_tctl >= 85
            else (3 if projected_tctl >= 55 else (2 if projected_tctl >= 28 else 1))
        )
        academic_year = max(sem_year, tctl_year) if target_semester <= 1 else sem_year
    else:
        academic_year = sem_year

    mos_min = t_cfg.get("mos_min_cohort")
    mos_required = bool(
        mos_min is not None and (resolved_cohort is None or resolved_cohort >= int(mos_min))
    )
    cnttcb_required = bool(resolved_cohort is None or resolved_cohort >= 2021)
    k24_gened_gates_applicable = bool(resolved_cohort is not None and resolved_cohort >= 2024)

    cohort_txt = (
        f"K{str(resolved_cohort)[-2:]}"
        if resolved_cohort is not None
        else (
            "K25+"
            if cohort_band == "k25_plus"
            else "K≤24"
            if cohort_band == "k24_or_earlier"
            else "chưa rõ khóa"
        )
    )
    return StudentTrackProfile(
        track=track,
        track_label=str(t_cfg.get("label") or track),
        track_short=str(t_cfg.get("short_label") or track),
        cohort_year=resolved_cohort,
        cohort_band=cohort_band,
        is_oisp=is_oisp,
        faculty_id=eff_fid,
        is_lab_faculty=eff_fid in LAB_SAFETY_FACULTIES,
        expected_pe_prefix=str(t_cfg.get("pe_prefix") or "L"),
        sk_quota=sk_quota,
        sk_max_per_term=sk_max_per_term,
        sk_yearly_milestones=sk_yearly_milestones,
        requires_sp_oisp=requires_sp_oisp,
        requires_cntn_d3=requires_cntn_d3,
        requires_jp_lang=requires_jp_lang,
        requires_jp_culture=requires_jp_culture,
        jp_curriculum_variant=jp_variant,
        exit_lang_code=exit_lang_code,
        exit_lang_codes=exit_lang_codes,
        exit_lang_label=exit_lang_label,
        academic_year=academic_year,
        mos_required=mos_required,
        cnttcb_required=cnttcb_required,
        k24_gened_gates_applicable=k24_gened_gates_applicable,
        confidence_note=f"{reason} · {cohort_txt}",
    )


def classify_zero_credit_course(
    code: str,
    name: str = "",
    *,
    credits: int = 0,
    groups: tuple[str, ...] = (),
    canonical_category: str = "",
    raw_catalog: str = "",
    profile: StudentTrackProfile | None = None,
) -> ZeroCreditClassification:
    """Classify any HCMUT course into its canonical zero-credit bucket and schedulability role."""
    upper = (code or "").strip().upper()
    nf = _fold_vi(name)
    rf = _fold_vi(raw_catalog)
    cat = (canonical_category or "").strip().lower()

    # 1. Non-schedulable graduation conditions (SA4001, ENG_*, JPN_GC, FRA_GC, CNTTCB, MOS*)
    if is_non_schedulable_grad_condition_code(upper):
        return ZeroCreditClassification(
            code=upper,
            is_zero_credit=True,
            is_non_gpa=True,
            bucket="grad_condition",
            subgroup="ctxh" if upper == CTXH_CODE else "certificate",
            bucket_label="ĐK tốt nghiệp · 0 TC",
            schedulable=False,
            counts_toward_credit_floor=False,
            mandatory_for_profile=True,
            rule_ref="Điều kiện tốt nghiệp HCMUT",
        )

    # 2. Schedulable SHCD / Student Activity courses (SA0001..SA0009)
    if is_shcd_schedulable_code(upper):
        sub = "shcd_final" if upper in SHCD_FINAL_YEAR_CODES else "shcd_periodic"
        lbl = "0 TC · SHCD cuối khóa" if sub == "shcd_final" else "0 TC · SHCD"
        return ZeroCreditClassification(
            code=upper,
            is_zero_credit=True,
            is_non_gpa=True,
            bucket="shcd",
            subgroup=sub,
            bucket_label=lbl,
            schedulable=True,
            counts_toward_credit_floor=False,
            mandatory_for_profile=True,
            rule_ref=str(_SHCD_CFG.get("rule_ref") or "SHCD"),
        )

    # 3. Physical Education (PE*)
    part = _detect_pe_part(upper, name, groups)
    if part is not None or upper.startswith("PE") or cat == "pe":
        sub = f"pe_hp{part}" if part in {1, 2, 3} else "pe_other"
        lbl = f"0 TC · GDTC HP{part}" if part in {1, 2, 3} else "0 TC · GDTC"
        return ZeroCreditClassification(
            code=upper,
            is_zero_credit=True,
            is_non_gpa=True,
            bucket="pe",
            subgroup=sub,
            bucket_label=lbl,
            schedulable=True,
            counts_toward_credit_floor=False,
            mandatory_for_profile=(part in {1, 2, None}),
            rule_ref="GDTC · 1 HP1 + 1 HP2",
        )

    # 4. National Defense (MI1003 / MI*)
    if upper.startswith("MI") or cat == "defense" or "giao duc quoc phong" in nf:
        return ZeroCreditClassification(
            code=upper,
            is_zero_credit=True,
            is_non_gpa=True,
            bucket="defense",
            subgroup="defense",
            bucket_label="0 TC · GDQP",
            schedulable=True,
            counts_toward_credit_floor=False,
            mandatory_for_profile=True,
            rule_ref="GDQP bắt buộc",
        )

    # 5. CNTN D.3 extension courses (^[A-Z]{2}\d{3}[A-Z]$)
    if is_cntn_d3_code(upper):
        return ZeroCreditClassification(
            code=upper,
            is_zero_credit=True,
            is_non_gpa=True,
            bucket="cntn_d3",
            subgroup=f"cntn_d3_{upper[:2]}",
            bucket_label="0 TC · CNTN D.3",
            schedulable=True,
            counts_toward_credit_floor=False,
            mandatory_for_profile=bool(profile is None or profile.requires_cntn_d3),
            rule_ref=str(_CNTN_CFG.get("rule_ref") or "CNTN D.3"),
        )

    # 6. K25+ Supplementary Skills (SK1001..SK4003)
    if upper in SK_SUPPLEMENTARY_CODES or upper.startswith("SK"):
        return ZeroCreditClassification(
            code=upper,
            is_zero_credit=True,
            is_non_gpa=True,
            bucket="sk_skills",
            subgroup="sk_skills",
            bucket_label="0 TC · KN bổ trợ",
            schedulable=True,
            counts_toward_credit_floor=False,
            mandatory_for_profile=bool(profile is None or profile.sk_quota > 0),
            rule_ref=str(_SK_CFG.get("rule_ref") or "QĐ 4705 & 1260"),
        )

    # 7. OISP Skills K<=2024 (SP1041 soft + SP1013..SP1027/SP1045 social)
    if upper == OISP_SOFT_SKILL_CODE:
        return ZeroCreditClassification(
            code=upper,
            is_zero_credit=True,
            is_non_gpa=True,
            bucket="sp_oisp",
            subgroup="sp_soft",
            bucket_label="0 TC · KN mềm OISP",
            schedulable=True,
            counts_toward_credit_floor=False,
            mandatory_for_profile=bool(profile is None or profile.requires_sp_oisp),
            rule_ref=str(_OISP_CFG.get("rule_ref") or "QĐ 1260 PL6"),
        )
    if upper in OISP_SOCIAL_SKILL_CODES:
        return ZeroCreditClassification(
            code=upper,
            is_zero_credit=True,
            is_non_gpa=True,
            bucket="sp_oisp",
            subgroup="sp_social",
            bucket_label="0 TC · KN xã hội",
            schedulable=True,
            counts_toward_credit_floor=False,
            mandatory_for_profile=bool(profile is None or profile.requires_sp_oisp),
            rule_ref=str(_OISP_CFG.get("rule_ref") or "QĐ 1260 PL6"),
        )

    # 8. Japanese Culture (SP1043) — never Japanese Language!
    if upper == JP_CULTURE_CODE or "van hoa nhat" in nf:
        return ZeroCreditClassification(
            code=upper,
            is_zero_credit=True,
            is_non_gpa=True,
            bucket="jp_culture",
            subgroup="jp_culture",
            bucket_label="0 TC · Văn hóa Nhật",
            schedulable=True,
            counts_toward_credit_floor=False,
            mandatory_for_profile=bool(profile is None or profile.requires_jp_culture),
            rule_ref="ĐHNB & CTQT Nhật (NUT EE) · Văn hóa Nhật",
        )

    # 9. Japanese Language (all 34 official LA* codes + JP* / title cue)
    if (
        upper in ALL_JAPANESE_LANGUAGE_CODES
        or bool(upper and re.fullmatch(r"JP\d+[A-Z0-9]*", upper))
        or "tieng nhat" in nf
        or "tieng nhat" in rf
    ):
        if upper in JP_DHNB_K25_KT_CODES:
            sub = "jp_k25_kt"
        elif upper in JP_DHNB_K25_KN_CODES:
            sub = "jp_k25_kn"
        elif upper in JP_DHNB_K24_CODES:
            sub = "jp_k24"
        elif upper in JP_CTQT_NUT_EE_CODES:
            sub = "jp_nut_ee"
        elif upper in JP_CTQT_NUT_GENERAL_CODES:
            sub = "jp_nut_gen"
        else:
            sub = "jp_other"
        return ZeroCreditClassification(
            code=upper,
            is_zero_credit=True,
            is_non_gpa=True,
            bucket="jp_lang",
            subgroup=sub,
            bucket_label="0 TC · Tiếng Nhật",
            schedulable=True,
            counts_toward_credit_floor=False,
            mandatory_for_profile=bool(profile is None or profile.requires_jp_lang),
            rule_ref=str(_JP_CFG.get("rule_ref") or "Tiếng Nhật ĐHNB / CTQT"),
        )

    # 10. Remedial English (LA0017 / LA0019 for CCAS_0)
    if upper in REMEDIAL_ENGLISH_CODES:
        return ZeroCreditClassification(
            code=upper,
            is_zero_credit=True,
            is_non_gpa=True,
            bucket="remedial_en",
            subgroup="remedial_en",
            bucket_label="0 TC · AV cơ bản",
            schedulable=True,
            counts_toward_credit_floor=False,
            mandatory_for_profile=False,
            rule_ref=str(_REM_CFG.get("rule_ref") or "CCAS_0"),
        )

    # 11. Other 0-credit courses or legacy grad_condition
    if cat == "grad_condition" or (not cat and "K" in groups and credits <= 0):
        return ZeroCreditClassification(
            code=upper,
            is_zero_credit=True,
            is_non_gpa=True,
            bucket="grad_condition",
            subgroup="grad_condition",
            bucket_label="ĐK tốt nghiệp · 0 TC",
            schedulable=False,
            counts_toward_credit_floor=False,
            mandatory_for_profile=True,
            rule_ref="Điều kiện tốt nghiệp HCMUT",
        )
    if credits <= 0:
        return ZeroCreditClassification(
            code=upper,
            is_zero_credit=True,
            is_non_gpa=True,
            bucket="other_zero",
            subgroup="other_zero",
            bucket_label="0 TC",
            schedulable=True,
            counts_toward_credit_floor=False,
            mandatory_for_profile=False,
            rule_ref="",
        )

    return ZeroCreditClassification(
        code=upper,
        is_zero_credit=False,
        is_non_gpa=False,
        bucket="",
        subgroup="",
        bucket_label="",
        schedulable=True,
        counts_toward_credit_floor=upper not in CREDIT_FLOOR_EXCLUDED_CODES,
        mandatory_for_profile=False,
        rule_ref="",
    )


def evaluate_credit_floor_warning(
    *,
    plan_credits: int | None = None,
    d1_credits: int = 0,
    min_credits: int | None = None,
    plan_courses: Iterable[Any] = (),
) -> dict[str, Any]:
    """Evaluate HCMUT 11-credit minimum semester floor warning (excluding 0-TC & LA0017/LA0019)."""
    floor = CREDIT_FLOOR_MIN_CREDITS
    floor_credits = plan_credits
    plan_items = list(plan_courses)
    if plan_items:
        recomputed = 0
        for item in plan_items:
            if isinstance(item, Mapping):
                c_code = str(item.get("code") or "").strip().upper()
                c_name = str(item.get("name") or "")
                c_cr = int(item.get("credits") or 0)
            else:
                c_code = str(getattr(item, "code", "") or "").strip().upper()
                c_name = str(getattr(item, "name", "") or "")
                c_cr = int(getattr(item, "credits", 0) or 0)
            if c_cr <= 0:
                continue
            zc = classify_zero_credit_course(c_code, c_name, credits=c_cr)
            if zc.counts_toward_credit_floor:
                recomputed += c_cr
        floor_credits = recomputed

    below_plan = (
        floor_credits is not None
        and floor_credits < floor
        and (floor_credits > 0 or bool(plan_items))
    )
    below_filter = min_credits is not None and 0 < min_credits < floor
    below_floor = below_plan or (floor_credits is None and below_filter)

    warning = ""
    if below_plan and floor_credits is not None:
        warning = (
            f"Phương án hiện có {floor_credits} TC tính sàn (< {floor} TC tối thiểu/HK chính; "
            "môn 0 TC & LA0017/LA0019 không tính vào sàn — ngoại lệ kỳ cuối / lớp dự thính Anh văn theo nhu cầu (1A–4A), học phần liên thông Thạc sĩ)."
        )
    elif below_filter and min_credits is not None:
        warning = (
            f"Ngưỡng tối thiểu đang đặt {min_credits} TC (< {floor} TC tối thiểu/HK chính — "
            "trừ kỳ cuối / lớp dự thính Anh văn theo nhu cầu (1A–4A), học phần liên thông Thạc sĩ)."
        )

    return {
        "min_credits": floor,
        "plan_floor_credits": floor_credits,
        "d1_credits": int(d1_credits),
        "below_floor": below_floor,
        "warning": warning,
        "exception_note": CREDIT_FLOOR_EXCEPTION_NOTE,
    }


def audit_student_requirements(
    *,
    profile: StudentTrackProfile,
    courses_by_code: Mapping[str, Any],
    earned_codes: Iterable[str],
    active_codes: Iterable[str] = (),
    d1_codes: Iterable[str] = (),
    planned_codes: Iterable[str] = (),
    assume_current_term_passed: bool = True,
    block_quotas: Mapping[str, int] | None = None,
    block_done_credits: Mapping[str, int] | None = None,
    plan_credits: int | None = None,
    plan_courses: Iterable[Any] = (),
    d1_credits: int = 0,
    min_credits: int | None = None,
) -> dict[str, Any]:
    """Audit all zero-credit buckets, non-course graduation milestones, and 11-TC floor."""
    earned_set = {str(c).strip().upper() for c in earned_codes if str(c).strip()}
    active_set = {str(c).strip().upper() for c in active_codes if str(c).strip()} - earned_set
    d1_set = {str(c).strip().upper() for c in d1_codes if str(c).strip()} - earned_set - active_set
    planned_set = (
        {str(c).strip().upper() for c in planned_codes if str(c).strip()}
        - earned_set
        - active_set
        - d1_set
    )
    eff_active = active_set if assume_current_term_passed else set()
    effective_done_set = earned_set | eff_active | d1_set
    all_known_codes = set(courses_by_code) | earned_set | active_set | d1_set | planned_set

    # Pre-classify all known codes once
    cls_map: dict[str, ZeroCreditClassification] = {}
    for code in all_known_codes:
        c_obj = courses_by_code.get(code)
        cls_map[code] = classify_zero_credit_course(
            code,
            getattr(c_obj, "name", "") if c_obj is not None else "",
            credits=int(getattr(c_obj, "credits", 0) or 0) if c_obj is not None else 0,
            groups=tuple(getattr(c_obj, "groups", ()) or ()) if c_obj is not None else (),
            canonical_category=str(getattr(c_obj, "canonical_category", "") or "")
            if c_obj is not None
            else "",
            raw_catalog=str(getattr(c_obj, "catalog", "") or "") if c_obj is not None else "",
            profile=profile,
        )

    def _codes_in(bucket_id: str, pool: set[str], subgroup: str | None = None) -> list[str]:
        return sorted(
            c
            for c in pool
            if c in cls_map
            and cls_map[c].bucket == bucket_id
            and (subgroup is None or cls_map[c].subgroup == subgroup)
        )

    buckets: list[dict[str, Any]] = []

    # 1. PE (HP1 + HP2)
    pe_parts_earned = {
        p
        for c in earned_set
        if c in cls_map
        and cls_map[c].bucket == "pe"
        and (
            p := _detect_pe_part(
                c,
                getattr(courses_by_code.get(c), "name", ""),
                tuple(getattr(courses_by_code.get(c), "groups", ()) or ()),
            )
        )
        in {1, 2}
    }
    pe_parts_active = {
        p
        for c in eff_active
        if c in cls_map
        and cls_map[c].bucket == "pe"
        and (
            p := _detect_pe_part(
                c,
                getattr(courses_by_code.get(c), "name", ""),
                tuple(getattr(courses_by_code.get(c), "groups", ()) or ()),
            )
        )
        in {1, 2}
    } - pe_parts_earned
    pe_parts_d1 = (
        {
            p
            for c in d1_set
            if c in cls_map
            and cls_map[c].bucket == "pe"
            and (
                p := _detect_pe_part(
                    c,
                    getattr(courses_by_code.get(c), "name", ""),
                    tuple(getattr(courses_by_code.get(c), "groups", ()) or ()),
                )
            )
            in {1, 2}
        }
        - pe_parts_earned
        - pe_parts_active
    )
    pe_parts_planned = (
        {
            p
            for c in planned_set
            if c in cls_map
            and cls_map[c].bucket == "pe"
            and (
                p := _detect_pe_part(
                    c,
                    getattr(courses_by_code.get(c), "name", ""),
                    tuple(getattr(courses_by_code.get(c), "groups", ()) or ()),
                )
            )
            in {1, 2}
        }
        - pe_parts_earned
        - pe_parts_active
        - pe_parts_d1
    )
    pe_done_parts = sorted(pe_parts_earned | pe_parts_active | pe_parts_d1)
    pe_done_parts_all = sorted(
        {
            p
            for c in (earned_set | eff_active | d1_set)
            if c in cls_map
            and cls_map[c].bucket == "pe"
            and (
                p := _detect_pe_part(
                    c,
                    getattr(courses_by_code.get(c), "name", ""),
                    tuple(getattr(courses_by_code.get(c), "groups", ()) or ()),
                )
            )
            in {1, 2, 3}
        }
    )
    pe_missing_parts = [p for p in (1, 2) if p not in pe_done_parts]
    pe_eff = len(pe_done_parts)
    buckets.append(
        {
            "id": "pe",
            "label": "Giáo dục Thể chất (GDTC)",
            "short_label": "GDTC",
            "done": len(pe_parts_earned),
            "active": len(pe_parts_active),
            "d1": len(pe_parts_d1),
            "planned": len(pe_parts_planned),
            "effective_done": pe_eff,
            "quota": 2,
            "remaining": max(0, 2 - pe_eff),
            "status": "satisfied" if pe_eff >= 2 else ("in_progress" if pe_eff > 0 else "needed"),
            "verified_codes": _codes_in("pe", earned_set),
            "pending_codes": _codes_in("pe", eff_active | d1_set | planned_set),
            "done_parts": pe_done_parts_all,
            "missing_parts": pe_missing_parts,
            "pe_prefix_hint": profile.expected_pe_prefix,
            "note": (
                f"Đủ 2 học phần (HP1 + HP2) · nhóm lớp chuẩn {profile.expected_pe_prefix}*"
                if pe_eff >= 2
                else f"Thiếu {', '.join(f'HP{p}' for p in pe_missing_parts)} · ưu tiên nhóm lớp {profile.expected_pe_prefix}*"
            ),
            "applicable": True,
        }
    )

    # 2. National Defense (MI1003)
    def_earned = _codes_in("defense", earned_set)
    def_active = _codes_in("defense", eff_active)
    def_d1 = _codes_in("defense", d1_set)
    def_planned = _codes_in("defense", planned_set)
    def_eff = min(1, len(def_earned) + len(def_active) + len(def_d1))
    buckets.append(
        {
            "id": "defense",
            "label": "Giáo dục Quốc phòng (MI1003)",
            "short_label": "GDQP",
            "done": min(1, len(def_earned)),
            "active": min(1, len(def_active)) if not def_earned else 0,
            "d1": min(1, len(def_d1)) if not (def_earned or def_active) else 0,
            "planned": min(1, len(def_planned)) if def_eff == 0 else 0,
            "effective_done": def_eff,
            "quota": 1,
            "remaining": max(0, 1 - def_eff),
            "status": "satisfied" if def_eff >= 1 else "needed",
            "verified_codes": def_earned,
            "pending_codes": sorted(set(def_active) | set(def_d1) | set(def_planned)),
            "note": "Đã hoàn thành MI1003" if def_eff >= 1 else "Cần hoàn thành MI1003 (0 TC)",
            "applicable": True,
        }
    )

    # 3. K25+ Supplementary Skills (SK1001..SK4003)
    sk_earned = _codes_in("sk_skills", earned_set)
    sk_active = _codes_in("sk_skills", eff_active)
    sk_d1 = _codes_in("sk_skills", d1_set)
    sk_planned = _codes_in("sk_skills", planned_set)
    sk_eff = len(sk_earned) + len(sk_active) + len(sk_d1)
    sk_quota = profile.sk_quota
    sk_required_now = 0
    sk_upcoming_target = 0
    if profile.sk_yearly_milestones:
        for yr, req_n in profile.sk_yearly_milestones:
            if profile.academic_year >= yr:
                sk_required_now = max(sk_required_now, req_n)
        upcoming_sk = [
            req_n for yr, req_n in profile.sk_yearly_milestones if yr > profile.academic_year
        ]
        sk_upcoming_target = (
            min(upcoming_sk) if upcoming_sk else max(sk_required_now, sk_quota or 4)
        )
    if sk_quota > 0 or sk_earned or sk_active or sk_d1 or _codes_in("sk_skills", all_known_codes):
        eff_q = max(1, sk_quota) if sk_quota > 0 else (4 if profile.is_oisp else 1)
        sk_rem = max(0, eff_q - sk_eff)
        if sk_eff >= eff_q:
            sk_status = "satisfied"
        elif sk_required_now > 0 and sk_eff < sk_required_now:
            sk_status = "overdue"
        elif sk_eff > 0 or (profile.sk_yearly_milestones and sk_eff < sk_upcoming_target):
            sk_status = "in_progress"
        else:
            sk_status = "needed"
        ms_note = (
            " · Mốc: Năm 2 (hết N1) ≥ 2 · Năm 3 (hết N2) ≥ 3 · Năm 4 (hết N3) ≥ 4 (chặn TT/TN)"
            if profile.sk_yearly_milestones
            else " · Chọn 1/8 môn SK1001–SK4003"
        )
        buckets.append(
            {
                "id": "sk_skills",
                "label": "Kỹ năng bổ trợ K25+ (SK1001–SK4003)",
                "short_label": "KN bổ trợ",
                "done": len(sk_earned),
                "active": len(sk_active),
                "d1": len(sk_d1),
                "planned": len(sk_planned),
                "effective_done": sk_eff,
                "quota": eff_q,
                "remaining": sk_rem,
                "status": sk_status,
                "verified_codes": sk_earned,
                "pending_codes": sorted(set(sk_active) | set(sk_d1) | set(sk_planned)),
                "yearly_milestones": {str(y): r for y, r in profile.sk_yearly_milestones},
                "required_now": sk_required_now,
                "upcoming_target": sk_upcoming_target,
                "year_target_now": sk_required_now,
                "note": f"Đã đạt/đang học {sk_eff}/{eff_q} môn{ms_note}",
                "applicable": sk_quota > 0,
            }
        )

    # 4. K<=2024 OISP Skills (SP1041 + 1/9 Social Skills)
    sp_soft_earned = _codes_in("sp_oisp", earned_set, "sp_soft")
    sp_soft_active = _codes_in("sp_oisp", eff_active, "sp_soft")
    sp_soft_d1 = _codes_in("sp_oisp", d1_set, "sp_soft")
    sp_soft_pending = sorted(set(sp_soft_active) | set(sp_soft_d1))
    sp_soft_done = bool(sp_soft_earned or sp_soft_pending)
    sp_soc_earned = _codes_in("sp_oisp", earned_set, "sp_social")
    sp_soc_active = _codes_in("sp_oisp", eff_active, "sp_social")
    sp_soc_d1 = _codes_in("sp_oisp", d1_set, "sp_social")
    sp_soc_pending = sorted(set(sp_soc_active) | set(sp_soc_d1))
    sp_soc_done = bool(sp_soc_earned or sp_soc_pending)
    sp_planned = _codes_in("sp_oisp", planned_set)
    if (
        profile.requires_sp_oisp
        or sp_soft_done
        or sp_soc_done
        or _codes_in("sp_oisp", all_known_codes)
    ):
        sp_done_cnt = int(bool(sp_soft_earned)) + int(bool(sp_soc_earned))
        sp_active_cnt = int(not sp_soft_earned and bool(sp_soft_active)) + int(
            not sp_soc_earned and bool(sp_soc_active)
        )
        sp_d1_cnt = int(not sp_soft_earned and not sp_soft_active and bool(sp_soft_d1)) + int(
            not sp_soc_earned and not sp_soc_active and bool(sp_soc_d1)
        )
        sp_eff = int(sp_soft_done) + int(sp_soc_done)
        missing_parts_txt: list[str] = []
        if not sp_soft_done:
            missing_parts_txt.append("SP1041 (Kỹ năng mềm / OISP Camp)")
        if not sp_soc_done:
            missing_parts_txt.append("1/9 Kỹ năng xã hội (SP1013–SP1045)")
        buckets.append(
            {
                "id": "sp_oisp",
                "label": "Kỹ năng OISP K≤24 (SP1041 + 1/9 KNXH)",
                "short_label": "KN OISP",
                "done": sp_done_cnt,
                "active": sp_active_cnt,
                "d1": sp_d1_cnt,
                "planned": min(max(0, 2 - sp_eff), len(sp_planned)),
                "effective_done": sp_eff,
                "quota": 2,
                "remaining": max(0, 2 - sp_eff),
                "status": "satisfied"
                if sp_eff >= 2
                else ("in_progress" if sp_eff > 0 else "needed"),
                "verified_codes": sorted(set(sp_soft_earned) | set(sp_soc_earned)),
                "pending_codes": sorted(
                    set(sp_soft_pending) | set(sp_soc_pending) | set(sp_planned)
                ),
                "soft_done": sp_soft_done,
                "social_done": sp_soc_done,
                "note": (
                    "Đủ SP1041 & 1/9 Kỹ năng xã hội (QĐ 1260 PL6)"
                    if sp_eff >= 2
                    else f"Thiếu: {', '.join(missing_parts_txt)}"
                ),
                "applicable": profile.requires_sp_oisp,
            }
        )

    # 5. Japanese Language (0 TC) & Japanese Culture (SP1043)
    jp_earned = _codes_in("jp_lang", earned_set)
    jp_active = _codes_in("jp_lang", eff_active)
    jp_d1 = _codes_in("jp_lang", d1_set)
    jp_planned = _codes_in("jp_lang", planned_set)
    if (
        profile.requires_jp_lang
        or jp_earned
        or jp_active
        or jp_d1
        or _codes_in("jp_lang", all_known_codes)
    ):
        if profile.jp_curriculum_variant == "dhnb_k25":
            jp_quota = 16
            jp_var_lbl = "ĐHNB K25+ (16 môn ghép KT + KN)"
        elif profile.jp_curriculum_variant == "ctqt_nut_ee":
            jp_quota = 10
            jp_var_lbl = "CTQT Nhật NUT EE (6 chung + 4 chuyên ngành)"
        else:
            jp_quota = 8
            jp_var_lbl = "ĐHNB K≤24 (8 môn Tiếng Nhật 1–8)"
        jp_eff = len(jp_earned) + len(jp_active) + len(jp_d1)
        buckets.append(
            {
                "id": "jp_lang",
                "label": "Tiếng Nhật (0 TC)",
                "short_label": "Tiếng Nhật",
                "done": len(jp_earned),
                "active": len(jp_active),
                "d1": len(jp_d1),
                "planned": len(jp_planned),
                "effective_done": jp_eff,
                "quota": jp_quota,
                "remaining": max(0, jp_quota - jp_eff),
                "status": "satisfied"
                if jp_eff >= jp_quota
                else ("in_progress" if jp_eff > 0 else "needed"),
                "verified_codes": jp_earned,
                "pending_codes": sorted(set(jp_active) | set(jp_d1) | set(jp_planned)),
                "note": f"{jp_var_lbl} · {jp_eff}/{jp_quota} môn",
                "applicable": profile.requires_jp_lang,
            }
        )

    jpc_earned = _codes_in("jp_culture", earned_set)
    jpc_active = _codes_in("jp_culture", eff_active)
    jpc_d1 = _codes_in("jp_culture", d1_set)
    jpc_pending = sorted(set(jpc_active) | set(jpc_d1))
    jpc_planned = _codes_in("jp_culture", planned_set)
    if (
        profile.requires_jp_culture
        or jpc_earned
        or jpc_pending
        or _codes_in("jp_culture", all_known_codes)
    ):
        jpc_eff = min(1, len(jpc_earned) + len(jpc_pending))
        buckets.append(
            {
                "id": "jp_culture",
                "label": "Văn hóa Nhật (SP1043)",
                "short_label": "Văn hóa Nhật",
                "done": min(1, len(jpc_earned)),
                "active": min(1, len(jpc_active)) if not jpc_earned else 0,
                "d1": min(1, len(jpc_d1)) if not (jpc_earned or jpc_active) else 0,
                "planned": min(1, len(jpc_planned)) if jpc_eff == 0 else 0,
                "effective_done": jpc_eff,
                "quota": 1,
                "remaining": max(0, 1 - jpc_eff),
                "status": "satisfied" if jpc_eff >= 1 else "needed",
                "verified_codes": jpc_earned,
                "pending_codes": sorted(set(jpc_pending) | set(jpc_planned)),
                "note": "Đã đạt SP1043"
                if jpc_eff >= 1
                else "Bắt buộc 0 TC cho hệ ĐHNB & CTQT Nhật (NUT EE) (không cộng GPA)",
                "applicable": profile.requires_jp_culture,
            }
        )

    # 6. CNTN D.3 Extension Courses (0 TC)
    cntn_earned = _codes_in("cntn_d3", earned_set)
    cntn_active = _codes_in("cntn_d3", eff_active)
    cntn_d1 = _codes_in("cntn_d3", d1_set)
    cntn_planned = _codes_in("cntn_d3", planned_set)
    cntn_all = _codes_in("cntn_d3", all_known_codes)
    if profile.requires_cntn_d3 or cntn_all:
        cntn_quota = max(len(cntn_all), len(cntn_earned) + len(cntn_active) + len(cntn_d1), 1)
        cntn_eff = len(cntn_earned) + len(cntn_active) + len(cntn_d1)
        buckets.append(
            {
                "id": "cntn_d3",
                "label": "Học phần mở rộng CNTN D.3 (0 TC)",
                "short_label": "CNTN D.3",
                "done": len(cntn_earned),
                "active": len(cntn_active),
                "d1": len(cntn_d1),
                "planned": len(cntn_planned),
                "effective_done": cntn_eff,
                "quota": cntn_quota,
                "remaining": max(0, cntn_quota - cntn_eff),
                "status": (
                    "satisfied"
                    if cntn_all and cntn_eff >= len(cntn_all)
                    else ("in_progress" if cntn_eff > 0 else "needed")
                ),
                "verified_codes": cntn_earned,
                "pending_codes": sorted(set(cntn_active) | set(cntn_d1) | set(cntn_planned)),
                "note": (
                    f"Nhận diện {len(cntn_all)} học phần D.3 (mẫu XX###A) · không tính GPA/TCTL"
                    if cntn_all
                    else "Môn mở rộng bắt buộc 0 TC của hệ CNTN (mẫu XX###A, 7 khoa)"
                ),
                "applicable": profile.requires_cntn_d3,
            }
        )

    # 7. SHCD (SA0001..SA0009, schedulable hall sessions — distinct from SA4001 CTXH)
    shcd_earned = _codes_in("shcd", earned_set)
    shcd_pending = _codes_in("shcd", eff_active | d1_set | planned_set)
    shcd_all = _codes_in("shcd", all_known_codes)
    if shcd_all:
        shcd_eff = len(shcd_earned) + len(_codes_in("shcd", eff_active | d1_set))
        buckets.append(
            {
                "id": "shcd",
                "label": "Sinh hoạt công dân (SA0001–SA0009)",
                "short_label": "SHCD",
                "done": len(shcd_earned),
                "active": len(_codes_in("shcd", eff_active)),
                "d1": len(_codes_in("shcd", d1_set)),
                "planned": len(_codes_in("shcd", planned_set)),
                "effective_done": shcd_eff,
                "quota": len(shcd_all),
                "remaining": max(0, len(shcd_all) - shcd_eff),
                "status": "satisfied" if shcd_eff >= len(shcd_all) else "optional",
                "verified_codes": shcd_earned,
                "pending_codes": shcd_pending,
                "note": "Có lịch hội trường (SA0004 định kỳ, SA0005/07/09 cuối khóa) · tách riêng SA4001 CTXH",
                "applicable": True,
            }
        )

    # 8. Remedial English (LA0017 / LA0019)
    rem_all = _codes_in("remedial_en", all_known_codes)
    if rem_all:
        rem_earned = _codes_in("remedial_en", earned_set)
        rem_eff = len(rem_earned) + len(_codes_in("remedial_en", eff_active | d1_set))
        buckets.append(
            {
                "id": "remedial_en",
                "label": "Anh văn cơ bản CCAS_0 (LA0017/19)",
                "short_label": "AV cơ bản",
                "done": len(rem_earned),
                "active": len(_codes_in("remedial_en", eff_active)),
                "d1": len(_codes_in("remedial_en", d1_set)),
                "planned": len(_codes_in("remedial_en", planned_set)),
                "effective_done": rem_eff,
                "quota": len(rem_all),
                "remaining": max(0, len(rem_all) - rem_eff),
                "status": "satisfied" if rem_eff >= len(rem_all) else "needed",
                "verified_codes": rem_earned,
                "pending_codes": _codes_in("remedial_en", eff_active | d1_set | planned_set),
                "note": "Ngoài CTĐT chuẩn · 0 TC và không tính vào sàn 11 TC/học kỳ",
                "applicable": True,
            }
        )

    # ------------------------------------------------------------------
    # Non-Course Graduation & Progression Milestone Gates
    # ------------------------------------------------------------------
    milestones: list[dict[str, Any]] = []

    # M1: SA4001 CTXH (QĐ 1260 PL3.C from HK1/2026-2027: Y1=0 -> Y2=4 -> Y3=8 -> Y4/ĐATN=12 -> TN=15)
    ctxh_cfg: Mapping[str, Any] = _MILESTONE_CFG.get("ctxh_sa4001") or {}
    raw_ctxh_req: Mapping[str, Any] = ctxh_cfg.get("yearly_days") or {}
    raw_ctxh_up: Mapping[str, Any] = ctxh_cfg.get("end_of_year_target_days") or {}
    ctxh_req_map = {int(k): int(v) for k, v in raw_ctxh_req.items()} or {1: 0, 2: 4, 3: 8, 4: 12}
    ctxh_up_map = {int(k): int(v) for k, v in raw_ctxh_up.items()} or {1: 4, 2: 8, 3: 12, 4: 15}
    ctxh_required_now = ctxh_req_map.get(profile.academic_year, 12)
    ctxh_upcoming_target = ctxh_up_map.get(profile.academic_year, 15)
    ctxh_mybk_ok = CTXH_CODE in earned_set
    if profile.academic_year <= 1:
        ctxh_stage = f"Năm 1: chưa chặn (hết N1 đạt ≥ {ctxh_upcoming_target}/15 ngày)"
    elif profile.academic_year >= 4:
        ctxh_stage = f"Năm 4/ĐATN: ≥ {ctxh_required_now}/15 ngày (TN: {ctxh_upcoming_target} ngày)"
    else:
        ctxh_stage = (
            f"Năm {profile.academic_year}: ≥ {ctxh_required_now}/15 ngày "
            f"(hết N{profile.academic_year}: {ctxh_upcoming_target} ngày)"
        )
    milestones.append(
        {
            "id": "ctxh_sa4001",
            "code": CTXH_CODE,
            "label": "Công tác xã hội (CTXH · 15 ngày)",
            "category": "graduation",
            "status": "verified_mybk" if ctxh_mybk_ok else "self_check",
            "verification_source": "mybk" if ctxh_mybk_ok else "self_check",
            "required_now": ctxh_required_now,
            "upcoming_target": ctxh_upcoming_target,
            "blocks": "Xét tốt nghiệp & mốc năm từ HK1/2026–2027",
            "target_stage": ctxh_stage,
            "progress_label": (
                "Đạt trên MyBK"
                if ctxh_mybk_ok
                else "Năm 2: 4 · Năm 3: 8 · Năm 4/ĐATN: 12 · TN: 15 ngày"
            ),
            "detail": (
                "Đã xác nhận hoàn thành SA4001 trên bảng điểm MyBK."
                if ctxh_mybk_ok
                else "Lộ trình kiểm soát từ HK1/2026–2027 (QĐ 1260 PL3.C): Năm 1 chưa chặn (hết N1 đạt 4 ngày) · Năm 2: 4 · Năm 3: 8 · Năm 4/ĐATN: 12 · TN: 15 ngày. Không xếp lịch trên ĐKMH."
            ),
            "applicable": True,
        }
    )

    # M2: CNTTCB (from K21, blocks SV_N2)
    if profile.cnttcb_required:
        cntt_ok = any(c.startswith("CNTT") for c in earned_set)
        milestones.append(
            {
                "id": "cnttcb",
                "code": "CNTTCB",
                "label": "Chứng chỉ Tin học cơ bản (CNTTCB)",
                "category": "progression",
                "status": "verified_mybk" if cntt_ok else "self_check",
                "verification_source": "mybk" if cntt_ok else "self_check",
                "blocks": "Chặn chuyển bậc SV_N2",
                "target_stage": "Trước Năm 2 (SV_N2)",
                "progress_label": "Đạt trên MyBK" if cntt_ok else "Tự đánh dấu",
                "detail": "Áp dụng từ K21; cần hoàn thành chuẩn CNTT cơ bản để tránh bị chặn bậc SV_N2.",
                "applicable": True,
            }
        )

    # M3: MOS Excel (CTTA/CTTT from K23, DHNB from K24, blocks Capstone/ĐATN)
    if profile.mos_required:
        mos_ok = any(c.startswith("MOS") for c in earned_set)
        milestones.append(
            {
                "id": "mos_excel",
                "code": "MOS_EXCEL",
                "label": "Chứng chỉ MOS Excel",
                "category": "graduation",
                "status": "verified_mybk" if mos_ok else "self_check",
                "verification_source": "mybk" if mos_ok else "self_check",
                "blocks": "Chặn Đồ án tốt nghiệp / Capstone",
                "target_stage": "Trước ĐATN / Capstone",
                "progress_label": "Đạt trên MyBK" if mos_ok else "Tự đánh dấu",
                "detail": (
                    "Bắt buộc cho hệ ĐHNB từ K24 để mở khóa Đồ án tốt nghiệp."
                    if profile.track == "DHNB"
                    else "Bắt buộc cho hệ CTTA / CTTT từ K23 để mở khóa Đồ án tốt nghiệp / Capstone."
                ),
                "applicable": True,
            }
        )

    # M4: Exit language certificate code(s) by track (supports dual requirement e.g. PFIEV ENG_GT_700 + FRA_GC)
    req_exit_codes = profile.exit_lang_codes or (profile.exit_lang_code,)
    matched_exit_codes: list[str] = []
    missing_exit_codes: list[str] = []
    for req_code in req_exit_codes:
        lang_aliases = EXIT_LANGUAGE_ALIASES.get(req_code, frozenset({req_code}))
        if profile.track == "CTQT":
            lang_aliases = lang_aliases | EXIT_LANGUAGE_ALIASES.get("ENG_GE_2", frozenset())
        hits = sorted(lang_aliases & earned_set)
        if hits:
            matched_exit_codes.append(hits[0])
        else:
            missing_exit_codes.append(req_code)

    all_exit_verified = bool(req_exit_codes) and not missing_exit_codes
    if len(req_exit_codes) > 1:
        total_req = len(req_exit_codes)
        done_req = len(matched_exit_codes)
        if all_exit_verified:
            exit_prog = f"Đạt {done_req}/{total_req} ({', '.join(matched_exit_codes)})"
            exit_detail = (
                f"Đã xác nhận đủ {done_req}/{total_req} chuẩn đầu ra "
                f"{', '.join(matched_exit_codes)} trên MyBK."
            )
        elif done_req > 0:
            exit_prog = (
                f"{done_req}/{total_req} · Đạt {', '.join(matched_exit_codes)} "
                f"(thiếu {', '.join(missing_exit_codes)})"
            )
            exit_detail = (
                f"Đã xác nhận {', '.join(matched_exit_codes)} trên MyBK ({done_req}/{total_req}); "
                f"còn thiếu {', '.join(missing_exit_codes)} để đủ chuẩn đầu ra hệ {profile.track_short}."
            )
        else:
            exit_prog = f"0/{total_req} ({profile.exit_lang_code})"
            exit_detail = (
                f"Chuẩn đầu ra song ngữ hệ {profile.track_short}: cần đạt cả "
                f"{' và '.join(req_exit_codes)}."
            )
    else:
        if all_exit_verified:
            exit_prog = f"Đạt {matched_exit_codes[0]}"
            exit_detail = f"Đã xác nhận mã chuẩn đầu ra {', '.join(matched_exit_codes)} trên MyBK."
        else:
            exit_prog = profile.exit_lang_code
            exit_detail = (
                f"Chuẩn đầu ra ngoại ngữ theo hệ {profile.track_short} ({profile.exit_lang_code})."
            )

    milestones.append(
        {
            "id": "exit_language",
            "code": profile.exit_lang_code,
            "required_codes": list(req_exit_codes),
            "matched_codes": matched_exit_codes,
            "missing_codes": missing_exit_codes,
            "label": profile.exit_lang_label,
            "category": "graduation",
            "status": "verified_mybk" if all_exit_verified else "self_check",
            "verification_source": "mybk" if all_exit_verified else "self_check",
            "blocks": "Xét tốt nghiệp",
            "target_stage": "Trước xét tốt nghiệp",
            "progress_label": exit_prog,
            "detail": exit_detail,
            "applicable": True,
        }
    )

    # M5: K25+ OISP SK Yearly Milestones (MyBK-verified! QĐ 1260 PL3.D: Y1=0 -> Y2=2 -> Y3=3 -> Y4=4)
    if profile.sk_yearly_milestones:
        sk_total_target = max(sk_quota or 4, sk_upcoming_target, 4)
        if sk_required_now > 0 and sk_eff < sk_required_now:
            sk_ms_status = "action_needed"
            sk_ms_stage = (
                f"Năm {profile.academic_year} (hết N{profile.academic_year - 1}): "
                f"cần ≥ {sk_required_now}/{sk_total_target} môn"
            )
            sk_ms_prog = f"{sk_eff}/{sk_required_now} môn (tổng {sk_total_target})"
            sk_ms_detail = (
                f"Hiện mới có {sk_eff}/{sk_required_now} môn SK cho Năm {profile.academic_year} "
                "(mốc chuẩn: Năm 2 (hết N1) ≥ 2 · Năm 3 (hết N2) ≥ 3 · Năm 4 (hết N3) ≥ 4)."
            )
        elif sk_eff >= sk_total_target:
            sk_ms_status = "verified_mybk"
            sk_ms_stage = f"Hoàn tất đủ {sk_total_target}/{sk_total_target} môn SK"
            sk_ms_prog = f"{sk_eff}/{sk_total_target} môn (đủ định mức)"
            sk_ms_detail = (
                f"Đã đạt/đang học đủ {sk_eff}/{sk_total_target} môn SK "
                "(đáp ứng trọn bộ mốc Năm 2 (hết N1) ≥ 2 · Năm 3 (hết N2) ≥ 3 · Năm 4 (hết N3) ≥ 4)."
            )
        elif sk_eff >= sk_upcoming_target:
            sk_ms_status = "verified_mybk"
            sk_ms_stage = (
                f"Đạt mục tiêu hết N{profile.academic_year} "
                f"(vào Năm {profile.academic_year + 1}): ≥ {sk_upcoming_target}/{sk_total_target} môn"
            )
            sk_ms_prog = f"{sk_eff}/{sk_total_target} môn (đạt mốc ≥ {sk_upcoming_target})"
            sk_ms_detail = (
                f"Đã đạt/đang học {sk_eff}/{sk_total_target} môn SK — đã đạt mục tiêu hết "
                f"N{profile.academic_year} (≥ {sk_upcoming_target}). "
                "Mốc chuẩn: Năm 2 (hết N1) ≥ 2 · Năm 3 (hết N2) ≥ 3 · Năm 4 (hết N3) ≥ 4."
            )
        else:
            sk_ms_status = "upcoming"
            sk_ms_stage = (
                f"Mục tiêu hết N{profile.academic_year} (vào Năm {profile.academic_year + 1}): "
                f"≥ {sk_upcoming_target}/{sk_total_target} môn"
            )
            sk_ms_prog = f"{sk_eff}/{sk_upcoming_target} môn (tổng {sk_total_target})"
            if sk_required_now == 0:
                sk_ms_detail = (
                    f"Năm 1 chưa bị chặn mốc SK ({sk_eff}/{sk_upcoming_target} môn hướng tới hết N1). "
                    "Mốc chuẩn: Năm 2 (hết N1) ≥ 2 · Năm 3 (hết N2) ≥ 3 · Năm 4 (hết N3) ≥ 4."
                )
            else:
                sk_ms_detail = (
                    f"Đúng tiến độ Năm {profile.academic_year} (đạt yêu cầu ≥ {sk_required_now}); "
                    f"mục tiêu hết N{profile.academic_year} (Năm {profile.academic_year + 1}) "
                    f"đạt ≥ {sk_upcoming_target}/{sk_total_target} môn."
                )
        milestones.append(
            {
                "id": "sk_yearly_milestones",
                "code": "SK_K25",
                "label": "Mốc Kỹ năng bổ trợ theo năm (K25+ OISP)",
                "category": "progression",
                "status": sk_ms_status,
                "verification_source": "mybk",
                "required_now": sk_required_now,
                "upcoming_target": sk_upcoming_target,
                "blocks": "Chặn Thực tập & Tốt nghiệp",
                "target_stage": sk_ms_stage,
                "progress_label": sk_ms_prog,
                "detail": sk_ms_detail,
                "applicable": True,
            }
        )

    # M6 & M7: K24+ GenEd year gates (Intro before Y2; Math/Science + Management before Y4)
    if profile.k24_gened_gates_applicable:
        intro_codes = [
            c
            for c, obj in courses_by_code.items()
            if str(getattr(obj, "canonical_category", "")).lower() == "intro"
            and int(getattr(obj, "credits", 0) or 0) > 0
        ]
        intro_done = any(c in effective_done_set for c in intro_codes)
        if intro_codes:
            intro_status = (
                "verified_mybk"
                if intro_done
                else ("action_needed" if profile.academic_year >= 2 else "upcoming")
            )
            intro_src = "mybk"
            intro_prog = "Đạt trên MyBK" if intro_done else f"Chưa xong ({intro_codes[0]})"
        else:
            intro_status = "self_check"
            intro_src = "self_check"
            intro_prog = "Kiểm tra CTĐT"
        milestones.append(
            {
                "id": "k24_gened_y2",
                "code": "GENED_Y2",
                "label": "Nhập môn ngành trước Năm 2 (K24+)",
                "category": "progression",
                "status": intro_status,
                "verification_source": intro_src,
                "blocks": "Ràng buộc tiến độ chuyển Năm 2",
                "target_stage": "Trước Năm 2",
                "progress_label": intro_prog,
                "detail": "Quy chế K24+ yêu cầu hoàn thành học phần Nhập môn ngành / kỹ thuật trước khi bước sang Năm 2.",
                "applicable": True,
            }
        )

        quotas_m = block_quotas or {}
        done_m = block_done_credits or {}
        ms_req = int(quotas_m.get("math_science", 0) or 0)
        mg_req = int(quotas_m.get("management", 0) or 0)
        ms_done = int(done_m.get("math_science", 0) or 0)
        mg_done = int(done_m.get("management", 0) or 0)
        if ms_req > 0 or mg_req > 0:
            y4_ok = (ms_req == 0 or ms_done >= ms_req) and (mg_req == 0 or mg_done >= mg_req)
            y4_status = (
                "verified_mybk"
                if y4_ok
                else ("action_needed" if profile.academic_year >= 4 else "upcoming")
            )
            y4_src = "mybk"
            y4_parts: list[str] = []
            if ms_req > 0:
                y4_parts.append(f"Toán-KHTN {ms_done}/{ms_req} TC")
            if mg_req > 0:
                y4_parts.append(f"QL {mg_done}/{mg_req} TC")
            y4_prog = " · ".join(y4_parts)
        else:
            y4_status = "self_check"
            y4_src = "self_check"
            y4_prog = "Kiểm tra CTĐT"
        milestones.append(
            {
                "id": "k24_gened_y4",
                "code": "GENED_Y4",
                "label": "Toán–KHTN & Quản lý trước Năm 4 (K24+)",
                "category": "progression",
                "status": y4_status,
                "verification_source": y4_src,
                "blocks": "Ràng buộc tiến độ chuyển Năm 4",
                "target_stage": "Trước Năm 4",
                "progress_label": y4_prog,
                "detail": "Quy chế K24+ yêu cầu hoàn tất khối Toán–Khoa học tự nhiên và Quản lý đại cương (B.2.3) trước Năm 4.",
                "applicable": True,
            }
        )

    # M8 & M9: PFIEV HK4 stage exam & 3 internships
    if profile.track == "PFIEV":
        milestones.append(
            {
                "id": "pfiev_stage_exam",
                "code": "PFIEV_HK4",
                "label": "Kỳ thi chuyển giai đoạn HK4 (PFIEV)",
                "category": "progression",
                "status": "self_check",
                "verification_source": "self_check",
                "blocks": "Chuyển sang giai đoạn Kỹ sư chuyên ngành",
                "target_stage": "Cuối HK4",
                "progress_label": "Tự đánh dấu",
                "detail": "Kỳ thi tổng hợp cuối giai đoạn Đại cương (HK4) bắt buộc của chương trình Việt - Pháp PFIEV.",
                "applicable": True,
            }
        )
        intern_done = [
            c
            for c in effective_done_set
            if c in courses_by_code
            and any(
                k in _fold_vi(str(getattr(courses_by_code[c], "name", "")))
                for k in ("thuc tap", "internship", "kien tap")
            )
        ]
        intern_ok = len(intern_done) >= 3
        milestones.append(
            {
                "id": "pfiev_internships",
                "code": "PFIEV_TT3",
                "label": "3 đợt Thực tập PFIEV (Công nhân · Kỹ thuật · Kỹ sư)",
                "category": "graduation",
                "status": "verified_mybk" if intern_ok else "self_check",
                "verification_source": "mybk" if intern_ok else "self_check",
                "blocks": "Xét tốt nghiệp kỹ sư PFIEV",
                "target_stage": "Đủ 3/3 đợt thực tập",
                "progress_label": f"{len(intern_done)}/3 đợt trên MyBK",
                "detail": "Chương trình PFIEV yêu cầu hoàn thành đủ 3 đợt: Thực tập Công nhân, Thực tập Kỹ thuật và Thực tập Kỹ sư.",
                "applicable": True,
            }
        )

    # M10: Lab Safety LMS reminder for lab faculties
    if profile.is_lab_faculty:
        milestones.append(
            {
                "id": "lab_safety_lms",
                "code": "LAB_LMS",
                "label": "An toàn phòng thí nghiệm (LMS)",
                "category": "safety",
                "status": "self_check",
                "verification_source": "self_check",
                "blocks": "Điều kiện vào Lab / Xưởng thực hành",
                "target_stage": "Trước học phần Thí nghiệm / Xưởng",
                "progress_label": "Nhắc nhở LMS",
                "detail": "Sinh viên các khoa có phòng thí nghiệm / xưởng cần hoàn thành bài kiểm tra An toàn PTN trên BKeL/LMS trước khi tham gia thực hành.",
                "applicable": True,
            }
        )

    credit_floor = evaluate_credit_floor_warning(
        plan_credits=plan_credits,
        plan_courses=plan_courses,
        d1_credits=d1_credits,
        min_credits=min_credits,
    )

    applicable_buckets = [b for b in buckets if b.get("applicable")]
    summary = {
        "buckets_done": sum(1 for b in applicable_buckets if b["status"] == "satisfied"),
        "buckets_total": len(applicable_buckets),
        "milestones_verified": sum(
            1
            for m in milestones
            if m["verification_source"] == "mybk" and m["status"] == "verified_mybk"
        ),
        "milestones_self_check": sum(
            1 for m in milestones if m["verification_source"] == "self_check"
        ),
        "milestones_action_needed": sum(1 for m in milestones if m["status"] == "action_needed"),
        "has_urgent_gate": any(m["status"] == "action_needed" for m in milestones)
        or any(b["status"] == "overdue" for b in applicable_buckets),
    }

    return {
        "profile": profile.to_dict(),
        "buckets": buckets,
        "milestones": milestones,
        "credit_floor": credit_floor,
        "summary": summary,
        "bucket_catalog": list(_CFG.get("bucket_catalog") or ()),
    }


def solver_policy_for_course(
    classification: ZeroCreditClassification,
    *,
    profile: StudentTrackProfile,
    requirements_audit: Mapping[str, Any],
    zero_credit_mode: ZeroCreditMode = "auto",
    zero_credit_buckets: Iterable[str] = (),
    is_failed_retake: bool = False,
    is_tier1: bool = False,
    is_pinned: bool = False,
    is_force_included: bool = False,
    is_anchored: bool = False,
) -> ZeroCreditSolverPolicy:
    """Determine eligibility, auto-suppression, CP-SAT bonus, and cap group for a 0-TC course."""
    if not classification.is_zero_credit:
        return ZeroCreditSolverPolicy()

    override = is_pinned or is_force_included
    bucket = classification.bucket
    sub = classification.subgroup

    # 1. Non-schedulable graduation condition (SA4001, ENG_*, JPN_GC, FRA_GC, CNTTCB, MOS*)
    if not classification.schedulable or bucket == "grad_condition":
        return ZeroCreditSolverPolicy(
            exclude=True,
            exclude_category="grad_cond",
            exclude_reason="Điều kiện tốt nghiệp / hoạt động sinh viên (không tính TC)",
            exclude_tag="ĐK tốt nghiệp · 0 TC",
            allow_in_cp_sat=False,
        )

    bucket_map: dict[str, Mapping[str, Any]] = {
        str(b.get("id") or ""): b
        for b in (requirements_audit.get("buckets") or ())
        if isinstance(b, Mapping)
    }

    # 2. Auto-suppress satisfied 0-TC quotas (PE parts, SK quota, SP social quota) unless overridden
    if not override and not is_failed_retake:
        if bucket == "pe" and sub in {"pe_hp1", "pe_hp2", "pe_hp3"}:
            part_num = int(sub[-1])
            pe_b = bucket_map.get("pe") or {}
            done_parts = set(pe_b.get("done_parts") or ())
            if part_num in done_parts:
                return ZeroCreditSolverPolicy(
                    exclude=True,
                    exclude_category="completed",
                    exclude_reason=f"Đã hoàn thành Giáo dục Thể chất (Học phần {part_num})",
                    exclude_tag=f"Đã xong GDTC HP{part_num}",
                )
        elif bucket == "sk_skills":
            sk_b = bucket_map.get("sk_skills") or {}
            sk_quota = int(sk_b.get("quota") or profile.sk_quota or 0)
            sk_done = int(sk_b.get("effective_done") or 0)
            if sk_quota > 0 and sk_done >= sk_quota:
                return ZeroCreditSolverPolicy(
                    exclude=True,
                    exclude_category="completed",
                    exclude_reason=f"Đã đủ định mức Kỹ năng bổ trợ ({sk_done}/{sk_quota} môn SK)",
                    exclude_tag="Đã đủ KN bổ trợ",
                )
        elif bucket == "sp_oisp" and sub == "sp_social":
            sp_b = bucket_map.get("sp_oisp") or {}
            if sp_b.get("social_done"):
                return ZeroCreditSolverPolicy(
                    exclude=True,
                    exclude_category="completed",
                    exclude_reason="Đã đủ định mức Kỹ năng xã hội OISP (1/9 môn SP1013–SP1045)",
                    exclude_tag="Đã đủ KN xã hội",
                )
        elif bucket == "sp_oisp" and sub == "sp_soft":
            sp_b = bucket_map.get("sp_oisp") or {}
            if sp_b.get("soft_done"):
                return ZeroCreditSolverPolicy(
                    exclude=True,
                    exclude_category="completed",
                    exclude_reason="Đã hoàn thành Kỹ năng mềm OISP (SP1041)",
                    exclude_tag="Đã xong SP1041",
                )
        elif bucket == "defense":
            def_b = bucket_map.get("defense") or {}
            if int(def_b.get("effective_done") or 0) >= 1:
                return ZeroCreditSolverPolicy(
                    exclude=True,
                    exclude_category="completed",
                    exclude_reason="Đã hoàn thành Giáo dục Quốc phòng (MI1003)",
                    exclude_tag="Đã xong GDQP",
                )

    # 3. User chose exclude mode -> hide unpinned/unforced 0-TC courses (except failed retakes if forced)
    if zero_credit_mode == "exclude" and not override and not is_anchored:
        return ZeroCreditSolverPolicy(
            exclude=True,
            exclude_category="filtered",
            exclude_reason="Môn 0 TC (đang bật chế độ ẩn môn 0 TC trong bộ lọc)",
            exclude_tag="Đang ẩn môn 0 TC",
        )

    # 4. Per-group CP-SAT cap computation: <= min(remaining_quota, max(0, max_per_term - d1_in_term))
    cap_key = sub or bucket or "other_zero"
    cap_limit = 1
    if bucket == "pe":
        cap_key = sub if sub in {"pe_hp1", "pe_hp2", "pe_hp3"} else "pe_other"
        cap_limit = 1
    elif bucket == "sk_skills":
        sk_b = bucket_map.get("sk_skills") or {}
        raw_rem = sk_b.get("remaining")
        rem = int(raw_rem) if isinstance(raw_rem, (int, float)) else max(1, profile.sk_quota or 1)
        sk_d1 = int(sk_b.get("d1") or 0)
        rem_term = max(0, max(1, profile.sk_max_per_term) - sk_d1)
        cap_key = "sk_skills"
        cap_limit = (
            max(1, min(rem, max(1, profile.sk_max_per_term)))
            if is_failed_retake
            else min(rem, rem_term)
        )
    elif bucket == "sp_oisp":
        cap_key = sub  # sp_soft (<=1) separate from sp_social (<=1)
        cap_limit = 1
    elif bucket == "jp_lang":
        jp_b = bucket_map.get("jp_lang") or {}
        jp_d1 = int(jp_b.get("d1") or 0)
        jp_max = 2 if (profile.jp_curriculum_variant == "dhnb_k25" or is_failed_retake) else 1
        cap_key = "jp_lang"
        cap_limit = max(1, jp_max - jp_d1) if is_failed_retake else max(0, jp_max - jp_d1)
    elif bucket == "cntn_d3":
        cntn_b = bucket_map.get("cntn_d3") or {}
        cntn_d1 = int(cntn_b.get("d1") or 0)
        cntn_max = int(_CNTN_CFG.get("max_per_term") or 3)
        cap_key = "cntn_d3"
        cap_limit = max(1, cntn_max - cntn_d1) if is_failed_retake else max(0, cntn_max - cntn_d1)
    elif bucket in {"jp_culture", "defense", "shcd", "remedial_en"}:
        b_info = bucket_map.get(bucket) or {}
        b_d1 = int(b_info.get("d1") or 0)
        cap_key = bucket
        cap_limit = max(1, 1 - b_d1) if is_failed_retake else max(0, 1 - b_d1)
    else:
        cap_key = f"zero_{classification.code}"
        cap_limit = 1

    # 5. Decide CP-SAT participation & objective bonus (strictly < credit Tier-1 mandatory!)
    selected_buckets = {str(b).strip().lower() for b in zero_credit_buckets if str(b).strip()}

    if is_force_included:
        return ZeroCreditSolverPolicy(
            allow_in_cp_sat=True,
            cp_sat_bonus=500,
            cap_group_key=cap_key,
            cap_group_limit=max(1, cap_limit),
        )
    if is_pinned or is_anchored:
        return ZeroCreditSolverPolicy(
            allow_in_cp_sat=True,
            cp_sat_bonus=380 if is_failed_retake else 120,
            cap_group_key=cap_key,
            cap_group_limit=cap_limit,
        )

    if zero_credit_mode == "pin_only":
        return ZeroCreditSolverPolicy(
            allow_in_cp_sat=False,
            cp_sat_bonus=0,
            cap_group_key=cap_key,
            cap_group_limit=cap_limit,
        )

    if cap_limit <= 0 and not is_failed_retake:
        return ZeroCreditSolverPolicy(
            allow_in_cp_sat=False,
            cp_sat_bonus=0,
            cap_group_key=cap_key,
            cap_group_limit=0,
        )

    if is_failed_retake:
        return ZeroCreditSolverPolicy(
            allow_in_cp_sat=True,
            cp_sat_bonus=380,
            cap_group_key=cap_key,
            cap_group_limit=cap_limit,
        )

    # Explicit bucket selection narrows/activates active scheduling for those buckets
    if selected_buckets:
        if bucket in selected_buckets:
            bonus = 340 if is_tier1 else (240 if bucket in {"pe", "cntn_d3", "sk_skills"} else 190)
            return ZeroCreditSolverPolicy(
                allow_in_cp_sat=True,
                cp_sat_bonus=bonus,
                cap_group_key=cap_key,
                cap_group_limit=cap_limit,
            )
        return ZeroCreditSolverPolicy(
            allow_in_cp_sat=False,
            cp_sat_bonus=0,
            cap_group_key=cap_key,
            cap_group_limit=cap_limit,
        )

    if zero_credit_mode == "include":
        if bucket == "other_zero" and not is_tier1:
            return ZeroCreditSolverPolicy(
                allow_in_cp_sat=False,
                cp_sat_bonus=0,
                cap_group_key=cap_key,
                cap_group_limit=cap_limit,
            )
        bonus = 360 if is_tier1 else (240 if bucket in {"pe", "cntn_d3", "sk_skills"} else 180)
        return ZeroCreditSolverPolicy(
            allow_in_cp_sat=True,
            cp_sat_bonus=bonus,
            cap_group_key=cap_key,
            cap_group_limit=cap_limit,
        )

    # Default mode: "auto" — zero anti-stuffing!
    # Auto-schedules Tier-1 mandatory 0-TC (e.g. mandatory JP, MI1003, CNTN D.3 for CNTN),
    # incomplete PE parts (HP1/HP2/HP3), while keeping flexible 0-TC (SP1043, SK, SP social,
    # SHCD, remedial EN) cleanly selectable in picker without auto-stuffing unpinned plans.
    if is_tier1:
        return ZeroCreditSolverPolicy(
            allow_in_cp_sat=True,
            cp_sat_bonus=380,
            cap_group_key=cap_key,
            cap_group_limit=cap_limit,
        )
    if bucket == "pe":
        return ZeroCreditSolverPolicy(
            allow_in_cp_sat=True,
            cp_sat_bonus=220,
            cap_group_key=cap_key,
            cap_group_limit=cap_limit,
        )
    if bucket == "cntn_d3" and profile.requires_cntn_d3:
        return ZeroCreditSolverPolicy(
            allow_in_cp_sat=True,
            cp_sat_bonus=260,
            cap_group_key=cap_key,
            cap_group_limit=cap_limit,
        )
    return ZeroCreditSolverPolicy(
        allow_in_cp_sat=False,
        cp_sat_bonus=0,
        cap_group_key=cap_key,
        cap_group_limit=cap_limit,
    )

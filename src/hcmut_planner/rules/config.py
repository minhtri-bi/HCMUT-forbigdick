"""Shared HCMUT rule configuration loaders, constants, and single-source classifiers (Layer 1)."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from functools import lru_cache
from importlib.resources import files
from pathlib import Path
from typing import Any

from ..domain.text import fold_vi

CNTN_D3_RE = re.compile(r"^[A-Z]{2}\d{3}[A-Z]$")
_NON_CNTN_D3_PREFIXES = frozenset({"PE", "MI", "SA", "SK", "SP", "LA"})

# Standard HCMUT Physical Education (Giáo dục Thể chất — Block J) part codes.
_PE_PART1_CODES: frozenset[str] = frozenset(
    {
        "PE1001",
        "PE1003",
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
_PE_PART2_CODES: frozenset[str] = frozenset(
    {
        "PE1002",
        "PE1005",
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
_PE_PART3_CODES: frozenset[str] = frozenset({"PE1007"})


@lru_cache(maxsize=1)
def load_aux_courses_seed() -> dict[str, dict[str, Any]]:
    """Load packaged seed metadata for supplementary 0-TC, Japanese K25+/NUT, SHCD & OISP courses."""
    try:
        raw = (
            files("hcmut_planner")
            .joinpath("rules/data/aux_courses_seed.json")
            .read_text(encoding="utf-8")
        )
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError, FileNotFoundError):
        return {}


@lru_cache(maxsize=1)
def load_requirements_config() -> dict[str, Any]:
    """Load packaged declarative HCMUT requirements & milestone configuration."""
    raw = files("hcmut_planner").joinpath("hcmut_requirements.json").read_text(encoding="utf-8")
    data = json.loads(raw)
    return data if isinstance(data, dict) else {}


@lru_cache(maxsize=1)
def load_tctd_curated() -> dict[str, Any]:
    """Load packaged curated HCMUT TCTD rules, conflict pairs, and community metadata."""
    raw = files("hcmut_planner").joinpath("tctd_curated.json").read_text(encoding="utf-8")
    data = json.loads(raw)
    return data if isinstance(data, dict) else {}


def _load_bundled_khmt_enrichment() -> dict[str, dict[str, Any]]:
    """Load packaged public 2024 KHMT curriculum metadata (zero student data)."""
    try:
        raw = (
            files("hcmut_planner").joinpath("khmt_2024_enrichment.json").read_text(encoding="utf-8")
        )
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError, FileNotFoundError):
        return {}


def load_local_khmt_enrichment(root: Path) -> dict[str, dict[str, Any]]:
    """Load local 2024_MT_KHMT catalog enrichment, falling back to packaged public metadata."""
    pkg_root = Path(__file__).resolve().parents[3]
    candidates = [
        root / "data" / "cache" / "catalog.review.json",
        pkg_root / "data" / "cache" / "catalog.review.json",
        root.parent / "hcmut-dkmh-planner-dev" / "data" / "cache" / "catalog.review.json",
        pkg_root.parent / "hcmut-dkmh-planner-dev" / "data" / "cache" / "catalog.review.json",
    ]
    cat_path = next((p for p in candidates if p.exists()), None)
    if cat_path is None:
        return _load_bundled_khmt_enrichment()
    try:
        cat = json.loads(cat_path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return _load_bundled_khmt_enrichment()

    road_candidates = [
        root / "data" / "cache" / "roadmap.review.json",
        pkg_root / "data" / "cache" / "roadmap.review.json",
        root.parent / "hcmut-dkmh-planner-dev" / "data" / "cache" / "roadmap.review.json",
        pkg_root.parent / "hcmut-dkmh-planner-dev" / "data" / "cache" / "roadmap.review.json",
    ]
    road_path = next((p for p in road_candidates if p.exists()), None)
    mandatory_terms: dict[str, int] = {}
    if road_path is not None:
        try:
            road = json.loads(road_path.read_text(encoding="utf-8-sig"))
            mandatory_terms = {
                k.upper(): int(v) for k, v in road.get("mandatory_terms", {}).items()
            }
        except (OSError, json.JSONDecodeError, ValueError):
            mandatory_terms = {}

    memberships = cat.get("memberships", {})
    out: dict[str, dict[str, Any]] = {}
    for c in cat.get("courses", []):
        code = str(c["code"]).upper()
        grps = sorted({str(m["group"]) for m in memberships.get(code, []) if m.get("group")})
        out[code] = {
            "name": c.get("name", code),
            "credits": int(c.get("credits", 0)),
            "groups": grps,
            "rules": c.get("rules", []),
            "mandatory_term": mandatory_terms.get(code),
        }
    return out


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
JAPANESE_LANGUAGE_CODES: frozenset[str] = ALL_JAPANESE_LANGUAGE_CODES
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


def pe_part(code: str, name: str = "", groups: tuple[str, ...] = ()) -> int | None:
    """Return HCMUT Physical Education part number (1, 2, or 3) if the course is PE."""
    upper = (code or "").strip().upper()
    if not upper.startswith("PE") and not any(g == "J" or g.startswith("J.") for g in groups):
        return None
    if "J.1" in groups:
        return 1
    if "J.2" in groups:
        return 2
    if "J.3" in groups:
        return 3
    m = re.search(
        r"(?:hoc\s+phan|hp|phan|physical\s+education|giao\s+duc\s+the\s+chat)\s*([123])\b",
        fold_vi(name),
    )
    if m:
        return int(m.group(1))
    if upper in _PE_PART1_CODES:
        return 1
    if upper in _PE_PART2_CODES:
        return 2
    if upper in _PE_PART3_CODES:
        return 3
    return None


def is_japanese_language_course(code: str, name: str = "", raw_catalog: str = "") -> bool:
    """Return True iff the course is a Japanese language course (never SP1043 Văn hóa Nhật)."""
    code_u = (code or "").strip().upper()
    if code_u == JP_CULTURE_CODE:
        return False
    if code_u in JAPANESE_LANGUAGE_CODES:
        return True
    if code_u and re.fullmatch(r"JP\d+[A-Z0-9]*", code_u):
        return True
    nf = fold_vi(name or "")
    rf = fold_vi(raw_catalog or "")
    if "van hoa nhat" in nf or "japanese culture" in nf:
        return False
    if "tieng nhat" in nf or "tieng nhat" in rf:
        return True
    return bool(re.search(r"\bjapanese\b", nf) or re.search(r"\bjapanese\b", rf))

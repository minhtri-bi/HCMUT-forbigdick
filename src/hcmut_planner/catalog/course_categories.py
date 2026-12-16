"""Course-code ownership and canonical curriculum category rules (Layer 2)."""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Literal

from ..domain.text import fold_vi
from ..domain.text import slugify as _domain_slugify
from ..rules.config import (
    ALL_JAPANESE_LANGUAGE_CODES,
    NON_COURSE_CERT_PREFIXES,
    OISP_ALL_ZERO_SP_CODES,
    REMEDIAL_ENGLISH_CODES,
    is_cntn_d3_code,
)

CANONICAL_CATEGORIES: tuple[str, ...] = (
    "math_science",
    "political_law",
    "foreign_lang",
    "management",
    "soft_skills_env",
    "intro",
    "pe",
    "defense",
    "major_foundation",
    "major_core",
    "major_elective",
    "free_elective",
    "graduation",
    "grad_condition",
)


RULE_TAG_TO_KIND: dict[
    str, Literal["prerequisite", "prior", "corequisite", "recommended", "unresolved"]
] = {
    "TQ": "prerequisite",
    "HT": "prior",
    "SH": "corequisite",
    "SHT": "corequisite",
    "KN": "recommended",
    "UN": "unresolved",
}


KIND_TO_RULE_TAG: dict[str, str] = {
    "prerequisite": "TQ",
    "prior": "HT",
    "corequisite": "SH",
    "recommended": "KN",
    "unresolved": "UN",
}


FACULTY_SHORT_IDS: dict[str, str] = {
    "khoa co khi": "ck",
    "khoa ky thuat dia chat va dau khi": "ge",
    "khoa dien - dien tu": "ee",
    "khoa ky thuat giao thong": "gt",
    "khoa ky thuat hoa hoc": "ch",
    "khoa moi truong va tai nguyen": "mt",
    "khoa khoa hoc va ky thuat may tinh": "cse",
    "khoa quan ly cong nghiep": "im",
    "khoa khoa hoc ung dung": "as",
    "khoa cong nghe vat lieu": "ma",
    "khoa ky thuat xay dung": "xd",
    "viet phap": "vp",
    "chuong trinh tien tien": "tt",
}


_GEN_ED_PREFIXES = frozenset({"MT", "PH", "CH", "SP", "LA", "PE", "MI", "SA", "SK", "EN", "IM"})


_ALWAYS_GEN_ED_PREFIXES = frozenset({"SP", "LA", "PE", "MI", "SA", "SK"})


_SHARED_FACULTY_GEN_ED_PREFIXES = frozenset({"MT", "PH", "CH", "EN", "IM"})


_B23_MGMT_CODES: frozenset[str] = frozenset(
    {"IM1013", "IM1021", "IM1023", "IM1025", "IM1027", "IM1031", "IM3001", "ME1019"}
)


_MOET_CODE_RE = re.compile(r"(?<!\d)(7\d{6})(?!\d)")


_COURSE_CODE_RE = re.compile(
    r"^(?:[A-Z]{2}\d{3}[0-9A-Z]|ENG_G[CTE](?:_\d+)?|JPN_(?:GC|N[23])|FRA_GC|CNTTCB|SA\d{4})$"
)


def _is_intrinsic_zero_credit_code(code_u: str) -> bool:
    """Return True if an HCMUT course code is intrinsically 0-credit / non-GPA."""
    if code_u.startswith(("PE", "MI", "SA", "SK", *NON_COURSE_CERT_PREFIXES)):
        return True
    return (
        is_cntn_d3_code(code_u)
        or code_u in ALL_JAPANESE_LANGUAGE_CODES
        or code_u in OISP_ALL_ZERO_SP_CODES
        or code_u in REMEDIAL_ENGLISH_CODES
    )


def _is_major_course_code(
    code: str,
    primary_prefixes: Iterable[str] = (),
    *,
    levels: str = "1234",
) -> bool:
    """Return True if ``code`` is a discriminating major course code.

    Excludes pure general-education prefixes (SP/LA/PE/MI/SA/SK) at all levels. For shared
    faculty prefixes (MT/PH/CH/EN/IM), keeps 2xxx-4xxx upper-level courses (and any prefix in
    ``primary_prefixes``) so im, ch, mt, and as faculties match accurately.
    """
    if not re.fullmatch(rf"[A-Z]{{2}}[{levels}]\d{{3}}", code):
        return False
    pref = code[:2]
    if pref in _ALWAYS_GEN_ED_PREFIXES:
        return False
    if pref in _SHARED_FACULTY_GEN_ED_PREFIXES:
        if code[2] in "234":
            return True
        return pref in primary_prefixes
    return True


def _program_code_matches(upper_name: str, pcode: str) -> bool:
    """Return True only on exact/authoritative program_code or 7-digit MOET code matches."""
    if not upper_name or not pcode:
        return False
    if pcode == upper_name:
        return True
    if len(pcode) >= 7 and pcode in upper_name:
        return True
    if len(upper_name) >= 7 and "_" in upper_name and upper_name in pcode:
        return True
    name_moet = set(_MOET_CODE_RE.findall(upper_name))
    if name_moet:
        pcode_moet = set(_MOET_CODE_RE.findall(pcode))
        if name_moet & pcode_moet:
            return True
    return False


def slugify(text: str) -> str:
    """Convert Vietnamese text into a stable ASCII snake_case identifier."""
    return _domain_slugify(text) or "unknown"


def _course_flags(name: str, credits: int, cat: str) -> dict[str, bool]:
    """Compute boolean semantic flags (lab, proj, intern, cap) from Vietnamese title & category."""
    f = fold_vi(name)
    is_cap = bool(
        any(
            k in f
            for k in (
                "do an tot nghiep",
                "luan van tot nghiep",
                "khoa luan tot nghiep",
                "capstone",
                "tot nghiep (",
            )
        )
        or (cat == "graduation" and credits >= 4 and ("do an" in f or "luan van" in f))
    )
    is_intern = any(k in f for k in ("thuc tap", "internship", "kien tap"))
    is_proj = (not is_cap) and any(
        k in f for k in ("do an", "project", "thiet ke mon hoc", "do an mon hoc")
    )
    is_lab = any(
        k in f
        for k in (
            "thi nghiem",
            "thuc hanh",
            "lab",
            "xuong",
            "thuc tap co khi",
            "thuc tap dien",
        )
    )
    return {"lab": is_lab, "proj": is_proj, "intern": is_intern, "cap": is_cap}


_INTRO_COURSE_NAME_CUES: tuple[str, ...] = (
    "nhap mon ve ky thuat",
    "nhap mon ky thuat",
    "nhap mon dien toan",
    "nhap mon nganh",
    "introduction to engineering",
    "introduction to computing",
    "introduction to computer",
)


_MATH_HEADING_WORD_RE = re.compile(
    r"(?<!tinh\s)(?<!an\s)(?<!ke\s)(?<!kiem\s)(?<!hoan\s)(?<!thanh\s)\btoan\b(?!\s+cau)"
)


def _has_math_heading_cue(text_folded: str) -> bool:
    """Return True if a folded heading refers to Mathematics/Natural Sciences, excluding Vietnamese
    homographs ('tính toán', 'an toàn', 'kế toán', 'toàn cầu') and specialty/track headings."""
    if any(k in text_folded for k in ("chuyen nganh", "dinh huong", "specialit", "specialt")):
        return False
    return bool(
        _MATH_HEADING_WORD_RE.search(text_folded)
        or any(
            k in text_folded
            for k in (
                "khoa hoc tu nhien",
                "kh tu nhien",
                "math",
                "basic science",
                "natural science",
            )
        )
    )


def classify_canonical_category(
    code: str,
    name: str,
    block_title: str,
    *,
    parent_title: str = "",
    credits: int = 3,
    mandatory: bool = True,
    faculty_id: str = "",
) -> str:
    """Classify a course into one of the 14 canonical semantic categories using text & code cues."""
    upper = code.upper()
    nf = fold_vi(name)
    bf = fold_vi(block_title)
    pf = fold_vi(parent_title)
    heading = f"{bf} {pf}".strip()

    # 1. Unmistakable universal HCMUT codes
    if upper.startswith("PE"):
        return "pe"
    if upper.startswith("MI"):
        return "defense"
    if upper.startswith(("SA", *NON_COURSE_CERT_PREFIXES)):
        return "grad_condition"
    if upper.startswith("SK") or upper in OISP_ALL_ZERO_SP_CODES:
        return "soft_skills_env"
    if upper.startswith("LA"):
        return "foreign_lang"
    if is_cntn_d3_code(upper):
        return "major_core" if upper[2:3] in {"3", "4"} else "major_foundation"

    # 2. Course-name / block-title high-priority cues (free elective BEFORE 'chuan dau ra'!)
    if any(
        k in bf or k in nf
        for k in (
            "tu chon tu do",
            "free elective",
            "free optional",
            "tu chon bo sung",
            "tu chon (khac)",
            "tu chon khac",
            "other/free",
        )
    ):
        return "free_elective"
    if any(k in nf for k in ("dieu kien tieng anh", "hoat dong sinh vien", "chuan dau ra")):
        return "grad_condition"
    if any(
        k in nf
        for k in (
            "do an tot nghiep",
            "luan van tot nghiep",
            "khoa luan tot nghiep",
            "do an chuyen nganh",
            "thuc tap ngoai truong",
            "thuc tap tot nghiep",
            "capstone",
        )
    ):
        return "graduation"
    if "giao duc the chat" in nf:
        return "pe"
    if "giao duc quoc phong" in nf:
        return "defense"

    # 3. Heading-driven semantic classification (primary signal, independent of block letter!)
    if (
        any(k in bf for k in ("dieu kien tot nghiep", "other graduation", "chung chi"))
        and credits == 0
    ):
        return "grad_condition"
    if any(k in bf for k in ("giao duc the chat", "the chat", "physical education")) and (
        upper == "XX0000" or credits == 0 or upper.startswith("PE")
    ):
        return "pe"
    if any(k in bf for k in ("quoc phong", "military", "national defense")) and (
        upper == "XX0000" or credits == 0 or upper.startswith("MI")
    ):
        return "defense"
    if any(k in bf for k in ("tot nghiep", "graduation", "capstone", "luan van")):
        return "graduation"
    if any(
        k in bf
        for k in (
            "tu chon tu do",
            "free elective",
            "tu chon bo sung",
            "tu chon (khac)",
            "tu chon khac",
            "other/free",
        )
    ):
        return "free_elective"
    if any(
        k in bf
        for k in (
            "ngoai ngu",
            "foreign language",
            "tieng anh",
            "tieng phap",
            "tieng nhat",
            "japanese",
            "english",
            "french",
        )
    ):
        return "foreign_lang"
    if any(
        k in bf
        for k in (
            "chinh tri",
            "phap luat",
            "xa hoi",
            "politics",
            "law",
            "socials",
            "ly luan",
        )
    ):
        return "political_law"
    if (
        any(
            k in bf
            for k in (
                "con nguoi va moi truong",
                "moi truong va con nguoi",
                "ky nang",
                "bo tro",
                "professional skill",
                "professional career",
                "professional ethic",
                "supplementary",
                "van hoa nhat",
            )
        )
        and not any(
            k in bf
            for k in (
                "giao duc chuyen nghiep",
                "professional education",
                "professional knowledge",
            )
        )
        and not any(k in nf for k in _INTRO_COURSE_NAME_CUES)
    ):
        return "soft_skills_env"
    if any(k in bf for k in ("nhap mon", "introduction to")) or (
        "orientation" in bf
        and not any(
            k in bf
            for k in (
                "tu chon",
                "elective",
                "chuyen nganh",
                "specialit",
                "specialt",
                "do an",
                "design project",
                "dinh huong",
            )
        )
    ):
        return "intro"
    if any(
        k in bf for k in ("quan ly", "khoi nghiep", "management", "entrepreneurship")
    ) and not any(
        k in bf for k in ("co so nganh", "bat buoc nganh", "chuyen nganh", "tu chon nganh")
    ):
        # Avoid misclassifying IM faculty major blocks as general management.
        return "management"
    if _has_math_heading_cue(bf):
        return "math_science"

    # Major blocks
    # Mixed mandatory+elective containers (e.g. 2020-2021 "Các môn bắt buộc và tự chọn của chuyên ngành /
    # Compulsory and Elective Major Courses") must NOT be misclassified as pure major_elective.
    if ("bat buoc" in bf and "tu chon" in bf) or ("compuls" in bf and "elective" in bf):
        if any(k in bf for k in ("co so", "foundation")):
            return "major_foundation"
        return "major_core"
    if any(
        k in bf
        for k in (
            "tu chon nganh",
            "tu chon chuyen nganh",
            "tu chon co so nganh",
            "tu chon dinh huong",
            "tu chon nhom",
            "elective major",
            "elective foundation",
            "elective special",
            "specialized elective",
        )
    ):
        return "major_elective"
    if any(k in bf for k in ("co so nganh", "kien thuc co so", "foundation", "core course")):
        return "major_foundation" if mandatory else "major_elective"
    if any(k in bf for k in ("bat buoc nganh", "compulsory major", "compulsary major")):
        return "major_core"
    if any(
        k in bf for k in ("chuyen nganh", "dinh huong", "specialit", "specialt", "nhom tu chon")
    ):
        return "major_elective" if not mandatory else "major_core"
    if "nganh" in bf or "major" in bf:
        return "major_core" if mandatory else "major_elective"

    # 4. Parent heading fallback
    if "tot nghiep" in pf or "graduation" in pf:
        return "graduation"
    if _has_math_heading_cue(pf):
        return "math_science"
    if "co so nganh" in pf or "foundation" in pf:
        return "major_foundation" if mandatory else "major_elective"
    if "chuyen nganh" in pf or "specialit" in pf:
        return "major_elective" if not mandatory else "major_core"
    if "nganh" in pf and not mandatory:
        return "major_elective"

    # 5. Course-code & name cues (crucial for 2019-2021 / KHGD-only PDFs)
    if upper.startswith("LA") or any(
        k in nf for k in ("anh van", "phap van", "tieng nhat", "tieng anh")
    ):
        return "foreign_lang"
    if upper in {"SP1007", "SP1031", "SP1033", "SP1035", "SP1037", "SP1039", "SP1073"} or any(
        k in nf
        for k in (
            "triet hoc mac",
            "kinh te chinh tri",
            "chu nghia xa hoi",
            "tu tuong ho chi minh",
            "lich su dang",
            "phap luat",
        )
    ):
        return "political_law"
    if upper in {"EN1003", "ME2019", "ME1017", "CO2001", "SP1041", "SP1043"} or any(
        k in nf
        for k in (
            "con nguoi va moi truong",
            "moi truong va con nguoi",
            "ky nang chuyen nghiep",
            "ky nang mem",
        )
    ):
        return "soft_skills_env"
    if any(k in nf for k in _INTRO_COURSE_NAME_CUES):
        return "intro"
    if (
        upper.startswith("MT")
        or upper
        in {
            "PH1003",
            "PH1005",
            "PH1007",
            "PH1009",
            "PH1011",
            "CH1003",
            "CH1015",
        }
    ) and (
        faculty_id not in ("as", "ch")
        or upper.startswith("MT")
        or upper in {"PH1003", "PH1007", "CH1003"}
    ):
        return "math_science"
    if upper in _B23_MGMT_CODES and faculty_id != "im":
        return "management"

    # Generic major course level fallback
    if "tu chon" in heading or not mandatory:
        return "major_elective"
    if re.fullmatch(r"[A-Z]{2}[12]\d{3}", upper):
        return "major_foundation"
    if re.fullmatch(r"[A-Z]{2}[34]\d{3}", upper):
        return "major_core"
    return "major_foundation"

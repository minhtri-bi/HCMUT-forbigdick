"""Dual-format HCMUT curriculum PDF parser & canonical block classifier (Layer 2)."""

from __future__ import annotations

import copy
import hashlib
import io
import json
import os
import re
import tempfile
import time
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Iterable
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import UTC, datetime
from importlib.resources import files
from pathlib import Path
from typing import Any, Literal

import pdfplumber

from ..domain.text import fold_vi
from ..domain.text import slugify as _domain_slugify
from ..rules.config import (
    ALL_JAPANESE_LANGUAGE_CODES,
    NON_COURSE_CERT_PREFIXES,
    OISP_ALL_ZERO_SP_CODES,
    REMEDIAL_ENGLISH_CODES,
    is_cntn_d3_code,
    load_aux_courses_seed,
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

_KHMT_SPECIALTY_LABELS: dict[str, str] = {
    "F.1": "Công nghệ Dữ liệu & Dữ liệu lớn",
    "F.2": "Công nghệ Phần mềm",
    "F.3": "Khoa học Máy tính tổng hợp",
    "F.4": "An ninh hệ thống & mạng",
    "F.5": "Trí tuệ nhân tạo",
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


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    """Atomically write ``data`` to ``path`` using a unique temporary file in the same directory."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as tf:
            tmp_path = Path(tf.name)
            tf.write(data)
            tf.flush()
        os.replace(tmp_path, path)
        tmp_path = None
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass


_COURSE_CODE_INLINE_RE = re.compile(
    r"\b([A-Z]{2}\d{3}[0-9A-Z]|ENG_G[CTE](?:_\d+)?|JPN_(?:GC|N[23])|FRA_GC|CNTTCB|SA\d{4})\b"
)
_PAREN_REL_RE = re.compile(
    r"\b([A-Z]{2}\d{3}[0-9A-Z]|ENG_G[CTE](?:_\d+)?|JPN_(?:GC|N[23])|FRA_GC|CNTTCB)\s*\(\s*(TQ|HT|SHT|SH|KN)\s*\)"
)
_BRACKET_REL_RE = re.compile(
    r"\b(TQ|HT|SHT|SH|KN)\s*\[\s*([A-Z]{2}\d{3}[0-9A-Z]|ENG_G[CTE](?:_\d+)?|JPN_(?:GC|N[23])|FRA_GC|CNTTCB)\s*\]"
)

_BLOCK_HEADING_RE = re.compile(
    r"^([A-Z](?:\s*\.\s*\d+|\d+)*(?:\s*-\s*\d+(?:\.\d+)*)?)\s*\.\s*(.+)$"
)
_ROMAN_HEADING_RE = re.compile(r"^([IVX]+(?:\.\d+)?)\s*\.?\s+(.+)$")
_NUM_HEADING_RE = re.compile(r"^(\d+(?:\.\d+)*(?:_[A-Za-z0-9]+)?)\s*\.\s+(.+)$")
_SEMESTER_ARABIC_RE = re.compile(
    r"(?:học\s*k[ỳì]|hoc\s*k[yi]|semester|(?<![a-z0-9])hk|_hk)\s*0*(\d{1,2})(?![0-9])",
    re.IGNORECASE,
)
_SEMESTER_ROMAN_RE = re.compile(
    r"(?:học\s*k[ỳì]|hoc\s*k[yi]|semester|(?<![a-z0-9])hk)\s+(XII|XI|IX|X|VIII|VII|VI|IV|V|III|II|I)(?![A-Za-z0-9])",
    re.IGNORECASE,
)
_ROMAN_TO_INT: dict[str, int] = {
    "I": 1,
    "II": 2,
    "III": 3,
    "IV": 4,
    "V": 5,
    "VI": 6,
    "VII": 7,
    "VIII": 8,
    "IX": 9,
    "X": 10,
    "XI": 11,
    "XII": 12,
}


def _extract_semester_number(text: str) -> int | None:
    """Extract semester number (1..12) from Arabic or Roman semester banners."""
    if not text:
        return None
    m = _SEMESTER_ARABIC_RE.search(text)
    if m:
        num = int(m.group(1))
        if 1 <= num <= 12:
            return num
    rm = _SEMESTER_ROMAN_RE.search(text)
    if rm:
        return _ROMAN_TO_INT.get(rm.group(1).upper())
    return None


_TRAILING_BB_TC_RE = re.compile(r"\s*\[(BB|TC)\](?:\s*(\d+(?:\.\d+)?))?\s*$", re.IGNORECASE)
_REQUIRE_CREDITS_RE = re.compile(
    r"(?:yêu\s*cầu|tối\s*thiểu|chọn|require[ds]?)\s*(\d+(?:\.\d+)?)\s*(?:tín\s*chỉ|tc|credits?)",
    re.IGNORECASE,
)
_TCTL_NUMBER_RE = re.compile(
    r"(?:tctl|tích\s*lũy|tich\s*luy)[^0-9]{0,25}(?:>=|≥|tối\s*thiểu|toi\s*thieu|từ|tu)?\s*(\d{2,3})\s*(?:tín\s*chỉ|tc|credits?)?",
    re.IGNORECASE,
)


def slugify(text: str) -> str:
    """Convert Vietnamese text into a stable ASCII snake_case identifier."""
    return _domain_slugify(text) or "unknown"


def faculty_id_for(faculty_name: str) -> str:
    folded = fold_vi(faculty_name)
    return FACULTY_SHORT_IDS.get(folded, slugify(faculty_name))


def _clean(text: str | None) -> str:
    if not text:
        return ""
    return " ".join(unicodedata.normalize("NFC", text).replace("\xa0", " ").split()).strip()


def _parse_int(text: str | None) -> int | None:
    if not text:
        return None
    m = re.search(r"\b(\d+(?:\.\d+)?)\b", text)
    if not m:
        return None
    try:
        val = round(float(m.group(1)))
    except ValueError:
        return None
    return val if 0 <= val <= 250 else None


def _is_likely_english_line(line: str) -> bool:
    """Heuristic to distinguish an English translation line from a Vietnamese course title."""
    if not line:
        return False
    # Any Vietnamese diacritic immediately marks it as Vietnamese.
    for ch in line:
        if ord(ch) > 127:
            return False
    # Common Vietnamese ASCII-only words that can appear without accents are rare in titles,
    # whereas English translation lines are purely ASCII.
    return bool(re.findall(r"[A-Za-z]+", line))


def _extract_vietnamese_name(raw_name: str) -> str:
    """Extract clean Vietnamese course title from bilingual cell text."""
    if not raw_name:
        return ""
    text = unicodedata.normalize("NFC", raw_name).replace("\xa0", " ").strip()
    if not text:
        return ""

    # Format 2 bilingual separator: "Giải tích 1 / Calculus 1"
    if " / " in text:
        vi_part = text.split(" / ", 1)[0]
        return _clean(vi_part)

    lines = [_clean(ln) for ln in text.splitlines() if _clean(ln)]
    if not lines:
        return ""
    if len(lines) == 1:
        # Handle inline " / " without leading/trailing space if right side looks English
        if "/" in lines[0]:
            parts = lines[0].split("/")
            if (
                len(parts) == 2
                and _is_likely_english_line(parts[1].strip())
                and not _is_likely_english_line(parts[0].strip())
            ):
                return _clean(parts[0])
        return lines[0]

    # Multi-line cell: collect Vietnamese lines before the English translation begins.
    vi_lines: list[str] = []
    for idx, ln in enumerate(lines):
        if (
            idx > 0
            and _is_likely_english_line(ln)
            and any(not _is_likely_english_line(prev) for prev in vi_lines)
        ):
            # Stop once English translation lines start (after at least one Vietnamese line).
            break
        vi_lines.append(ln)
    joined = _clean(" ".join(vi_lines))
    if " / " in joined:
        joined = _clean(joined.split(" / ", 1)[0])
    return joined or lines[0]


def _extract_relations(text: str, self_code: str = "") -> list[list[str]]:
    """Extract compact [[req_code, tag], ...] covering TQ, HT, SH/SHT, KN in both formats."""
    if not text:
        return []
    seen: set[tuple[str, str]] = set()
    out: list[list[str]] = []
    upper_self = self_code.upper()

    for m in _BRACKET_REL_RE.finditer(text):
        raw_tag, req_code = m.group(1).upper(), m.group(2).upper()
        tag = "SH" if raw_tag == "SHT" else raw_tag
        if req_code == upper_self:
            continue
        key = (req_code, tag)
        if key not in seen:
            seen.add(key)
            out.append([req_code, tag])

    for m in _PAREN_REL_RE.finditer(text):
        req_code, raw_tag = m.group(1).upper(), m.group(2).upper()
        tag = "SH" if raw_tag == "SHT" else raw_tag
        if req_code == upper_self:
            continue
        key = (req_code, tag)
        if key not in seen:
            seen.add(key)
            out.append([req_code, tag])

    return out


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


def _parse_block_heading(text: str) -> dict[str, Any] | None:
    """Parse a curriculum block heading line/cell into structured metadata, or None."""
    cleaned = _clean(text)
    if not cleaned or len(cleaned) < 3:
        return None
    # Reject table column header lines or pure note lines
    cf = fold_vi(cleaned)
    if cf.startswith(("stt", "ma hoc phan", "ma mon hoc", "ghi chu", "x - cot loi")):
        return None
    if re.match(r"^\d+\s+[A-Z]{2}\d{3}[0-9A-Z]\b", cleaned):
        return None

    # Check [BB] / [TC] marker anywhere near the end
    flag: str | None = None
    quota: int | None = None
    body = cleaned
    bb_m = _TRAILING_BB_TC_RE.search(cleaned)
    if bb_m:
        flag = bb_m.group(1).upper()
        if bb_m.group(2):
            quota = round(float(bb_m.group(2)))
        body = cleaned[: bb_m.start()].strip()
    if quota is None:
        # Format 2 style or inline "(Chọn 15 tín chỉ) [TC]": extract credits inside parens
        req_m = _REQUIRE_CREDITS_RE.search(cleaned)
        if req_m:
            quota = round(float(req_m.group(1)))

    # 0. Roman numeral heading (2019-2021 format) BEFORE single-letter block regex so
    #    "I. Các môn bắt buộc (Compulsary Courses) 87" and "II.1 Chuyên ngành: ... 43" capture trailing credits
    #    while preserving 2024+ lettered block "I. Điều kiện tốt nghiệp" for `_BLOCK_HEADING_RE`.
    rm = _ROMAN_HEADING_RE.match(body)
    if rm:
        roman_raw = rm.group(1)
        roman_root = roman_raw.split(".", 1)[0]
        rest = rm.group(2)
        rf = fold_vi(rest)
        is_roman_sub = "." in roman_raw and roman_root in {"I", "II", "III", "IV", "V", "VI"}
        is_roman_main = roman_root in {"II", "III", "IV", "V", "VI"} or (
            roman_root == "I" and any(k in rf for k in ("cac mon bat buoc", "compuls", "tu chon"))
        )
        if is_roman_sub or is_roman_main:
            # Reject "I. Cấu trúc CTĐT" / "II. Kế hoạch giảng dạy" section titles
            if any(k in rf for k in ("cau truc", "ke hoach giang day", "muc tieu")):
                return None
            tm = re.search(r"\s+(\d{1,3})\s*$", rest)
            if tm and quota is None:
                quota = int(tm.group(1))
                rest = rest[: tm.start()].strip()
            title = _extract_vietnamese_name(rest)
            if flag is None:
                flag = "TC" if ("tu chon" in rf and "bat buoc" not in rf) else "BB"
            return {
                "id": roman_raw,
                "title": title,
                "flag": flag,
                "quota": quota,
                "depth": roman_raw.count(".") + 1,
            }

    # 1. Alphanumeric lettered block: "A.", "A.1.", "A1.", "B.2.3 .", "B4 - 4.1.", "D.1.1."
    bm = _BLOCK_HEADING_RE.match(body)
    if bm:
        raw_id = re.sub(r"\s+", "", bm.group(1))
        title = _extract_vietnamese_name(bm.group(2))
        if not title:
            title = _clean(bm.group(2))
        # Normalize duplicate leading letter like "A. A. Toán..." -> "Toán..."
        title = re.sub(r"^(?:[A-Z]\d*(?:\.\d+)*|\d+(?:\.\d+)?)\s*\.\s*", "", title).strip()
        if flag is None:
            tf = fold_vi(title)
            if (
                any(k in tf for k in ("tu chon", "elective", "chuyen nganh", "dinh huong"))
                and "bat buoc" not in tf
            ):
                flag = "TC"
            elif _has_math_heading_cue(tf) or any(
                k in tf
                for k in (
                    "bat buoc",
                    "compuls",
                    "co so nganh",
                    "ngoai ngu",
                    "chinh tri",
                    "nhap mon",
                    "quoc phong",
                    "tot nghiep",
                )
            ):
                flag = "BB"
        return {
            "id": raw_id,
            "title": title,
            "flag": flag,
            "quota": quota,
            "depth": raw_id.count(".") + 1,
        }

    # 3. Numbered heading (2022-2025 format): "1. Kiến thức giáo dục đại cương",
    #    "1. 1. Kiến thức...", "2.1 . 2.1 Kiến thức Cơ sở ngành", "2.2.1. Tự chọn ngành", "1.1_b. ..."
    nm = _NUM_HEADING_RE.match(body)
    if nm:
        nid = nm.group(1)
        rest = nm.group(2).strip()
        if not re.match(r"^(?:\d+(?:\.\d+)?\s+)?[A-Z]{2}\d{3}[0-9A-Z]\b", rest):
            # Strip echoed prefix when STT and title cells both contain the section number (e.g. "2.1 . 2.1 Kiến thức...")
            rest = re.sub(rf"^{re.escape(nid)}\s*\.?\s+", "", rest).strip()
            rf = fold_vi(rest)
            if flag is not None or any(
                k in rf
                for k in (
                    "kien thuc",
                    "tu chon",
                    "bat buoc",
                    "chung chi",
                    "co so nganh",
                    "chuyen nganh",
                    "tot nghiep",
                    "giao duc",
                    "dai cuong",
                    "nganh",
                    "khoa hoc tu nhien",
                    "chinh tri",
                    "nhap mon",
                    "quan ly",
                    "moi truong",
                    "ngoai ngu",
                )
            ):
                if quota is None:
                    qm = re.search(r"(\d{1,3})\s*(?:tín\s*chỉ|tc|credits?)", rest, re.IGNORECASE)
                    if qm:
                        quota = int(qm.group(1))
                if flag is None:
                    flag = "TC" if "tu chon" in rf else "BB"
                return {
                    "id": f"S{nid}",
                    "title": _extract_vietnamese_name(rest),
                    "flag": flag,
                    "quota": quota,
                    "depth": nid.count(".") + 1,
                }

    # 4. Plain unnumbered subheadings in 2022-2023 CTĐT (e.g. "Toán (Mathematics)", "Ngành (Major)",
    #    "Nhóm tự chọn A (chọn 9 tín chỉ...)", or STT-prefixed "4 Nhóm tự chọn A (chọn 3 tín chỉ...)")
    if re.search(r"-\s*\d{2,3}(?:\.\d+)?\s*(?:tín\s*chỉ|credits?)", cleaned, re.IGNORECASE):
        return None
    plain_clean = re.sub(
        r"^\d+\s+(?=(?:nhóm|nhom)\s+(?:tự\s+chọn|tu\s+chon|quản\s+lý|quan\s+ly))",
        "",
        cleaned,
        flags=re.IGNORECASE,
    )
    plain_f = fold_vi(plain_clean)
    known_plain = (
        "toan (",
        "khoa hoc tu nhien",
        "toan va kh tu nhien",
        "kinh te- chinh tri",
        "kinh te - chinh tri",
        "giao duc chung khac",
        "con nguoi va moi truong",
        "ngoai ngu",
        "nhap mon",
        "nhom quan ly",
        "nhom tu chon",
        "cac mon tu chon",
        "quan ly (",
        "quan ly cho ky su",
        "co so nganh",
        "bat buoc nganh",
        "tu chon nganh",
        "nganh (",
        "chuyen nganh",
        "tot nghiep",
        "tu chon tu do",
        "dieu kien tot nghiep",
        "giao duc quoc phong",
        "giao duc the chat",
        "chung chi",
    )
    if (
        len(plain_clean) <= 160
        and not plain_clean.endswith("-")
        and plain_clean.count("(") <= plain_clean.count(")")
        and any(plain_f.startswith(p) or f"({p}" in plain_f for p in known_plain)
    ):
        if quota is None:
            qm = re.search(r"(\d{1,3})\s*(?:tín\s*chỉ|tc|credits?)", plain_clean, re.IGNORECASE)
            if qm:
                quota = int(qm.group(1))
        if flag is None:
            flag = (
                "TC"
                if any(k in plain_f for k in ("tu chon", "elective", "chon ", "toi thieu"))
                and "bat buoc" not in plain_f
                else "BB"
            )
        return {
            "id": slugify(plain_clean[:40]).upper()[:16],
            "title": _extract_vietnamese_name(plain_clean),
            "flag": flag,
            "quota": quota,
            "depth": 2,
        }

    return None


def _is_track_heading(block_id: str, title: str, mandatory: bool) -> bool:
    """Return True if a block represents a specialty or major elective concentration track."""
    tf = fold_vi(title)
    # Explicit specialty/orientation headings (e.g. "Chuyên ngành: Quản lý Công nghiệp",
    # "Chuyên ngành: Quản lý Tài nguyên Đất và Khoáng sản") are ALWAYS tracks even when the
    # specialty name itself contains general-ed words like "quản lý" or "môi trường".
    if ("chuyen nganh:" in tf or "dinh huong:" in tf) and not re.search(
        r"-\s*\d{2,3}(?:\.\d+)?\s*(?:tin\s*chi|credits?)", tf
    ):
        return True
    # Mandatory major foundation/core blocks (e.g. "Cơ sở Ngành/Chuyên ngành (Core courses)")
    # are NOT mutually-exclusive specialty tracks unless explicitly elective/orientation-scoped.
    if (
        "co so nganh" in tf
        and mandatory
        and not any(k in tf for k in ("tu chon", "dinh huong", "- chuyen nganh"))
    ):
        return False
    if _has_math_heading_cue(tf) or any(
        k in tf
        for k in (
            "the chat",
            "quoc phong",
            "ngoai ngu",
            "tieng anh",
            "tieng phap",
            "tieng nhat",
            "quan ly",
            "ky nang",
            "tu chon tu do",
            "bo tro",
            "dieu kien tot nghiep",
            "chinh tri",
            "nhap mon",
        )
    ):
        return False
    if re.fullmatch(r"F\.\d+", block_id):
        return True
    if any(
        k in tf
        for k in ("chuyen nganh", "dinh huong", "huong chuyen sau", "nhom tu chon", "chuyen sau")
    ):
        # Exclude generic top-level container / project titles (stripping English parens like "(Major Courses)")
        tf_vi = re.sub(r"\s*\([^)]*\)", "", tf).strip()
        return tf_vi not in {
            "nganh/chuyen nganh",
            "chuyen nganh",
            "chuyen nganh chung",
            "khoi kien thuc chuyen nganh chung",
            "cac mon chuyen nganh",
            "bat buoc chuyen nganh",
            "tu chon chuyen nganh",
            "kien thuc chuyen nganh",
            "do an chuyen nganh",
        }
    return bool(
        not mandatory
        and re.fullmatch(r"[DEFG]\.\d+(?:\.\d+)?", block_id)
        and any(k in tf for k in ("tu chon nganh", "tu chon chuyen nganh", "nhom ", "huong "))
    )


def _detect_table_columns(row: list[str | None]) -> dict[str, int] | None:
    """Detect column indices dynamically from a table header row."""
    joined = [fold_vi(_clean(c)) for c in row]
    if not any(
        "ma hoc phan" in c or "ma mon" in c or "msmh" in c or "course id" in c for c in joined
    ):
        return None
    cols: dict[str, int] = {}
    for idx, cell in enumerate(joined):
        if "stt" in cell or cell == "no.":
            cols.setdefault("stt", idx)
        elif "ma hoc phan" in cell or "ma mon" in cell or "msmh" in cell or "course id" in cell:
            cols["code"] = idx
        elif "ten hoc phan" in cell or "ten mon" in cell or "course title" in cell:
            cols["name"] = idx
        elif "ghi chu" in cell or "notes" in cell or "cot loi" in cell or "honors" in cell:
            # Check BEFORE "credit" so "Môn cốt lõi TN / Honors Credit" never overwrites the Credits column!
            cols.setdefault("notes", idx)
        elif "tin chi" in cell or "credit" in cell:
            cols.setdefault("credits", idx)
        elif "khoi kien thuc" in cell or "subject group" in cell:
            cols["block_col"] = idx
        elif (
            "tien quyet" in cell
            or "song hanh" in cell
            or "dieu kien" in cell
            or "prerequis" in cell
        ):
            cols["reqs"] = idx
    return cols if "code" in cols else None


def _extract_header_metadata(pages_text: list[str]) -> dict[str, Any]:
    """Extract program_code, total_credits, declared specialties, and text-level TCTL gates."""
    head_text = "\n".join(pages_text[:2])
    full_text = "\n".join(pages_text)

    program_code = ""
    pm = re.search(
        r"(?:Mã\s*chương\s*trình\s*đào\s*tạo|Program\s*curriculum\s*no\.?)\s*[:\-]?\s*([A-Z0-9_]{6,40})",
        head_text,
        re.IGNORECASE,
    )
    if pm:
        cand = pm.group(1).strip()
        if any(ch.isdigit() for ch in cand) and "_" in cand:
            program_code = cand

    total_credits: int | None = None
    # Format 2: "Số tín chỉ yêu cầu 132"
    cm = re.search(r"Số\s*tín\s*chỉ\s*yêu\s*cầu\s*[:\-]?\s*(\d{2,3})", head_text, re.IGNORECASE)
    if cm:
        total_credits = int(cm.group(1))
    if total_credits is None:
        # Format 1: "Ngành: ... - 132.0 Tín chỉ" or "Major: ... - 128.0 Credits"
        cm2 = re.search(
            r"(?:Ngành|Major)\s*:[^\n]{1,120}?-\s*(\d{2,3}(?:\.\d+)?)\s*(?:Tín\s*chỉ|Credits?)",
            head_text,
            re.IGNORECASE,
        )
        if cm2:
            total_credits = round(float(cm2.group(1)))
    if total_credits is None:
        cm3 = re.search(r"(\d{3}(?:\.\d+)?)\s*(?:Tín\s*chỉ|Credits?)", head_text, re.IGNORECASE)
        if cm3:
            val = round(float(cm3.group(1)))
            if 100 <= val <= 220:
                total_credits = val

    # Text-level TCTL gates (e.g. "TCTL >= 83", "tích lũy tối thiểu 105 tín chỉ")
    text_tctl_gates: dict[str, int] = {}
    for line in full_text.splitlines():
        m_tctl = _TCTL_NUMBER_RE.search(line)
        if not m_tctl:
            continue
        val = int(m_tctl.group(1))
        if not (20 <= val <= 180):
            continue
        codes_in_line = _COURSE_CODE_INLINE_RE.findall(line)
        for c in codes_in_line:
            text_tctl_gates[c.upper()] = val
        lf = fold_vi(line)
        if not codes_in_line:
            if "do an tot nghiep" in lf or "luan van tot nghiep" in lf:
                text_tctl_gates.setdefault("_capstone", val)
            elif "do an chuyen nganh" in lf:
                text_tctl_gates.setdefault("_specialty_project", val)
            elif "thuc tap ngoai truong" in lf or "thuc tap tot nghiep" in lf:
                text_tctl_gates.setdefault("_internship", val)

    return {
        "program_code": program_code,
        "total_credits": total_credits,
        "text_tctl_gates": text_tctl_gates,
    }


def _detect_pdf_kind(pages_text: list[str], hint_kind: str) -> str:
    """Detect whether PDF is combined_2026, khgd, or ctdt."""
    head = "\n".join(pages_text[:3])
    full_sample = "\n".join(pages_text[:10])
    if (
        "Mã chương trình đào tạo" in head
        or "THÔNG TIN TỔNG QUÁT" in head.upper()
        or "D.2. Kế hoạch giảng dạy" in "\n".join(pages_text)
        or bool(_BRACKET_REL_RE.search(full_sample))
    ):
        return "combined_2026"
    if hint_kind == "khgd" or "KẾ HOẠCH GIẢNG DẠY" in head.upper() or "Program Plan" in head:
        return "khgd"
    return "ctdt"


def _parse_spanning_cell_lines(
    cell_text: str,
    *,
    state: dict[str, Any],
    on_heading: Any,
    on_course: Any,
    fallback_credits: int | None = None,
) -> None:
    """Handle merged/spanning cells that may contain headings AND swallowed course rows."""
    lines = [_clean(ln) for ln in cell_text.splitlines() if _clean(ln)]
    if not lines:
        return
    if state.get("mode") == "appendix":
        return

    # Fast check: does this cell contain any course code at all?
    has_code = any(_COURSE_CODE_INLINE_RE.search(ln) for ln in lines)
    if not has_code:
        joined = _clean(" ".join(lines))
        if _is_elective_appendix_banner(fold_vi(joined)):
            state["mode"] = "appendix"
            return
        heading = _parse_block_heading(joined)
        if heading:
            on_heading(heading)
            return
        # Try line by line if multiple headings were merged into one cell
        for ln in lines:
            if _is_elective_appendix_banner(fold_vi(ln)):
                state["mode"] = "appendix"
                return
            h = _parse_block_heading(ln)
            if h:
                on_heading(h)
        return

    # Mixed cell (e.g., 2023 CTĐT merging heading + first course row).
    _span_course_re = re.compile(
        r"^(?:(\d+(?:\.\d+)?)\s+)?([A-Z]{2}\d{3}[0-9A-Z]|ENG_G[CTE](?:_\d+)?|JPN_(?:GC|N[23])|FRA_GC|CNTTCB|SA\d{4})\*?\s+(?:([^\d\n]{1,40}?)\s+)?(\d{1,2})\b(.*)$"
    )
    _span_course_nocred_re = re.compile(
        r"^(\d+(?:\.\d+)?)\s+([A-Z]{2}\d{3}[0-9A-Z]|ENG_G[CTE](?:_\d+)?|JPN_(?:GC|N[23])|FRA_GC|CNTTCB|SA\d{4})\*?(?:\s+(?!\((?:TQ|HT|SHT|SH|KN)\))(.*))?$"
    )
    pending_heading_lines: list[str] = []
    pending_title_lines: list[str] = []
    i = 0
    while i < len(lines):
        ln = lines[i]
        if _is_elective_appendix_banner(fold_vi(ln)):
            state["mode"] = "appendix"
            return
        m_row = _span_course_re.match(ln)
        m_nocred = (
            _span_course_nocred_re.match(ln)
            if (m_row is None and fallback_credits is not None)
            else None
        )
        if m_row or m_nocred:
            if pending_heading_lines:
                h = _parse_block_heading(_clean(" ".join(pending_heading_lines)))
                if h:
                    on_heading(h)
                pending_heading_lines.clear()
            if m_row is not None:
                stt = m_row.group(1) or ""
                code = m_row.group(2).upper()
                wrapped_title_tail = (m_row.group(3) or "").strip()
                credits = int(m_row.group(4))
                tail = m_row.group(5).strip()
            else:
                assert m_nocred is not None and fallback_credits is not None
                stt = m_nocred.group(1) or ""
                code = m_nocred.group(2).upper()
                wrapped_title_tail = ""
                credits = int(fallback_credits)
                tail = (m_nocred.group(3) or "").strip()
            # Vietnamese title is typically the last non-heading line right before `1 MT1003 4`
            vi_name = ""
            if pending_title_lines:
                if wrapped_title_tail:
                    pending_title_lines.append(wrapped_title_tail)
                vi_name = _extract_vietnamese_name("\n".join(pending_title_lines))
                pending_title_lines.clear()
            elif wrapped_title_tail:
                vi_name = _extract_vietnamese_name(wrapped_title_tail)
            # Check if tail or next line has prerequisites
            rel_text = tail
            if i + 1 < len(lines) and (
                _PAREN_REL_RE.search(lines[i + 1]) or _BRACKET_REL_RE.search(lines[i + 1])
            ):
                rel_text = f"{rel_text} {lines[i + 1]}"
            on_course(
                stt=stt,
                code=code,
                name=vi_name or code,
                credits=credits,
                reqs_text=rel_text,
                notes_text="",
                block_override="",
            )
            # Skip immediately following English-only translation line
            if (
                i + 1 < len(lines)
                and _is_likely_english_line(lines[i + 1])
                and not _COURSE_CODE_INLINE_RE.search(lines[i + 1])
            ):
                i += 1
        else:
            # Check if the immediately following line is a course row BEFORE treating a plain
            # Vietnamese course title (like "Nhập môn về lập trình" or "Quản lý dự án cho kỹ sư")
            # as a plain block heading!
            lookahead_has_code = i + 1 < len(lines) and (
                _span_course_re.match(lines[i + 1]) is not None
                or (
                    fallback_credits is not None
                    and _span_course_nocred_re.match(lines[i + 1]) is not None
                )
            )
            is_explicit_heading = bool(
                _BLOCK_HEADING_RE.match(ln)
                or _ROMAN_HEADING_RE.match(ln)
                or _NUM_HEADING_RE.match(ln)
                or _TRAILING_BB_TC_RE.search(ln)
                or _REQUIRE_CREDITS_RE.search(ln)
                or "(" in ln
                or fold_vi(ln).startswith(("nhom ", "tu chon ", "chuyen nganh ", "nganh ("))
            )
            h = (
                None
                if (lookahead_has_code and not is_explicit_heading)
                else _parse_block_heading(ln)
            )
            if h:
                if pending_heading_lines:
                    h_prev = _parse_block_heading(_clean(" ".join(pending_heading_lines)))
                    if h_prev:
                        on_heading(h_prev)
                    pending_heading_lines.clear()
                on_heading(h)
                pending_title_lines.clear()
            else:
                if lookahead_has_code or pending_title_lines:
                    pending_title_lines.append(ln)
                else:
                    pending_heading_lines.append(ln)
        i += 1

    if pending_heading_lines:
        h = _parse_block_heading(_clean(" ".join(pending_heading_lines)))
        if h:
            on_heading(h)


def _make_pdf_parse_callbacks(
    state: dict[str, Any],
    courses: dict[str, dict[str, Any]],
    mandatory_terms: dict[str, int],
    block_quotas: dict[str, dict[str, Any]],
    tracks: dict[str, dict[str, Any]],
    tctl_gates: dict[str, int],
    *,
    faculty_id: str,
) -> tuple[Any, Any]:
    """Build unified ``(on_heading, on_course)`` callbacks shared by pdfplumber and pypdf paths."""

    def on_heading(h: dict[str, Any]) -> None:
        if state["mode"] == "appendix":
            return
        bid = h["id"]
        title = h["title"]
        depth = h["depth"]
        flag = h["flag"]
        quota = h["quota"]

        prev_block_f = fold_vi(state.get("block_title") or "")
        parent_f = fold_vi(state.get("parent_title") or "")
        is_gened_science_elective = (
            bid.startswith("NHOM_TU_CHON_")
            and any(k in parent_f for k in ("dai cuong", "general"))
            and _has_math_heading_cue(prev_block_f)
        )
        if is_gened_science_elective:
            bid = f"{bid[:12]}_SCI"

        if depth <= 1:
            state["parent_title"] = title
            state["sub_parent_title"] = ""
            state["mandatory"] = flag != "TC"
        else:
            if depth == 2:
                state["sub_parent_title"] = title
            if flag == "TC":
                state["mandatory"] = False
            elif flag == "BB":
                state["mandatory"] = True

        state["block_id"] = bid
        state["block_title"] = title
        state["started_structure"] = True

        eff_parent_title = (
            state.get("sub_parent_title") or state["parent_title"]
            if depth >= 3
            else state["parent_title"]
        )
        cat = (
            "math_science"
            if is_gened_science_elective
            else classify_canonical_category(
                "XX0000",
                title,
                title,
                parent_title=eff_parent_title,
                mandatory=state["mandatory"],
                faculty_id=faculty_id,
            )
        )
        if quota is not None:
            block_quotas[bid] = {
                "title": title,
                "mandatory": bool(state["mandatory"]),
                "credits": quota,
                "cat": cat,
            }
        if not is_gened_science_elective and _is_track_heading(
            bid, title, bool(state["mandatory"])
        ):
            tracks.setdefault(
                bid,
                {
                    "id": bid,
                    "label": title,
                    "credits": quota,
                    "codes": [],
                },
            )

    def on_course(
        *,
        stt: str,
        code: str,
        name: str,
        credits: int,
        reqs_text: str,
        notes_text: str,
        block_override: str,
    ) -> None:
        if state["mode"] == "appendix":
            return
        code_u = code.strip().rstrip("*").upper()
        if not _COURSE_CODE_RE.fullmatch(code_u):
            return

        rels = _extract_relations(f"{reqs_text} {notes_text}", self_code=code_u)
        # Check row-level TCTL gates in notes/reqs
        m_tctl = _TCTL_NUMBER_RE.search(f"{reqs_text} {notes_text}")
        if m_tctl:
            val = int(m_tctl.group(1))
            if 20 <= val <= 180:
                tctl_gates[code_u] = val

        if state["mode"] == "teaching_plan":
            sem = state["semester"]
            stt_clean = stt.strip()
            is_dotted = "." in stt_clean
            is_mandatory_slot = (
                sem is not None
                and not state["in_elective_sem"]
                and not is_dotted
                and bool(stt_clean)
                and stt_clean.isdigit()
            )
            if is_mandatory_slot and sem is not None:
                prev_sem = mandatory_terms.get(code_u)
                if prev_sem is None or sem < prev_sem:
                    mandatory_terms[code_u] = sem

            # Also record/supplement course info in case it's KHGD-only or missing metadata
            existing = courses.get(code_u)
            if existing is None:
                cat = classify_canonical_category(
                    code_u,
                    name,
                    block_override or ("Bắt buộc" if is_mandatory_slot else "Tự chọn"),
                    credits=credits,
                    mandatory=is_mandatory_slot,
                    faculty_id=faculty_id,
                )
                courses[code_u] = {
                    "name": name or code_u,
                    "credits": credits,
                    "groups": [],
                    "cat": cat,
                    "mandatory": is_mandatory_slot,
                    "rules": rels,
                }
            else:
                if (not existing["name"] or existing["name"] == code_u) and name:
                    existing["name"] = name
                if existing["credits"] == 0 and credits > 0:
                    existing["credits"] = credits
                # Merge any supplemental prerequisites from teaching plan
                if rels:
                    seen_r = {(r[0], r[1]) for r in existing["rules"]}
                    for r in rels:
                        if (r[0], r[1]) not in seen_r:
                            seen_r.add((r[0], r[1]))
                            existing["rules"].append(r)
            return

        # Structure mode
        b_title = block_override or state["block_title"]
        parent_bid = state["block_id"]
        b_id = slugify(block_override).upper()[:16] if block_override else parent_bid
        course_groups: list[str] = []
        if parent_bid:
            course_groups.append(parent_bid)
        if b_id and b_id not in course_groups:
            course_groups.append(b_id)
        mandatory = bool(state["mandatory"])
        cat = classify_canonical_category(
            code_u,
            name,
            b_title,
            parent_title=state["parent_title"],
            credits=credits,
            mandatory=mandatory,
            faculty_id=faculty_id,
        )
        if cat in {"free_elective", "pe"}:
            mandatory = False

        existing = courses.get(code_u)
        if existing is None:
            courses[code_u] = {
                "name": name or code_u,
                "credits": credits,
                "groups": course_groups,
                "cat": cat,
                "mandatory": mandatory,
                "rules": rels,
            }
        else:
            for gid in course_groups:
                if gid not in existing["groups"]:
                    existing["groups"].append(gid)
            if (not existing["name"] or existing["name"] == code_u) and name:
                existing["name"] = name
            if existing["credits"] == 0 and credits > 0:
                existing["credits"] = credits
            if mandatory:
                existing["mandatory"] = True
            if rels:
                seen_r = {(r[0], r[1]) for r in existing["rules"]}
                for r in rels:
                    if (r[0], r[1]) not in seen_r:
                        seen_r.add((r[0], r[1]))
                        existing["rules"].append(r)

        for gid in course_groups:
            if gid in tracks and code_u not in tracks[gid]["codes"]:
                tracks[gid]["codes"].append(code_u)

    return on_heading, on_course


def _is_structure_banner(row_f: str) -> bool:
    """Return True if a folded banner introduces the Curriculum Structure section (D.1 / I)."""
    return any(
        k in row_f
        for k in (
            "d.1. cau truc",
            "curriculum structure",
            "i. cau truc ctdt",
            "program structure",
        )
    )


def _is_teaching_plan_banner(row_f: str) -> bool:
    """Return True if a folded banner introduces the Teaching Plan section (D.2 / II), excluding combined D.1+D.2 titles."""
    if _is_structure_banner(row_f) or "cau truc va ke hoach" in row_f:
        return False
    return "ke hoach giang day" in row_f or "teaching plan" in row_f or "program plan" in row_f


def _is_elective_appendix_banner(row_f: str) -> bool:
    """Return True for the 2021-2023 post-curriculum '**' specialty elective breakdown appendix
    that repeats subset quotas ('chọn 1/2/6 TC') and must not clobber main curriculum block_quotas."""
    return (
        "hoc phan trong nhom tu chon **" in row_f
        or "courses in the elective group **" in row_f
        or ("nhom tu chon **" in row_f and "duoc quy dinh cho chuyen nganh" in row_f)
    )


def _extract_band_lines_text(page: Any, y_min: float, y_max: float) -> str:
    """Reconstruct newline-joined text for all words within vertical band ``(y_min, y_max)``."""
    band_lines: dict[int, list[tuple[float, str]]] = defaultdict(list)
    for w in page.extract_words() or []:
        top = float(w.get("top", 0.0))
        if y_min <= top <= y_max:
            w_txt = str(w.get("text") or "").strip()
            if w_txt:
                band_lines[round(top / 4.0)].append((float(w.get("x0", 0.0)), w_txt))
    out_lines: list[str] = []
    for _, line_words in sorted(band_lines.items()):
        line_words.sort(key=lambda t: t[0])
        line_txt = _clean(" ".join(t[1] for t in line_words))
        if line_txt:
            out_lines.append(line_txt)
    return "\n".join(out_lines)


def _find_d2_teaching_plan_y(page: Any) -> float | None:
    """Locate the y-coordinate of an explicit 'D.2. Kế hoạch giảng dạy / Teaching plan' line (never 'D.2. Chuyên ngành')."""
    lines_by_y: dict[int, list[tuple[float, float, str]]] = defaultdict(list)
    for w in page.extract_words() or []:
        text = str(w.get("text") or "").strip()
        if not text:
            continue
        top = float(w.get("top", 0.0))
        x0 = float(w.get("x0", 0.0))
        lines_by_y[round(top / 4.0)].append((x0, top, text))
    for _, items in sorted(lines_by_y.items()):
        items.sort(key=lambda t: t[0])
        line_text = " ".join(t[2] for t in items)
        line_f = fold_vi(line_text)
        if line_f.startswith("d.2.") and _is_teaching_plan_banner(line_f):
            return min(t[1] for t in items)
    return None


def _apply_non_table_headings(
    page: Any,
    y_min: float,
    y_max: float,
    *,
    state: dict[str, Any],
    on_heading: Any,
) -> None:
    """Scan non-table words in vertical band ``(y_min, y_max)`` for page-break block headings."""
    if state["mode"] != "structure" or y_max <= y_min:
        return
    band_lines: dict[int, list[tuple[float, str]]] = defaultdict(list)
    for w in page.extract_words() or []:
        top = float(w.get("top", 0.0))
        if y_min < top < y_max:
            w_txt = str(w.get("text") or "").strip()
            if w_txt:
                band_lines[round(top / 4.0)].append((float(w.get("x0", 0.0)), w_txt))
    for _, line_words in sorted(band_lines.items()):
        line_words.sort(key=lambda t: t[0])
        line_txt = _clean(" ".join(t[1] for t in line_words))
        if not line_txt or _COURSE_CODE_INLINE_RE.search(line_txt):
            continue
        lf = fold_vi(line_txt)
        if _is_teaching_plan_banner(lf):
            state["mode"] = "teaching_plan"
            state["semester"] = None
            state["in_elective_sem"] = False
            break
        if _is_elective_appendix_banner(lf):
            state["mode"] = "appendix"
            break
        if _is_structure_banner(lf):
            continue
        h = _parse_block_heading(line_txt)
        if h:
            on_heading(h)


def parse_curriculum_pdf(
    pdf_path: Path | bytes | io.BytesIO,
    *,
    hint_kind: str = "ctdt",
    faculty_id: str = "",
) -> dict[str, Any]:
    """Parse a single HCMUT curriculum PDF from disk Path or in-memory bytes/BytesIO."""
    open_target: Path | io.BytesIO
    if isinstance(pdf_path, Path):
        if not pdf_path.is_file():
            return {"status": "missing", "error": "PDF file not found"}
        open_target = pdf_path
    elif isinstance(pdf_path, bytes):
        if not pdf_path:
            return {"status": "missing", "error": "Empty PDF bytes"}
        open_target = io.BytesIO(pdf_path)
    else:
        pdf_path.seek(0)
        open_target = pdf_path

    try:
        with pdfplumber.open(open_target) as pdf:
            num_pages = len(pdf.pages)
            if num_pages == 0:
                return {"status": "no_text_layer", "pages": 0, "chars": 0, "error": "Empty PDF"}

            # Fast pre-check on first, middle, and last pages to skip vector-outlined/scanned PDFs
            # without iterating thousands of vector curves on every page.
            sample_indices = sorted({0, num_pages // 2, num_pages - 1})
            sample_chars = sum(len(pdf.pages[i].chars) for i in sample_indices)
            if sample_chars < 40:
                return {
                    "status": "no_text_layer",
                    "pages": num_pages,
                    "chars": sample_chars,
                    "error": "PDF has no extractable text layer (vector-outlined or scanned)",
                }

            pages_text: list[str] = []
            total_chars = 0
            for page in pdf.pages:
                total_chars += len(page.chars)
                pages_text.append(page.extract_text() or "")

            if total_chars < 80:
                return {
                    "status": "no_text_layer",
                    "pages": num_pages,
                    "chars": total_chars,
                    "error": "PDF has no extractable text layer (vector-outlined or scanned)",
                }

            detected_kind = _detect_pdf_kind(pages_text, hint_kind)
            header_meta = _extract_header_metadata(pages_text)

            courses: dict[str, dict[str, Any]] = {}
            mandatory_terms: dict[str, int] = {}
            block_quotas: dict[str, dict[str, Any]] = {}
            tracks: dict[str, dict[str, Any]] = {}
            tctl_gates: dict[str, int] = dict(header_meta["text_tctl_gates"])

            state: dict[str, Any] = {
                "mode": "teaching_plan" if detected_kind == "khgd" else "structure",
                "started_structure": detected_kind != "combined_2026",
                "block_id": "",
                "block_title": "",
                "parent_title": "",
                "mandatory": True,
                "semester": None,
                "in_elective_sem": False,
                "cols": {"stt": 0, "code": 1, "name": 2, "credits": 3, "reqs": 4, "notes": 5},
                "pending_heading": "",
            }

            on_heading, on_course = _make_pdf_parse_callbacks(
                state,
                courses,
                mandatory_terms,
                block_quotas,
                tracks,
                tctl_gates,
                faculty_id=faculty_id,
            )

            # Iterate every page using dynamic extract_tables() + text cues
            for page_idx, page in enumerate(pdf.pages):
                state_before_page = dict(state)
                page_txt = pages_text[page_idx]
                # Detect Format 2 transition to D.2. Teaching plan from page text as well
                if detected_kind == "combined_2026" and not state["started_structure"]:
                    if (
                        "Mã học phần" in page_txt
                        or "Course ID" in page_txt
                        or "Cấu trúc chương trình" in page_txt
                    ):
                        state["started_structure"] = True
                    else:
                        # Still grab program_code / total_credits from Page 1 table if missed
                        if page_idx == 0:
                            for tbl in page.extract_tables() or []:
                                for r in tbl:
                                    cells = [_clean(c) for c in r]
                                    for ci, val in enumerate(cells):
                                        if "Mã chương trình đào tạo" in val and ci + 1 < len(cells):
                                            cand = cells[ci + 1]
                                            if cand and "_" in cand:
                                                header_meta["program_code"] = cand
                                        if "Số tín chỉ yêu cầu" in val and ci + 1 < len(cells):
                                            parsed_c = _parse_int(cells[ci + 1])
                                            if parsed_c and parsed_c >= 90:
                                                header_meta["total_credits"] = parsed_c
                        continue

                table_objs = page.find_tables() or []
                tables = [t.extract() for t in table_objs]
                courses_before_page = len(courses) + len(mandatory_terms)

                # For combined_2026, a single page can contain BOTH the end of D.1 and the start of D.2!
                # Check if "D.2. Kế hoạch giảng dạy" appears between two tables on this page
                # (never matching D.1's specialty block "D.2. Chuyên ngành").
                d2_marker_y: float | None = None
                if (
                    detected_kind == "combined_2026"
                    and state["mode"] == "structure"
                    and (
                        "kế hoạch giảng dạy" in page_txt.lower()
                        or "teaching plan" in page_txt.lower()
                    )
                ):
                    d2_marker_y = _find_d2_teaching_plan_y(page)

                prev_table_bottom = -1.0
                for t_idx, tbl in enumerate(tables):
                    cur_table_top = (
                        float(table_objs[t_idx].bbox[1]) if t_idx < len(table_objs) else 0.0
                    )
                    if (
                        state["mode"] == "structure"
                        and t_idx < len(table_objs)
                        and (page_idx > 0 or t_idx > 0)
                    ):
                        _apply_non_table_headings(
                            page,
                            prev_table_bottom,
                            cur_table_top - 1.0,
                            state=state,
                            on_heading=on_heading,
                        )
                    if (
                        d2_marker_y is not None
                        and t_idx < len(table_objs)
                        and cur_table_top >= d2_marker_y - 5
                    ):
                        state["mode"] = "teaching_plan"
                        state["semester"] = None
                        state["in_elective_sem"] = False

                    t_rows = (
                        getattr(table_objs[t_idx], "rows", None)
                        if t_idx < len(table_objs)
                        else None
                    )
                    for r_idx, row in enumerate(tbl):
                        if not row:
                            continue
                        non_empty = [c for c in row if _clean(c)]
                        if not non_empty:
                            continue

                        # 1. Detect table header row dynamically
                        detected_cols = _detect_table_columns(row)
                        if detected_cols is not None:
                            state["cols"] = detected_cols
                            continue

                        # 2. Check for Semester banners FIRST (since some banners say
                        # "Kế hoạch giảng dạy (Học kỳ 1 - 2024)" or "Kế hoạch giảng dạy học kì I"),
                        # then Structure vs Teaching Plan vs Specialty Appendix transitions.
                        first_cell = _clean(row[0])
                        row_joined = _clean(" ".join(_clean(c) for c in row if c))
                        row_f = fold_vi(row_joined)
                        code_preview = (
                            _clean(row[state["cols"].get("code", 1)]).rstrip("*").strip()
                            if state["cols"].get("code", 1) < len(row)
                            else ""
                        )
                        has_course_code_in_row = bool(
                            _COURSE_CODE_RE.fullmatch(code_preview.upper())
                            or _COURSE_CODE_INLINE_RE.search(row_joined)
                        )

                        sem_num = None
                        if not has_course_code_in_row:
                            sem_num = _extract_semester_number(first_cell)
                            if sem_num is None and (
                                state["mode"] == "teaching_plan"
                                or "ke hoach giang day" in row_f
                                or "hoc ky" in row_f
                                or "hoc ki" in row_f
                            ):
                                sem_num = _extract_semester_number(row_joined)
                        if sem_num is not None:
                            state["mode"] = "teaching_plan"
                            state["semester"] = sem_num
                            state["in_elective_sem"] = False
                            continue

                        if not has_course_code_in_row and _is_structure_banner(row_f):
                            state["mode"] = "structure"
                            state["started_structure"] = True
                            continue

                        if not has_course_code_in_row and _is_teaching_plan_banner(row_f):
                            state["mode"] = "teaching_plan"
                            state["semester"] = None
                            state["in_elective_sem"] = False
                            continue

                        if _is_elective_appendix_banner(row_f):
                            state["mode"] = "appendix"
                            continue

                        if state["mode"] == "appendix":
                            continue

                        if state["mode"] == "teaching_plan":
                            if (
                                "cac hoc phan bat buoc" in row_f
                                or "compulsory" in row_f
                                or "compulsary" in row_f
                            ):
                                state["in_elective_sem"] = False
                                continue
                            if "cac hoc phan tu chon" in row_f or "elective course" in row_f:
                                state["in_elective_sem"] = True
                                continue

                        # 3. Extract cell values using detected column map
                        cols = state["cols"]
                        code_idx = cols.get("code", 1)
                        stt_idx = cols.get("stt", 0)
                        name_idx = cols.get("name", 2)
                        cred_idx = cols.get("credits", 3)
                        reqs_idx = cols.get("reqs", 4)
                        notes_idx = cols.get("notes", 5)
                        block_col_idx = cols.get("block_col")

                        code_val = (
                            _clean(row[code_idx]).rstrip("*").strip() if code_idx < len(row) else ""
                        )
                        # Sometimes course code has trailing whitespace, stray newline, or K2026 '*' talent marker
                        code_match = _COURSE_CODE_RE.fullmatch(code_val.upper())

                        if code_match:
                            stt_val = _clean(row[stt_idx]) if stt_idx < len(row) else ""
                            raw_name = row[name_idx] if name_idx < len(row) else ""
                            vi_name = _extract_vietnamese_name(raw_name or "")
                            cred_val = (
                                _parse_int(_clean(row[cred_idx])) if cred_idx < len(row) else None
                            )
                            reqs_val = _clean(row[reqs_idx]) if reqs_idx < len(row) else ""
                            notes_val = _clean(row[notes_idx]) if notes_idx < len(row) else ""
                            block_ov = (
                                _extract_vietnamese_name(row[block_col_idx] or "")
                                if block_col_idx is not None and block_col_idx < len(row)
                                else ""
                            )

                            # Format 2 teaching plan: elective slot header followed by empty-STT rows
                            if (
                                state["mode"] == "teaching_plan"
                                and detected_kind == "combined_2026"
                            ):
                                if stt_val == "":
                                    # Empty STT under an elective slot in Format 2 Teaching Plan
                                    pass
                                else:
                                    state["in_elective_sem"] = False

                            on_course(
                                stt=stt_val,
                                code=code_val.upper(),
                                name=vi_name or code_val.upper(),
                                credits=cred_val if cred_val is not None else 0,
                                reqs_text=reqs_val,
                                notes_text=notes_val,
                                block_override=block_ov,
                            )
                            continue

                        # 4. Non-course row: check for spanning cell, block heading, or elective slot banner
                        if state["mode"] == "teaching_plan":
                            # In Format 2 Teaching Plan, a row with STT and NO course code (e.g. "7 | Giáo dục thể chất...")
                            # introduces an elective slot whose following empty-STT rows are options.
                            if (
                                detected_kind == "combined_2026"
                                and first_cell.isdigit()
                                and not code_val
                            ):
                                state["in_elective_sem"] = True
                            continue

                        # Recover borderless single-column STT-only rows (e.g. ['17\n17.1', None, ...])
                        # whose heading + first course text sit in the same row bbox on the page.
                        if (
                            len(non_empty) == 1
                            and first_cell
                            and re.fullmatch(r"[\d.\s]+", first_cell)
                            and t_rows is not None
                            and r_idx < len(t_rows)
                        ):
                            row_bbox = getattr(t_rows[r_idx], "bbox", None)
                            if row_bbox is not None:
                                band_txt = _extract_band_lines_text(
                                    page, float(row_bbox[1]) - 2.0, float(row_bbox[3]) + 2.0
                                )
                                if band_txt:
                                    _fallback_parse_page_text(
                                        band_txt,
                                        state=state,
                                        on_heading=on_heading,
                                        on_course=on_course,
                                    )
                                    continue

                        # Structure mode: check if this row is a block heading or merged heading+course cell
                        # Combine non-empty cells except trailing pure-credit column
                        raw_primary = row[0] or ""
                        col1_val = _clean(row[1]) if len(row) > 1 else ""
                        if (
                            not _clean(raw_primary)
                            and len(non_empty) == 1
                            and (not col1_val or _parse_block_heading(col1_val) is None)
                        ):
                            # Continuation English-only row or col-2 sub-label inside elective pool
                            # (while preserving col-1 block headings like ['', 'Ngoại ngữ (Foreign Language)'])
                            continue

                        # If credits column has a number on a heading row, attach it for _parse_block_heading
                        raw_cred_cell = (row[cred_idx] or "") if cred_idx < len(row) else ""
                        cred_lines = [_clean(x) for x in raw_cred_cell.splitlines() if _clean(x)]
                        cred_tail = _clean(raw_cred_cell)
                        if (
                            raw_primary
                            and "\n" in raw_primary
                            and _COURSE_CODE_INLINE_RE.search(raw_primary)
                        ):
                            _parse_spanning_cell_lines(
                                raw_primary,
                                state=state,
                                on_heading=on_heading,
                                on_course=on_course,
                                fallback_credits=int(cred_tail) if cred_tail.isdigit() else None,
                            )
                            continue

                        # Handle multi-line Roman heading cells:
                        # - Header+Roman merged cells (e.g. "STT MSMH...\nNo. Course ID...\nI. Các môn bắt buộc 88")
                        # - Top-level Roman headings with English translation on line 2
                        # - Roman specialty cells with wrapped title + standalone credit line ("50") or swallowed placeholder
                        if raw_primary and "\n" in raw_primary:
                            prim_lines = [_clean(x) for x in raw_primary.splitlines() if _clean(x)]
                            roman_idx: int | None = None
                            for idx_p, ln_p in enumerate(prim_lines):
                                rm_p = _ROMAN_HEADING_RE.match(ln_p)
                                if rm_p is not None and "." in rm_p.group(1):
                                    roman_idx = idx_p
                                    break
                            if roman_idx is None:
                                for idx_p, ln_p in enumerate(prim_lines):
                                    if (
                                        _ROMAN_HEADING_RE.match(ln_p) is not None
                                        and _parse_block_heading(ln_p) is not None
                                    ):
                                        roman_idx = idx_p
                                        break
                            if roman_idx is not None:
                                roman_line = prim_lines[roman_idx]
                                first_cred = cred_lines[0] if cred_lines else ""
                                if (
                                    not first_cred.isdigit()
                                    and roman_idx + 1 < len(prim_lines)
                                    and prim_lines[roman_idx + 1].isdigit()
                                ):
                                    first_cred = prim_lines[roman_idx + 1]
                                roman_cand = roman_line
                                if first_cred.isdigit() and not re.search(
                                    r"\s\d{1,3}$", roman_cand
                                ):
                                    roman_cand = f"{roman_cand} {first_cred}"
                                roman_h = _parse_block_heading(roman_cand)
                                if roman_h:
                                    on_heading(roman_h)
                                    continue

                        # Assemble full heading text from non-None cells (rejoining PDF column-split [BB]/[TC] tokens)
                        candidate_parts = [_clean(c) for c in row if _clean(c)]
                        candidate_text = _clean(" ".join(candidate_parts))
                        candidate_text = re.sub(
                            r"\[\s*([BT])\s+([BC])\s*\]", r"[\1\2]", candidate_text
                        )
                        candidate_text = re.sub(
                            r"\[\s*([BT])\s*(\d{1,2})\s*([BC])\s*\]",
                            r"[\1\3] \2",
                            candidate_text,
                        )
                        if cred_tail.isdigit() and not candidate_text.endswith(cred_tail):
                            candidate_text = f"{candidate_text} {cred_tail}"

                        heading = _parse_block_heading(candidate_text)
                        if heading:
                            if (
                                heading["quota"] is None
                                and raw_cred_cell
                                and not cred_tail.isdigit()
                                and len(row) > 2
                                and row[1] is None
                                and row[2] is None
                            ):
                                # Recover credit digit interleaved into overlapping spanning heading text
                                # (e.g. 'roup of Ma3' or 'nghi 3' in credits column).
                                cleaned_cred = re.sub(
                                    r"(?i)\b(?:part|phần|phan|nhóm|nhom|group|level)\s*\d+",
                                    "",
                                    cred_tail,
                                )
                                embedded_nums = re.findall(r"(?<!\d)(\d{1,2})(?!\d)", cleaned_cred)
                                if len(embedded_nums) == 1 and 1 <= int(embedded_nums[0]) <= 60:
                                    heading["quota"] = int(embedded_nums[0])
                            on_heading(heading)
                            continue

                        # Fallback: check if any cell in row has a course code embedded
                        if _COURSE_CODE_INLINE_RE.search(candidate_text):
                            _parse_spanning_cell_lines(
                                "\n".join(c for c in row if c),
                                state=state,
                                on_heading=on_heading,
                                on_course=on_course,
                                fallback_credits=int(cred_tail) if cred_tail.isdigit() else None,
                            )

                    if t_idx < len(table_objs):
                        prev_table_bottom = max(prev_table_bottom, float(table_objs[t_idx].bbox[3]))

                # Recover page-break block headings positioned below the last table on this page
                # (e.g. "Nhóm tự chọn A (chọn 12 tín chỉ...)" at the bottom of page N before courses on page N+1).
                if state["mode"] == "structure" and table_objs:
                    _apply_non_table_headings(
                        page,
                        prev_table_bottom - 1.0,
                        float(getattr(page, "height", 10000.0)) + 1.0,
                        state=state,
                        on_heading=on_heading,
                    )

                # Page-level text fallback: recover any courses missed by table extraction
                if state["mode"] == "appendix" and state_before_page["mode"] == "appendix":
                    continue
                page_codes = {m.upper() for m in _COURSE_CODE_INLINE_RE.findall(page_txt)}
                is_tp_page = (
                    state["mode"] == "teaching_plan" or state_before_page["mode"] == "teaching_plan"
                )
                if is_tp_page:
                    missing_on_page = {c for c in page_codes if c not in mandatory_terms}
                else:
                    missing_on_page = {
                        c for c in page_codes if c not in courses and c not in mandatory_terms
                    }
                if missing_on_page:
                    if len(courses) + len(mandatory_terms) == courses_before_page:
                        _fallback_parse_page_text(
                            page_txt,
                            state=state,
                            on_heading=on_heading,
                            on_course=on_course,
                        )
                    else:
                        fb_state = dict(state_before_page)
                        fb_block_quotas: dict[str, dict[str, Any]] = {}
                        fb_tracks: dict[str, dict[str, Any]] = {}
                        recovered_codes: set[str] = set()
                        fb_on_heading, fb_on_course = _make_pdf_parse_callbacks(
                            fb_state,
                            courses,
                            mandatory_terms,
                            fb_block_quotas,
                            fb_tracks,
                            tctl_gates,
                            faculty_id=faculty_id,
                        )

                        def _on_missing_course(
                            *,
                            stt: str,
                            code: str,
                            name: str,
                            credits: int,
                            reqs_text: str,
                            notes_text: str,
                            block_override: str,
                            _missing: set[str] = missing_on_page,
                            _delegate: Any = fb_on_course,
                            _recovered: set[str] = recovered_codes,
                        ) -> None:
                            code_u = code.strip().upper()
                            if code_u not in _missing:
                                return
                            _recovered.add(code_u)
                            _delegate(
                                stt=stt,
                                code=code_u,
                                name=name,
                                credits=credits,
                                reqs_text=reqs_text,
                                notes_text=notes_text,
                                block_override=block_override,
                            )

                        _fallback_parse_page_text(
                            page_txt,
                            state=fb_state,
                            on_heading=fb_on_heading,
                            on_course=_on_missing_course,
                        )
                        if recovered_codes:
                            # Backfill only genuinely missing block quotas/tracks for recovered courses
                            # without ever overwriting cleanly table-parsed block_quotas!
                            touched_blocks: set[str] = set()
                            for rc in recovered_codes:
                                c_info = courses.get(rc)
                                if c_info:
                                    touched_blocks.update(c_info.get("groups") or ())
                            for bid in touched_blocks:
                                if bid in fb_block_quotas and bid not in block_quotas:
                                    block_quotas[bid] = fb_block_quotas[bid]
                            for tid, t_info in fb_tracks.items():
                                new_codes = [c for c in t_info["codes"] if c in recovered_codes]
                                if not new_codes:
                                    continue
                                dest = tracks.setdefault(
                                    tid,
                                    {
                                        "id": t_info["id"],
                                        "label": t_info["label"],
                                        "credits": t_info["credits"],
                                        "codes": [],
                                    },
                                )
                                for c in new_codes:
                                    if c not in dest["codes"]:
                                        dest["codes"].append(c)

            # Finalize tracks: drop empty tracks
            clean_tracks = [t for t in tracks.values() if t["codes"]]

            return {
                "status": "ok",
                "detected_kind": detected_kind,
                "pages": num_pages,
                "chars": total_chars,
                "program_code": header_meta["program_code"],
                "total_credits": header_meta["total_credits"],
                "courses": courses,
                "mandatory_terms": mandatory_terms,
                "block_quotas": block_quotas,
                "tracks": clean_tracks,
                "tctl_gates": tctl_gates,
            }
    except Exception as exc:  # noqa: BLE001 - pdfminer raises varied errors on malformed PDFs
        # Fallback to pypdf layout text extraction if pdfplumber/pdfminer hits malformed PDF objects
        pypdf_res = _parse_pdf_with_pypdf_fallback(
            pdf_path, hint_kind=hint_kind, faculty_id=faculty_id
        )
        if pypdf_res is not None:
            return pypdf_res
        return {"status": "parse_error", "error": f"{type(exc).__name__}: {exc}"}


def _parse_pdf_with_pypdf_fallback(
    pdf_path: Path | bytes | io.BytesIO,
    *,
    hint_kind: str,
    faculty_id: str,
) -> dict[str, Any] | None:
    """Resilient fallback using pypdf layout text extraction when pdfminer fails on a PDF."""
    try:
        import pypdf
    except ImportError:
        return None
    try:
        if isinstance(pdf_path, Path):
            reader = pypdf.PdfReader(str(pdf_path))
        elif isinstance(pdf_path, bytes):
            reader = pypdf.PdfReader(io.BytesIO(pdf_path))
        else:
            pdf_path.seek(0)
            reader = pypdf.PdfReader(pdf_path)
        pages_text = [
            (pg.extract_text(extraction_mode="layout") or pg.extract_text() or "")
            for pg in reader.pages
        ]
    except Exception:  # noqa: BLE001 - external PDF fallback guard
        return None
    total_chars = sum(len(t.strip()) for t in pages_text)
    if total_chars < 80:
        return None

    detected_kind = _detect_pdf_kind(pages_text, hint_kind)
    header_meta = _extract_header_metadata(pages_text)
    courses: dict[str, dict[str, Any]] = {}
    mandatory_terms: dict[str, int] = {}
    block_quotas: dict[str, dict[str, Any]] = {}
    tracks: dict[str, dict[str, Any]] = {}
    tctl_gates: dict[str, int] = dict(header_meta["text_tctl_gates"])

    state: dict[str, Any] = {
        "mode": "teaching_plan" if detected_kind == "khgd" else "structure",
        "started_structure": detected_kind != "combined_2026",
        "block_id": "",
        "block_title": "",
        "parent_title": "",
        "mandatory": True,
        "semester": None,
        "in_elective_sem": False,
    }

    on_heading, on_course = _make_pdf_parse_callbacks(
        state,
        courses,
        mandatory_terms,
        block_quotas,
        tracks,
        tctl_gates,
        faculty_id=faculty_id,
    )

    for page_txt in pages_text:
        _fallback_parse_page_text(
            page_txt,
            state=state,
            on_heading=on_heading,
            on_course=on_course,
        )

    if not courses and not mandatory_terms:
        return None
    clean_tracks = [t for t in tracks.values() if t["codes"]]
    return {
        "status": "ok",
        "detected_kind": detected_kind,
        "pages": len(pages_text),
        "chars": total_chars,
        "program_code": header_meta["program_code"],
        "total_credits": header_meta["total_credits"],
        "courses": courses,
        "mandatory_terms": mandatory_terms,
        "block_quotas": block_quotas,
        "tracks": clean_tracks,
        "tctl_gates": tctl_gates,
    }


def _fallback_parse_page_text(
    page_txt: str,
    *,
    state: dict[str, Any],
    on_heading: Any,
    on_course: Any,
) -> None:
    """Line-based text fallback for borderless PDFs where extract_tables misses rows."""
    lines = [_clean(ln) for ln in page_txt.splitlines() if _clean(ln)]
    prev_vi = ""
    for ln in lines:
        has_inline_code = bool(_COURSE_CODE_INLINE_RE.search(ln))
        lf = fold_vi(ln)
        if not has_inline_code:
            if (
                state["mode"] == "teaching_plan"
                or "ke hoach giang day" in lf
                or "hoc ky" in lf
                or "hoc ki" in lf
            ):
                sem_num = _extract_semester_number(ln)
                if sem_num is not None:
                    state["mode"] = "teaching_plan"
                    state["semester"] = sem_num
                    state["in_elective_sem"] = False
                    prev_vi = ""
                    continue
            if _is_structure_banner(lf):
                state["mode"] = "structure"
                state["started_structure"] = True
                prev_vi = ""
                continue
            if _is_teaching_plan_banner(lf):
                state["mode"] = "teaching_plan"
                state["semester"] = None
                state["in_elective_sem"] = False
                prev_vi = ""
                continue
        if _is_elective_appendix_banner(lf):
            state["mode"] = "appendix"
            prev_vi = ""
            continue
        if state["mode"] == "appendix":
            continue
        if state["mode"] == "teaching_plan":
            if "cac hoc phan bat buoc" in lf or "compuls" in lf:
                state["in_elective_sem"] = False
                continue
            if "cac hoc phan tu chon" in lf or "elective course" in lf:
                state["in_elective_sem"] = True
                continue
        else:
            h = _parse_block_heading(ln)
            if h:
                on_heading(h)
                prev_vi = ""
                continue

        # Match: "1 MT1003 Giải tích 1 4 ..." or "1 CO4347* Đồ án 4 ..." or "1 MT1003 4 ..."
        m = re.match(
            r"^(?:(\d+(?:\.\d+)?)\s+)?([A-Z]{2}\d{3}[0-9A-Z]|ENG_G[CTE](?:_\d+)?|JPN_(?:GC|N[23])|FRA_GC|CNTTCB|SA\d{4})\*?\s+(.*)$",
            ln,
        )
        if m:
            stt = m.group(1) or ""
            code = m.group(2).upper()
            rest = m.group(3)
            # Extract trailing credit digit (avoid matching "(Học phần 1)" / "Giải tích 1" inside title)
            all_nums = list(re.finditer(r"(?<!\()\b(\d{1,2})\b(?!\))", rest))
            cm = None
            for cand_m in reversed(all_nums):
                val_c = int(cand_m.group(1))
                if 0 <= val_c <= 15:
                    cm = cand_m
                    break
            credits = int(cm.group(1)) if cm else 0
            if _is_intrinsic_zero_credit_code(code):
                credits = 0
            # Extract name before credit digit if present, else use prev_vi
            name_part = rest[: cm.start()].strip() if cm else ""
            if name_part:
                # Strip inline prerequisite/course-code tails (e.g. "Tiếng Nhật 4 LA1045 (TQ) LA1047 (TQ)")
                name_part = re.split(
                    r"\s+(?:[A-Z]{2}\d{3}[0-9A-Z]\b|(?:TQ|HT|SH|SHT|KN)\s*\[|\((?:TQ|HT|SH|SHT|KN)\))",
                    name_part,
                    maxsplit=1,
                )[0].strip()
            vi_name = _extract_vietnamese_name(name_part) if name_part else prev_vi
            on_course(
                stt=stt,
                code=code,
                name=vi_name or code,
                credits=credits,
                reqs_text=rest,
                notes_text="",
                block_override="",
            )
            prev_vi = ""
        elif not _is_likely_english_line(ln):
            prev_vi = ln


def _load_verified_khmt_2024() -> dict[str, dict[str, Any]]:
    """Load packaged verified `khmt_2024_enrichment.json` for zero-loss KHMT 2024 fidelity."""
    try:
        raw = (
            files("hcmut_planner").joinpath("khmt_2024_enrichment.json").read_text(encoding="utf-8")
        )
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError, FileNotFoundError):
        local = Path(__file__).resolve().parent / "khmt_2024_enrichment.json"
        if local.is_file():
            return json.loads(local.read_text(encoding="utf-8"))
        return {}


def _infer_primary_prefixes(courses: dict[str, Any], faculty_id: str) -> list[str]:
    """Identify the 1-3 dominant major-specific 2-letter course prefixes for a program."""
    counts: Counter[str] = Counter()
    for code in courses:
        m = re.match(r"^([A-Z]{2})\d{4}$", code)
        if not m:
            continue
        pref = m.group(1)
        if pref in _GEN_ED_PREFIXES and not (
            (pref == "IM" and faculty_id == "im")
            or (pref == "CH" and faculty_id == "ch")
            or (pref == "EN" and faculty_id == "mt")
            or (pref in {"PH", "MT"} and faculty_id == "as")
        ):
            # Keep IM for Industrial Management, CH for Chemical, EN for Environment, AS/PH/MT for Applied Sci
            continue
        counts[pref] += 1
    if not counts:
        # Fallback to any 2-letter prefix
        for code in courses:
            m = re.match(r"^([A-Z]{2})\d{4}$", code)
            if m:
                counts[m.group(1)] += 1
    return [p for p, _ in counts.most_common(3)]


def _merge_khmt_2024_verified(
    prog_courses: dict[str, dict[str, Any]],
    mandatory_terms: dict[str, int],
    tracks: list[dict[str, Any]],
    tctl_gates: dict[str, int],
) -> tuple[dict[str, dict[str, Any]], dict[str, int], list[dict[str, Any]], dict[str, int]]:
    """Overlay verified `khmt_2024_enrichment.json` onto KHMT 2024 with zero precision loss."""
    verified = _load_verified_khmt_2024()
    if not verified:
        return prog_courses, mandatory_terms, tracks, tctl_gates

    merged_courses = copy.deepcopy(prog_courses)
    merged_terms = dict(mandatory_terms)
    f_track_codes: dict[str, list[str]] = defaultdict(list)

    for code, item in verified.items():
        code_u = code.upper()
        groups = [str(g) for g in item.get("groups", [])]
        rules_compact: list[list[str]] = []
        for r in item.get("rules", []):
            rc = str(r.get("code", "")).upper()
            rk = str(r.get("kind", ""))
            tag = KIND_TO_RULE_TAG.get(rk, "UN")
            if rc:
                rules_compact.append([rc, tag])
        m_term = item.get("mandatory_term")
        if m_term is not None:
            merged_terms[code_u] = int(m_term)

        # Determine canonical category from verified KHMT 2024 group codes
        cat = _khmt_group_to_cat(code_u, groups)
        is_mandatory = m_term is not None or any(
            g in {"A", "B.1", "B.2.1", "B.2.2", "B.3", "C", "D", "H", "I"} for g in groups
        )
        merged_courses[code_u] = {
            "name": str(item.get("name") or code_u),
            "credits": int(item.get("credits", 0)),
            "groups": groups,
            "cat": cat,
            "mandatory": is_mandatory,
            "rules": rules_compact,
        }
        for g in groups:
            if g in _KHMT_SPECIALTY_LABELS and code_u not in f_track_codes[g]:
                f_track_codes[g].append(code_u)

    verified_tracks = [
        {
            "id": gid,
            "label": _KHMT_SPECIALTY_LABELS[gid],
            "credits": 15,
            "codes": sorted(f_track_codes.get(gid, [])),
        }
        for gid in ("F.1", "F.2", "F.3", "F.4", "F.5")
        if f_track_codes.get(gid)
    ]
    merged_gates = dict(tctl_gates)
    merged_gates.setdefault("CO3335", 83)
    merged_gates.setdefault("CO4029", 89)
    merged_gates.setdefault("CO4337", 105)
    return merged_courses, merged_terms, verified_tracks, merged_gates


def _khmt_group_to_cat(code: str, groups: list[str]) -> str:
    if "A" in groups:
        return "math_science"
    if "B.1" in groups:
        return "political_law"
    if "B.2.1" in groups:
        return "intro"
    if "B.2.2" in groups:
        return "soft_skills_env"
    if "B.2.3" in groups:
        return "management"
    if "B.3" in groups:
        return "foreign_lang"
    if "C" in groups:
        return "major_foundation"
    if "D" in groups:
        return "major_core"
    if any(g.startswith(("E.", "F.")) for g in groups):
        return "major_elective"
    if "G" in groups:
        return "free_elective"
    if "H" in groups:
        return "graduation"
    if "I" in groups:
        return "defense"
    if any(g.startswith("J") for g in groups):
        return "pe"
    if "K" in groups:
        return "grad_condition"
    return classify_canonical_category(code, "", "", faculty_id="cse")


def _filter_tracks_for_shared_pdf_major(
    tracks: list[dict[str, Any]],
    major_name: str,
    sibling_major_names: Iterable[str] = (),
    *,
    shared_file_id: bool = False,
) -> list[dict[str, Any]]:
    """Isolate tracks belonging to ``major_name`` when a multi-specialty PDF spans multiple sibling majors
    (e.g. CTTT 2024 where HCMUT publishes separate Drive copies of the same 4-specialty PDF)."""
    if len(tracks) <= 1:
        return tracks
    major_f = fold_vi(major_name)
    if not major_f:
        return tracks
    matching = [t for t in tracks if major_f in fold_vi(str(t.get("label") or ""))]
    if not (0 < len(matching) < len(tracks)):
        return tracks
    if shared_file_id:
        return matching
    sibling_fs = [
        sf for s in sibling_major_names if (sf := fold_vi(s)) and sf != major_f and len(sf) >= 6
    ]
    if not sibling_fs:
        return tracks
    non_matching = [t for t in tracks if t not in matching]
    if len(matching) < 2:
        return tracks
    matched_siblings: set[str] = set()
    for t in non_matching:
        lf = fold_vi(str(t.get("label") or ""))
        hit = next((sf for sf in sibling_fs if sf in lf), None)
        if hit is None:
            return tracks
        matched_siblings.add(hit)
    if len(matched_siblings) >= 2:
        return matching
    return tracks


def _parse_pdf_worker(args: tuple[str, str, str, str]) -> tuple[tuple[str, str], dict[str, Any]]:
    """Top-level multiprocessing worker for parallel PDF parsing."""
    file_id, hint_kind, faculty_id, pdf_path_str = args
    res = parse_curriculum_pdf(
        Path(pdf_path_str),
        hint_kind=hint_kind,
        faculty_id=faculty_id,
    )
    return (file_id, hint_kind), res


def build_catalog_bundle(
    *,
    spa_index: dict[str, Any],
    pdf_dir: Path,
    download_results: dict[str, dict[str, Any]],
    parse_workers: int | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Parse all cached PDFs from `spa_index` into the compact bundle + full audit report."""
    # Pre-collect all unique (file_id, hint_kind) parse jobs and run them in parallel across CPU cores
    pdf_cache: dict[tuple[str, str], dict[str, Any]] = {}
    parse_stats: Counter[str] = Counter()
    failed_pdfs: list[dict[str, Any]] = []

    jobs: dict[tuple[str, str], tuple[str, str, str, str]] = {}
    fid_majors: dict[str, set[str]] = defaultdict(set)
    fid_sha: dict[str, str] = {}
    sha_majors: dict[str, set[str]] = defaultdict(set)
    faculty_major_names: dict[str, set[str]] = defaultdict(set)
    for row in spa_index.get("rows", []):
        fac_id = faculty_id_for(str(row["faculty"]).strip())
        row_major_name = str(row["major"]).strip()
        row_major_key = f"{fac_id}__{slugify(row_major_name)}"
        if row_major_name:
            faculty_major_names[fac_id].add(row_major_name)
        for kind in ("combined", "ctdt", "khgd"):
            for item in row.get(kind, []):
                fid = str(item.get("file_id") or "")
                if not fid:
                    continue
                if kind in ("combined", "ctdt"):
                    fid_majors[fid].add(row_major_key)
                    if fid not in fid_sha:
                        p_sha = pdf_dir / f"{fid}.pdf"
                        if p_sha.is_file():
                            fid_sha[fid] = hashlib.sha256(p_sha.read_bytes()).hexdigest()
                    if fid in fid_sha:
                        sha_majors[fid_sha[fid]].add(row_major_key)
                key = (fid, kind)
                if key in jobs or key in pdf_cache:
                    continue
                dl_info = download_results.get(fid, {})
                if dl_info.get("status") not in ("downloaded", "cached"):
                    res = {
                        "status": "download_failed",
                        "error": dl_info.get("error", "not downloaded"),
                    }
                    pdf_cache[key] = res
                    parse_stats["download_failed"] += 1
                    failed_pdfs.append({"file_id": fid, "hint_kind": kind, **res})
                else:
                    jobs[key] = (fid, kind, fac_id, str(pdf_dir / f"{fid}.pdf"))

    workers = parse_workers if parse_workers is not None else min(8, max(2, os.cpu_count() or 4))
    t_parse = time.monotonic()
    total_jobs = len(jobs)
    done_jobs = 0
    if total_jobs > 0:
        if workers <= 1 or total_jobs <= 4:
            for job_args in jobs.values():
                key, res = _parse_pdf_worker(job_args)
                pdf_cache[key] = res
                parse_stats[res["status"]] += 1
                if res["status"] != "ok":
                    failed_pdfs.append({"file_id": key[0], "hint_kind": key[1], **res})
                done_jobs += 1
        else:
            with ProcessPoolExecutor(max_workers=workers) as pool:
                futs = [pool.submit(_parse_pdf_worker, job_args) for job_args in jobs.values()]
                for fut in as_completed(futs):
                    key, res = fut.result()
                    pdf_cache[key] = res
                    parse_stats[res["status"]] += 1
                    if res["status"] != "ok":
                        failed_pdfs.append({"file_id": key[0], "hint_kind": key[1], **res})
                    done_jobs += 1
                    if done_jobs % 50 == 0 or done_jobs == total_jobs:
                        print(
                            f"[parse] {done_jobs}/{total_jobs} "
                            f"(ok={parse_stats['ok']}, no_text={parse_stats['no_text_layer']}, "
                            f"err={parse_stats['parse_error']}) in {time.monotonic() - t_parse:.1f}s",
                            flush=True,
                        )

    def get_parsed(file_id: str, hint_kind: str, faculty_id: str) -> dict[str, Any]:
        key = (file_id, hint_kind)
        if key in pdf_cache:
            return pdf_cache[key]
        res = parse_curriculum_pdf(
            pdf_dir / f"{file_id}.pdf",
            hint_kind=hint_kind,
            faculty_id=faculty_id,
        )
        pdf_cache[key] = res
        parse_stats[res["status"]] += 1
        if res["status"] != "ok":
            failed_pdfs.append({"file_id": file_id, "hint_kind": hint_kind, **res})
        return res

    # Deduplicated global course registry: {code: {name, credits, cat, lab, proj, intern, cap}}
    global_courses: dict[str, dict[str, Any]] = {}
    global_course_name_votes: dict[str, Counter[str]] = defaultdict(Counter)
    global_course_cat_votes: dict[str, Counter[str]] = defaultdict(Counter)
    global_course_credit_votes: dict[str, Counter[int]] = defaultdict(Counter)

    programs_out: dict[str, dict[str, Any]] = {}
    faculties_order: list[str] = []
    faculties_map: dict[str, dict[str, Any]] = {}
    audit_programs: list[dict[str, Any]] = []

    for row in spa_index.get("rows", []):
        faculty_name = str(row["faculty"]).strip()
        major_name = str(row["major"]).strip()
        fac_id = faculty_id_for(faculty_name)
        maj_slug = slugify(major_name)
        major_id = f"{fac_id}__{maj_slug}"

        if fac_id not in faculties_map:
            faculties_order.append(fac_id)
            faculties_map[fac_id] = {
                "id": fac_id,
                "name": faculty_name,
                "majors": [],
            }

        # Group links strictly by numeric cohort_year (matching catalog/sync.py) so ctdt+khgd
        # always pair cleanly even when HCMUT mixes labels like "Từ 2024" vs "2024".
        cohorts_by_year: dict[int, dict[str, Any]] = {}
        for kind in ("combined", "ctdt", "khgd"):
            for item in row.get(kind, []):
                c_yr = int(item["cohort_year"])
                rec = cohorts_by_year.setdefault(
                    c_yr, {"cohort": str(item["cohort"]), "cohort_year": c_yr}
                )
                rec[kind] = item

        major_program_ids: list[str] = []
        # Sort cohorts newest-first for clean UX
        for cohort_year, bundle in sorted(cohorts_by_year.items(), key=lambda kv: -kv[0]):
            cohort_label = str(bundle["cohort"])
            prog_id = f"{major_id}__{cohort_year}"
            if prog_id in programs_out:
                prog_id = f"{major_id}__{slugify(cohort_label)}"

            comb_item = bundle.get("combined")
            ctdt_item = bundle.get("ctdt")
            khgd_item = bundle.get("khgd")

            prog_courses: dict[str, dict[str, Any]] = {}
            mandatory_terms: dict[str, int] = {}
            block_quotas: dict[str, dict[str, Any]] = {}
            tracks: list[dict[str, Any]] = []
            tctl_gates: dict[str, int] = {}
            program_code = ""
            total_credits: int | None = None
            source_format = ""
            file_ids_used: dict[str, str] = {}
            parse_statuses: dict[str, str] = {}
            inherited_ctdt_from: int | None = None
            inherited_src_fid = ""

            if comb_item:
                fid = comb_item["file_id"]
                file_ids_used["combined"] = fid
                parsed = get_parsed(fid, "combined", fac_id)
                parse_statuses["combined"] = parsed["status"]
                source_format = "combined_2026"
                if parsed["status"] == "ok":
                    prog_courses = copy.deepcopy(parsed["courses"])
                    mandatory_terms = dict(parsed["mandatory_terms"])
                    block_quotas = dict(parsed["block_quotas"])
                    tracks = list(parsed["tracks"])
                    tctl_gates = dict(parsed["tctl_gates"])
                    program_code = parsed.get("program_code", "")
                    total_credits = parsed.get("total_credits")
            else:
                source_format = "ctdt_khgd"
                if ctdt_item:
                    fid = ctdt_item["file_id"]
                    file_ids_used["ctdt"] = fid
                    parsed_c = get_parsed(fid, "ctdt", fac_id)
                    parse_statuses["ctdt"] = parsed_c["status"]
                    if parsed_c["status"] == "ok":
                        prog_courses = copy.deepcopy(parsed_c["courses"])
                        mandatory_terms = dict(parsed_c["mandatory_terms"])
                        block_quotas = dict(parsed_c["block_quotas"])
                        tracks = list(parsed_c["tracks"])
                        tctl_gates = dict(parsed_c["tctl_gates"])
                        program_code = parsed_c.get("program_code", "")
                        total_credits = parsed_c.get("total_credits")

                parsed_k: dict[str, Any] | None = None
                if khgd_item:
                    fid = khgd_item["file_id"]
                    file_ids_used["khgd"] = fid
                    parsed_k = get_parsed(fid, "khgd", fac_id)
                    parse_statuses["khgd"] = parsed_k["status"]

                # General structural inheritance: when HCMUT publishes ONLY an early-year KHGD PDF
                # (no CTĐT link yet, < 35 courses, <= 4 semesters, < 50% of declared total credits —
                # e.g. K2024 EE Dual Degree 1-page Year-1 KHGD), inherit the base CTĐT structure
                # from the nearest prior cohort of the exact same major, then overlay the newer
                # cohort's KHGD schedule/rules on top while keeping source_file_ids strictly truthful.
                if ctdt_item is None and parsed_k is not None and parsed_k["status"] == "ok":
                    k_courses = parsed_k["courses"]
                    k_terms = parsed_k["mandatory_terms"]
                    k_tc_target = parsed_k.get("total_credits") or 132
                    k_cr_sum = sum(int(v.get("credits") or 0) for v in k_courses.values())
                    max_k_sem = max(k_terms.values(), default=0)
                    if len(k_courses) < 35 and max_k_sem <= 4 and k_cr_sum < 0.5 * k_tc_target:
                        for prev_yr in sorted(
                            (y for y in cohorts_by_year if y < cohort_year),
                            reverse=True,
                        ):
                            prev_bundle = cohorts_by_year[prev_yr]
                            prev_src = prev_bundle.get("ctdt") or prev_bundle.get("combined")
                            prev_kind = "ctdt" if prev_bundle.get("ctdt") else "combined"
                            if not prev_src:
                                continue
                            parsed_prev = get_parsed(prev_src["file_id"], prev_kind, fac_id)
                            if parsed_prev["status"] == "ok" and len(parsed_prev["courses"]) >= 40:
                                prog_courses = copy.deepcopy(parsed_prev["courses"])
                                mandatory_terms = dict(parsed_prev["mandatory_terms"])
                                block_quotas = copy.deepcopy(parsed_prev["block_quotas"])
                                tracks = copy.deepcopy(parsed_prev["tracks"])
                                tctl_gates = dict(parsed_prev["tctl_gates"])
                                program_code = parsed_prev.get("program_code", "")
                                total_credits = parsed_k.get("total_credits") or parsed_prev.get(
                                    "total_credits"
                                )
                                prev_khgd = prev_bundle.get("khgd")
                                if prev_khgd:
                                    parsed_pk = get_parsed(prev_khgd["file_id"], "khgd", fac_id)
                                    if parsed_pk["status"] == "ok":
                                        for c, term in parsed_pk["mandatory_terms"].items():
                                            if term > max_k_sem:
                                                prev_t = mandatory_terms.get(c)
                                                if prev_t is None or term < prev_t:
                                                    mandatory_terms[c] = term
                                inherited_ctdt_from = prev_yr
                                inherited_src_fid = str(prev_src["file_id"])
                                break

                if parsed_k is not None and parsed_k["status"] == "ok":
                    if total_credits is None:
                        total_credits = parsed_k.get("total_credits")
                    for c, term in parsed_k["mandatory_terms"].items():
                        prev = mandatory_terms.get(c)
                        if prev is None or term < prev or inherited_ctdt_from is not None:
                            mandatory_terms[c] = term
                    for c, gate in parsed_k["tctl_gates"].items():
                        tctl_gates.setdefault(c, gate)
                    # Supplement missing courses / prereqs / credits from KHGD
                    for c, kinfo in parsed_k["courses"].items():
                        if c not in prog_courses:
                            prog_courses[c] = copy.deepcopy(kinfo)
                        else:
                            cur = prog_courses[c]
                            if (not cur["name"] or cur["name"] == c) and kinfo["name"]:
                                cur["name"] = kinfo["name"]
                            if cur["credits"] == 0 and kinfo["credits"] > 0:
                                cur["credits"] = kinfo["credits"]
                            if kinfo["rules"]:
                                seen_r = {(r[0], r[1]) for r in cur["rules"]}
                                for r in kinfo["rules"]:
                                    if (r[0], r[1]) not in seen_r:
                                        seen_r.add((r[0], r[1]))
                                        cur["rules"].append(r)

            # Preserve verified KHMT 2024 fidelity (F.1..F.5, rules, mandatory terms)
            is_khmt_2024 = (
                fac_id == "cse" and maj_slug == "khoa_hoc_may_tinh" and cohort_year == 2024
            )
            if is_khmt_2024:
                prog_courses, mandatory_terms, tracks, tctl_gates = _merge_khmt_2024_verified(
                    prog_courses, mandatory_terms, tracks, tctl_gates
                )
                program_code = program_code or "2024_MT_KHMT"
                total_credits = total_credits or 128

            # Resolve generic placeholder TCTL gates onto actual capstone/internship courses
            if tctl_gates:
                resolved_gates: dict[str, int] = {}
                for gk, gv in tctl_gates.items():
                    if not gk.startswith("_"):
                        resolved_gates[gk] = gv
                    else:
                        for c, info in prog_courses.items():
                            fl = _course_flags(info["name"], info["credits"], info["cat"])
                            if (
                                (gk == "_capstone" and fl["cap"])
                                or (
                                    gk == "_internship"
                                    and fl["intern"]
                                    and info["cat"] == "graduation"
                                )
                                or (
                                    gk == "_specialty_project"
                                    and "do an chuyen nganh" in fold_vi(info["name"])
                                )
                            ):
                                resolved_gates.setdefault(c, gv)
                tctl_gates = resolved_gates

            # Resolve missing total_credits (e.g. KHGD-only 5-year PFIEV cohorts) from the nearest
            # sibling cohort of the exact same major before falling back to 132.
            if total_credits is None:
                for sib_yr in sorted(
                    (y for y in cohorts_by_year if y != cohort_year),
                    key=lambda y: (abs(y - cohort_year), -y),
                ):
                    sib_b = cohorts_by_year[sib_yr]
                    sib_src = sib_b.get("ctdt") or sib_b.get("combined") or sib_b.get("khgd")
                    sib_kind = (
                        "ctdt"
                        if sib_b.get("ctdt")
                        else ("combined" if sib_b.get("combined") else "khgd")
                    )
                    if not sib_src:
                        continue
                    parsed_sib = get_parsed(sib_src["file_id"], sib_kind, fac_id)
                    if parsed_sib.get("status") == "ok" and parsed_sib.get("total_credits"):
                        total_credits = int(parsed_sib["total_credits"])
                        break

            # Isolate specialty tracks when a multi-specialty PDF covers multiple sibling majors (e.g. CTTT 2024)
            shared_src_fid = (
                file_ids_used.get("combined") or file_ids_used.get("ctdt") or inherited_src_fid
            )
            if tracks:
                is_shared_pdf = bool(
                    shared_src_fid
                    and (
                        len(fid_majors.get(shared_src_fid, ())) >= 2
                        or len(sha_majors.get(fid_sha.get(shared_src_fid, ""), ())) >= 2
                    )
                )
                tracks = _filter_tracks_for_shared_pdf_major(
                    tracks,
                    major_name,
                    faculty_major_names.get(fac_id, ()),
                    shared_file_id=is_shared_pdf,
                )

            # Update global deduplicated course registry
            compact_prog_courses: dict[str, dict[str, Any]] = {}
            prereq_count = 0
            khgd_mapped_count = 0
            for code_u, info in sorted(prog_courses.items()):
                name_v = _clean(info["name"]) or code_u
                cred_v = int(info["credits"])
                cat_v = info["cat"]
                if name_v != code_u:
                    global_course_name_votes[code_u][name_v] += 1
                global_course_cat_votes[code_u][cat_v] += 1
                global_course_credit_votes[code_u][cred_v] += 1

                m_term = mandatory_terms.get(code_u)
                if m_term is not None:
                    khgd_mapped_count += 1
                rules_list = info.get("rules", [])
                prereq_count += len(rules_list)

                entry: dict[str, Any] = {
                    "g": info.get("groups", []),
                    "cat": cat_v,
                    "m": bool(info.get("mandatory", m_term is not None)),
                    "t": m_term,
                    "r": rules_list,
                }
                compact_prog_courses[code_u] = entry

            audit_programs.append(
                {
                    "program_id": prog_id,
                    "faculty": faculty_name,
                    "faculty_id": fac_id,
                    "major": major_name,
                    "cohort": cohort_label,
                    "cohort_year": cohort_year,
                    "format": source_format,
                    "program_code": program_code,
                    "total_credits": total_credits,
                    "file_ids": file_ids_used,
                    "parse_statuses": parse_statuses,
                    "courses_count": len(compact_prog_courses),
                    "prereq_edges": prereq_count,
                    "khgd_terms_mapped": khgd_mapped_count,
                    "tracks_count": len(tracks),
                    **(
                        {"inherited_ctdt_from": inherited_ctdt_from}
                        if inherited_ctdt_from is not None
                        else {}
                    ),
                }
            )

            if not compact_prog_courses:
                # Record empty/unparseable programs in audit report, skip adding empty shells to runtime bundle
                continue

            primary_prefixes = _infer_primary_prefixes(compact_prog_courses, fac_id)
            programs_out[prog_id] = {
                "id": prog_id,
                "faculty_id": fac_id,
                "faculty": faculty_name,
                "major": major_name,
                "cohort": cohort_label,
                "cohort_year": cohort_year,
                "program_code": program_code,
                "total_credits": total_credits or 132,
                "primary_prefixes": primary_prefixes,
                "block_quotas": block_quotas,
                "tracks": tracks,
                "tctl_gates": tctl_gates,
                "courses": compact_prog_courses,
            }
            major_program_ids.append(prog_id)

        if major_program_ids:
            faculties_map[fac_id]["majors"].append(
                {
                    "id": major_id,
                    "name": major_name,
                    "program_ids": major_program_ids,
                }
            )

    # Finalize deduplicated top-level `courses` map
    for code_u in sorted(
        set(global_course_cat_votes)
        | set(global_course_credit_votes)
        | set(global_course_name_votes)
    ):
        name_best = (
            global_course_name_votes[code_u].most_common(1)[0][0]
            if global_course_name_votes[code_u]
            else code_u
        )
        # Non-credit universal HCMUT blocks (PE, Defense, Student Activities, Skills, CNTN D.3, 0-TC JP/SP, Grad conditions)
        if _is_intrinsic_zero_credit_code(code_u):
            cred_best = 0
        else:
            cred_votes = global_course_credit_votes[code_u]
            nonzero_votes = {k: v for k, v in cred_votes.items() if k > 0}
            zero_votes = cred_votes.get(0, 0)
            if nonzero_votes and sum(nonzero_votes.values()) >= zero_votes:
                cred_best = max(nonzero_votes.items(), key=lambda kv: (kv[1], kv[0]))[0]
            else:
                cred_best = cred_votes.most_common(1)[0][0] if cred_votes else 0
        cat_best = (
            global_course_cat_votes[code_u].most_common(1)[0][0]
            if global_course_cat_votes[code_u]
            else "major_foundation"
        )
        flags = _course_flags(name_best, cred_best, cat_best)
        global_courses[code_u] = {
            "name": name_best,
            "credits": cred_best,
            "cat": cat_best,
            "lab": flags["lab"],
            "proj": flags["proj"],
            "intern": flags["intern"],
            "cap": flags["cap"],
        }

    # Merge canonical auxiliary / 0-credit seed courses (26 JP K25+/NUT codes, LA0017/19, SA0001..0009,
    # SP1041/OISP skills) so packaged courses.json.gz stays reproducible without manual post-build patches.
    for code_s, seed_entry in sorted(load_aux_courses_seed().items()):
        code_u = code_s.strip().upper()
        seed_name = _clean(str(seed_entry.get("name") or code_u)) or code_u
        seed_credits = (
            0 if _is_intrinsic_zero_credit_code(code_u) else int(seed_entry.get("credits") or 0)
        )
        seed_cat = str(seed_entry.get("cat") or "soft_skills_env")
        existing_gc = global_courses.get(code_u)
        if existing_gc is None:
            flags_s = _course_flags(seed_name, seed_credits, seed_cat)
            global_courses[code_u] = {
                "name": seed_name,
                "credits": seed_credits,
                "cat": seed_cat,
                "lab": bool(seed_entry.get("lab", flags_s["lab"])),
                "proj": bool(seed_entry.get("proj", flags_s["proj"])),
                "intern": bool(seed_entry.get("intern", flags_s["intern"])),
                "cap": bool(seed_entry.get("cap", flags_s["cap"])),
            }
        else:
            existing_gc["credits"] = seed_credits
            if code_u in OISP_ALL_ZERO_SP_CODES or code_u.startswith("SK"):
                existing_gc["cat"] = "soft_skills_env"
            elif code_u in ALL_JAPANESE_LANGUAGE_CODES or code_u in REMEDIAL_ENGLISH_CODES:
                existing_gc["cat"] = "foreign_lang"
            cur_name = str(existing_gc.get("name") or "")
            if (
                not cur_name
                or cur_name == code_u
                or _COURSE_CODE_INLINE_RE.search(cur_name)
                or "(TQ)" in cur_name
            ):
                existing_gc["name"] = seed_name

    faculties_list = [faculties_map[fid] for fid in faculties_order if faculties_map[fid]["majors"]]
    all_cohorts = sorted({p["cohort_year"] for p in programs_out.values()}, reverse=True)
    fac_cnt = len(faculties_list)
    maj_cnt = sum(len(f["majors"]) for f in faculties_list)
    prog_cnt = len(programs_out)
    course_cnt = len(global_courses)

    catalog_data: dict[str, Any] = {
        "meta": {
            "schema_version": 1,
            "generated_at": datetime.now(UTC).isoformat(),
            "source_url": spa_index.get("index_url", ""),
            "chunk_url": spa_index.get("chunk_url", ""),
            "faculties_count": fac_cnt,
            "majors_count": maj_cnt,
            "programs_count": prog_cnt,
            "unique_courses_count": course_cnt,
            "total_faculties": fac_cnt,
            "total_majors": maj_cnt,
            "total_program_versions": prog_cnt,
            "total_unique_courses": course_cnt,
            "cohorts": all_cohorts,
        },
        "courses": global_courses,
        "faculties": faculties_list,
        "programs": programs_out,
    }

    dl_counts = Counter(r.get("status", "unknown") for r in download_results.values())
    empty_programs = [p for p in audit_programs if p["courses_count"] == 0]
    audit_report: dict[str, Any] = {
        "generated_at": catalog_data["meta"]["generated_at"],
        "source_index": {
            "index_url": spa_index.get("index_url", ""),
            "chunk_url": spa_index.get("chunk_url", ""),
            "faculties_count": spa_index.get("faculties_count", 0),
            "majors_count": spa_index.get("majors_count", 0),
            "total_links": spa_index.get("total_links", 0),
            "unique_file_ids_count": spa_index.get("unique_file_ids_count", 0),
        },
        "downloads": {
            "total_unique": len(download_results),
            "downloaded": dl_counts.get("downloaded", 0),
            "cached": dl_counts.get("cached", 0),
            "failed": dl_counts.get("failed", 0),
            "failed_items": [
                r
                for r in download_results.values()
                if r.get("status") not in ("downloaded", "cached")
            ],
        },
        "parsing": {
            "unique_pdf_parses": sum(parse_stats.values()),
            "by_status": dict(parse_stats),
            "failed_or_empty_pdfs": failed_pdfs,
        },
        "catalog_summary": {
            "faculties_count": catalog_data["meta"]["faculties_count"],
            "majors_count": catalog_data["meta"]["majors_count"],
            "programs_count": catalog_data["meta"]["programs_count"],
            "empty_programs_count": len(empty_programs),
            "unique_courses_count": catalog_data["meta"]["unique_courses_count"],
            "total_prereq_edges": sum(p["prereq_edges"] for p in audit_programs),
            "programs_with_khgd_terms": sum(
                1 for p in audit_programs if p["khgd_terms_mapped"] > 0
            ),
            "programs_with_tracks": sum(1 for p in audit_programs if p["tracks_count"] > 0),
            "cohorts": all_cohorts,
        },
        "empty_programs": empty_programs,
        "programs": audit_programs,
    }
    return catalog_data, audit_report


# ---------------------------------------------------------------------------
# Runtime APIs
# ---------------------------------------------------------------------------

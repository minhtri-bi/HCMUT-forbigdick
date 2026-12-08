"""Universal dual-format HCMUT curriculum PDF parser and 4-tier lazy runtime catalog APIs.

Parses all 13 HCMUT faculties/programs x 68 majors x cohorts (2020-2027) from:
- Format 1 (2020-2025 / 2027): paired CTĐT + KHGD PDFs
- Format 2 (Từ 2026): single combined CTĐT + Teaching Plan PDFs

4-Tier Hierarchical Storage under `hcmut_planner/curricula/`:
- Tier 0 (`index.json`): lightweight faculty/major/cohort index + signature codes + file_ids (<2ms)
- Tier 1 (`courses.json.gz`): shared deduplicated course dictionary (lazy-loaded once)
- Tier 2 (`faculties/<fid>.json.gz`): 13 per-faculty gzipped shards (lazy-loaded on demand)
- Tier 3 (`curricula_overlay.json.gz` locally or pure RAM dict in Cloud mode): incremental sync overlay

Also provides SSRF-allowlisted live update checking and on-demand PDF ingestion from
`hcmut.edu.vn` and Google Drive (`drive.google.com` / `drive.usercontent.google.com`).
"""

from __future__ import annotations

import copy
import gzip
import html
import http.cookiejar
import io
import json
import os
import re
import tempfile
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from collections.abc import Iterable
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import UTC, datetime
from functools import lru_cache
from importlib.resources import files
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

import pdfplumber

if TYPE_CHECKING:
    from .planner_advanced import WorkspaceData

HCMUT_INDEX_URL = "https://hcmut.edu.vn/bai-viet/chuong-trinh-dao-tao-tu-khoa-2019"
HCMUT_ROUTE_PATH = "/bai-viet/chuong-trinh-dao-tao-tu-khoa-2019"
_SYNC_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)
_ALLOWED_SYNC_HOSTS = frozenset(
    {
        "hcmut.edu.vn",
        "www.hcmut.edu.vn",
        "drive.google.com",
        "drive.usercontent.google.com",
    }
)
_DRIVE_ID_PATTERNS = (
    re.compile(r"/file/d/([A-Za-z0-9_-]{10,})"),
    re.compile(r"/d/([A-Za-z0-9_-]{10,})"),
    re.compile(r"[?&]id=([A-Za-z0-9_-]{10,})"),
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
_MAX_SYNC_FETCH_BYTES = 25 * 1024 * 1024
_COURSE_CODE_RE = re.compile(r"^(?:[A-Z]{2}\d{4}|ENG_GC(?:_\d+)?|SA\d{4})$")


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


_COURSE_CODE_INLINE_RE = re.compile(r"\b([A-Z]{2}\d{4}|ENG_GC(?:_\d+)?|SA\d{4})\b")
_PAREN_REL_RE = re.compile(r"\b([A-Z]{2}\d{4}|ENG_GC(?:_\d+)?)\s*\(\s*(TQ|HT|SHT|SH|KN)\s*\)")
_BRACKET_REL_RE = re.compile(r"\b(TQ|HT|SHT|SH|KN)\s*\[\s*([A-Z]{2}\d{4}|ENG_GC(?:_\d+)?)\s*\]")

_BLOCK_HEADING_RE = re.compile(
    r"^([A-Z](?:\s*\.\s*\d+|\d+)*(?:\s*-\s*\d+(?:\.\d+)*)?)\s*\.\s*(.+)$"
)
_ROMAN_HEADING_RE = re.compile(r"^([IVX]+)\.\s+(.+)$")
_NUM_HEADING_RE = re.compile(r"^(\d+(?:\.\d+)?)\.\s+([^\d].+)$")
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


def fold_vi(text: str) -> str:
    """Accent-insensitive lowercase folding for Vietnamese text."""
    decomposed = unicodedata.normalize("NFKD", text.casefold()).replace("đ", "d")
    return " ".join("".join(ch for ch in decomposed if not unicodedata.combining(ch)).split())


def slugify(text: str) -> str:
    """Convert Vietnamese text into a stable ASCII snake_case identifier."""
    folded = fold_vi(text)
    slug = re.sub(r"[^a-z0-9]+", "_", folded).strip("_")
    return slug or "unknown"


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
    if upper.startswith(("ENG_", "SA")):
        return "grad_condition"
    if upper.startswith("SK"):
        return "soft_skills_env"
    if upper.startswith("LA"):
        return "foreign_lang"

    # 2. Course-name graduation / PE / defense cues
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
    if any(k in bf for k in ("giao duc the chat", "the chat", "physical education")):
        return "pe"
    if any(k in bf for k in ("quoc phong", "military", "national defense")):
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
    if any(
        k in bf
        for k in (
            "con nguoi va moi truong",
            "moi truong va con nguoi",
            "ky nang",
            "bo tro",
            "professional",
            "supplementary",
            "van hoa nhat",
        )
    ):
        return "soft_skills_env"
    if any(k in bf for k in ("nhap mon", "introduction to", "orientation")):
        return "intro"
    if any(
        k in bf for k in ("quan ly", "khoi nghiep", "management", "entrepreneurship")
    ) and not any(
        k in bf for k in ("co so nganh", "bat buoc nganh", "chuyen nganh", "tu chon nganh")
    ):
        # Avoid misclassifying IM faculty major blocks as general management.
        return "management"
    if any(
        k in bf
        for k in (
            "toan",
            "khoa hoc tu nhien",
            "kh tu nhien",
            "math",
            "basic science",
            "natural science",
        )
    ):
        return "math_science"

    # Major blocks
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
    if "toan" in pf or "khoa hoc tu nhien" in pf or "math" in pf:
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
    if any(
        k in nf
        for k in (
            "nhap mon ve ky thuat",
            "nhap mon ky thuat",
            "nhap mon dien toan",
            "nhap mon nganh",
        )
    ):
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
    if re.match(r"^\d+\s+[A-Z]{2}\d{4}\b", cleaned):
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
    else:
        # Format 2 style: "... (yêu cầu 30 tín chỉ) / ... (require 30 credits)"
        req_m = _REQUIRE_CREDITS_RE.search(cleaned)
        if req_m:
            quota = round(float(req_m.group(1)))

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
            elif any(
                k in tf
                for k in (
                    "bat buoc",
                    "compuls",
                    "toan",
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

    # 2. Roman numeral heading (2019-2021 format): "I. Các môn bắt buộc ... 95"
    rm = _ROMAN_HEADING_RE.match(body)
    if rm:
        roman = rm.group(1)
        if roman in {"I", "II", "III", "IV", "V", "VI"}:
            rest = rm.group(2)
            # Reject "I. Cấu trúc CTĐT" / "II. Kế hoạch giảng dạy" section titles
            rf = fold_vi(rest)
            if any(k in rf for k in ("cau truc", "ke hoach giang day", "muc tieu")):
                return None
            tm = re.search(r"\s+(\d{1,3})\s*$", rest)
            if tm and quota is None:
                quota = int(tm.group(1))
                rest = rest[: tm.start()].strip()
            title = _extract_vietnamese_name(rest)
            if flag is None:
                flag = "TC" if ("tu chon" in rf and "bat buoc" not in rf) else "BB"
            return {"id": roman, "title": title, "flag": flag, "quota": quota, "depth": 1}

    # 3. Numbered heading (2022-2023 format): "1. Kiến thức giáo dục đại cương", "3. Tự chọn tự do: 9 tín chỉ"
    nm = _NUM_HEADING_RE.match(body)
    if nm:
        nid = nm.group(1)
        rest = nm.group(2)
        rf = fold_vi(rest)
        if any(
            k in rf
            for k in (
                "kien thuc",
                "tu chon",
                "chung chi",
                "co so nganh",
                "chuyen nganh",
                "tot nghiep",
                "giao duc",
                "dai cuong",
                "nganh",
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

    # 4. Plain unnumbered subheadings in 2022-2023 CTĐT (e.g. "Toán (Mathematics)", "Tốt nghiệp (Graduation)")
    known_plain = (
        "toan (",
        "khoa hoc tu nhien",
        "toan va kh tu nhien",
        "kinh te- chinh tri",
        "kinh te - chinh tri",
        "giao duc chung khac",
        "ngoai ngu",
        "nhap mon",
        "quan ly",
        "co so nganh",
        "bat buoc nganh",
        "tu chon nganh",
        "chuyen nganh",
        "tot nghiep",
        "tu chon tu do",
        "dieu kien tot nghiep",
        "chung chi",
    )
    if len(cleaned) <= 130 and any(cf.startswith(p) or f"({p}" in cf for p in known_plain):
        if quota is None:
            qm = re.search(r"(\d{1,3})\s*(?:tín\s*chỉ|tc|credits?)", cleaned, re.IGNORECASE)
            if qm:
                quota = int(qm.group(1))
        if flag is None:
            flag = (
                "TC" if ("tu chon" in cf or "chuyen nganh" in cf) and "bat buoc" not in cf else "BB"
            )
        return {
            "id": slugify(cleaned[:40]).upper()[:16],
            "title": _extract_vietnamese_name(cleaned),
            "flag": flag,
            "quota": quota,
            "depth": 2,
        }

    return None


def _is_track_heading(block_id: str, title: str, mandatory: bool) -> bool:
    """Return True if a block represents a specialty or major elective concentration track."""
    tf = fold_vi(title)
    if any(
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
            "toan",
            "khoa hoc tu nhien",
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
        # Exclude generic top-level container titles like "Ngành/Chuyên ngành" or "Các môn chuyên ngành"
        return tf not in {
            "nganh/chuyen nganh",
            "chuyen nganh",
            "cac mon chuyen nganh",
            "tu chon chuyen nganh",
            "kien thuc chuyen nganh",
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
        elif "tin chi" in cell or "credit" in cell:
            cols["credits"] = idx
        elif "khoi kien thuc" in cell or "subject group" in cell:
            cols["block_col"] = idx
        elif (
            "tien quyet" in cell
            or "song hanh" in cell
            or "dieu kien" in cell
            or "prerequis" in cell
        ):
            cols["reqs"] = idx
        elif "ghi chu" in cell or "notes" in cell or "cot loi" in cell or "honors" in cell:
            cols.setdefault("notes", idx)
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
) -> None:
    """Handle merged/spanning cells that may contain headings AND swallowed course rows."""
    lines = [_clean(ln) for ln in cell_text.splitlines() if _clean(ln)]
    if not lines:
        return

    # Fast check: does this cell contain any course code at all?
    has_code = any(_COURSE_CODE_INLINE_RE.search(ln) for ln in lines)
    if not has_code:
        # Join all lines in case of a multi-line wrapped heading
        joined = _clean(" ".join(lines))
        heading = _parse_block_heading(joined)
        if heading:
            on_heading(heading)
            return
        # Try line by line if multiple headings were merged into one cell
        for ln in lines:
            h = _parse_block_heading(ln)
            if h:
                on_heading(h)
        return

    # Mixed cell (e.g., 2023 CTĐT merging heading + first course row).
    pending_heading_lines: list[str] = []
    pending_title_lines: list[str] = []
    i = 0
    while i < len(lines):
        ln = lines[i]
        m_row = re.match(
            r"^(?:(\d+(?:\.\d+)?)\s+)?([A-Z]{2}\d{4}|ENG_GC(?:_\d+)?|SA\d{4})\s+(\d{1,2})\b(.*)$",
            ln,
        )
        if m_row:
            if pending_heading_lines:
                h = _parse_block_heading(_clean(" ".join(pending_heading_lines)))
                if h:
                    on_heading(h)
                pending_heading_lines.clear()
            stt = m_row.group(1) or ""
            code = m_row.group(2).upper()
            credits = int(m_row.group(3))
            tail = m_row.group(4).strip()
            # Vietnamese title is typically the last non-heading line right before `1 MT1003 4`
            vi_name = ""
            if pending_title_lines:
                vi_name = _extract_vietnamese_name("\n".join(pending_title_lines))
                pending_title_lines.clear()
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
            h = _parse_block_heading(ln)
            if h:
                if pending_heading_lines:
                    h_prev = _parse_block_heading(_clean(" ".join(pending_heading_lines)))
                    if h_prev:
                        on_heading(h_prev)
                    pending_heading_lines.clear()
                on_heading(h)
                pending_title_lines.clear()
            else:
                # Could be a heading fragment or the Vietnamese name above a course line
                lookahead_has_code = (
                    i + 1 < len(lines)
                    and re.match(r"^(?:\d+(?:\.\d+)?\s+)?[A-Z]{2}\d{4}\s+\d", lines[i + 1])
                    is not None
                )
                if lookahead_has_code or pending_title_lines:
                    pending_title_lines.append(ln)
                else:
                    pending_heading_lines.append(ln)
        i += 1

    if pending_heading_lines:
        h = _parse_block_heading(_clean(" ".join(pending_heading_lines)))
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

            def on_heading(h: dict[str, Any]) -> None:
                bid = h["id"]
                title = h["title"]
                depth = h["depth"]
                flag = h["flag"]
                quota = h["quota"]

                if depth <= 1:
                    state["parent_title"] = title
                    state["mandatory"] = flag != "TC"
                else:
                    if flag == "TC":
                        state["mandatory"] = False
                    elif flag == "BB":
                        state["mandatory"] = True

                state["block_id"] = bid
                state["block_title"] = title
                state["started_structure"] = True

                cat = classify_canonical_category(
                    "XX0000",
                    title,
                    title,
                    parent_title=state["parent_title"],
                    mandatory=state["mandatory"],
                    faculty_id=faculty_id,
                )
                if quota is not None:
                    block_quotas[bid] = {
                        "title": title,
                        "mandatory": bool(state["mandatory"]),
                        "credits": quota,
                        "cat": cat,
                    }
                if _is_track_heading(bid, title, bool(state["mandatory"])):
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
                code_u = code.strip().upper()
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
                b_id = state["block_id"]
                if block_override:
                    b_id = slugify(block_override).upper()[:16]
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
                        "groups": [b_id] if b_id else [],
                        "cat": cat,
                        "mandatory": mandatory,
                        "rules": rels,
                    }
                else:
                    if b_id and b_id not in existing["groups"]:
                        existing["groups"].append(b_id)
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

                if b_id in tracks and code_u not in tracks[b_id]["codes"]:
                    tracks[b_id]["codes"].append(code_u)

            # Iterate every page using dynamic extract_tables() + text cues
            for page_idx, page in enumerate(pdf.pages):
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
                # Check if "D.2. Kế hoạch giảng dạy" appears between two tables on this page.
                d2_marker_y: float | None = None
                if (
                    detected_kind == "combined_2026"
                    and state["mode"] == "structure"
                    and (
                        "kế hoạch giảng dạy" in page_txt.lower()
                        or "teaching plan" in page_txt.lower()
                    )
                ):
                    for w in page.extract_words() or []:
                        if w.get("text", "").upper() == "D.2.":
                            d2_marker_y = float(w["top"])
                            break

                for t_idx, tbl in enumerate(tables):
                    if (
                        d2_marker_y is not None
                        and t_idx < len(table_objs)
                        and table_objs[t_idx].bbox[1] >= d2_marker_y - 5
                    ):
                        state["mode"] = "teaching_plan"
                        state["semester"] = None
                        state["in_elective_sem"] = False

                    for row in tbl:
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
                        # then generic Teaching Plan / Mandatory-Elective transitions.
                        first_cell = _clean(row[0])
                        row_joined = _clean(" ".join(_clean(c) for c in row if c))
                        row_f = fold_vi(row_joined)
                        code_preview = (
                            _clean(row[state["cols"].get("code", 1)])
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

                        if not has_course_code_in_row and (
                            "ke hoach giang day" in row_f
                            or "teaching plan" in row_f
                            or "program plan" in row_f
                        ):
                            state["mode"] = "teaching_plan"
                            state["semester"] = None
                            state["in_elective_sem"] = False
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

                        code_val = _clean(row[code_idx]) if code_idx < len(row) else ""
                        # Sometimes course code has trailing whitespace or stray newline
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

                        # Structure mode: check if this row is a block heading or merged heading+course cell
                        # Combine non-empty cells except trailing pure-credit column
                        raw_primary = row[0] or ""
                        if not _clean(raw_primary) and len(non_empty) == 1:
                            # Continuation English-only row like [None, None, 'Calculus 1', None, None, None]
                            continue

                        # If credits column has a number on a heading row, attach it for _parse_block_heading
                        cred_tail = _clean(row[cred_idx]) if cred_idx < len(row) else ""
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
                            )
                            continue

                        # Assemble full heading text from non-None cells (excluding English-only continuation)
                        candidate_parts = [_clean(c) for c in row if _clean(c)]
                        candidate_text = _clean(" ".join(candidate_parts))
                        if cred_tail.isdigit() and not candidate_text.endswith(cred_tail):
                            candidate_text = f"{candidate_text} {cred_tail}"

                        heading = _parse_block_heading(candidate_text)
                        if heading:
                            on_heading(heading)
                            continue

                        # Fallback: check if any cell in row has a course code embedded
                        if _COURSE_CODE_INLINE_RE.search(candidate_text):
                            _parse_spanning_cell_lines(
                                "\n".join(c for c in row if c),
                                state=state,
                                on_heading=on_heading,
                                on_course=on_course,
                            )

                # Page-level text fallback: if tables missed courses present in page text
                page_codes = {m.upper() for m in _COURSE_CODE_INLINE_RE.findall(page_txt)}
                missing_on_page = [
                    c for c in page_codes if c not in courses and c not in mandatory_terms
                ]
                if len(courses) + len(mandatory_terms) == courses_before_page and missing_on_page:
                    _fallback_parse_page_text(
                        page_txt,
                        state=state,
                        on_heading=on_heading,
                        on_course=on_course,
                    )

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
        "block_id": "",
        "block_title": "",
        "parent_title": "",
        "mandatory": True,
        "semester": None,
        "in_elective_sem": False,
    }

    def on_heading(h: dict[str, Any]) -> None:
        state["block_id"] = h["id"]
        state["block_title"] = h["title"]
        if h["depth"] <= 1:
            state["parent_title"] = h["title"]
            state["mandatory"] = h["flag"] != "TC"
        elif h["flag"] == "TC":
            state["mandatory"] = False
        elif h["flag"] == "BB":
            state["mandatory"] = True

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
        code_u = code.strip().upper()
        if not _COURSE_CODE_RE.fullmatch(code_u):
            return
        rels = _extract_relations(f"{reqs_text} {notes_text}", self_code=code_u)
        sem = state["semester"]
        stt_clean = stt.strip()
        is_mandatory_slot = (
            sem is not None
            and not state["in_elective_sem"]
            and "." not in stt_clean
            and stt_clean.isdigit()
        )
        if state["mode"] == "teaching_plan" and is_mandatory_slot and sem is not None:
            prev = mandatory_terms.get(code_u)
            if prev is None or sem < prev:
                mandatory_terms[code_u] = sem
        cat = classify_canonical_category(
            code_u,
            name,
            block_override or state["block_title"],
            parent_title=state["parent_title"],
            credits=credits,
            mandatory=is_mandatory_slot
            if state["mode"] == "teaching_plan"
            else bool(state["mandatory"]),
            faculty_id=faculty_id,
        )
        existing = courses.get(code_u)
        if existing is None:
            courses[code_u] = {
                "name": name or code_u,
                "credits": credits,
                "groups": [state["block_id"]] if state["block_id"] else [],
                "cat": cat,
                "mandatory": is_mandatory_slot
                if state["mode"] == "teaching_plan"
                else bool(state["mandatory"]),
                "rules": rels,
            }
        else:
            if existing["credits"] == 0 and credits > 0:
                existing["credits"] = credits
            if rels:
                seen_r = {(r[0], r[1]) for r in existing["rules"]}
                for r in rels:
                    if (r[0], r[1]) not in seen_r:
                        seen_r.add((r[0], r[1]))
                        existing["rules"].append(r)

    for page_txt in pages_text:
        _fallback_parse_page_text(
            page_txt,
            state=state,
            on_heading=on_heading,
            on_course=on_course,
        )

    if not courses and not mandatory_terms:
        return None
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
        "tracks": list(tracks.values()),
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
        if state["mode"] == "teaching_plan":
            if not _COURSE_CODE_INLINE_RE.search(ln):
                sem_num = _extract_semester_number(ln)
                if sem_num is not None:
                    state["semester"] = sem_num
                    state["in_elective_sem"] = False
                    continue
            lf = fold_vi(ln)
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

        # Match: "1 MT1003 Giải tích 1 4 ..." or "1 MT1003 4 ..."
        m = re.match(
            r"^(?:(\d+(?:\.\d+)?)\s+)?([A-Z]{2}\d{4}|ENG_GC(?:_\d+)?|SA\d{4})\s+(.*)$",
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
            if code.startswith(("PE", "MI", "SA", "SK", "ENG_")):
                credits = 0
            # Extract name before credit digit if present, else use prev_vi
            name_part = rest[: cm.start()].strip() if cm else ""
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
    for row in spa_index.get("rows", []):
        fac_id = faculty_id_for(str(row["faculty"]).strip())
        for kind in ("combined", "ctdt", "khgd"):
            for item in row.get(kind, []):
                fid = str(item.get("file_id") or "")
                if not fid:
                    continue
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

        # Group links by cohort_year (keeping combined separate if same year, though 2026 is unique)
        cohorts_by_key: dict[tuple[int, str], dict[str, Any]] = {}
        for item in row.get("combined", []):
            key = (int(item["cohort_year"]), str(item["cohort"]))
            cohorts_by_key.setdefault(
                key, {"cohort": item["cohort"], "cohort_year": int(item["cohort_year"])}
            )["combined"] = item
        for item in row.get("ctdt", []):
            key = (int(item["cohort_year"]), str(item["cohort"]))
            cohorts_by_key.setdefault(
                key, {"cohort": item["cohort"], "cohort_year": int(item["cohort_year"])}
            )["ctdt"] = item
        for item in row.get("khgd", []):
            key = (int(item["cohort_year"]), str(item["cohort"]))
            cohorts_by_key.setdefault(
                key, {"cohort": item["cohort"], "cohort_year": int(item["cohort_year"])}
            )["khgd"] = item

        major_program_ids: list[str] = []
        # Sort cohorts newest-first for clean UX
        for (cohort_year, cohort_label), bundle in sorted(
            cohorts_by_key.items(), key=lambda kv: (-kv[0][0], kv[0][1])
        ):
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

                if khgd_item:
                    fid = khgd_item["file_id"]
                    file_ids_used["khgd"] = fid
                    parsed_k = get_parsed(fid, "khgd", fac_id)
                    parse_statuses["khgd"] = parsed_k["status"]
                    if parsed_k["status"] == "ok":
                        if total_credits is None:
                            total_credits = parsed_k.get("total_credits")
                        for c, term in parsed_k["mandatory_terms"].items():
                            prev = mandatory_terms.get(c)
                            if prev is None or term < prev:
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
        # Non-credit universal HCMUT blocks (PE, Defense, Student Activities, Skills, Grad conditions)
        if code_u.startswith(("PE", "MI", "SA", "SK", "ENG_")):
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


def _empty_catalog() -> dict[str, Any]:
    return {
        "meta": {
            "schema_version": 1,
            "faculties_count": 0,
            "majors_count": 0,
            "programs_count": 0,
            "unique_courses_count": 0,
            "total_faculties": 0,
            "total_majors": 0,
            "total_program_versions": 0,
            "total_unique_courses": 0,
            "cohorts": [],
        },
        "courses": {},
        "faculties": [],
        "programs": {},
    }


def describe_cohort_applicability(
    cohort_year: int,
    cohort_label: str,
    major_cohort_years: Iterable[int],
) -> dict[str, Any]:
    """Describe which K-cohorts, birth years (2kX), and start term a curriculum frame applies to."""
    intake_from = int(cohort_year)
    next_year = min((int(y) for y in major_cohort_years if int(y) > intake_from), default=None)
    yy_from = intake_from % 100
    by_from = (intake_from - 18) % 100
    start_term = f"HK{yy_from:02d}1"

    is_open_range = cohort_label.startswith("Từ ") or (
        next_year is not None and (next_year - intake_from) >= 2
    )
    intake_to: int | None
    if is_open_range:
        if next_year is not None:
            intake_to = next_year - 1
            if intake_to > intake_from:
                yy_to = intake_to % 100
                by_to = (intake_to - 18) % 100
                k_range = f"K{yy_from}–K{yy_to}"
                birth_years = f"2k{by_from}–2k{by_to}"
            else:
                k_range = f"K{yy_from}"
                birth_years = f"2k{by_from}"
        else:
            intake_to = None
            k_range = f"K{yy_from}+"
            birth_years = f"2k{by_from}+"
    elif next_year is None and intake_from <= 2023:
        intake_to = None
        k_range = f"K{yy_from}+"
        birth_years = f"2k{by_from}+"
    else:
        intake_to = intake_from
        k_range = f"K{yy_from}"
        birth_years = f"2k{by_from}"

    applicable_label = f"{cohort_label} · {k_range} ({birth_years} · từ {start_term})"
    return {
        "applicable_label": applicable_label,
        "k_range": k_range,
        "birth_years": birth_years,
        "start_term": start_term,
        "intake_from": intake_from,
        "intake_to": intake_to,
    }


def infer_student_intake_year(student_class: str = "", program_name: str = "") -> int | None:
    """Infer a student's verified intake year ONLY from explicit student-cohort markers.

    Parses ``K19..K29`` in ``student_class`` or ``program_name``, or HCMUT class codes
    such as ``MT25KH01`` / ``CK24CD02`` in ``student_class``. Never treats a bare 4-digit
    CTĐT edition year (e.g. ``_2024``, ``(Từ 2024)``) as the student's intake year.
    """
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


def infer_intake_year(program_name: str = "", student_class: str = "") -> int | None:
    """Infer a cohort/CTĐT year, preferring verified student intake markers over CTĐT edition."""
    verified = infer_student_intake_year(student_class=student_class, program_name=program_name)
    if verified is not None:
        return verified
    pname = (program_name or "").strip()
    if pname:
        ym = re.search(r"(201\d|202\d)", pname)
        if ym:
            return int(ym.group(1))
    return None


def infer_target_semester_for_intake(term: str, intake_year: int) -> int:
    """Compute suggested curriculum semester (1..8) for an offering term (e.g. HK262/20261) & intake year."""
    compact = re.sub(r"[\s_-]+", "", (term or "").strip().upper())
    m4 = re.search(r"(?:HK)?(20\d{2})([123])", compact)
    if m4:
        year = int(m4.group(1))
        sem = int(m4.group(2))
    else:
        m2 = re.search(r"(?:HK)?(\d{2})([123])", compact)
        if not m2:
            return 4
        year = 2000 + int(m2.group(1))
        sem = int(m2.group(2))
    raw_sem = (year - int(intake_year)) * 2 + min(2, sem)
    return max(1, min(8, raw_sem))


# ---------------------------------------------------------------------------
# 4-Tier Hierarchical Storage + Tier 3 Overlay + Lazy Runtime APIs
# ---------------------------------------------------------------------------


def _compute_signature_codes(
    programs: dict[str, dict[str, Any]],
    *,
    limit: int = 12,
) -> dict[str, list[str]]:
    """Select up to 12 discriminating non-gen-ed 2xxx/3xxx course codes per program for Tier 0."""
    doc_freq: Counter[str] = Counter()
    for prog in programs.values():
        primary_prefs = set(prog.get("primary_prefixes", []))
        for code in prog.get("courses", {}):
            if _is_major_course_code(code, primary_prefs, levels="23"):
                doc_freq[code] += 1

    sigs: dict[str, list[str]] = {}
    for pid, prog in programs.items():
        courses = prog.get("courses", {})
        primary_prefs = set(prog.get("primary_prefixes", []))
        cands: list[tuple[int, int, int, str]] = []
        for code, pinfo in courses.items():
            if not re.fullmatch(r"[A-Z]{2}[23]\d{3}", code):
                continue
            pref = code[:2]
            if pref in _GEN_ED_PREFIXES and pref not in primary_prefs:
                continue
            in_primary = 0 if pref in primary_prefs else 1
            is_mand = 0 if pinfo.get("m") else 1
            df = doc_freq.get(code, 999)
            cands.append((in_primary, df, is_mand, code))
        cands.sort()
        sigs[pid] = [c[3] for c in cands[:limit]]
    return sigs


def build_tiered_store_payloads(
    catalog_data: dict[str, Any],
    *,
    source_file_ids_by_program: dict[str, dict[str, str]] | None = None,
    known_unparseable: dict[str, dict[str, Any]] | None = None,
) -> tuple[dict[str, Any], dict[str, dict[str, Any]], dict[str, dict[str, dict[str, Any]]]]:
    """Split a full catalog dict into Tier 0 index, Tier 1 shared courses, and Tier 2 faculty shards."""
    programs: dict[str, dict[str, Any]] = catalog_data.get("programs", {})
    courses: dict[str, dict[str, Any]] = catalog_data.get("courses", {})
    src_fids = source_file_ids_by_program or {}
    sigs = _compute_signature_codes(programs, limit=12)

    faculty_shards: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
    faculties_index: list[dict[str, Any]] = []

    for fac in catalog_data.get("faculties", []):
        fac_id = str(fac["id"])
        majors_index: list[dict[str, Any]] = []
        for maj in fac.get("majors", []):
            maj_pids = [pid for pid in maj.get("program_ids", []) if pid in programs]
            major_cohort_years = [int(programs[pid].get("cohort_year", 0)) for pid in maj_pids]
            cohorts_index: list[dict[str, Any]] = []
            for pid in maj_pids:
                prog = programs[pid]
                faculty_shards[fac_id][pid] = prog
                c_year = int(prog.get("cohort_year", 0))
                c_label = str(prog.get("cohort", ""))
                app = describe_cohort_applicability(c_year, c_label, major_cohort_years)
                fids = {
                    k: str(v)
                    for k, v in (src_fids.get(pid) or prog.get("source_file_ids") or {}).items()
                    if v
                }
                cohorts_index.append(
                    {
                        "program_id": pid,
                        "faculty_id": fac_id,
                        "cohort": c_label,
                        "cohort_year": c_year,
                        "applicable_label": app["applicable_label"],
                        "k_range": app["k_range"],
                        "birth_years": app["birth_years"],
                        "start_term": app["start_term"],
                        "intake_from": app["intake_from"],
                        "intake_to": app["intake_to"],
                        "program_code": str(prog.get("program_code") or ""),
                        "total_credits": int(prog.get("total_credits") or 132),
                        "courses_count": len(prog.get("courses", {})),
                        "tracks_count": len(prog.get("tracks", [])),
                        "primary_prefixes": list(prog.get("primary_prefixes", [])),
                        "signature_codes": sigs.get(pid, []),
                        "source_file_ids": fids,
                    }
                )
            if cohorts_index:
                majors_index.append(
                    {
                        "id": str(maj["id"]),
                        "name": str(maj["name"]),
                        "cohorts": cohorts_index,
                    }
                )
        if majors_index:
            faculties_index.append(
                {
                    "id": fac_id,
                    "name": str(fac["name"]),
                    "majors": majors_index,
                }
            )

    old_meta = catalog_data.get("meta", {})
    fac_cnt = len(faculties_index)
    maj_cnt = sum(len(f["majors"]) for f in faculties_index)
    prog_cnt = sum(len(m["cohorts"]) for f in faculties_index for m in f["majors"])
    course_cnt = len(courses)
    cohorts_all = sorted({int(p.get("cohort_year", 0)) for p in programs.values()}, reverse=True)

    meta_v2: dict[str, Any] = {
        "storage_mode": "tiered_4layer",
        "schema_version": 2,
        "generated_at": old_meta.get("generated_at") or datetime.now(UTC).isoformat(),
        "source_url": old_meta.get("source_url") or HCMUT_INDEX_URL,
        "chunk_url": old_meta.get("chunk_url") or "",
        "total_faculties": fac_cnt,
        "total_majors": maj_cnt,
        "total_program_versions": prog_cnt,
        "total_unique_courses": course_cnt,
        "faculties_count": fac_cnt,
        "majors_count": maj_cnt,
        "programs_count": prog_cnt,
        "unique_courses_count": course_cnt,
        "cohorts": cohorts_all,
        "overlay_count": 0,
    }
    if known_unparseable:
        meta_v2["known_unparseable"] = known_unparseable

    index_payload = {"meta": meta_v2, "faculties": faculties_index}
    return index_payload, courses, dict(faculty_shards)


def write_tiered_catalog_store(
    out_dir: Path,
    catalog_data: dict[str, Any],
    *,
    source_file_ids_by_program: dict[str, dict[str, str]] | None = None,
    known_unparseable: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Write Tier 0 (`index.json`), Tier 1 (`courses.json.gz`), and Tier 2 (`faculties/<fid>.json.gz`)."""
    index_payload, courses_payload, faculty_shards = build_tiered_store_payloads(
        catalog_data,
        source_file_ids_by_program=source_file_ids_by_program,
        known_unparseable=known_unparseable,
    )
    fac_dir = out_dir / "faculties"
    fac_dir.mkdir(parents=True, exist_ok=True)

    index_bytes = json.dumps(index_payload, ensure_ascii=False, separators=(",", ":")).encode(
        "utf-8"
    )
    (out_dir / "index.json").write_bytes(index_bytes)

    courses_raw = json.dumps(courses_payload, ensure_ascii=False, separators=(",", ":")).encode(
        "utf-8"
    )
    courses_gz = gzip.compress(courses_raw, compresslevel=9)
    (out_dir / "courses.json.gz").write_bytes(courses_gz)

    shard_sizes: dict[str, int] = {}
    for fid, shard in sorted(faculty_shards.items()):
        shard_raw = json.dumps(shard, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        shard_gz = gzip.compress(shard_raw, compresslevel=9)
        (fac_dir / f"{fid}.json.gz").write_bytes(shard_gz)
        shard_sizes[fid] = len(shard_gz)

    # Remove any stale shard files not in current faculty_shards
    for old_file in fac_dir.glob("*.json.gz"):
        if old_file.name.removesuffix(".json.gz") not in faculty_shards:
            old_file.unlink(missing_ok=True)

    return {
        "out_dir": str(out_dir),
        "index_bytes": len(index_bytes),
        "courses_gz_bytes": len(courses_gz),
        "faculty_shards_gz_bytes": shard_sizes,
        "total_tiered_bytes": len(index_bytes) + len(courses_gz) + sum(shard_sizes.values()),
    }


# --- Tier 3: Incremental User Overlay (Local atomic gzip OR pure RAM dict in Cloud mode) ---


def empty_overlay() -> dict[str, Any]:
    """Return an empty Tier 3 incremental overlay dict."""
    return {
        "schema_version": 2,
        "updated_at": "",
        "courses": {},
        "programs": {},
        "source_file_ids": {},
    }


def _overlay_cache_path(root_dir: Path) -> Path:
    return root_dir / "data" / "cache" / "curricula_overlay.json.gz"


def load_local_overlay(root_dir: Path) -> dict[str, Any]:
    """Load Tier 3 incremental overlay from `<root_dir>/data/cache/curricula_overlay.json.gz`."""
    path = _overlay_cache_path(root_dir)
    if not path.is_file():
        return empty_overlay()
    try:
        data = json.loads(gzip.decompress(path.read_bytes()).decode("utf-8"))
        if isinstance(data, dict) and isinstance(data.get("programs"), dict):
            return {
                "schema_version": int(data.get("schema_version", 2)),
                "updated_at": str(data.get("updated_at") or ""),
                "courses": dict(data.get("courses") or {}),
                "programs": dict(data.get("programs") or {}),
                "source_file_ids": dict(data.get("source_file_ids") or {}),
            }
    except (OSError, gzip.BadGzipFile, json.JSONDecodeError, ValueError):
        pass
    return empty_overlay()


def save_local_overlay(root_dir: Path, overlay: dict[str, Any]) -> None:
    """Atomically write Tier 3 overlay to `<root_dir>/data/cache/curricula_overlay.json.gz`."""
    path = _overlay_cache_path(root_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema_version": 2,
        "updated_at": str(overlay.get("updated_at") or datetime.now(UTC).isoformat()),
        "courses": dict(overlay.get("courses") or {}),
        "programs": dict(overlay.get("programs") or {}),
        "source_file_ids": dict(overlay.get("source_file_ids") or {}),
    }
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    gz = gzip.compress(raw, compresslevel=6)
    _atomic_write_bytes(path, gz)


def merge_program_into_overlay(
    overlay: dict[str, Any] | None,
    program: dict[str, Any],
    new_courses: dict[str, dict[str, Any]],
    source_file_ids: dict[str, str],
) -> dict[str, Any]:
    """Return an updated Tier 3 overlay containing `program`, its base `new_courses`, and `source_file_ids`."""
    base = empty_overlay() if overlay is None else copy.deepcopy(overlay)
    pid = str(program.get("id") or "")
    if not pid:
        raise ValueError("Overlay program must carry a non-empty 'id'")
    base.setdefault("courses", {}).update(copy.deepcopy(new_courses))
    base.setdefault("programs", {})[pid] = copy.deepcopy(program)
    base.setdefault("source_file_ids", {})[pid] = {
        k: str(v) for k, v in source_file_ids.items() if v
    }
    base["schema_version"] = 2
    base["updated_at"] = datetime.now(UTC).isoformat()
    return base


# --- Tier 0 / Tier 1 / Tier 2 Cached Loaders ---


def _read_packaged_bytes(*parts: str) -> bytes | None:
    """Read packaged resource bytes via importlib.resources with direct filesystem fallback."""
    try:
        res = files("hcmut_planner")
        for part in parts:
            res = res.joinpath(part)
        return res.read_bytes()
    except (OSError, FileNotFoundError):
        local = Path(__file__).resolve().parent.joinpath(*parts)
        if local.is_file():
            try:
                return local.read_bytes()
            except OSError:
                return None
    return None


@lru_cache(maxsize=1)
def _load_tier0_index_cached() -> dict[str, Any] | None:
    raw = _read_packaged_bytes("curricula", "index.json")
    if raw is None:
        return None
    try:
        data = json.loads(raw.decode("utf-8"))
        if isinstance(data, dict) and "faculties" in data and "meta" in data:
            return data
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    return None


@lru_cache(maxsize=1)
def _tier0_pid_to_faculty_cached() -> dict[str, str]:
    idx = _load_tier0_index_cached()
    if idx is None:
        return {}
    mapping: dict[str, str] = {}
    for fac in idx.get("faculties", []):
        fid = str(fac["id"])
        for maj in fac.get("majors", []):
            for coh in maj.get("cohorts", []):
                pid = str(coh.get("program_id") or "")
                if pid:
                    mapping[pid] = fid
    return mapping


@lru_cache(maxsize=1)
def _load_tier1_courses_cached() -> dict[str, dict[str, Any]]:
    raw_gz = _read_packaged_bytes("curricula", "courses.json.gz")
    if raw_gz is None:
        return {}
    try:
        data = json.loads(gzip.decompress(raw_gz).decode("utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, gzip.BadGzipFile, json.JSONDecodeError):
        return {}


@lru_cache(maxsize=32)
def _load_tier2_faculty_cached(faculty_id: str) -> dict[str, dict[str, Any]]:
    fid = slugify(faculty_id)
    if not fid:
        return {}
    raw_gz = _read_packaged_bytes("curricula", "faculties", f"{fid}.json.gz")
    if raw_gz is None:
        return {}
    try:
        data = json.loads(gzip.decompress(raw_gz).decode("utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, gzip.BadGzipFile, json.JSONDecodeError):
        return {}


@lru_cache(maxsize=1)
def _load_legacy_monolith_cached() -> dict[str, Any] | None:
    raw_gz = _read_packaged_bytes("hcmut_curricula.json.gz")
    if raw_gz is None:
        return None
    try:
        data = json.loads(gzip.decompress(raw_gz).decode("utf-8"))
        if isinstance(data, dict) and "programs" in data and "courses" in data:
            return data
    except (OSError, gzip.BadGzipFile, json.JSONDecodeError):
        return None
    return None


def clear_catalog_caches() -> None:
    """Clear all `@lru_cache` catalog tier loaders cleanly."""
    _load_tier0_index_cached.cache_clear()
    _tier0_pid_to_faculty_cached.cache_clear()
    _load_tier1_courses_cached.cache_clear()
    _load_tier2_faculty_cached.cache_clear()
    _load_legacy_monolith_cached.cache_clear()


def _merge_overlay_into_index(
    base_index: dict[str, Any],
    overlay: dict[str, Any],
) -> dict[str, Any]:
    """Merge Tier 3 overlay programs into a deep copy of the Tier 0 index."""
    overlay_programs: dict[str, dict[str, Any]] = overlay.get("programs") or {}
    overlay_fids: dict[str, dict[str, str]] = overlay.get("source_file_ids") or {}
    if not overlay_programs:
        meta = dict(base_index.get("meta", {}))
        meta["overlay_count"] = 0
        meta["storage_mode"] = "tiered_4layer"
        return {"meta": meta, "faculties": base_index.get("faculties", [])}

    faculties: list[dict[str, Any]] = copy.deepcopy(base_index.get("faculties", []))
    fac_by_id: dict[str, dict[str, Any]] = {f["id"]: f for f in faculties}
    affected_majors: list[dict[str, Any]] = []

    for pid, prog in overlay_programs.items():
        fac_id = str(prog.get("faculty_id") or faculty_id_for(str(prog.get("faculty") or "")))
        fac_name = str(prog.get("faculty") or fac_id.upper())
        maj_name = str(prog.get("major") or pid)
        maj_id = f"{fac_id}__{slugify(maj_name)}"

        fac_node: dict[str, Any] | None = fac_by_id.get(fac_id)
        if fac_node is None:
            fac_node = {"id": fac_id, "name": fac_name, "majors": []}
            faculties.append(fac_node)
            fac_by_id[fac_id] = fac_node

        majors_list: list[dict[str, Any]] = fac_node["majors"]
        maj_node: dict[str, Any] | None = next((m for m in majors_list if m["id"] == maj_id), None)
        if maj_node is None:
            maj_node = {"id": maj_id, "name": maj_name, "cohorts": []}
            majors_list.append(maj_node)

        cohorts_list: list[dict[str, Any]] = maj_node["cohorts"]
        c_year = int(prog.get("cohort_year") or 0)
        c_label = str(prog.get("cohort") or str(c_year))
        prog_primary = set(prog.get("primary_prefixes", []))
        sig_codes = [
            c
            for c in sorted(prog.get("courses", {}))
            if _is_major_course_code(c, prog_primary, levels="23")
        ][:12]
        fids = {
            k: str(v)
            for k, v in (overlay_fids.get(pid) or prog.get("source_file_ids") or {}).items()
            if v
        }
        entry: dict[str, Any] = {
            "program_id": pid,
            "faculty_id": fac_id,
            "cohort": c_label,
            "cohort_year": c_year,
            "program_code": str(prog.get("program_code") or ""),
            "total_credits": int(prog.get("total_credits") or 132),
            "courses_count": len(prog.get("courses", {})),
            "tracks_count": len(prog.get("tracks", [])),
            "primary_prefixes": list(prog.get("primary_prefixes", [])),
            "signature_codes": sig_codes,
            "source_file_ids": fids,
            "from_overlay": True,
        }
        existing_idx = next(
            (i for i, c in enumerate(cohorts_list) if c["program_id"] == pid),
            None,
        )
        if existing_idx is not None:
            cohorts_list[existing_idx] = entry
        else:
            cohorts_list.append(entry)
        if maj_node not in affected_majors:
            affected_majors.append(maj_node)

    # Re-sort & recompute cohort applicability labels for any major touched by overlay
    for maj_node in affected_majors:
        maj_node["cohorts"].sort(key=lambda c: (-int(c.get("cohort_year", 0)), c.get("cohort", "")))
        years = [int(c.get("cohort_year", 0)) for c in maj_node["cohorts"]]
        for coh in maj_node["cohorts"]:
            app = describe_cohort_applicability(
                int(coh.get("cohort_year", 0)),
                str(coh.get("cohort", "")),
                years,
            )
            coh.update(app)

    meta = dict(base_index.get("meta", {}))
    fac_cnt = len(faculties)
    maj_cnt = sum(len(f["majors"]) for f in faculties)
    prog_cnt = sum(len(m["cohorts"]) for f in faculties for m in f["majors"])
    all_cohorts = sorted(
        {
            int(c.get("cohort_year", 0))
            for f in faculties
            for m in f["majors"]
            for c in m["cohorts"]
        },
        reverse=True,
    )
    overlay_courses = overlay.get("courses") or {}
    if overlay_courses:
        base_courses = _load_tier1_courses_cached()
        course_cnt = len(set(base_courses.keys()) | set(overlay_courses.keys()))
    else:
        course_cnt = int(meta.get("unique_courses_count", 0))

    meta["storage_mode"] = "tiered_4layer"
    meta["schema_version"] = 2
    meta["overlay_count"] = len(overlay_programs)
    meta["faculties_count"] = fac_cnt
    meta["majors_count"] = maj_cnt
    meta["programs_count"] = prog_cnt
    meta["unique_courses_count"] = course_cnt
    meta["total_faculties"] = fac_cnt
    meta["total_majors"] = maj_cnt
    meta["total_program_versions"] = prog_cnt
    meta["total_unique_courses"] = course_cnt
    meta["cohorts"] = all_cohorts
    return {"meta": meta, "faculties": faculties}


def load_catalog_index(overlay: dict[str, Any] | None = None) -> dict[str, Any]:
    """Load Tier 0 `index.json` + Tier 3 overlay (<2ms, ZERO faculty shard decompression)."""
    base = _load_tier0_index_cached()
    if base is None:
        legacy = _load_legacy_monolith_cached()
        if legacy is not None:
            base, _, _ = build_tiered_store_payloads(legacy)
        else:
            empty = _empty_catalog()
            empty["meta"]["storage_mode"] = "tiered_4layer"
            empty["meta"]["overlay_count"] = 0
            return {"meta": empty["meta"], "faculties": []}

    if overlay and overlay.get("programs"):
        return _merge_overlay_into_index(base, overlay)

    meta = dict(base.get("meta", {}))
    meta["storage_mode"] = "tiered_4layer"
    meta["overlay_count"] = 0
    return {"meta": meta, "faculties": base.get("faculties", [])}


def load_shared_courses(overlay: dict[str, Any] | None = None) -> dict[str, dict[str, Any]]:
    """Load Tier 1 shared course dictionary (`courses.json.gz`) merged with Tier 3 overlay courses."""
    base = _load_tier1_courses_cached()
    if not base:
        legacy = _load_legacy_monolith_cached()
        if legacy is not None:
            base = legacy.get("courses", {})
    overlay_courses = (overlay or {}).get("courses") or {}
    if overlay_courses:
        return {**base, **overlay_courses}
    return base


def load_faculty_shard(
    faculty_id: str,
    overlay: dict[str, Any] | None = None,
) -> dict[str, dict[str, Any]]:
    """Lazy-load ONLY 1 faculty's Tier 2 gzipped shard, merged with Tier 3 overlay for that faculty."""
    fid = slugify(faculty_id)
    shard = _load_tier2_faculty_cached(fid)
    if not shard and _load_tier0_index_cached() is None:
        legacy = _load_legacy_monolith_cached()
        if legacy is not None:
            shard = {
                pid: p
                for pid, p in legacy.get("programs", {}).items()
                if str(p.get("faculty_id") or "") == fid
            }

    overlay_progs = (overlay or {}).get("programs") or {}
    overlay_for_fid = {
        pid: p
        for pid, p in overlay_progs.items()
        if str(p.get("faculty_id") or pid.split("__", 1)[0]) == fid
    }
    if overlay_for_fid:
        return {**shard, **overlay_for_fid}
    return shard


def get_program_by_id(
    program_id: str,
    overlay: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Resolve `program_id` using Tier 0 + ONLY 1 faculty shard (or Tier 3 overlay)."""
    if not program_id:
        return None
    overlay_progs = (overlay or {}).get("programs") or {}
    if program_id in overlay_progs:
        return overlay_progs[program_id]

    pid_map = _tier0_pid_to_faculty_cached()
    fid = pid_map.get(program_id) or (program_id.split("__", 1)[0] if "__" in program_id else "")
    if not fid:
        return None
    return load_faculty_shard(fid, overlay=overlay).get(program_id)


def load_hcmut_catalog(overlay: dict[str, Any] | None = None) -> dict[str, Any]:
    """Assemble full backward-compatible catalog dict from Tier 0+1+2+3 (for legacy callers/tests)."""
    idx = load_catalog_index(overlay=overlay)
    if not idx.get("faculties"):
        return _empty_catalog()

    courses = load_shared_courses(overlay=overlay)
    programs: dict[str, dict[str, Any]] = {}
    faculties_compat: list[dict[str, Any]] = []

    for fac in idx.get("faculties", []):
        fid = str(fac["id"])
        shard = load_faculty_shard(fid, overlay=overlay)
        programs.update(shard)
        majors_compat = [
            {
                "id": maj["id"],
                "name": maj["name"],
                "program_ids": [c["program_id"] for c in maj.get("cohorts", [])],
            }
            for maj in fac.get("majors", [])
        ]
        faculties_compat.append({"id": fid, "name": fac["name"], "majors": majors_compat})

    return {
        "meta": idx["meta"],
        "courses": courses,
        "faculties": faculties_compat,
        "programs": programs,
    }


# Keep backward-compatible `.cache_clear()` attribute on `load_hcmut_catalog` for existing callers/tests
setattr(load_hcmut_catalog, "cache_clear", clear_catalog_caches)  # noqa: B010


def list_faculties_and_programs(
    catalog: dict[str, Any] | None = None,
    *,
    overlay: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return faculty -> major -> cohort hierarchy.

    When `catalog is None`, reads ONLY Tier 0 `index.json` + Tier 3 overlay (ZERO shard decompression).
    """
    if catalog is None:
        return load_catalog_index(overlay=overlay)

    programs = catalog.get("programs", {})
    faculties_out: list[dict[str, Any]] = []

    for fac in catalog.get("faculties", []):
        majors_out: list[dict[str, Any]] = []
        for maj in fac.get("majors", []):
            maj_pids = [pid for pid in maj.get("program_ids", []) if pid in programs]
            major_cohort_years = [int(programs[pid].get("cohort_year", 0)) for pid in maj_pids]
            cohorts_out: list[dict[str, Any]] = []
            for pid in maj_pids:
                prog = programs[pid]
                c_year = int(prog.get("cohort_year", 0))
                c_label = str(prog.get("cohort", ""))
                applicability = describe_cohort_applicability(c_year, c_label, major_cohort_years)
                cohorts_out.append(
                    {
                        "program_id": pid,
                        "faculty_id": str(prog.get("faculty_id") or fac["id"]),
                        "cohort": c_label,
                        "cohort_year": c_year,
                        "applicable_label": applicability["applicable_label"],
                        "k_range": applicability["k_range"],
                        "birth_years": applicability["birth_years"],
                        "start_term": applicability["start_term"],
                        "intake_from": applicability["intake_from"],
                        "intake_to": applicability["intake_to"],
                        "total_credits": prog.get("total_credits", 0),
                        "courses_count": len(prog.get("courses", {})),
                        "tracks_count": len(prog.get("tracks", [])),
                    }
                )
            if cohorts_out:
                majors_out.append(
                    {
                        "id": maj["id"],
                        "name": maj["name"],
                        "cohorts": cohorts_out,
                    }
                )
        if majors_out:
            faculties_out.append(
                {
                    "id": fac["id"],
                    "name": fac["name"],
                    "majors": majors_out,
                }
            )

    meta_out = dict(catalog.get("meta", {}))
    fac_cnt = len(faculties_out)
    maj_cnt = sum(len(f["majors"]) for f in faculties_out)
    prog_cnt = sum(len(m["cohorts"]) for f in faculties_out for m in f["majors"])
    course_cnt = int(meta_out.get("unique_courses_count", len(catalog.get("courses", {}))))
    meta_out["faculties_count"] = fac_cnt
    meta_out["majors_count"] = maj_cnt
    meta_out["programs_count"] = prog_cnt
    meta_out["unique_courses_count"] = course_cnt
    meta_out["total_faculties"] = fac_cnt
    meta_out["total_majors"] = maj_cnt
    meta_out["total_program_versions"] = prog_cnt
    meta_out["total_unique_courses"] = course_cnt
    meta_out.setdefault("overlay_count", 0)
    meta_out.setdefault("storage_mode", "tiered_4layer")

    return {
        "meta": meta_out,
        "faculties": faculties_out,
    }


def _score_name_and_cohort(
    *,
    folded_name: str,
    name_tokens: set[str],
    wants_vp: bool,
    wants_tt: bool,
    wants_dual: bool,
    fac_id: str,
    fac_folded: str,
    maj_folded: str,
    c_year: int,
    cohort_label: str,
    major_years: Iterable[int],
    inferred_cohort: int | None,
) -> float:
    """Shared name + faculty + asymmetric floor cohort scoring used by both Tier 0 and Tier 2."""
    score = 0.0
    if folded_name and maj_folded:
        if maj_folded == folded_name:
            score += 65.0
        elif maj_folded in folded_name:
            score += 50.0 + min(10.0, len(maj_folded) / 4.0)
        elif len(folded_name) >= 5 and folded_name in maj_folded:
            score += 36.0
        else:
            maj_tokens = {t for t in re.findall(r"[a-z0-9]+", maj_folded) if len(t) >= 2}
            if maj_tokens and name_tokens:
                inter = len(maj_tokens & name_tokens)
                if inter:
                    score += 35.0 * (inter / len(maj_tokens | name_tokens))

        abbr = "".join(w[0] for w in maj_folded.split() if w and w[0].isalpha())
        if len(abbr) >= 3 and re.search(rf"\b{re.escape(abbr)}\b", folded_name):
            score += 30.0
        maj_no_kt = re.sub(r"^ky thuat\s+", "", maj_folded)
        abbr2 = "".join(w[0] for w in maj_no_kt.split() if w and w[0].isalpha())
        if len(abbr2) >= 3 and re.search(rf"\b{re.escape(abbr2)}\b", folded_name):
            score += 22.0

    if wants_vp:
        score += 18.0 if fac_id == "vp" else -12.0
    elif fac_id == "vp" and folded_name:
        score -= 6.0
    if wants_tt:
        score += 18.0 if fac_id == "tt" else -12.0
    elif fac_id == "tt" and folded_name:
        score -= 6.0
    if wants_dual:
        score += 14.0 if "song nganh" in maj_folded else -8.0
    elif "song nganh" in maj_folded and folded_name:
        score -= 6.0
    if fac_folded and fac_folded in folded_name:
        score += 10.0

    if inferred_cohort:
        app = describe_cohort_applicability(c_year, cohort_label, major_years)
        in_effective_range = c_year <= inferred_cohort and (
            app["intake_to"] is None or inferred_cohort <= int(app["intake_to"])
        )
        if c_year == inferred_cohort:
            score += 22.0
        elif 0 < c_year < inferred_cohort:
            score += max(0.0, 16.0 - 2.0 * (inferred_cohort - c_year))
            if cohort_label.startswith("Từ "):
                score += 2.0
        elif c_year > inferred_cohort:
            score -= 12.0 * (c_year - inferred_cohort)
        if in_effective_range:
            score += 10.0
    elif c_year == 2024:
        score += 1.6
    elif c_year == 2025:
        score += 1.4
    elif c_year == 2026:
        score += 1.1
    else:
        score += max(0.0, (c_year - 2018) * 0.15)
    return score


def _score_programs_for_workspace(
    programs: dict[str, dict[str, Any]],
    *,
    raw_name: str,
    folded_name: str,
    upper_name: str,
    name_tokens: set[str],
    wants_vp: bool,
    wants_tt: bool,
    wants_dual: bool,
    ws_codes: set[str],
    ws_major_codes: set[str],
    inferred_cohort: int | None,
) -> tuple[dict[str, Any] | None, float]:
    """Run exact Stage 1 (program_code) + Stage 2/3 (name + full course Jaccard + floor cohort) scoring."""
    if not programs:
        return None, -1.0

    # Stage 1: exact / authoritative program_code or 7-digit MOET code match
    stage1_matched_majors: set[tuple[str, str]] = set()
    if upper_name:
        code_matches: list[tuple[float, dict[str, Any]]] = []
        for prog in programs.values():
            pcode = str(prog.get("program_code") or "").upper()
            if _program_code_matches(upper_name, pcode):
                fac_id = str(prog.get("faculty_id") or "")
                maj_name = str(prog.get("major") or "")
                stage1_matched_majors.add((fac_id, maj_name))
                c_yr = int(prog.get("cohort_year") or 0)
                # Never let a future cohort (e.g. 2026 Format-2 PDF carrying the MOET code)
                # short-circuit away from a matching earlier cohort (e.g. 2024 Format-1 PDF).
                if inferred_cohort and c_yr > inferred_cohort and pcode != upper_name:
                    continue
                bonus = 100.0
                if pcode == upper_name:
                    bonus += 20.0
                if inferred_cohort:
                    if c_yr == inferred_cohort:
                        bonus += 25.0
                    elif c_yr > inferred_cohort:
                        bonus -= 20.0
                    else:
                        bonus -= min(12.0, (inferred_cohort - c_yr) * 1.5)
                maj_folded = fold_vi(maj_name)
                is_vp_prog = fac_id == "vp" or "viet phap" in maj_folded or "pfiev" in maj_folded
                is_tt_prog = fac_id == "tt" or "tien tien" in maj_folded
                is_dual_prog = "song nganh" in maj_folded
                if wants_vp == is_vp_prog:
                    bonus += 6.0 if wants_vp else 2.0
                else:
                    bonus -= 10.0
                if wants_tt == is_tt_prog:
                    bonus += 6.0 if wants_tt else 2.0
                else:
                    bonus -= 10.0
                if wants_dual == is_dual_prog:
                    bonus += 6.0 if wants_dual else 1.0
                else:
                    bonus -= 10.0
                prog_codes = set(prog.get("courses", {}).keys())
                if ws_codes and prog_codes:
                    all_union = len(ws_codes | prog_codes)
                    if all_union:
                        bonus += 15.0 * (len(ws_codes & prog_codes) / all_union)
                    if ws_major_codes:
                        prog_prefs = set(prog.get("primary_prefixes", []))
                        prog_major = {c for c in prog_codes if _is_major_course_code(c, prog_prefs)}
                        if prog_major:
                            m_inter = len(ws_major_codes & prog_major)
                            m_union = len(ws_major_codes | prog_major)
                            bonus += 15.0 * (m_inter / m_union)
                            bonus += 15.0 * (m_inter / len(ws_major_codes))
                code_matches.append((bonus, prog))
        if code_matches:
            code_matches.sort(key=lambda x: (-x[0], -int(x[1].get("cohort_year", 0))))
            return code_matches[0][1], code_matches[0][0]

    major_years_map: dict[tuple[str, str], list[int]] = defaultdict(list)
    for prog in programs.values():
        key_fm = (str(prog.get("faculty_id") or ""), str(prog.get("major") or ""))
        major_years_map[key_fm].append(int(prog.get("cohort_year") or 0))

    ws_prefs = {c[:2] for c in ws_major_codes}
    best_prog: dict[str, Any] | None = None
    best_score = -1.0

    for prog in programs.values():
        maj_name = str(prog.get("major") or "")
        fac_id = str(prog.get("faculty_id") or "")
        c_year = int(prog.get("cohort_year") or 0)
        key_fm = (fac_id, maj_name)

        score = _score_name_and_cohort(
            folded_name=folded_name,
            name_tokens=name_tokens,
            wants_vp=wants_vp,
            wants_tt=wants_tt,
            wants_dual=wants_dual,
            fac_id=fac_id,
            fac_folded=fold_vi(str(prog.get("faculty") or "")),
            maj_folded=fold_vi(maj_name),
            c_year=c_year,
            cohort_label=str(prog.get("cohort") or ""),
            major_years=major_years_map.get(key_fm, (c_year,)),
            inferred_cohort=inferred_cohort,
        )
        if key_fm in stage1_matched_majors:
            score += 60.0

        prog_codes = set(prog.get("courses", {}).keys())
        if ws_codes and prog_codes:
            all_inter = len(ws_codes & prog_codes)
            all_union = len(ws_codes | prog_codes)
            if all_union:
                score += 40.0 * (all_inter / all_union)

            prog_prefs = set(prog.get("primary_prefixes", []))
            if ws_major_codes:
                prog_major_codes = {c for c in prog_codes if _is_major_course_code(c, prog_prefs)}
                if prog_major_codes:
                    m_inter = len(ws_major_codes & prog_major_codes)
                    m_union = len(ws_major_codes | prog_major_codes)
                    score += 55.0 * (m_inter / m_union)
                    score += 25.0 * (m_inter / len(ws_major_codes))

            if ws_prefs and prog_prefs and (ws_prefs & prog_prefs):
                score += 12.0 * (len(ws_prefs & prog_prefs) / len(ws_prefs | prog_prefs))

        if score > best_score:
            best_score = score
            best_prog = prog

    if best_score < 5.0:
        return None, best_score
    return best_prog, best_score


def match_program_for_workspace(
    program_name: str,
    course_codes: Iterable[str],
    preferred_cohort: int | None = None,
    *,
    student_class: str = "",
    overlay: dict[str, Any] | None = None,
    catalog: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Match a student workspace to the best HCMUT program dict using Tier-0 routing + floor matching.

    When `catalog is None`, pre-scores Tier 0 `index.json` to select the top 2 candidate faculties,
    lazily loading ONLY those 1-2 faculty shards (falling back to remaining shards only if score < 30.0).
    """
    raw_name = (program_name or "").strip()
    folded_name = fold_vi(raw_name)
    upper_name = raw_name.upper()
    ws_codes = {c.strip().upper() for c in course_codes if c and c.strip()}
    ws_major_codes = {c for c in ws_codes if _is_major_course_code(c)}
    inferred_cohort = (
        preferred_cohort
        if preferred_cohort is not None
        else infer_intake_year(raw_name, student_class)
    )
    name_tokens = set(re.findall(r"[a-z0-9]+", folded_name))
    wants_vp = "viet phap" in folded_name or "pfiev" in folded_name or "_vp_" in folded_name
    wants_tt = "tien tien" in folded_name or "advanced" in folded_name or "_tt_" in folded_name
    wants_dual = "song nganh" in folded_name

    # Explicit catalog dict path (backward compatible)
    if catalog is not None:
        best_prog, _ = _score_programs_for_workspace(
            catalog.get("programs", {}),
            raw_name=raw_name,
            folded_name=folded_name,
            upper_name=upper_name,
            name_tokens=name_tokens,
            wants_vp=wants_vp,
            wants_tt=wants_tt,
            wants_dual=wants_dual,
            ws_codes=ws_codes,
            ws_major_codes=ws_major_codes,
            inferred_cohort=inferred_cohort,
        )
        return best_prog

    # Lazy Tier-0 pre-scoring -> load ONLY top 2 candidate faculties
    idx = load_catalog_index(overlay=overlay)
    faculties = idx.get("faculties", [])
    if not faculties:
        return None

    ws_prefs = {c[:2] for c in ws_major_codes}
    fac_best_prescore: dict[str, float] = {}
    code_hit_faculties: set[str] = set()

    for fac in faculties:
        fac_id = str(fac["id"])
        fac_folded = fold_vi(str(fac["name"]))
        best_f = -999.0
        for maj in fac.get("majors", []):
            maj_folded = fold_vi(str(maj["name"]))
            cohorts = maj.get("cohorts", [])
            maj_years = [int(c.get("cohort_year", 0)) for c in cohorts]
            for coh in cohorts:
                pcode = str(coh.get("program_code") or "").upper()
                if _program_code_matches(upper_name, pcode):
                    code_hit_faculties.add(fac_id)
                    best_f = max(best_f, 150.0)
                    continue
                ps = _score_name_and_cohort(
                    folded_name=folded_name,
                    name_tokens=name_tokens,
                    wants_vp=wants_vp,
                    wants_tt=wants_tt,
                    wants_dual=wants_dual,
                    fac_id=fac_id,
                    fac_folded=fac_folded,
                    maj_folded=maj_folded,
                    c_year=int(coh.get("cohort_year", 0)),
                    cohort_label=str(coh.get("cohort") or ""),
                    major_years=maj_years,
                    inferred_cohort=inferred_cohort,
                )
                # Fast Tier 0 course routing via primary_prefixes + signature_codes
                prefs = set(coh.get("primary_prefixes", []))
                if ws_prefs and prefs and (ws_prefs & prefs):
                    ps += 25.0 * (len(ws_prefs & prefs) / len(ws_prefs | prefs))
                sigs = set(coh.get("signature_codes", []))
                if ws_codes and sigs:
                    sig_hits = len(ws_codes & sigs)
                    if sig_hits:
                        ps += 40.0 * (sig_hits / min(len(sigs), max(1, len(ws_major_codes))))
                best_f = max(best_f, ps)
        fac_best_prescore[fac_id] = best_f

    ranked_fids = [fid for fid, _ in sorted(fac_best_prescore.items(), key=lambda kv: -kv[1])]
    candidate_fids = list(dict.fromkeys([*sorted(code_hit_faculties), *ranked_fids[:2]]))

    candidate_programs: dict[str, dict[str, Any]] = {}
    for fid in candidate_fids:
        candidate_programs.update(load_faculty_shard(fid, overlay=overlay))

    best_prog, best_score = _score_programs_for_workspace(
        candidate_programs,
        raw_name=raw_name,
        folded_name=folded_name,
        upper_name=upper_name,
        name_tokens=name_tokens,
        wants_vp=wants_vp,
        wants_tt=wants_tt,
        wants_dual=wants_dual,
        ws_codes=ws_codes,
        ws_major_codes=ws_major_codes,
        inferred_cohort=inferred_cohort,
    )

    # Fallback to remaining shards ONLY if top-2 confidence is low (< 30.0)
    if best_score < 30.0:
        remaining_fids = [fid for fid in ranked_fids if fid not in set(candidate_fids)]
        if remaining_fids:
            for fid in remaining_fids:
                candidate_programs.update(load_faculty_shard(fid, overlay=overlay))
            best_prog, _ = _score_programs_for_workspace(
                candidate_programs,
                raw_name=raw_name,
                folded_name=folded_name,
                upper_name=upper_name,
                name_tokens=name_tokens,
                wants_vp=wants_vp,
                wants_tt=wants_tt,
                wants_dual=wants_dual,
                ws_codes=ws_codes,
                ws_major_codes=ws_major_codes,
                inferred_cohort=inferred_cohort,
            )

    return best_prog


def build_program_enrichment(
    program: dict[str, Any],
    *,
    catalog: dict[str, Any] | None = None,
    overlay: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Expand a compact program entry into normalized enrichment + full program metadata."""
    global_courses: dict[str, dict[str, Any]] = (
        catalog.get("courses", {}) if catalog is not None else load_shared_courses(overlay=overlay)
    )
    expanded_courses: dict[str, dict[str, Any]] = {}

    for code, pinfo in program.get("courses", {}).items():
        base = global_courses.get(code, {})
        code_u = code.strip().upper()
        rules_expanded = [
            {
                "code": str(r[0]).upper(),
                "kind": RULE_TAG_TO_KIND.get(str(r[1]).upper(), "unresolved"),
            }
            for r in pinfo.get("r", [])
            if isinstance(r, (list, tuple)) and len(r) >= 2
        ]
        eff_category = (
            "foreign_lang"
            if code_u.startswith("LA")
            else str(pinfo.get("cat") or base.get("cat") or "major_foundation")
        )
        eff_mandatory = bool(pinfo.get("m", False))
        if code_u in {"LA1003", "LA1005", "LA1007", "LA1009"} and pinfo.get("t") is not None:
            eff_mandatory = True
        expanded_courses[code] = {
            "name": str(base.get("name") or code),
            "credits": int(base.get("credits", 0)),
            "groups": list(pinfo.get("g", [])),
            "category": eff_category,
            "mandatory": eff_mandatory,
            "mandatory_term": pinfo.get("t"),
            "rules": rules_expanded,
            "lab": bool(base.get("lab", False)),
            "proj": bool(base.get("proj", False)),
            "intern": bool(base.get("intern", False)),
            "cap": bool(base.get("cap", False)),
        }

    return {
        "program_id": program.get("id", ""),
        "faculty_id": program.get("faculty_id", ""),
        "faculty": program.get("faculty", ""),
        "major": program.get("major", ""),
        "cohort": program.get("cohort", ""),
        "cohort_year": int(program.get("cohort_year", 0)),
        "program_code": program.get("program_code", ""),
        "total_credits": int(program.get("total_credits", 132)),
        "primary_prefixes": list(program.get("primary_prefixes", [])),
        "block_quotas": copy.deepcopy(program.get("block_quotas", {})),
        "tracks": copy.deepcopy(program.get("tracks", [])),
        "tctl_gates": dict(program.get("tctl_gates", {})),
        "courses": expanded_courses,
    }


# Deterministic non-overlapping weekly time-slot pool across Mon..Sat (days 2..7)
# Used by `build_demo_workspace_for_program` so L01..L03 sections always yield feasible plans.
_DEMO_SLOT_WINDOWS: tuple[tuple[int, int, int, str, Literal["CS1", "CS2"]], ...] = (
    (2, 2, 4, "H6-201", "CS2"),
    (2, 7, 9, "H6-304", "CS2"),
    (3, 2, 4, "B4-205", "CS1"),
    (3, 7, 9, "H1-202", "CS2"),
    (4, 2, 4, "H2-301", "CS2"),
    (4, 7, 9, "C5-204", "CS1"),
    (5, 2, 4, "H6-402", "CS2"),
    (5, 7, 9, "B1-302", "CS1"),
    (6, 2, 4, "H3-201", "CS2"),
    (6, 7, 9, "H6-105", "CS2"),
    (7, 2, 4, "C4-202", "CS1"),
    (2, 4, 6, "B4-301", "CS1"),
    (3, 4, 6, "H6-204", "CS2"),
    (4, 4, 6, "B1-203", "CS1"),
    (5, 4, 6, "H1-305", "CS2"),
    (6, 4, 6, "C5-301", "CS1"),
    (2, 10, 12, "H2-203", "CS2"),
    (3, 10, 12, "B4-402", "CS1"),
    (4, 10, 12, "H6-501", "CS2"),
    (5, 10, 12, "C4-305", "CS1"),
    (6, 10, 12, "H3-303", "CS2"),
)


def build_demo_workspace_for_program(
    program_id: str,
    target_semester: int = 4,
    *,
    catalog: dict[str, Any] | None = None,
    overlay: dict[str, Any] | None = None,
) -> WorkspaceData:
    """Build a realistic interactive `WorkspaceData` demo for ANY of the 68 majors x any cohort."""
    # Lazy imports to avoid circular imports with planner_advanced
    from .models import Grade, Rule
    from .planner_advanced import (
        ScanAudit,
        WorkspaceCourse,
        WorkspaceData,
        WorkspaceSection,
        WorkspaceSlot,
    )

    if catalog is not None:
        prog = catalog.get("programs", {}).get(program_id)
    else:
        prog = get_program_by_id(program_id, overlay=overlay)
    if prog is None:
        raise KeyError(f"Unknown HCMUT program_id: {program_id!r}")

    enrichment = build_program_enrichment(prog, catalog=catalog, overlay=overlay)
    courses_map = enrichment["courses"]
    target_sem = max(2, min(8, int(target_semester)))

    ws_courses: list[WorkspaceCourse] = []
    for code, info in sorted(courses_map.items()):
        rules_tuple = tuple(
            Rule(kind=r["kind"], code=r["code"])
            for r in info["rules"]
            if re.fullmatch(r"^[A-Z][A-Z0-9_]{1,19}$", r["code"])
        )
        ws_courses.append(
            WorkspaceCourse(
                code=code,
                name=info["name"],
                credits=int(info["credits"]),
                mandatory_term=info["mandatory_term"],
                groups=tuple(info["groups"]),
                rules=rules_tuple,
                catalog=info["category"],
                canonical_category=info["category"],
                is_mandatory=bool(info["mandatory"]),
            )
        )

    # Identify earlier-semester courses to mark passed, plus target-semester & elective offerings.
    has_terms = any(c.mandatory_term is not None for c in ws_courses)
    if has_terms:
        earlier_courses = [
            c
            for c in ws_courses
            if c.mandatory_term is not None and 1 <= c.mandatory_term < target_sem
        ]
        target_courses = [c for c in ws_courses if c.mandatory_term == target_sem]
        upcoming_courses = [
            c
            for c in ws_courses
            if c.mandatory_term is not None and c.mandatory_term == target_sem + 1
        ]
    else:
        # Synthesize semester ordering cleanly for cohorts without KHGD terms (e.g. 2019-2023)
        gen_and_found = [
            c
            for c in ws_courses
            if c.credits > 0
            and c.catalog
            in {"math_science", "intro", "foreign_lang", "political_law", "major_foundation"}
        ]
        mid = min(len(gen_and_found), max(10, (target_sem - 1) * 5))
        earlier_courses = gen_and_found[:mid]
        earlier_set_tmp = {c.code for c in earlier_courses}
        target_courses = [
            c
            for c in ws_courses
            if c.code not in earlier_set_tmp
            and c.credits > 0
            and c.catalog in {"major_foundation", "major_core", "political_law", "foreign_lang"}
        ][:5]
        upcoming_courses = []

    # Sort earlier courses deterministically; pick 2 retakeable C/C+ courses (credits >= 2, GPA-bearing)
    earlier_sorted = sorted(earlier_courses, key=lambda c: (c.mandatory_term or 9, c.code))
    retake_pool = [
        c
        for c in earlier_sorted
        if c.credits >= 2
        and c.catalog not in {"pe", "defense", "grad_condition"}
        and not c.code.startswith(("PE", "MI", "SA", "LA"))
    ]
    # Prefer 3-4 TC math/science/foundation courses for realistic GPA improvement leverage
    retake_pool.sort(key=lambda c: (-c.credits, c.mandatory_term or 9, c.code))
    retake_codes = [c.code for c in retake_pool[:2]]

    pass_pattern = (
        ("A", 8.8, 4.0),
        ("B+", 8.1, 3.5),
        ("B", 7.4, 3.0),
        ("A", 9.0, 4.0),
        ("B+", 8.2, 3.5),
    )
    grades: list[Grade] = []
    earned_credits = 0
    gpa4_num = 0.0
    gpa10_num = 0.0
    gpa_den = 0

    for idx, c in enumerate(earlier_sorted):
        if c.code in retake_codes:
            if c.code == retake_codes[0]:
                letter, score, g4 = "C", 5.8, 2.0
            else:
                letter, score, g4 = "C+", 6.6, 2.5
        elif c.credits == 0 or c.catalog in {"pe", "defense", "grad_condition"}:
            letter, score, g4 = "DT", None, 0.0
        else:
            letter, score, g4 = pass_pattern[idx % len(pass_pattern)]
        grades.append(Grade(code=c.code, letter=letter, score=score, attempted=True))
        earned_credits += c.credits
        if c.credits > 0 and score is not None:
            gpa4_num += g4 * c.credits
            gpa10_num += score * c.credits
            gpa_den += c.credits

    # Ensure sufficient earned credits for realistic target_semester standing
    gpa_4 = round(gpa4_num / gpa_den, 2) if gpa_den else 3.25
    gpa_10 = round(gpa10_num / gpa_den, 2) if gpa_den else 7.80

    passed_codes = {g.code for g in grades}
    # Select open-section pool: target_semester mandatory + 2 retakeable + upcoming + electives (mgmt/specialty)
    open_pool: list[WorkspaceCourse] = []
    seen_open: set[str] = set()

    def add_open(c: WorkspaceCourse) -> None:
        if (
            c.code not in seen_open
            and c.credits > 0
            and c.catalog not in {"pe", "defense", "grad_condition"}
        ):
            seen_open.add(c.code)
            open_pool.append(c)

    for c in target_courses:
        if c.code not in passed_codes:
            add_open(c)
    for rc in retake_codes:
        match_c = next((c for c in ws_courses if c.code == rc), None)
        if match_c is not None:
            add_open(match_c)
    for c in upcoming_courses[:3]:
        if c.code not in passed_codes:
            add_open(c)

    # Add management + soft skills + specialty/major electives (up to 16 total open courses)
    elective_candidates = [
        c
        for c in ws_courses
        if c.code not in passed_codes
        and c.code not in seen_open
        and c.credits >= 2
        and c.catalog in {"management", "soft_skills_env", "major_elective", "major_core"}
        and not courses_map[c.code]["cap"]
        and not courses_map[c.code]["intern"]
    ]
    for c in elective_candidates:
        if len(open_pool) >= 16:
            break
        add_open(c)

    # Generate 3 non-overlapping open sections (L01, L02, L03) per course across CS1 & CS2
    # Assign primary window idx = course_idx % len(_DEMO_SLOT_WINDOWS) so L01 of the first 8 courses
    # occupy completely disjoint day/period slots (guaranteeing zero-conflict schedules!).
    sections: list[WorkspaceSection] = []
    n_win = len(_DEMO_SLOT_WINDOWS)
    weeks_full = tuple(range(1, 16))
    registered_d1: dict[str, str] = {}

    for c_idx, course in enumerate(open_pool):
        dur = max(2, min(4, course.credits))
        for s_idx, grp in enumerate(("L01", "L02", "L03")):
            # Spread L01 across disjoint slots, L02 and L03 shifted to alternative days/campuses
            w_idx = (c_idx + s_idx * 7) % n_win
            day, start, _end, room, campus = _DEMO_SLOT_WINDOWS[w_idx]
            end = min(16, start + dur - 1)
            cap = 75 if s_idx < 2 else 60
            reg = 42 + ((c_idx * 5 + s_idx * 9) % 24)
            sections.append(
                WorkspaceSection(
                    code=course.code,
                    group=grp,
                    subgroup="",
                    registered=min(reg, cap - 5),
                    capacity=cap,
                    action="Đăng ký",
                    slots=(
                        WorkspaceSlot(
                            day=day,
                            start=start,
                            end=end,
                            room=room,
                            campus=campus,
                            weeks=weeks_full,
                            weeks_raw="1-15",
                        ),
                    ),
                )
            )

    # Register 2 realistic D1 courses from target_courses (using their L01 section)
    for c in open_pool:
        if c.code in {tc.code for tc in target_courses} and c.code not in passed_codes:
            registered_d1[c.code] = "L01"
            if len(registered_d1) >= 2:
                break
    if not registered_d1 and open_pool:
        registered_d1[open_pool[0].code] = "L01"

    prog_label = f"{enrichment['major']} ({enrichment['cohort']})"
    if enrichment["program_code"]:
        prog_label = f"{enrichment['program_code']} — {prog_label}"

    return WorkspaceData(
        term="HK262",
        dot_dk_name=f"HK262 · Demo CTĐT ({enrichment['major']})",
        available_dots=("HK262 · Đợt 2 (Demo)",),
        dot_is_open=True,
        dot_status_note="Dữ liệu mô phỏng CTĐT chính thức ĐHBK TP.HCM (HCMUT)",
        active_term="HK261",
        program_name=prog_label,
        program_id=program_id,
        faculty_name=enrichment["faculty"],
        cohort_year=int(enrichment["cohort_year"]) or None,
        student_class=f"L01-{enrichment['faculty_id'].upper()}",
        detected_prefix="L",
        target_semester=target_sem,
        earned_credits=earned_credits,
        gpa_4=gpa_4,
        gpa_10=gpa_10,
        courses=tuple(ws_courses),
        grades=tuple(grades),
        active=(),
        registered_d1=registered_d1,
        sections=tuple(sections),
        scan_audit=ScanAudit(
            source_mode=f"catalog_demo:{program_id}",
            read_only_verified=True,
            scanned_at=datetime.now(UTC).isoformat(),
            notes=(
                f"Khởi tạo demo từ CTĐT {enrichment['major']} ({enrichment['cohort']})",
                (
                    f"Đã nạp {len(ws_courses)} học phần, {len(grades)} môn đã đạt ({earned_credits} TC), "
                    f"{len(retake_codes)} môn cải thiện (C/C+), {len(registered_d1)} môn Đợt 1."
                ),
            ),
        ),
    )


_TCTD_EXACT_CODE_RE = re.compile(r"^[A-Z]{2}\d{4}$")
_TCTD_B23_MGMT_CODES: frozenset[str] = _B23_MGMT_CODES
_TCTD_INTRO_ORIENTATION_PHRASES: tuple[str, ...] = (
    "nhap mon ve ky thuat",
    "nhap mon ky thuat",
    "nhap mon dien toan",
    "nhap mon nganh",
    "gioi thieu nganh",
)
_TCTD_GRAD_NAME_KEYWORDS: tuple[str, ...] = (
    "thuc tap tot nghiep",
    "do an chuyen nganh",
    "luan van tot nghiep",
    "do an tot nghiep",
    "khoa luan tot nghiep",
)
_TCTD_FACULTY_LABELS: dict[str, str] = {
    "IM": "QLCN (IM*)",
    "ME": "Cơ khí (ME*)",
    "CH": "Hóa (CH*)",
    "CO": "MT & KHMT (CO*)",
    "EE": "Điện - ĐT (EE*)",
    "CI": "Xây dựng (CI*)",
    "GE": "Địa chất - DK (GE*)",
    "AS": "KH Ứng dụng (AS*)",
    "EN": "Môi trường (EN*)",
    "TR": "GTVT (TR*)",
    "MA": "Vật liệu (MA*)",
    "IU": "Bảo dưỡng CN (IU*)",
}
_TCTD_ELIGIBLE_IM_NOTE = (
    "Môn QLCN (IM*) phổ biến toàn trường cho TCTD — kiểm tra BKeL & duyệt CVHT/Khoa."
)
_TCTD_ELIGIBLE_OTHER_NOTE = (
    "Môn ngoài ngành (TCTD) — cần trùng <50%, kiểm tra BKeL & duyệt CVHT/Khoa."
)
_DEMO_EXTRA_CS1_WINDOWS: tuple[tuple[int, int, str], ...] = (
    (3, 2, "B4-205"),
    (4, 7, "C5-204"),
    (5, 7, "B1-302"),
    (7, 2, "C4-202"),
    (2, 4, "B4-301"),
    (4, 4, "B1-203"),
    (6, 4, "C5-301"),
    (3, 10, "B4-402"),
    (5, 10, "C4-305"),
    (2, 7, "B1-404"),
    (6, 7, "B4-201"),
    (7, 7, "C5-202"),
)


def is_qlcn_program_id(program_id: str) -> bool:
    """Return True if ``program_id`` (or program label) belongs to Khoa QLCN (IM)."""
    raw = (program_id or "").strip()
    if not raw:
        return False
    low = raw.lower()
    if low == "im" or low.startswith(("im__", "qlcn__", "qlcn_")):
        return True
    slug = slugify(raw)
    return "qlcn" in slug or "quan_ly_cong_nghiep" in slug


def _tctd_ineligibility_reason(
    code: str,
    name: str,
    credits: int,
    home_cat: str,
    *,
    is_qlcn_student: bool,
) -> str:
    """Return concise Vietnamese QĐ 2928 disqualification reason, or '' if potentially eligible."""
    upper = code.strip().upper()
    cat = (home_cat or "").strip().lower()
    nf = fold_vi(name)

    if (
        credits <= 0
        or upper.startswith(("ENG_", "SA", "PE", "MI"))
        or cat in {"pe", "defense", "pe_defense", "grad_condition"}
    ):
        return "Không hợp lệ TCTD (QĐ 2928): môn 0 TC, GDTC, GDQP hoặc điều kiện tốt nghiệp."
    if upper.startswith("LA") or cat == "foreign_lang":
        return "Không hợp lệ TCTD (QĐ 2928): học phần Ngoại ngữ không tính vào khối Tự chọn tự do."
    if upper.startswith("SP") or cat == "political_law":
        return (
            "Không hợp lệ TCTD (QĐ 2928): môn Lý luận chính trị / Pháp luật đại cương "
            "không tính TCTD."
        )
    if (
        upper.startswith(("MT", "PH")) and (len(upper) < 3 or upper[2] == "1")
    ) or cat == "math_science":
        return (
            "Không hợp lệ TCTD (QĐ 2928): môn Toán / Khoa học tự nhiên đại cương không tính TCTD."
        )
    if cat == "soft_skills_env":
        return (
            "Không hợp lệ TCTD (QĐ 2928): môn Kỹ năng mềm / Môi trường thuộc khối đại cương, "
            "không tính TCTD."
        )
    if upper in _TCTD_B23_MGMT_CODES:
        return (
            "Không hợp lệ TCTD (QĐ 2928): thuộc nhóm quản lý đại cương B.2.3 "
            "(chọn theo khối B.2.3, không dùng bổ sung TCTD)."
        )
    if cat in {"graduation", "project"} or any(k in nf for k in _TCTD_GRAD_NAME_KEYWORDS):
        return (
            "Không hợp lệ TCTD (QĐ 2928): học phần Thực tập / Đồ án / Luận văn tốt nghiệp "
            "không tính TCTD."
        )
    if (
        cat == "intro"
        or any(p in nf for p in _TCTD_INTRO_ORIENTATION_PHRASES)
        or ("nhap mon" in nf and bool(re.fullmatch(r"[A-Z]{2}1\d{3}", upper)))
    ):
        return "Không hợp lệ TCTD (QĐ 2928): học phần Nhập môn / Giới thiệu ngành không tính TCTD."
    if is_qlcn_student and upper.startswith("IM"):
        return (
            "Không hợp lệ TCTD (QĐ 2928): sinh viên Khoa QLCN không dùng môn IM* "
            "cùng khoa để tính TCTD ngoài ngành."
        )
    return ""


def search_tctd_catalog_courses(
    *,
    query: str = "",
    faculty: str = "",
    exclude_codes: Iterable[str] = frozenset(),
    program_id: str = "",
    include_ineligible: bool = False,
    limit: int = 40,
    overlay: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Search official HCMUT catalog courses for Free Elective (TCTD) selection under QĐ 2928."""
    shared = load_shared_courses(overlay=overlay)
    excluded_set = {
        str(c).strip().upper() for c in exclude_codes if isinstance(c, str) and c.strip()
    }
    query_clean = (query or "").strip()
    query_upper = query_clean.upper()
    query_folded = fold_vi(query_clean)
    exact_code_query = query_upper if _TCTD_EXACT_CODE_RE.fullmatch(query_upper) else ""
    faculty_norm = (faculty or "").strip().upper()
    eff_limit = max(1, min(100, int(limit)))
    is_qlcn_student = is_qlcn_program_id(program_id)

    faculty_counts: Counter[str] = Counter()
    matches: list[dict[str, Any]] = []

    for raw_code, info in shared.items():
        upper = str(raw_code).strip().upper()
        if not upper or upper in excluded_set:
            continue
        name = str(info.get("name") or upper).strip() or upper
        credits = int(info.get("credits", 0) or 0)
        home_cat = str(info.get("cat") or "").strip()
        prefix = upper[:2] if len(upper) >= 2 and upper[:2].isalpha() else ""

        inelig_reason = _tctd_ineligibility_reason(
            upper, name, credits, home_cat, is_qlcn_student=is_qlcn_student
        )
        is_eligible = not inelig_reason
        if is_eligible and prefix:
            faculty_counts[prefix] += 1

        is_exact_match = bool(exact_code_query and upper == exact_code_query)
        if faculty_norm and prefix != faculty_norm:
            continue
        if not is_eligible:
            if is_exact_match:
                pass
            elif include_ineligible:
                if credits <= 0 or upper.startswith("ENG_"):
                    continue
            else:
                continue

        if query_folded:
            name_folded = fold_vi(name)
            if query_upper not in upper and query_folded not in name_folded:
                continue

        if is_eligible:
            tctd_status = "needs_approval"
            recommended_group = "qlcn_im" if (prefix == "IM" and not is_qlcn_student) else ""
            tctd_note = (
                _TCTD_ELIGIBLE_IM_NOTE
                if recommended_group == "qlcn_im"
                else _TCTD_ELIGIBLE_OTHER_NOTE
            )
        else:
            tctd_status = "warning"
            recommended_group = ""
            tctd_note = inelig_reason

        matches.append(
            {
                "code": upper,
                "name": name,
                "credits": credits,
                "prefix": prefix,
                "faculty_label": _TCTD_FACULTY_LABELS.get(prefix, f"{prefix} ({prefix}*)")
                if prefix
                else "",
                "home_category": home_cat,
                "eligible": is_eligible,
                "tctd_status": tctd_status,
                "tctd_note": tctd_note,
                "recommended_group": recommended_group,
            }
        )

    prioritize_im = (not query_folded) and (not faculty_norm) and (not is_qlcn_student)
    matches.sort(
        key=lambda item: (
            0 if (exact_code_query and item["code"] == exact_code_query) else 1,
            0 if item["eligible"] else 1,
            0 if (prioritize_im and item["prefix"] == "IM") else 1,
            0 if (query_upper and item["code"].startswith(query_upper)) else 1,
            item["prefix"],
            item["code"],
        )
    )

    faculties = [
        {
            "code": pref,
            "prefix": pref,
            "label": _TCTD_FACULTY_LABELS.get(pref, f"{pref} ({pref}*)"),
            "count": cnt,
        }
        for pref, cnt in sorted(
            faculty_counts.items(),
            key=lambda kv: (0 if (not is_qlcn_student and kv[0] == "IM") else 1, -kv[1], kv[0]),
        )
        if cnt > 0
    ]

    return {
        "items": matches[:eff_limit],
        "faculties": faculties,
        "total_matched": len(matches),
        "is_qlcn_student": is_qlcn_student,
    }


def _extract_section_intervals(existing_sections: Iterable[Any]) -> list[tuple[int, int, int]]:
    """Extract (day, start, end) intervals from WorkspaceSection models or dicts."""
    intervals: list[tuple[int, int, int]] = []
    for sec in existing_sections:
        raw_slots = sec.get("slots", ()) if isinstance(sec, dict) else getattr(sec, "slots", ())
        for sl in raw_slots or ():
            if isinstance(sl, dict):
                day = sl.get("day")
                start = sl.get("start")
                end = sl.get("end")
            else:
                day = getattr(sl, "day", None)
                start = getattr(sl, "start", None)
                end = getattr(sl, "end", None)
            if isinstance(day, int) and isinstance(start, int) and isinstance(end, int):
                intervals.append((day, start, end))
    return intervals


def build_demo_extra_course_and_sections(
    code: str,
    *,
    existing_sections: Iterable[Any] = (),
    outside_ctdt: bool = True,
    overlay: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]] | None:
    """Build an official-catalog course payload and 2 deterministic non-overlapping demo sections."""
    upper = (code or "").strip().upper()
    if not upper:
        return None
    shared = load_shared_courses(overlay=overlay)
    base = shared.get(upper)
    if base is None:
        return None

    name = str(base.get("name") or upper).strip() or upper
    raw_credits = int(base.get("credits", 3) or 0)
    credits = raw_credits if 0 <= raw_credits <= 30 else 3
    home_cat = str(base.get("cat") or "").strip()

    if upper.startswith("LA"):
        canonical_cat = "foreign_lang"
    elif outside_ctdt:
        canonical_cat = "free_elective"
    else:
        canonical_cat = home_cat

    course_payload: dict[str, Any] = {
        "code": upper,
        "name": name,
        "credits": credits,
        "mandatory_term": None,
        "groups": (),
        "rules": (),
        "catalog": "ctdt",
        "canonical_category": canonical_cat,
        "is_mandatory": False,
        "outside_ctdt": bool(outside_ctdt),
    }

    dur = max(2, min(4, credits if credits > 0 else 3))
    occupied = _extract_section_intervals(existing_sections)
    seed = sum((idx + 1) * ord(ch) for idx, ch in enumerate(upper))
    n_win = len(_DEMO_EXTRA_CS1_WINDOWS)

    ranked_windows: list[tuple[int, int, int, int, int, str]] = []
    for offset in range(n_win):
        w_idx = (seed + offset) % n_win
        day, start, room = _DEMO_EXTRA_CS1_WINDOWS[w_idx]
        end = min(16, start + dur - 1)
        overlap_cnt = sum(
            1 for o_day, o_st, o_en in occupied if o_day == day and not (end < o_st or start > o_en)
        )
        ranked_windows.append((overlap_cnt, offset, day, start, end, room))
    ranked_windows.sort(key=lambda item: (item[0], item[1]))

    chosen: list[tuple[int, int, int, str]] = []
    for _ov, _off, day, start, end, room in ranked_windows:
        if not chosen:
            chosen.append((day, start, end, room))
        elif day != chosen[0][0]:
            chosen.append((day, start, end, room))
            break
    if len(chosen) < 2:
        d0, st0, en0, _r0 = chosen[0]
        for _ov, _off, day, start, end, room in ranked_windows:
            if day != d0 or end < st0 or start > en0:
                chosen.append((day, start, end, room))
                break

    weeks_full = tuple(range(1, 16))
    sections_payload: list[dict[str, Any]] = []
    for grp, (day, start, end, room) in zip(("L01", "L02"), chosen, strict=True):
        sections_payload.append(
            {
                "code": upper,
                "group": grp,
                "subgroup": "",
                "registered": 28,
                "capacity": 60,
                "action": "Đăng ký",
                "slots": [
                    {
                        "day": day,
                        "start": start,
                        "end": end,
                        "room": room,
                        "campus": "CS1",
                        "weeks": weeks_full,
                        "weeks_raw": "1-15",
                    }
                ],
            }
        )

    return course_payload, sections_payload


def prune_catalog_data(
    catalog_dict: dict[str, Any],
    *,
    keep_cohorts: Iterable[int | str] | None = None,
    exclude_faculties: Iterable[str] | None = None,
) -> dict[str, Any]:
    """Filter a catalog dict by cohort years/labels and/or excluded faculties, pruning unused courses."""
    keep_years: set[int] = set()
    keep_labels: set[str] = set()
    if keep_cohorts is not None:
        for item in keep_cohorts:
            if isinstance(item, int):
                keep_years.add(item)
            else:
                s = str(item).strip()
                if s.isdigit():
                    keep_years.add(int(s))
                else:
                    keep_labels.add(fold_vi(s))
                    ym = re.search(r"(20\d{2})", s)
                    if ym:
                        keep_years.add(int(ym.group(1)))

    excluded_facs: set[str] = set()
    if exclude_faculties is not None:
        for f in exclude_faculties:
            fs = fold_vi(str(f))
            excluded_facs.add(fs)
            excluded_facs.add(faculty_id_for(str(f)))

    old_programs: dict[str, dict[str, Any]] = catalog_dict.get("programs", {})
    new_programs: dict[str, dict[str, Any]] = {}
    used_codes: set[str] = set()

    for pid, prog in old_programs.items():
        fac_id = str(prog.get("faculty_id") or "")
        fac_folded = fold_vi(str(prog.get("faculty") or ""))
        if excluded_facs and (fac_id in excluded_facs or fac_folded in excluded_facs):
            continue
        if keep_cohorts is not None:
            c_year = int(prog.get("cohort_year") or 0)
            c_lbl = fold_vi(str(prog.get("cohort") or ""))
            if c_year not in keep_years and c_lbl not in keep_labels:
                continue
        new_programs[pid] = copy.deepcopy(prog)
        used_codes.update(prog.get("courses", {}).keys())

    old_courses: dict[str, dict[str, Any]] = catalog_dict.get("courses", {})
    new_courses = {c: copy.deepcopy(old_courses[c]) for c in sorted(used_codes) if c in old_courses}

    new_faculties: list[dict[str, Any]] = []
    for fac in catalog_dict.get("faculties", []):
        new_majors: list[dict[str, Any]] = []
        for maj in fac.get("majors", []):
            kept_pids = [pid for pid in maj.get("program_ids", []) if pid in new_programs]
            if kept_pids:
                new_majors.append(
                    {
                        "id": maj["id"],
                        "name": maj["name"],
                        "program_ids": kept_pids,
                    }
                )
        if new_majors:
            new_faculties.append(
                {
                    "id": fac["id"],
                    "name": fac["name"],
                    "majors": new_majors,
                }
            )

    new_meta = dict(catalog_dict.get("meta", {}))
    fac_cnt = len(new_faculties)
    maj_cnt = sum(len(f["majors"]) for f in new_faculties)
    prog_cnt = len(new_programs)
    course_cnt = len(new_courses)
    new_meta["faculties_count"] = fac_cnt
    new_meta["majors_count"] = maj_cnt
    new_meta["programs_count"] = prog_cnt
    new_meta["unique_courses_count"] = course_cnt
    new_meta["total_faculties"] = fac_cnt
    new_meta["total_majors"] = maj_cnt
    new_meta["total_program_versions"] = prog_cnt
    new_meta["total_unique_courses"] = course_cnt
    new_meta["cohorts"] = sorted(
        {int(p.get("cohort_year", 0)) for p in new_programs.values()},
        reverse=True,
    )
    return {
        "meta": new_meta,
        "courses": new_courses,
        "faculties": new_faculties,
        "programs": new_programs,
    }


# ---------------------------------------------------------------------------
# Auto-Diff & On-Demand Live Sync Tool (Strict HTTPS SSRF Allowlist)
# ---------------------------------------------------------------------------


def _validate_sync_url(url: str) -> str:
    """Strictly validate that `url` uses HTTPS and an exact allowlisted HCMUT / Google Drive host."""
    parsed = urllib.parse.urlsplit(url.strip())
    if parsed.scheme.lower() != "https":
        raise ValueError(f"Blocked non-HTTPS sync URL: {url!r}")
    if parsed.username or parsed.password:
        raise ValueError(f"Blocked sync URL with embedded credentials: {url!r}")
    try:
        port = parsed.port
    except ValueError:
        raise ValueError(f"Blocked sync URL with invalid port: {url!r}") from None
    if port not in (None, 443):
        raise ValueError(f"Blocked non-443 sync port {port!r} in URL: {url!r}")
    host = (parsed.hostname or "").lower()
    if host not in _ALLOWED_SYNC_HOSTS:
        raise ValueError(f"Blocked non-allowlisted sync host {host!r} in URL: {url!r}")
    return url.strip()


class _SafeSyncRedirectHandler(urllib.request.HTTPRedirectHandler):
    """HTTP redirect handler enforcing HTTPS + `_ALLOWED_SYNC_HOSTS` on EVERY redirect hop."""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> urllib.request.Request | None:
        resolved = urllib.parse.urljoin(req.full_url, newurl)
        _validate_sync_url(resolved)
        return super().redirect_request(req, fp, code, msg, headers, resolved)


def _safe_https_fetch(
    url: str,
    *,
    timeout: int = 25,
    cookie_jar: http.cookiejar.CookieJar | None = None,
    max_bytes: int = _MAX_SYNC_FETCH_BYTES,
) -> tuple[bytes, str]:
    """Fetch HTTPS content strictly from `_ALLOWED_SYNC_HOSTS` across initial URL & all redirects."""
    checked_url = _validate_sync_url(url)
    cj = cookie_jar if cookie_jar is not None else http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(
        _SafeSyncRedirectHandler(),
        urllib.request.HTTPCookieProcessor(cj),
    )
    opener.addheaders = [
        ("User-Agent", _SYNC_USER_AGENT),
        (
            "Accept",
            "application/pdf,application/octet-stream,text/html,application/javascript,*/*;q=0.8",
        ),
    ]
    with opener.open(checked_url, timeout=timeout) as resp:
        final_url = str(resp.geturl() or checked_url)
        _validate_sync_url(final_url)
        payload = resp.read(max_bytes + 1)
        if len(payload) > max_bytes:
            raise ValueError(f"Sync response exceeded {max_bytes} byte limit for {final_url!r}")
        content_type = str(resp.headers.get("Content-Type") or "")
    return payload, content_type


def _extract_drive_file_id(url: str) -> str:
    for pat in _DRIVE_ID_PATTERNS:
        m = pat.search(url)
        if m:
            return m.group(1)
    return ""


def _parse_cohort_year_label(label: str) -> int:
    m = re.search(r"(20\d{2})", label)
    return int(m.group(1)) if m else 0


def _parse_js_string_literal(source: str, idx: int) -> tuple[str, int]:
    quote = source[idx]
    idx += 1
    out: list[str] = []
    n = len(source)
    while idx < n:
        ch = source[idx]
        if ch == "\\":
            idx += 1
            if idx >= n:
                break
            esc = source[idx]
            if esc == "n":
                out.append("\n")
            elif esc == "t":
                out.append("\t")
            elif esc == "r":
                out.append("\r")
            elif esc == "u" and idx + 4 < n:
                out.append(chr(int(source[idx + 1 : idx + 5], 16)))
                idx += 4
            elif esc == "x" and idx + 2 < n:
                out.append(chr(int(source[idx + 1 : idx + 3], 16)))
                idx += 2
            else:
                out.append(esc)
            idx += 1
        elif ch == quote:
            return "".join(out), idx + 1
        else:
            out.append(ch)
            idx += 1
    raise ValueError("Unterminated JS string in HCMUT SPA chunk")


def _skip_js_ws(source: str, idx: int) -> int:
    n = len(source)
    while idx < n and source[idx] in " \t\r\n":
        idx += 1
    return idx


def _parse_react_create_element(source: str, idx: int) -> tuple[Any, int]:
    idx = _skip_js_ws(source, idx)
    ch = source[idx]
    if ch in ('"', "'"):
        return _parse_js_string_literal(source, idx)
    if source.startswith("null", idx):
        return None, idx + 4
    if source.startswith("void 0", idx):
        return None, idx + 6
    if source.startswith("!0", idx):
        return True, idx + 2
    if source.startswith("!1", idx):
        return False, idx + 2
    if source.startswith("true", idx):
        return True, idx + 4
    if source.startswith("false", idx):
        return False, idx + 5
    if ch == "{":
        idx += 1
        obj: dict[str, Any] = {}
        while True:
            idx = _skip_js_ws(source, idx)
            if source[idx] == "}":
                return obj, idx + 1
            if source[idx] in ('"', "'"):
                key, idx = _parse_js_string_literal(source, idx)
            else:
                km = re.match(r"[A-Za-z0-9_$]+", source[idx:])
                if km is None:
                    raise ValueError(f"Expected JS key at {idx}")
                key = km.group(0)
                idx += len(key)
            idx = _skip_js_ws(source, idx)
            if source[idx] != ":":
                raise ValueError(f"Expected ':' at {idx}")
            idx += 1
            val, idx = _parse_react_create_element(source, idx)
            obj[key] = val
            idx = _skip_js_ws(source, idx)
            if source[idx] == ",":
                idx += 1
    if ch == "[":
        idx += 1
        arr: list[Any] = []
        while True:
            idx = _skip_js_ws(source, idx)
            if source[idx] == "]":
                return arr, idx + 1
            val, idx = _parse_react_create_element(source, idx)
            arr.append(val)
            idx = _skip_js_ws(source, idx)
            if source[idx] == ",":
                idx += 1
    ce = re.match(r"(?:[A-Za-z_$][A-Za-z0-9_$]*\.)?createElement\(", source[idx:])
    if ce:
        idx += len(ce.group(0))
        args: list[Any] = []
        while True:
            idx = _skip_js_ws(source, idx)
            if source[idx] == ")":
                tag = args[0] if args else ""
                props = args[1] if len(args) > 1 and isinstance(args[1], dict) else {}
                children = args[2:] if len(args) > 2 else []
                return {"tag": tag, "props": props, "children": children}, idx + 1
            arg, idx = _parse_react_create_element(source, idx)
            args.append(arg)
            idx = _skip_js_ws(source, idx)
            if source[idx] == ",":
                idx += 1
    num = re.match(r"-?\d+(?:\.\d+)?", source[idx:])
    if num:
        raw = num.group(0)
        return (float(raw) if "." in raw else int(raw)), idx + len(raw)
    raise ValueError(f"Unexpected JS token at {idx}: {source[idx : idx + 40]}")


def _react_node_text(node: Any) -> str:
    if node is None:
        return ""
    if isinstance(node, str):
        return node
    if isinstance(node, dict):
        if node.get("tag") == "br":
            return " "
        return "".join(_react_node_text(c) for c in node.get("children", []))
    return str(node)


def _extract_td_drive_links(node: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []

    def walk(cur: Any) -> None:
        if not isinstance(cur, dict):
            return
        if cur.get("tag") == "a":
            href = str(cur.get("props", {}).get("href") or "").strip()
            label = _clean(_react_node_text(cur))
            fid = _extract_drive_file_id(href)
            if href and fid:
                out.append(
                    {
                        "cohort": label or str(_parse_cohort_year_label(label)),
                        "cohort_year": _parse_cohort_year_label(label),
                        "url": href,
                        "file_id": fid,
                    }
                )
            return
        for child in cur.get("children", []):
            walk(child)

    walk(node)
    return out


def fetch_remote_hcmut_index(*, timeout: int = 25) -> dict[str, Any]:
    """Dynamically fetch live HCMUT curriculum index from `hcmut.edu.vn` via strict HTTPS allowlist."""
    html_bytes, _ = _safe_https_fetch(HCMUT_INDEX_URL, timeout=timeout)
    page_html = html_bytes.decode("utf-8", errors="replace")

    home_match = re.search(r'src=["\'](/js/home/home\.[^"\']+\.js[^"\']*)["\']', page_html)
    if home_match is None:
        raise RuntimeError("Could not locate /js/home/home.*.js in HCMUT curriculum page HTML")
    home_js_url = urllib.parse.urljoin("https://hcmut.edu.vn", home_match.group(1))
    home_bytes, _ = _safe_https_fetch(home_js_url, timeout=timeout)
    home_js = home_bytes.decode("utf-8", errors="replace")

    route_idx = home_js.find(HCMUT_ROUTE_PATH)
    if route_idx == -1:
        raise RuntimeError(f"Could not find route {HCMUT_ROUTE_PATH!r} inside {home_js_url}")
    chunk_ids = re.findall(r"\.e\((\d+)\)", home_js[route_idx : route_idx + 400])
    if not chunk_ids:
        raise RuntimeError(f"Could not locate webpack chunk id for route {HCMUT_ROUTE_PATH!r}")

    prefix_match = re.search(r'([A-Za-z0-9_/-]+/)"\s*\+\s*e\s*\+\s*"\."\s*\+\s*\{', home_js)
    chunk_prefix = prefix_match.group(1) if prefix_match else "js/home/"
    if not chunk_prefix.startswith("/"):
        chunk_prefix = "/" + chunk_prefix

    hash_map_start = home_js.find('e+"."+{')
    if hash_map_start == -1:
        raise RuntimeError("Could not locate webpack chunk hash map in HCMUT home bundle")
    brace_open = home_js.find("{", hash_map_start)
    brace_close = home_js.find("}", brace_open)
    chunk_hashes = dict(
        re.findall(r'(\d+)\s*:\s*"([a-f0-9]+)"', home_js[brace_open + 1 : brace_close])
    )

    chosen_id = ""
    chosen_hash = ""
    chunk_js = ""
    chunk_url = ""
    for cid in reversed(chunk_ids):
        chash = chunk_hashes.get(cid)
        if not chash:
            continue
        cand_url = f"https://hcmut.edu.vn{chunk_prefix}{cid}.{chash}.js"
        cand_bytes, _ = _safe_https_fetch(cand_url, timeout=timeout)
        cand_js = cand_bytes.decode("utf-8", errors="replace")
        if "drive.google.com" in cand_js and "tbody" in cand_js:
            chosen_id = cid
            chosen_hash = chash
            chunk_js = cand_js
            chunk_url = cand_url
            break
    if not chunk_js:
        raise RuntimeError(f"None of route chunks {chunk_ids} contained the curriculum tbody table")

    tbody_marker = chunk_js.find('"tbody"')
    if tbody_marker == -1:
        tbody_marker = chunk_js.find("'tbody'")
    ce_start = chunk_js.rfind("createElement(", 0, tbody_marker)
    if ce_start == -1:
        raise RuntimeError("Could not locate createElement('tbody', ...) in curriculum chunk")
    tbody_node, _ = _parse_react_create_element(chunk_js, ce_start)

    rows: list[dict[str, Any]] = []
    current_faculty = ""
    remaining_span = 0
    for tr in tbody_node.get("children", []):
        if not isinstance(tr, dict) or tr.get("tag") != "tr":
            continue
        tds = [c for c in tr.get("children", []) if isinstance(c, dict) and c.get("tag") == "td"]
        if not tds:
            continue
        if remaining_span <= 0:
            fac_td = tds[0]
            current_faculty = _clean(_react_node_text(fac_td))
            remaining_span = int(fac_td.get("props", {}).get("rowSpan") or 1)
            rest = tds[1:]
        else:
            rest = tds
        remaining_span -= 1
        if len(rest) < 4:
            continue
        major = _clean(_react_node_text(rest[0]))
        fac_id = faculty_id_for(current_faculty)
        comb = _extract_td_drive_links(rest[1])
        ctdt = _extract_td_drive_links(rest[2])
        khgd = _extract_td_drive_links(rest[3])

        # Group into per-(major, cohort_year) entries with normalized `file_ids`
        cohorts_grouped: dict[int, dict[str, Any]] = {}
        for kind, links in (("combined", comb), ("ctdt", ctdt), ("khgd", khgd)):
            for item in links:
                c_yr = int(item["cohort_year"])
                rec = cohorts_grouped.setdefault(
                    c_yr,
                    {
                        "faculty_id": fac_id,
                        "faculty": current_faculty,
                        "major": major,
                        "cohort": str(item["cohort"]),
                        "cohort_year": c_yr,
                        "file_ids": {},
                    },
                )
                rec["file_ids"][kind] = str(item["file_id"])

        for c_yr, rec in sorted(cohorts_grouped.items(), key=lambda kv: -kv[0]):
            pid = f"{fac_id}__{slugify(major)}__{c_yr}"
            rec["key"] = pid
            rows.append(rec)

    return {
        "fetched_at": datetime.now(UTC).isoformat(),
        "source_url": HCMUT_INDEX_URL,
        "home_js_url": home_js_url,
        "chunk_id": chosen_id,
        "chunk_hash": chosen_hash,
        "chunk_url": chunk_url,
        "rows": rows,
    }


def _normalize_remote_rows(
    remote_index: dict[str, Any], *, min_cohort: int
) -> list[dict[str, Any]]:
    """Normalize remote index rows from either `fetch_remote_hcmut_index()` or mocked test dicts."""
    out: list[dict[str, Any]] = []
    for raw in remote_index.get("rows", []):
        c_yr = int(raw.get("cohort_year") or 0)
        if c_yr < min_cohort:
            continue
        fac_name = str(raw.get("faculty") or "")
        fac_id = str(raw.get("faculty_id") or faculty_id_for(fac_name))
        maj_name = str(raw.get("major") or "")
        cohort_lbl = str(raw.get("cohort") or str(c_yr))
        fids = {k: str(v) for k, v in (raw.get("file_ids") or {}).items() if v}
        key = str(raw.get("key") or f"{fac_id}__{slugify(maj_name)}__{c_yr}")
        out.append(
            {
                "key": key,
                "faculty_id": fac_id,
                "faculty": fac_name,
                "major": maj_name,
                "cohort": cohort_lbl,
                "cohort_year": c_yr,
                "file_ids": fids,
            }
        )
    return out


def check_hcmut_page_updates(
    *,
    min_cohort: int = 2020,
    overlay: dict[str, Any] | None = None,
    remote_index: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compare live `hcmut.edu.vn` curriculum index against Tier 0 + Tier 3 `source_file_ids`."""
    remote = remote_index if remote_index is not None else fetch_remote_hcmut_index()
    local_idx = load_catalog_index(overlay=overlay)

    known_majors: set[tuple[str, str]] = set()
    local_file_ids: dict[str, dict[str, str]] = {}
    for fac in local_idx.get("faculties", []):
        fid = str(fac["id"])
        for maj in fac.get("majors", []):
            known_majors.add((fid, slugify(str(maj["name"]))))
            for coh in maj.get("cohorts", []):
                pid = str(coh.get("program_id") or "")
                if pid:
                    local_file_ids[pid] = {
                        k: str(v) for k, v in (coh.get("source_file_ids") or {}).items() if v
                    }

    # Include known vector-outlined PDFs so we don't spuriously re-flag unchanged unparseable PDFs,
    # while immediately detecting if HCMUT uploads a new file_id for them.
    known_unparseable_raw: dict[str, Any] = local_idx.get("meta", {}).get("known_unparseable") or {}
    known_unparseable: dict[str, dict[str, str]] = {
        pid: {k: str(v) for k, v in (info.get("file_ids") or {}).items() if v}
        for pid, info in known_unparseable_raw.items()
        if isinstance(info, dict)
    }

    remote_entries = _normalize_remote_rows(remote, min_cohort=min_cohort)
    up_to_date = 0
    updates: list[dict[str, Any]] = []

    for entry in remote_entries:
        key = entry["key"]
        fac_id = entry["faculty_id"]
        maj_slug = slugify(entry["major"])
        remote_fids = entry["file_ids"]

        if key in local_file_ids and local_file_ids[key] == remote_fids:
            up_to_date += 1
            continue
        if (
            key not in local_file_ids
            and key in known_unparseable
            and known_unparseable[key] == remote_fids
        ):
            up_to_date += 1
            continue

        if (fac_id, maj_slug) not in known_majors:
            kind = "new_major"
        elif key not in local_file_ids:
            kind = "new_cohort"
        else:
            kind = "updated_pdf"

        updates.append(
            {
                "key": key,
                "kind": kind,
                "faculty_id": fac_id,
                "faculty": entry["faculty"],
                "major": entry["major"],
                "cohort": entry["cohort"],
                "cohort_year": entry["cohort_year"],
                "file_ids": remote_fids,
            }
        )

    return {
        "checked_at": datetime.now(UTC).isoformat(),
        "source_url": str(remote.get("source_url") or HCMUT_INDEX_URL),
        "chunk_url": str(remote.get("chunk_url") or ""),
        "total_remote_programs": len(remote_entries),
        "up_to_date_count": up_to_date,
        "updates": updates,
    }


def _extract_drive_confirm_url_safe(html_text: str, file_id: str) -> str | None:
    """Parse Google Drive virus-scan confirmation form/token and enforce allowlist."""
    form_match = re.search(
        r'<form[^>]*id=["\']download-form["\'][^>]*action=["\']([^"\']+)["\'][^>]*>(.*?)</form>',
        html_text,
        re.IGNORECASE | re.DOTALL,
    )
    if form_match:
        action = html.unescape(form_match.group(1))
        body = form_match.group(2)
        params: dict[str, str] = {}
        for inp in re.finditer(r"<input\b([^>]+)>", body, re.IGNORECASE):
            attrs = inp.group(1)
            nm = re.search(r'name=["\']([^"\']+)["\']', attrs)
            vm = re.search(r'value=["\']([^"\']*)["\']', attrs)
            if nm:
                params[html.unescape(nm.group(1))] = html.unescape(vm.group(1)) if vm else ""
        params.setdefault("id", file_id)
        params.setdefault("export", "download")
        sep = "&" if "?" in action else "?"
        cand = f"{action}{sep}{urllib.parse.urlencode(params)}"
        return _validate_sync_url(cand)

    confirm_m = re.search(r"confirm=([0-9A-Za-z_-]+)", html_text)
    uuid_m = re.search(r"uuid=([0-9A-Za-z_-]+)", html_text)
    if confirm_m:
        qs: dict[str, str] = {
            "id": file_id,
            "export": "download",
            "confirm": confirm_m.group(1),
        }
        if uuid_m:
            qs["uuid"] = uuid_m.group(1)
        return _validate_sync_url(
            f"https://drive.usercontent.google.com/download?{urllib.parse.urlencode(qs)}"
        )
    return None


def _download_drive_pdf_bytes_safe(
    file_id: str,
    *,
    raw_pdf_cache_dir: Path | None = None,
    timeout: int = 25,
) -> bytes | None:
    """Download a single Drive PDF strictly via `_safe_https_fetch` (disk-cached only if dir given)."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{10,120}", file_id):
        raise ValueError(f"Invalid Google Drive file_id: {file_id!r}")

    cache_path = (raw_pdf_cache_dir / f"{file_id}.pdf") if raw_pdf_cache_dir is not None else None
    if cache_path is not None and cache_path.is_file():
        cached = cache_path.read_bytes()
        if len(cached) >= 16 and b"%PDF-" in cached[:1024]:
            return cached

    urls = (
        f"https://drive.usercontent.google.com/download?id={file_id}&export=download&confirm=t",
        f"https://drive.google.com/uc?export=download&id={file_id}",
    )
    cj = http.cookiejar.CookieJar()
    for url in urls:
        try:
            raw, ctype = _safe_https_fetch(url, timeout=timeout, cookie_jar=cj)
        except (urllib.error.URLError, TimeoutError, OSError):
            continue

        if len(raw) >= 16 and b"%PDF-" in raw[:1024]:
            pdf_start = raw.find(b"%PDF-")
            payload = raw[pdf_start:] if pdf_start > 0 else raw
            if cache_path is not None:
                _atomic_write_bytes(cache_path, payload)
            return payload

        if "html" in ctype.lower() or raw[:200].lstrip().startswith(b"<"):
            html_text = raw.decode("utf-8", errors="replace")
            try:
                confirm_url = _extract_drive_confirm_url_safe(html_text, file_id)
            except ValueError:
                confirm_url = None
            if confirm_url:
                try:
                    raw2, _ = _safe_https_fetch(confirm_url, timeout=timeout, cookie_jar=cj)
                except (urllib.error.URLError, TimeoutError, OSError):
                    continue
                if len(raw2) >= 16 and b"%PDF-" in raw2[:1024]:
                    pdf_start = raw2.find(b"%PDF-")
                    payload = raw2[pdf_start:] if pdf_start > 0 else raw2
                    if cache_path is not None:
                        _atomic_write_bytes(cache_path, payload)
                    return payload
    return None


def fetch_and_ingest_hcmut_updates(
    target_keys: list[str],
    *,
    min_cohort: int = 2020,
    overlay: dict[str, Any] | None = None,
    raw_pdf_cache_dir: Path | None = None,
    max_items: int = 8,
    remote_index: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Selectively download, parse, and merge allowlisted remote HCMUT updates into Tier 3 overlay.

    Never accepts arbitrary user URLs: `target_keys` are matched strictly against the live
    `hcmut.edu.vn` curriculum index and capped at `max_items`.
    """
    remote = remote_index if remote_index is not None else fetch_remote_hcmut_index()
    remote_by_key = {
        entry["key"]: entry for entry in _normalize_remote_rows(remote, min_cohort=min_cohort)
    }

    updated_overlay = empty_overlay() if overlay is None else copy.deepcopy(overlay)
    ingested: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []

    capped_keys = list(dict.fromkeys(str(k).strip() for k in target_keys if str(k).strip()))[
        : max(1, int(max_items))
    ]
    for key in capped_keys:
        entry = remote_by_key.get(key)
        if entry is None:
            skipped.append({"key": key, "reason": "unknown_key_not_in_hcmut_index"})
            continue

        fac_id = entry["faculty_id"]
        fids: dict[str, str] = entry["file_ids"]
        prog_courses: dict[str, dict[str, Any]] = {}
        mandatory_terms: dict[str, int] = {}
        block_quotas: dict[str, dict[str, Any]] = {}
        tracks: list[dict[str, Any]] = []
        tctl_gates: dict[str, int] = {}
        program_code = ""
        total_credits: int | None = None

        if "combined" in fids:
            pdf_bytes = _download_drive_pdf_bytes_safe(
                fids["combined"], raw_pdf_cache_dir=raw_pdf_cache_dir
            )
            if pdf_bytes is None:
                skipped.append({"key": key, "reason": "download_failed"})
                continue
            parsed = parse_curriculum_pdf(
                io.BytesIO(pdf_bytes), hint_kind="combined", faculty_id=fac_id
            )
            if parsed.get("status") != "ok":
                skipped.append({"key": key, "reason": parsed.get("status", "parse_failed")})
                continue
            prog_courses = copy.deepcopy(parsed["courses"])
            mandatory_terms = dict(parsed["mandatory_terms"])
            block_quotas = dict(parsed["block_quotas"])
            tracks = list(parsed["tracks"])
            tctl_gates = dict(parsed["tctl_gates"])
            program_code = str(parsed.get("program_code") or "")
            total_credits = parsed.get("total_credits")
        else:
            if "ctdt" in fids:
                pdf_bytes = _download_drive_pdf_bytes_safe(
                    fids["ctdt"], raw_pdf_cache_dir=raw_pdf_cache_dir
                )
                if pdf_bytes is not None:
                    parsed_c = parse_curriculum_pdf(
                        io.BytesIO(pdf_bytes), hint_kind="ctdt", faculty_id=fac_id
                    )
                    if parsed_c.get("status") == "ok":
                        prog_courses = copy.deepcopy(parsed_c["courses"])
                        mandatory_terms = dict(parsed_c["mandatory_terms"])
                        block_quotas = dict(parsed_c["block_quotas"])
                        tracks = list(parsed_c["tracks"])
                        tctl_gates = dict(parsed_c["tctl_gates"])
                        program_code = str(parsed_c.get("program_code") or "")
                        total_credits = parsed_c.get("total_credits")
            if "khgd" in fids:
                pdf_bytes = _download_drive_pdf_bytes_safe(
                    fids["khgd"], raw_pdf_cache_dir=raw_pdf_cache_dir
                )
                if pdf_bytes is not None:
                    parsed_k = parse_curriculum_pdf(
                        io.BytesIO(pdf_bytes), hint_kind="khgd", faculty_id=fac_id
                    )
                    if parsed_k.get("status") == "ok":
                        if total_credits is None:
                            total_credits = parsed_k.get("total_credits")
                        for c, term in parsed_k["mandatory_terms"].items():
                            prev = mandatory_terms.get(c)
                            if prev is None or term < prev:
                                mandatory_terms[c] = term
                        for c, kinfo in parsed_k["courses"].items():
                            if c not in prog_courses:
                                prog_courses[c] = copy.deepcopy(kinfo)
                            elif kinfo["rules"]:
                                seen_r = {(r[0], r[1]) for r in prog_courses[c]["rules"]}
                                for r in kinfo["rules"]:
                                    if (r[0], r[1]) not in seen_r:
                                        seen_r.add((r[0], r[1]))
                                        prog_courses[c]["rules"].append(r)

        if not prog_courses:
            skipped.append({"key": key, "reason": "no_courses_extracted"})
            continue

        compact_courses: dict[str, dict[str, Any]] = {}
        new_base_courses: dict[str, dict[str, Any]] = {}
        for code_u, info in sorted(prog_courses.items()):
            name_v = _clean(info["name"]) or code_u
            cred_v = (
                0 if code_u.startswith(("PE", "MI", "SA", "SK", "ENG_")) else int(info["credits"])
            )
            cat_v = str(info["cat"])
            flags = _course_flags(name_v, cred_v, cat_v)
            new_base_courses[code_u] = {
                "name": name_v,
                "credits": cred_v,
                "cat": cat_v,
                "lab": flags["lab"],
                "proj": flags["proj"],
                "intern": flags["intern"],
                "cap": flags["cap"],
            }
            m_term = mandatory_terms.get(code_u)
            compact_courses[code_u] = {
                "g": info.get("groups", []),
                "cat": cat_v,
                "m": bool(info.get("mandatory", m_term is not None)),
                "t": m_term,
                "r": info.get("rules", []),
            }

        prog_obj = {
            "id": key,
            "faculty_id": fac_id,
            "faculty": entry["faculty"],
            "major": entry["major"],
            "cohort": entry["cohort"],
            "cohort_year": entry["cohort_year"],
            "program_code": program_code,
            "total_credits": total_credits or 132,
            "primary_prefixes": _infer_primary_prefixes(compact_courses, fac_id),
            "block_quotas": block_quotas,
            "tracks": tracks,
            "tctl_gates": tctl_gates,
            "courses": compact_courses,
        }
        updated_overlay = merge_program_into_overlay(
            updated_overlay, prog_obj, new_base_courses, fids
        )
        ingested.append(
            {
                "key": key,
                "faculty": entry["faculty"],
                "major": entry["major"],
                "cohort": entry["cohort"],
                "courses_count": len(compact_courses),
            }
        )

    new_meta = load_catalog_index(overlay=updated_overlay)["meta"]
    return updated_overlay, {
        "ingested": ingested,
        "skipped": skipped,
        "meta": new_meta,
    }

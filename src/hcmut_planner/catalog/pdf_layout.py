"""PDF text, table-layout and curriculum block parsing (Layer 2)."""

from __future__ import annotations

import io
import re
import unicodedata
from collections import defaultdict
from pathlib import Path
from typing import Any

import pdfplumber

from ..domain.text import fold_vi
from .course_categories import (
    _COURSE_CODE_RE,
    _has_math_heading_cue,
    _is_intrinsic_zero_credit_code,
    classify_canonical_category,
    slugify,
)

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

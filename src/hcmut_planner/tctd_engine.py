"""Unified Free Elective (TCTD) Rule Engine, Progress Auditor, and Recommender.

Deep module acting as the Single Source of Truth for HCMUT QĐ 2928, HĐHV HK222 (QLCN),
HK223 (EN1003), and HK251 (GE1013 / IM3051 / CI3289) free-elective rules across all 13 faculties.
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from functools import lru_cache
from importlib.resources import files
from itertools import combinations
from typing import Any
from unicodedata import combining, normalize

TCTD_EXACT_CODE_RE = re.compile(r"^[A-Z]{2}\d{4}$")

# 7 general management B.2.3 courses strictly disallowed as outside-CTĐT free electives
# (IM1021 is handled separately under whole-school exemption rules).
TCTD_B23_STRICT_DISALLOWED_CODES: frozenset[str] = frozenset(
    {"IM1013", "IM1023", "IM1025", "IM1027", "IM1031", "IM3001", "ME1019"}
)

TCTD_DISALLOWED_CODE_PREFIXES: frozenset[str] = frozenset({"LA", "PE", "MI", "SP", "SA"})
TCTD_DISALLOWED_LEVEL1_PREFIXES: frozenset[str] = frozenset({"MT", "PH"})

TCTD_INTRO_ORIENTATION_PHRASES: tuple[str, ...] = (
    "nhap mon ve ky thuat",
    "nhap mon ky thuat",
    "nhap mon dien toan",
    "nhap mon nganh",
    "gioi thieu nganh",
)

TCTD_GRAD_NAME_KEYWORDS: tuple[str, ...] = (
    "thuc tap tot nghiep",
    "do an chuyen nganh",
    "luan van tot nghiep",
    "do an tot nghiep",
    "khoa luan tot nghiep",
)

TCTD_FACULTY_LABELS: dict[str, str] = {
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

_ELIGIBLE_IM_NOTE = "Ngoài CTĐT (TCTD) — môn QLCN (IM*) được chấp nhận toàn trường (HĐHV HK222) cho SV ngoài Khoa QLCN."
_ELIGIBLE_OTHER_NOTE = (
    "Ngoài CTĐT (TCTD) — cần trùng <50%, kiểm tra danh sách loại trừ BKeL & duyệt CVHT/Khoa."
)
_CAUTION_FOUNDATION_NOTE = "Ngoài CTĐT (CSN khoa khác) — thường không tính TCTD theo quy chế, kiểm tra BKeL & duyệt CVHT trước."

_GRADE_PASS_LETTERS: frozenset[str] = frozenset(
    {"A+", "A", "A-", "B+", "B", "B-", "C+", "C", "C-", "D+", "D", "DT", "M", "MT"}
)


def _fold_vi(text: str) -> str:
    """Accent-insensitive lowercase folding for Vietnamese text matching."""
    decomposed = normalize("NFKD", (text or "").casefold()).replace("đ", "d")
    return " ".join("".join(ch for ch in decomposed if not combining(ch)).split())


def _slugify(text: str) -> str:
    folded = _fold_vi(text)
    return re.sub(r"[^a-z0-9]+", "_", folded).strip("_")


def is_qlcn_program(program_id: str) -> bool:
    """Return True if ``program_id`` (or faculty label) identifies Khoa Quản lý Công nghiệp."""
    raw = (program_id or "").strip()
    if not raw:
        return False
    low = raw.lower()
    if low == "im" or low.startswith(("im__", "qlcn__", "qlcn_")):
        return True
    slug = _slugify(raw)
    return "qlcn" in slug or "quan_ly_cong_nghiep" in slug


def infer_faculty_id(program_id: str, faculty_name: str = "") -> str:
    """Infer short canonical HCMUT faculty_id (e.g. 'cse', 'im', 'ge', 'xd') from program metadata."""
    if is_qlcn_program(program_id) or is_qlcn_program(faculty_name):
        return "im"
    raw = (program_id or "").strip().lower()
    if "__" in raw:
        head = raw.split("__", 1)[0].strip()
        if re.fullmatch(r"[a-z]{2,4}", head):
            return head
    if re.fullmatch(r"[a-z]{2,4}", raw):
        return raw
    slug = _slugify(f"{program_id} {faculty_name}")
    if "dia_chat" in slug or "dau_khi" in slug:
        return "ge"
    if "xay_dung" in slug or "kien_truc" in slug:
        return "xd"
    if "hoa_hoc" in slug or "thuc_pham" in slug or "sinh_hoc" in slug:
        return "ch"
    if "co_khi" in slug or "det_may" in slug:
        return "ck"
    if "moi_truong" in slug or "tai_nguyen" in slug:
        return "mt"
    if "may_tinh" in slug:
        return "cse"
    if "dien" in slug or "vi_mach" in slug:
        return "ee"
    return ""


@lru_cache(maxsize=1)
def load_tctd_curated() -> dict[str, Any]:
    """Load packaged curated HCMUT TCTD rules, conflict pairs, and community metadata."""
    raw = files("hcmut_planner").joinpath("tctd_curated.json").read_text(encoding="utf-8")
    data = json.loads(raw)
    return data if isinstance(data, dict) else {}


def _conflict_map(curated: Mapping[str, Any]) -> dict[str, list[tuple[str, str]]]:
    out: dict[str, list[tuple[str, str]]] = {}
    for entry in curated.get("conflict_pairs") or ():
        if not isinstance(entry, Mapping):
            continue
        raw_codes = [
            str(c).strip().upper()
            for c in (entry.get("codes") or ())
            if isinstance(c, str) and c.strip()
        ]
        reason = str(entry.get("reason") or "Trùng nội dung học phần.").strip()
        for code in raw_codes:
            others = [o for o in raw_codes if o != code]
            if not others:
                continue
            bucket = out.setdefault(code, [])
            for other in others:
                bucket.append((other, reason))
    return out


def get_tctd_conflict_pairs() -> tuple[tuple[str, str], ...]:
    """Return canonical uppercase 2-tuples of mutually conflicting TCTD course codes."""
    curated = load_tctd_curated()
    seen: set[tuple[str, str]] = set()
    pairs: list[tuple[str, str]] = []
    for entry in curated.get("conflict_pairs") or ():
        if not isinstance(entry, Mapping):
            continue
        raw_codes = sorted(
            {
                str(c).strip().upper()
                for c in (entry.get("codes") or ())
                if isinstance(c, str) and c.strip()
            }
        )
        for a, b in combinations(raw_codes, 2):
            pair = (a, b)
            if pair not in seen:
                seen.add(pair)
                pairs.append(pair)
    return tuple(pairs)


@dataclass(frozen=True, slots=True)
class TctdStudentContext:
    """Immutable student context snapshot for pure TCTD eligibility and ranking."""

    program_id: str = ""
    faculty_name: str = ""
    primary_prefixes: frozenset[str] = frozenset()
    ctdt_codes: frozenset[str] = frozenset()
    taken_codes: frozenset[str] = frozenset()
    effective_passed_codes: frozenset[str] = frozenset()
    b23_done: bool = False
    projected_tctl: int | None = None
    free_elective_quota: int = 0
    free_elective_remaining: int | None = None
    free_elective_satisfied: bool = False
    rank_mode: str = "balanced"

    @property
    def faculty_id(self) -> str:
        return infer_faculty_id(self.program_id, self.faculty_name)

    @property
    def is_qlcn_student(self) -> bool:
        return self.faculty_id == "im" or is_qlcn_program(self.program_id)


@dataclass(frozen=True, slots=True)
class TctdVerdict:
    """Single-source-of-truth eligibility assessment for a candidate TCTD course."""

    code: str
    eligible: bool
    eligibility_kind: (
        str  # exempt | qlcn | major_elective | caution_foundation | conflict | blocked
    )
    tctd_status: str  # needs_approval | warning
    severity: str  # info | warning
    note: str
    conflict_with: str = ""
    gate_warning: str = ""
    recommended_group: str = ""
    effective_home_category: str = ""


def _infer_fallback_home_cat(code: str, folded_name: str) -> str:
    if code.startswith(("PE", "MI", "SA", "ENG_")):
        return "grad_condition"
    if code.startswith("LA"):
        return "foreign_lang"
    if code.startswith("SP"):
        return "political_law"
    if code.startswith(("MT1", "PH1")):
        return "math_science"
    if any(k in folded_name for k in TCTD_GRAD_NAME_KEYWORDS):
        return "graduation"
    if any(p in folded_name for p in TCTD_INTRO_ORIENTATION_PHRASES):
        return "intro"
    return ""


def _compute_gate_warning(
    upper: str,
    curated_meta: Mapping[str, Any] | None,
    ctx: TctdStudentContext,
) -> str:
    """Return short gate cue if student's projected TCTL or prerequisites are not yet met."""
    parts: list[str] = []
    if ctx.projected_tctl is not None:
        if re.fullmatch(r"[A-Z]{2}4\d{3}", upper) and ctx.projected_tctl < 85:
            parts.append("Cần ≥85 TCTL")
        elif re.fullmatch(r"[A-Z]{2}3\d{3}", upper) and ctx.projected_tctl < 55:
            parts.append("Cần ≥55 TCTL")

    if curated_meta and (ctx.projected_tctl is not None or ctx.effective_passed_codes):
        known_prereqs = [
            str(c).strip().upper()
            for c in (curated_meta.get("known_prereqs") or ())
            if isinstance(c, str) and c.strip()
        ]
        missing = [req for req in known_prereqs if req not in ctx.effective_passed_codes]
        if missing:
            parts.append(f"Cần {', '.join(missing[:2])}")
    return " · ".join(parts)


def evaluate_tctd_eligibility(
    code: str,
    name: str,
    credits: int,
    home_cat: str,
    *,
    ctx: TctdStudentContext | None = None,
    canonical_category: str = "",
    strict_b23_block: bool = True,
) -> TctdVerdict:
    """Evaluate HCMUT 10-step TCTD eligibility (QĐ 2928 + HK222/HK223/HK251)."""
    st = ctx or TctdStudentContext()
    curated = load_tctd_curated()
    upper = (code or "").strip().upper()
    nf = _fold_vi(name or "")
    cat_overrides: Mapping[str, Any] = curated.get("catalog_category_overrides") or {}
    eff_home = str(cat_overrides.get(upper) or home_cat or "").strip().lower()
    if not eff_home:
        eff_home = _infer_fallback_home_cat(upper, nf)
    eff_canonical = (canonical_category or "").strip().lower()

    curated_courses: Mapping[str, Any] = curated.get("courses") or {}
    curated_meta: Mapping[str, Any] | None = (
        curated_courses.get(upper) if isinstance(curated_courses.get(upper), Mapping) else None
    )
    gate_warn = _compute_gate_warning(upper, curated_meta, st)

    # Check pairwise overlap conflicts against taken courses (passed + active + d1 + selected)
    cmap = _conflict_map(curated)
    conflict_with = ""
    conflict_reason = ""
    for other_code, c_reason in cmap.get(upper, ()):
        if other_code in st.taken_codes:
            conflict_with = other_code
            conflict_reason = c_reason
            break

    def _blocked(msg: str) -> TctdVerdict:
        return TctdVerdict(
            code=upper,
            eligible=False,
            eligibility_kind="blocked",
            tctd_status="warning",
            severity="warning",
            note=msg,
            conflict_with=conflict_with,
            gate_warning=gate_warn,
            recommended_group="",
            effective_home_category=eff_home,
        )

    # Step 1: Zero-credit / PE / Defense / Grad conditions / Foreign lang / Political / Graduation
    if (
        credits <= 0
        or upper.startswith(("ENG_", "SA", "PE", "MI"))
        or eff_home in {"pe", "defense", "pe_defense", "grad_condition"}
        or eff_canonical in {"pe", "defense", "pe_defense", "grad_condition"}
    ):
        return _blocked(
            "Không hợp lệ TCTD (QĐ 2928): môn 0 TC, GDTC, GDQP hoặc điều kiện tốt nghiệp."
        )
    if upper.startswith("LA") or eff_home == "foreign_lang" or eff_canonical == "foreign_lang":
        return _blocked(
            "Không hợp lệ TCTD (QĐ 2928): học phần Ngoại ngữ không tính vào khối Tự chọn tự do."
        )
    if upper.startswith("SP") or eff_home == "political_law" or eff_canonical == "political_law":
        return _blocked(
            "Không hợp lệ TCTD (QĐ 2928): môn Lý luận chính trị / Pháp luật đại cương không tính TCTD."
        )
    if (
        eff_home in {"graduation", "project"}
        or eff_canonical in {"graduation", "project"}
        or any(k in nf for k in TCTD_GRAD_NAME_KEYWORDS)
    ):
        return _blocked(
            "Không hợp lệ TCTD (QĐ 2928): học phần Thực tập / Đồ án / Luận văn tốt nghiệp không tính TCTD."
        )

    # Step 2: Term-specific disallowed overrides (EN1003 HK223, IM3051 HK251) & soft_skills_env
    disallowed_map: Mapping[str, Any] = curated.get("disallowed_overrides") or {}
    if upper in disallowed_map and isinstance(disallowed_map[upper], Mapping):
        return _blocked(str(disallowed_map[upper].get("reason") or "Không hợp lệ TCTD (QĐ 2928)."))
    if eff_home == "soft_skills_env" or eff_canonical == "soft_skills_env":
        return _blocked(
            "Không hợp lệ TCTD (QĐ 2928): môn Kỹ năng mềm / Môi trường thuộc khối đại cương, không tính TCTD."
        )

    # Step 3 & 4: Verified whole-school exemptions (IM1021, GE1013)
    exempt_map: Mapping[str, Any] = curated.get("exempt_whole_school") or {}
    if upper in exempt_map and isinstance(exempt_map[upper], Mapping):
        ex = exempt_map[upper]
        excl_facs = {str(f).strip().lower() for f in (ex.get("excluded_faculties") or ())}
        if st.faculty_id and st.faculty_id in excl_facs:
            if upper.startswith("IM") and st.is_qlcn_student:
                return _blocked(
                    "Không hợp lệ TCTD (QĐ 2928): sinh viên Khoa QLCN không dùng môn IM* cùng khoa để tính TCTD ngoài ngành."
                )
            return _blocked(
                f"Không hợp lệ TCTD (QĐ 2928): {upper} nằm trong chương trình/khoa của bạn, không tính TCTD ngoài ngành."
            )
        excl_ctdt = {str(c).strip().upper() for c in (ex.get("excluded_if_ctdt_has") or ())}
        overlap_ctdt = sorted(excl_ctdt & st.ctdt_codes)
        if overlap_ctdt:
            return _blocked(
                f"Không hợp lệ TCTD (QĐ 2928): trùng với học phần {', '.join(overlap_ctdt)} đã có trong CTĐT ngành của bạn."
            )
        if conflict_with:
            return TctdVerdict(
                code=upper,
                eligible=False,
                eligibility_kind="conflict",
                tctd_status="warning",
                severity="warning",
                note=f"Cảnh báo trùng TCTD: {conflict_reason} (đã có {conflict_with}).",
                conflict_with=conflict_with,
                gate_warning=gate_warn,
                recommended_group="",
                effective_home_category=eff_home,
            )
        rec_grp = "qlcn_im" if (upper.startswith("IM") and not st.is_qlcn_student) else "exempt"
        note = str(ex.get("note") or _ELIGIBLE_OTHER_NOTE)
        if st.free_elective_satisfied:
            note = (
                "Đã đủ định mức TCTD — môn học thêm chỉ thay môn tự chọn điểm thấp trong nhóm "
                "(không cộng dồn vô hạn vào ĐTBTLN)."
            )
        return TctdVerdict(
            code=upper,
            eligible=True,
            eligibility_kind="exempt",
            tctd_status="needs_approval",
            severity="info",
            note=note,
            conflict_with="",
            gate_warning=gate_warn,
            recommended_group=rec_grp,
            effective_home_category=eff_home,
        )

    # Step 5: Strict B.2.3 general management courses (7 codes)
    if upper in TCTD_B23_STRICT_DISALLOWED_CODES and strict_b23_block:
        return _blocked(
            "Không hợp lệ TCTD (QĐ 2928): thuộc nhóm quản lý đại cương B.2.3 "
            "(chọn theo khối B.2.3, không dùng bổ sung TCTD)."
        )

    # Step 6 & 7: Math / Basic Sciences & Intro / Orientation courses
    if (
        (upper[:2] in TCTD_DISALLOWED_LEVEL1_PREFIXES and (len(upper) < 3 or upper[2] == "1"))
        or eff_home == "math_science"
        or eff_canonical == "math_science"
    ):
        return _blocked(
            "Không hợp lệ TCTD (QĐ 2928): môn Toán / Khoa học tự nhiên đại cương không tính TCTD."
        )
    if (
        eff_home == "intro"
        or eff_canonical == "intro"
        or any(p in nf for p in TCTD_INTRO_ORIENTATION_PHRASES)
        or ("nhap mon" in nf and bool(re.fullmatch(r"[A-Z]{2}1\d{3}", upper)))
    ):
        return _blocked(
            "Không hợp lệ TCTD (QĐ 2928): học phần Nhập môn / Giới thiệu ngành không tính TCTD."
        )

    # Step 8: QLCN students cannot use IM* courses as outside-CTĐT TCTD
    if st.is_qlcn_student and upper.startswith("IM"):
        return _blocked(
            "Không hợp lệ TCTD (QĐ 2928): sinh viên Khoa QLCN không dùng môn IM* cùng khoa để tính TCTD ngoài ngành."
        )

    # Pairwise conflict check for non-exempt courses (e.g. CI3289 vs IM1021, IM1033 vs IM1011)
    if conflict_with:
        return TctdVerdict(
            code=upper,
            eligible=False,
            eligibility_kind="conflict",
            tctd_status="warning",
            severity="warning",
            note=f"Cảnh báo trùng TCTD: {conflict_reason} (đã có {conflict_with}).",
            conflict_with=conflict_with,
            gate_warning=gate_warn,
            recommended_group="",
            effective_home_category=eff_home,
        )

    # Step 9: QLCN IM* courses (foundation or major) for non-QLCN students (HĐHV HK222)
    if upper.startswith("IM") and not st.is_qlcn_student:
        note = (
            "Đã đủ định mức TCTD — môn học thêm chỉ thay môn tự chọn điểm thấp trong nhóm "
            "(không cộng dồn vô hạn vào ĐTBTLN)."
            if st.free_elective_satisfied
            else _ELIGIBLE_IM_NOTE
        )
        return TctdVerdict(
            code=upper,
            eligible=True,
            eligibility_kind="qlcn",
            tctd_status="needs_approval",
            severity="info",
            note=note,
            gate_warning=gate_warn,
            recommended_group="qlcn_im",
            effective_home_category=eff_home,
        )

    # Step 10a: Non-QLCN major_foundation from another faculty (caution, hidden from Recommended tab)
    if eff_home == "major_foundation":
        note = (
            "Đã đủ định mức TCTD — môn học thêm chỉ thay môn tự chọn điểm thấp trong nhóm."
            if st.free_elective_satisfied
            else _CAUTION_FOUNDATION_NOTE
        )
        return TctdVerdict(
            code=upper,
            eligible=True,
            eligibility_kind="caution_foundation",
            tctd_status="needs_approval",
            severity="info",
            note=note,
            gate_warning=gate_warn,
            recommended_group="",
            effective_home_category=eff_home,
        )

    # Step 10b: Major elective / specialized courses from other faculties
    rec_grp = (
        "featured" if (curated_meta is not None and curated_meta.get("tier") == "featured") else ""
    )
    note = (
        "Đã đủ định mức TCTD — môn học thêm chỉ thay môn tự chọn điểm thấp trong nhóm "
        "(không cộng dồn vô hạn vào ĐTBTLN)."
        if st.free_elective_satisfied
        else _ELIGIBLE_OTHER_NOTE
    )
    return TctdVerdict(
        code=upper,
        eligible=True,
        eligibility_kind="major_elective",
        tctd_status="needs_approval",
        severity="info",
        note=note,
        gate_warning=gate_warn,
        recommended_group=rec_grp,
        effective_home_category=eff_home,
    )


def _is_grade_passed(grade_obj: Any) -> bool:
    """Return True if a WorkspaceGrade (or dict) represents a passed course."""
    if isinstance(grade_obj, Mapping):
        letter = str(grade_obj.get("letter") or "").strip().upper()
        score = grade_obj.get("score")
    else:
        letter = str(getattr(grade_obj, "letter", "") or "").strip().upper()
        score = getattr(grade_obj, "score", None)
    if letter in _GRADE_PASS_LETTERS:
        return True
    if letter in {"F", "RT", "VT", "CT", "CH", "I", "W"}:
        return False
    if isinstance(score, (int, float)):
        return float(score) >= 4.0
    return False


def audit_tctd_progress(
    *,
    block_quotas: Mapping[str, int],
    courses_by_code: Mapping[str, Any],
    grades: Iterable[Any],
    active_codes: Iterable[str],
    d1_codes: Iterable[str],
    shared_courses: Mapping[str, Mapping[str, Any]],
    program_enrichment: Mapping[str, Any] | None = None,
    program_id: str = "",
    faculty_name: str = "",
    primary_prefixes: Iterable[str] = (),
    b23_done: bool = False,
    projected_tctl: int | None = None,
    assume_current_term_passed: bool = True,
    has_open_major_electives: bool = False,
    planned_extra_codes: Iterable[str] = (),
) -> dict[str, Any]:
    """Audit real HCMUT TCTD credits across outside-CTĐT grades, active, D1, and major overflow."""
    fe_quota = max(0, int(block_quotas.get("free_elective", 0) or 0))
    me_quota = max(0, int(block_quotas.get("major_elective", 0) or 0))

    enr_courses: Mapping[str, Any] = (
        program_enrichment.get("courses") or {} if isinstance(program_enrichment, Mapping) else {}
    )
    ctdt_codes: set[str] = {str(c).strip().upper() for c in enr_courses if str(c).strip()}
    for code, c_obj in courses_by_code.items():
        if not getattr(c_obj, "outside_ctdt", False) and (
            getattr(c_obj, "canonical_category", "") != "free_elective"
        ):
            ctdt_codes.add(code.strip().upper())

    grade_map: dict[str, Any] = {}
    earned_all: set[str] = set()
    for g in grades:
        g_code = (
            str(g.get("code") if isinstance(g, Mapping) else getattr(g, "code", "")).strip().upper()
        )
        if not g_code:
            continue
        if _is_grade_passed(g):
            earned_all.add(g_code)
            grade_map[g_code] = g

    active_all = {str(c).strip().upper() for c in active_codes if str(c).strip()} - earned_all
    d1_all = {str(c).strip().upper() for c in d1_codes if str(c).strip()} - earned_all - active_all
    planned_all = (
        {str(c).strip().upper() for c in planned_extra_codes if str(c).strip()}
        - earned_all
        - active_all
        - d1_all
    )

    taken_all = earned_all | active_all | d1_all
    eff_passed = earned_all | (active_all if assume_current_term_passed else set())

    base_ctx = TctdStudentContext(
        program_id=program_id,
        faculty_name=faculty_name,
        primary_prefixes=frozenset(p.strip().upper() for p in primary_prefixes if p),
        ctdt_codes=frozenset(ctdt_codes),
        taken_codes=frozenset(),  # self-conflict ignored during historical audit
        effective_passed_codes=frozenset(eff_passed),
        b23_done=b23_done,
        projected_tctl=projected_tctl,
        free_elective_quota=fe_quota,
    )

    def _course_info(code: str) -> tuple[str, int, str, bool]:
        c_obj = courses_by_code.get(code)
        sh = shared_courses.get(code) or {}
        g_obj = grade_map.get(code)
        g_name = (
            (
                str(g_obj.get("name") or "")
                if isinstance(g_obj, Mapping)
                else str(getattr(g_obj, "name", "") or "")
            )
            if g_obj is not None
            else ""
        )
        g_cr = (
            (
                int(g_obj.get("credits") or 0)
                if isinstance(g_obj, Mapping)
                else int(getattr(g_obj, "credits", 0) or 0)
            )
            if g_obj is not None
            else 0
        )

        name = (
            (getattr(c_obj, "name", "") if c_obj is not None else "")
            or str(sh.get("name") or "")
            or g_name
            or code
        )
        credits = (
            (int(getattr(c_obj, "credits", 0) or 0) if c_obj is not None else 0)
            or g_cr
            or int(sh.get("credits", 0) or 0)
        )
        home_cat = str(sh.get("cat") or "").strip().lower()
        is_explicit_fe = bool(
            c_obj is not None and getattr(c_obj, "canonical_category", "") == "free_elective"
        )
        return name, credits, home_cat, is_explicit_fe

    counted_courses: list[dict[str, Any]] = []
    ineligible_outside_courses: list[dict[str, Any]] = []
    earned_direct = 0
    active_direct = 0
    d1_direct = 0
    planned_credits = 0

    def _inspect_bucket(codes_bucket: set[str], source_label: str) -> int:
        total_cr = 0
        for code in sorted(codes_bucket):
            c_obj = courses_by_code.get(code)
            in_ctdt = code in ctdt_codes
            is_outside = bool(getattr(c_obj, "outside_ctdt", False)) or (not in_ctdt)
            is_explicit_fe = bool(
                c_obj is not None and getattr(c_obj, "canonical_category", "") == "free_elective"
            )
            if not is_outside and not is_explicit_fe:
                continue
            name, credits, home_cat, _ = _course_info(code)
            if credits <= 0:
                continue
            # Foreign language LA* outside CTĐT belongs to foreign_lang, not TCTD
            if code.startswith("LA"):
                continue
            if is_explicit_fe and not is_outside:
                total_cr += credits
                counted_courses.append(
                    {
                        "code": code,
                        "name": name,
                        "credits": credits,
                        "source": source_label,
                        "note": "Khối Tự chọn tự do trong CTĐT",
                    }
                )
                continue
            verdict = evaluate_tctd_eligibility(
                code,
                name,
                credits,
                home_cat,
                ctx=base_ctx,
            )
            if verdict.eligible:
                total_cr += credits
                counted_courses.append(
                    {
                        "code": code,
                        "name": name,
                        "credits": credits,
                        "source": source_label,
                        "note": verdict.note,
                    }
                )
            else:
                ineligible_outside_courses.append(
                    {
                        "code": code,
                        "name": name,
                        "credits": credits,
                        "source": source_label,
                        "reason": verdict.note,
                    }
                )
        return total_cr

    earned_direct = _inspect_bucket(earned_all, "grade")
    active_direct = _inspect_bucket(active_all, "active")
    d1_direct = _inspect_bucket(d1_all, "d1")
    planned_credits = _inspect_bucket(planned_all, "plan")

    # Major-elective overflow (Step 9 of HCMUT TCTD rules)
    earned_overflow = 0
    active_overflow = 0
    d1_overflow = 0
    if me_quota > 0:

        def _me_credits(bucket: set[str]) -> tuple[int, list[str]]:
            cr_sum = 0
            codes_used: list[str] = []
            for code in sorted(bucket):
                c_obj = courses_by_code.get(code)
                if c_obj is None:
                    continue
                if getattr(c_obj, "outside_ctdt", False):
                    continue
                if getattr(c_obj, "canonical_category", "") != "major_elective":
                    continue
                cr = int(getattr(c_obj, "credits", 0) or 0)
                if cr > 0:
                    cr_sum += cr
                    codes_used.append(code)
            return cr_sum, codes_used

        me_earned, me_earned_codes = _me_credits(earned_all)
        me_active, _ = _me_credits(active_all)
        me_d1, _ = _me_credits(d1_all)

        earned_overflow = max(0, me_earned - me_quota)
        eff_me_after_active = me_earned + (me_active if assume_current_term_passed else 0)
        active_overflow = max(0, eff_me_after_active - me_quota) - earned_overflow
        eff_me_after_d1 = eff_me_after_active + me_d1
        d1_overflow = max(0, eff_me_after_d1 - me_quota) - earned_overflow - active_overflow

        if earned_overflow > 0:
            counted_courses.append(
                {
                    "code": "TCCN+",
                    "name": f"Tràn Tự chọn chuyên ngành ({len(me_earned_codes)} môn đạt)",
                    "credits": earned_overflow,
                    "source": "overflow",
                    "note": f"Học vượt định mức TCCN ({me_earned}/{me_quota} TC) tự tràn sang TCTD.",
                }
            )
        if active_overflow + d1_overflow > 0:
            counted_courses.append(
                {
                    "code": "TCCN+*",
                    "name": "Tràn Tự chọn chuyên ngành (đang học / Đ1)",
                    "credits": active_overflow + d1_overflow,
                    "source": "overflow_pending",
                    "note": "Dự kiến tràn sang TCTD sau khi hoàn thành các môn TCCN đang học / Đ1.",
                }
            )

    eff_active = (active_direct + active_overflow) if assume_current_term_passed else 0
    eff_d1 = d1_direct + d1_overflow
    eff_earned = earned_direct + earned_overflow
    effective_done = eff_earned + eff_active + eff_d1
    remaining = max(0, fe_quota - effective_done) if fe_quota > 0 else 0

    if fe_quota <= 0:
        status = "not_required"
    elif remaining == 0:
        status = "satisfied"
    elif remaining <= 4:
        status = "almost_done"
    else:
        status = "needs_plan"

    # Build actionable credit-fit combo blueprints when credits are still needed
    combos: list[dict[str, Any]] = []
    if remaining > 0:
        is_qlcn = base_ctx.is_qlcn_student
        cnt_3 = math.ceil(remaining / 3)
        surplus_3 = cnt_3 * 3 - remaining
        combos.append(
            {
                "id": "exact_3tc",
                "title": f"{cnt_3} môn 3 TC ({'vừa khít' if surplus_3 == 0 else f'dư +{surplus_3} TC'})",
                "credits_plan": cnt_3 * 3,
                "surplus": surplus_3,
                "risk_level": "low",
                "action": "filter_3tc",
                "hint": (
                    "Ưu tiên TCCN khoa khác 3 TC — gọn tín chỉ, tránh dư TC."
                    if is_qlcn
                    else "Ưu tiên QLCN / đặc cách 3 TC — vừa khít định mức, nhẹ tải."
                ),
            }
        )

        if has_open_major_electives or me_quota > 0:
            combos.append(
                {
                    "id": "major_overflow",
                    "title": f"Học vượt {cnt_3} môn TCCN ngành",
                    "credits_plan": cnt_3 * 3,
                    "surplus": surplus_3,
                    "risk_level": "zero",
                    "action": "filter_major_elective",
                    "hint": "An toàn 100%, không lo loại trừ — lọc thẳng môn TCCN đang mở của ngành.",
                }
            )

        ge_ctx = TctdStudentContext(
            program_id=program_id,
            faculty_name=faculty_name,
            primary_prefixes=base_ctx.primary_prefixes,
            ctdt_codes=base_ctx.ctdt_codes,
            taken_codes=frozenset(taken_all),
            effective_passed_codes=base_ctx.effective_passed_codes,
            b23_done=b23_done,
            projected_tctl=projected_tctl,
            free_elective_quota=fe_quota,
            free_elective_remaining=remaining,
        )
        ge_verdict = evaluate_tctd_eligibility(
            "GE1013", "Khoa học trái đất", 4, "math_science", ctx=ge_ctx
        )
        if ge_verdict.eligible and "GE1013" not in taken_all and remaining >= 3:
            rest_3 = math.ceil(max(0, remaining - 4) / 3)
            total_ge = 4 + rest_3 * 3
            surplus_ge = total_ge - remaining
            combos.append(
                {
                    "id": "earth_science_mix",
                    "title": (
                        f"GE1013 (4 TC) + {rest_3} môn 3 TC" if rest_3 > 0 else "GE1013 (4 TC)"
                    ),
                    "credits_plan": total_ge,
                    "surplus": surplus_ge,
                    "risk_level": "medium",
                    "action": "focus_ge1013",
                    "hint": (
                        f"Khớp đúng {remaining} TC · lưu ý có thực địa 3N2Đ (có phí)."
                        if surplus_ge == 0
                        else f"Tổng {total_ge} TC (dư +{surplus_ge} TC) · thực địa 3N2Đ có phí."
                    ),
                }
            )

    return {
        "quota": fe_quota,
        "done": effective_done,
        "remaining": remaining,
        "status": status,
        "tuition_flat_limit": 18,
        "breakdown": {
            "earned_direct": earned_direct,
            "earned_overflow": earned_overflow,
            "earned_total": eff_earned,
            "active": eff_active,
            "d1": eff_d1,
            "planned": planned_credits,
            "effective_done": effective_done,
        },
        "counted_courses": counted_courses,
        "ineligible_outside_courses": ineligible_outside_courses,
        "combos": combos,
    }


def _dedupe_fit_tags(
    tags: list[str],
    *,
    eligibility_kind: str,
    credits: int,
    gate_warning: str,
) -> list[str]:
    """Keep at most 2 concise, non-redundant micro-tags (omit tokens already in badge/credits)."""
    redundant: set[str] = {f"{credits} tc"}
    if eligibility_kind == "qlcn":
        redundant.add("qlcn")
    if eligibility_kind == "exempt":
        redundant.update({"đặc cách", "dac cach"})
    if gate_warning:
        redundant.add(gate_warning.casefold())

    out: list[str] = []
    for raw in tags:
        t = str(raw).strip()
        if not t:
            continue
        if t.casefold() in redundant:
            continue
        if t not in out:
            out.append(t)
        if len(out) >= 2:
            break
    return out


def _score_tctd_candidate(
    *,
    credits: int,
    verdict: TctdVerdict,
    curated_meta: Mapping[str, Any] | None,
    ctx: TctdStudentContext,
    schedule_fits: bool | None = None,
) -> tuple[int, list[str], str]:
    """Compute transparent 0..100 personal fit score, concise UI tags, and credit-delta note."""
    if not verdict.eligible:
        tags: list[str] = []
        if verdict.conflict_with:
            tags.append(f"Trùng {verdict.conflict_with}")
        if verdict.gate_warning:
            tags.append(verdict.gate_warning)
        return 0, tags[:2], ""

    score = 0
    tags = []
    credit_delta_note = ""

    # 1. Rule safety & faculty authority (0..35)
    if verdict.eligibility_kind in {"exempt", "qlcn"}:
        score += 35
    elif verdict.eligibility_kind == "major_elective":
        score += 26
    elif verdict.eligibility_kind == "caution_foundation":
        score += 10
        tags.append("CSN khoa khác")

    # 2. Personal gate fit: TCTL + prerequisites (0..25)
    if not verdict.gate_warning:
        score += 25
    else:
        if "TCTL" not in verdict.gate_warning:
            score += 10

    # 3. Credit fit vs remaining TCTD quota (0..15)
    rem = ctx.free_elective_remaining
    if rem is not None and rem > 0 and credits > 0:
        if credits == rem:
            score += 15
            tags.append("Vừa khít")
        elif rem % credits == 0:
            score += 13
        elif credits < rem:
            if rem % 3 == 0 and credits == 4:
                score += 4
                credit_delta_note = "Dư +1 TC"
                tags.append("Dư +1 TC")
            else:
                score += 10
        else:
            surplus = credits - rem
            score += max(2, 8 - surplus * 2)
            credit_delta_note = f"Dư +{surplus} TC"
            tags.append(credit_delta_note)
    elif credits == 3:
        score += 12
    else:
        score += 8

    # 4. Workload & rank-mode fit (0..15)
    tier = str((curated_meta or {}).get("tier") or "")
    wl = int((curated_meta or {}).get("workload_hint") or 3)
    light_pref = ctx.rank_mode in {"light_load", "gpa_boost", "exam_safe", "free_days"}
    if tier == "caution":
        score += 2 if light_pref else 5
    elif wl <= 2:
        score += 15
    elif wl == 3:
        score += 10 if not light_pref else 8
    else:
        score += 5

    # 5. Curated popularity / community verification (0..10)
    if tier == "featured":
        score += 10
    elif curated_meta is not None:
        score += 4
    else:
        score += 5

    if schedule_fits is True:
        score = min(100, score + 8)
        tags.insert(0, "Khớp giờ")

    # Append curated neutral micro-tags
    for t in (curated_meta or {}).get("tags") or ():
        t_str = str(t).strip()
        if t_str and t_str not in tags:
            tags.append(t_str)

    clean_tags = _dedupe_fit_tags(
        tags,
        eligibility_kind=verdict.eligibility_kind,
        credits=credits,
        gate_warning=verdict.gate_warning,
    )
    return min(100, max(0, score)), clean_tags, credit_delta_note


def evaluate_tctd_solver_recommendation(
    code: str,
    name: str,
    credits: int,
    home_cat: str,
    *,
    ctx: TctdStudentContext,
    schedule_fits: bool,
) -> dict[str, Any]:
    """Assess whether an eligible outside-CTĐT course should be auto-recommended for scheduling."""
    curated = load_tctd_curated()
    curated_courses: Mapping[str, Any] = curated.get("courses") or {}
    upper = (code or "").strip().upper()
    curated_meta: Mapping[str, Any] | None = (
        curated_courses.get(upper) if isinstance(curated_courses.get(upper), Mapping) else None
    )
    verdict = evaluate_tctd_eligibility(
        upper,
        name,
        credits,
        home_cat,
        ctx=ctx,
        strict_b23_block=ctx.b23_done,
    )
    fit_score, fit_tags, credit_delta = _score_tctd_candidate(
        credits=credits,
        verdict=verdict,
        curated_meta=curated_meta,
        ctx=ctx,
        schedule_fits=schedule_fits,
    )
    tier = str((curated_meta or {}).get("tier") or "")
    needs_credits = not ctx.free_elective_satisfied and (
        ctx.free_elective_remaining is None or ctx.free_elective_remaining > 0
    )
    safe_kind = verdict.eligibility_kind in {"exempt", "qlcn", "major_elective"}
    eligible_for_auto = bool(
        needs_credits
        and verdict.eligible
        and safe_kind
        and not verdict.gate_warning
        and tier != "caution"
    )
    is_recommended = bool(eligible_for_auto and schedule_fits and fit_score >= 68)
    solver_bonus = 0
    if is_recommended:
        solver_bonus = 145 if (tier == "featured" or fit_score >= 82) else 95
    elif (
        needs_credits
        and verdict.eligible
        and safe_kind
        and not verdict.gate_warning
        and schedule_fits
    ):
        solver_bonus = 50
    elif not verdict.eligible:
        solver_bonus = -350

    return {
        "recommended": is_recommended,
        "eligible_for_auto": eligible_for_auto,
        "eligible": verdict.eligible,
        "fit_score": fit_score,
        "fit_tags": fit_tags,
        "credit_delta_note": credit_delta,
        "schedule_fits": schedule_fits,
        "solver_bonus": solver_bonus,
        "eligibility_kind": verdict.eligibility_kind,
    }


def pick_quick_tctd_codes(
    ranked_items: Iterable[Mapping[str, Any]],
    *,
    remaining_credits: int,
    max_picks: int = 3,
) -> list[dict[str, Any]]:
    """Select up to ``max_picks`` top conflict-free, gate-cleared TCTD courses fitting remaining credits."""
    if remaining_credits <= 0:
        return []
    curated = load_tctd_curated()
    cmap = _conflict_map(curated)
    target_count = max(1, min(max_picks, math.ceil(remaining_credits / 3)))
    chosen: list[dict[str, Any]] = []
    chosen_codes: set[str] = set()
    acc_credits = 0

    for item in ranked_items:
        if len(chosen) >= target_count or acc_credits >= remaining_credits:
            break
        if not item.get("eligible"):
            continue
        if item.get("eligibility_kind") not in {"exempt", "qlcn", "major_elective"}:
            continue
        if item.get("gate_warning") or item.get("curated_tier") == "caution":
            continue
        code = str(item.get("code") or "").strip().upper()
        if not code or code in chosen_codes:
            continue
        # Avoid selecting two mutually conflicting courses in the same quick bundle
        if any(other in chosen_codes for other, _ in cmap.get(code, ())):
            continue
        cr = int(item.get("credits") or 0)
        if cr <= 0:
            continue
        # Prefer exact 3-TC fits over 4-TC when remaining is divisible by 3
        if remaining_credits % 3 == 0 and cr == 4 and len(chosen) < target_count:
            continue
        chosen.append(
            {
                "code": code,
                "name": str(item.get("name") or code),
                "credits": cr,
            }
        )
        chosen_codes.add(code)
        acc_credits += cr

    return chosen


def recommend_tctd_courses(
    shared_courses: Mapping[str, Mapping[str, Any]],
    *,
    ctx: TctdStudentContext | None = None,
    query: str = "",
    faculty: str = "",
    mode: str = "all",
    exclude_codes: Iterable[str] = frozenset(),
    include_ineligible: bool = False,
    limit: int = 40,
    schedule_fit_codes: Iterable[str] = (),
) -> dict[str, Any]:
    """Search and rank HCMUT catalog courses for TCTD with personalized scoring & custom fallback."""
    st = ctx or TctdStudentContext()
    curated = load_tctd_curated()
    curated_courses: Mapping[str, Any] = curated.get("courses") or {}
    fit_code_set = {str(c).strip().upper() for c in schedule_fit_codes if str(c).strip()}

    excluded_set = {
        str(c).strip().upper() for c in exclude_codes if isinstance(c, str) and c.strip()
    }
    query_clean = (query or "").strip()
    query_upper = query_clean.upper()
    query_folded = _fold_vi(query_clean)
    exact_code_query = query_upper if TCTD_EXACT_CODE_RE.fullmatch(query_upper) else ""
    faculty_norm = (faculty or "").strip().upper()
    eff_mode = "recommended" if (mode or "").strip().lower() == "recommended" else "all"
    eff_limit = max(1, min(100, int(limit)))

    faculty_counts: Counter[str] = Counter()
    matches: list[dict[str, Any]] = []
    exact_code_found_in_catalog = False
    is_browsing_recommended = (
        eff_mode == "recommended"
        and not query_folded
        and not faculty_norm
        and not include_ineligible
    )

    for raw_code, info in shared_courses.items():
        upper = str(raw_code).strip().upper()
        if not upper:
            continue
        if exact_code_query and upper == exact_code_query:
            exact_code_found_in_catalog = True
        if upper in excluded_set:
            continue

        name = str(info.get("name") or upper).strip() or upper
        credits = int(info.get("credits", 0) or 0)
        home_cat = str(info.get("cat") or "").strip()
        prefix = upper[:2] if len(upper) >= 2 and upper[:2].isalpha() else ""

        verdict = evaluate_tctd_eligibility(upper, name, credits, home_cat, ctx=st)
        if verdict.eligible and prefix:
            faculty_counts[prefix] += 1

        is_exact_match = bool(exact_code_query and upper == exact_code_query)
        if faculty_norm and prefix != faculty_norm:
            continue
        if not verdict.eligible:
            if is_exact_match:
                pass
            elif include_ineligible:
                if credits <= 0 or upper.startswith("ENG_"):
                    continue
            else:
                continue

        # In Recommended browse mode, hide non-QLCN caution_foundation courses (Decision #2)
        if is_browsing_recommended and verdict.eligibility_kind == "caution_foundation":
            continue

        if query_folded:
            name_folded = _fold_vi(name)
            if query_upper not in upper and query_folded not in name_folded:
                continue

        curated_meta: Mapping[str, Any] | None = (
            curated_courses.get(upper) if isinstance(curated_courses.get(upper), Mapping) else None
        )
        curated_tier = str((curated_meta or {}).get("tier") or "")
        sched_fit = True if upper in fit_code_set else None
        fit_score, fit_tags, credit_delta_note = _score_tctd_candidate(
            credits=credits,
            verdict=verdict,
            curated_meta=curated_meta,
            ctx=st,
            schedule_fits=sched_fit,
        )

        # In Recommended browse mode, prefer curated featured courses + strong IM* QLCN fits
        if is_browsing_recommended and curated_tier == "caution":
            continue

        note_text = verdict.note
        community_note = str((curated_meta or {}).get("short_note") or "").strip()
        if verdict.eligible and community_note:
            note_text = community_note

        matches.append(
            {
                "code": upper,
                "name": name,
                "credits": credits,
                "prefix": prefix,
                "faculty_label": TCTD_FACULTY_LABELS.get(prefix, f"{prefix} ({prefix}*)")
                if prefix
                else "",
                "home_category": verdict.effective_home_category or home_cat,
                "eligible": verdict.eligible,
                "eligibility_kind": verdict.eligibility_kind,
                "tctd_status": verdict.tctd_status,
                "tctd_note": note_text,
                "rule_note": verdict.note,
                "recommended_group": verdict.recommended_group,
                "curated_tier": curated_tier,
                "fit_score": fit_score,
                "fit_tags": fit_tags,
                "gate_warning": verdict.gate_warning,
                "conflict_with": verdict.conflict_with,
                "credit_delta_note": credit_delta_note,
                "schedule_fits": bool(sched_fit),
                "in_catalog": True,
            }
        )

    prioritize_im = (not query_folded) and (not faculty_norm) and (not st.is_qlcn_student)
    if eff_mode == "recommended" and not query_folded and not faculty_norm:
        matches.sort(
            key=lambda item: (
                0 if item["eligible"] else 1,
                0 if not item["gate_warning"] else 1,
                0
                if item["curated_tier"] == "featured"
                else (2 if item["curated_tier"] == "caution" else 1),
                -int(item["fit_score"]),
                0 if (prioritize_im and item["prefix"] == "IM") else 1,
                item["prefix"],
                item["code"],
            )
        )
    else:
        matches.sort(
            key=lambda item: (
                0 if (exact_code_query and item["code"] == exact_code_query) else 1,
                0 if item["eligible"] else 1,
                0 if (prioritize_im and item["prefix"] == "IM") else 1,
                0
                if item["curated_tier"] == "featured"
                else (2 if item["curated_tier"] == "caution" else 1),
                0 if (query_upper and item["code"].startswith(query_upper)) else 1,
                -int(item["fit_score"]),
                item["prefix"],
                item["code"],
            )
        )

    faculties = [
        {
            "code": pref,
            "prefix": pref,
            "label": TCTD_FACULTY_LABELS.get(pref, f"{pref} ({pref}*)"),
            "count": cnt,
        }
        for pref, cnt in sorted(
            faculty_counts.items(),
            key=lambda kv: (0 if (not st.is_qlcn_student and kv[0] == "IM") else 1, -kv[1], kv[0]),
        )
        if cnt > 0
    ]

    # Custom code fallback for valid 6-char HCMUT codes absent from local catalog (e.g. ME4625, ME4533)
    custom_code_candidate: dict[str, Any] | None = None
    if (
        exact_code_query
        and not exact_code_found_in_catalog
        and exact_code_query not in excluded_set
    ):
        pref = exact_code_query[:2]
        if pref not in TCTD_DISALLOWED_CODE_PREFIXES and not (
            pref in TCTD_DISALLOWED_LEVEL1_PREFIXES and exact_code_query[2] == "1"
        ):
            custom_verdict = evaluate_tctd_eligibility(
                exact_code_query, exact_code_query, 3, "", ctx=st
            )
            custom_code_candidate = {
                "code": exact_code_query,
                "name": f"Mã môn ngoài danh mục cục bộ ({exact_code_query})",
                "credits": 0,
                "prefix": pref,
                "faculty_label": TCTD_FACULTY_LABELS.get(pref, f"{pref} ({pref}*)"),
                "eligible": custom_verdict.eligible,
                "eligibility_kind": "custom_unverified"
                if custom_verdict.eligible
                else custom_verdict.eligibility_kind,
                "tctd_status": custom_verdict.tctd_status,
                "tctd_note": (
                    "Chưa có trong danh mục cục bộ — có thể quét trực tiếp lớp mở từ MyBK (kiểm tra BKeL & duyệt CVHT)."
                    if custom_verdict.eligible
                    else custom_verdict.note
                ),
                "gate_warning": custom_verdict.gate_warning,
                "in_catalog": False,
            }

    quick_picks = (
        pick_quick_tctd_codes(
            matches,
            remaining_credits=int(st.free_elective_remaining or 0),
            max_picks=3,
        )
        if (st.free_elective_remaining or 0) > 0
        else []
    )

    return {
        "items": matches[:eff_limit],
        "faculties": faculties,
        "total_matched": len(matches),
        "is_qlcn_student": st.is_qlcn_student,
        "student_faculty_id": st.faculty_id,
        "program_known": bool(st.faculty_id or st.program_id),
        "mode": eff_mode,
        "quick_picks": quick_picks,
        "custom_code_candidate": custom_code_candidate,
    }


def select_auto_scan_tctd_codes(
    shared_courses: Mapping[str, Mapping[str, Any]],
    *,
    ctx: TctdStudentContext,
    exclude_codes: Iterable[str] = (),
    max_codes: int = 8,
) -> tuple[str, ...]:
    """Select curated featured TCTD course codes to auto-scan when TCTD credits remain."""
    if ctx.free_elective_satisfied or (
        ctx.free_elective_quota > 0 and (ctx.free_elective_remaining or 0) <= 0
    ):
        return ()
    eff_max = max(0, int(max_codes))
    if eff_max <= 0:
        return ()

    curated = load_tctd_curated()
    curated_courses: Mapping[str, Any] = curated.get("courses") or {}
    rec = recommend_tctd_courses(
        shared_courses,
        ctx=ctx,
        exclude_codes=exclude_codes,
        mode="recommended",
        include_ineligible=False,
        limit=40,
    )
    selected: list[str] = []
    for item in rec.get("items") or ():
        code = str(item.get("code") or "").strip().upper()
        if not code:
            continue
        meta = curated_courses.get(code)
        if not isinstance(meta, Mapping) or meta.get("tier") != "featured":
            continue
        if item.get("eligible") is not True or item.get("gate_warning"):
            continue
        if item.get("eligibility_kind") not in {"exempt", "qlcn", "major_elective"}:
            continue
        selected.append(code)
        if len(selected) >= eff_max:
            break
    return tuple(selected)

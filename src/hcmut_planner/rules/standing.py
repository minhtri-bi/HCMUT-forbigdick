"""Academic standing, TCTL gates, course workload assessment, and focus tracks (Layer 1)."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Literal

from ..domain.grade import is_grade_attempted
from ..domain.models import FocusTrack
from ..domain.text import fold_vi
from .config import (
    ALL_JAPANESE_LANGUAGE_CODES,
    NON_COURSE_CERT_PREFIXES,
    OISP_ALL_ZERO_SP_CODES,
    OISP_SOCIAL_SKILL_CODES,
    REMEDIAL_ENGLISH_CODES,
    SK_SUPPLEMENTARY_CODES,
    is_cntn_d3_code,
    is_japanese_language_course,
    is_shcd_schedulable_code,
    pe_part,
)
from .tctd import TctdStudentContext, evaluate_tctd_eligibility, is_qlcn_program

CANONICAL_CATEGORY_LABELS: dict[str, tuple[str, str]] = {
    "math_science": ("Toán & KHTN", "Toán và Khoa học Tự nhiên"),
    "political_law": ("Chính trị · XH", "Kinh tế - Chính trị - Xã hội - Luật"),
    "foreign_lang": ("Ngoại ngữ", "Ngoại ngữ"),
    "management": ("Quản lý", "Kiến thức quản lý / khởi nghiệp"),
    "soft_skills_env": ("Kỹ năng · MT", "Kỹ năng chuyên nghiệp & Môi trường"),
    "intro": ("Nhập môn", "Nhập môn ngành / kỹ thuật"),
    "pe": ("Thể chất", "Giáo dục thể chất"),
    "defense": ("GDQP", "Giáo dục quốc phòng"),
    "major_foundation": ("Cơ sở ngành", "Kiến thức cơ sở ngành"),
    "major_core": ("Bắt buộc ngành", "Kiến thức bắt buộc ngành"),
    "major_elective": ("TC chuyên ngành", "Tự chọn ngành / chuyên ngành"),
    "free_elective": ("Tự chọn TD", "Tự chọn tự do / bổ sung"),
    "graduation": ("Tốt nghiệp", "Học phần tốt nghiệp & Thực tập"),
    "grad_condition": ("ĐK tốt nghiệp", "Điều kiện tốt nghiệp / Chứng chỉ"),
}

# Official HCMUT year-level accumulated-credit (TCTL) thresholds.
YEAR_THRESHOLDS = (
    ("SV_N4", 85),
    ("SV_N3", 55),
    ("SV_N2", 28),
    ("SV_N1", 0),
)

# Specific HCMUT graduation/internship minimum accumulated credits (verified KHMT defaults).
COURSE_TCTL_GATES: dict[str, tuple[int, str]] = {
    "CO3335": (83, "Thực tập ngoài trường yêu cầu ≥ 83 TC tích lũy"),
    "CO4029": (89, "Đồ án Chuyên ngành yêu cầu ≥ 89 TC tích lũy"),
    "CO4337": (105, "Đồ án Tốt nghiệp yêu cầu ≥ 105 TC tích lũy"),
}

# Political theory standard HCMUT progression (Ministry of Education / CTĐT).
POLITICAL_CHAIN: dict[str, str] = {
    "SP1033": "SP1031",
    "SP1035": "SP1033",
    "SP1039": "SP1035",
    "SP1037": "SP1039",
}

SPECIALTY_LABELS: dict[str, str] = {
    "F.1": "Công nghệ Dữ liệu & Dữ liệu lớn (F.1)",
    "F.2": "Công nghệ Phần mềm (F.2)",
    "F.3": "Khoa học Máy tính tổng hợp (F.3)",
    "F.4": "An ninh hệ thống & mạng (F.4)",
    "F.5": "Trí tuệ nhân tạo (F.5)",
}

# Curated workload and domain tags for verified 2024 KHMT courses.
# Unknown courses across all 13 faculties use the universal 6-criterion rubric cleanly.
_CURATED_COURSE_META: dict[str, tuple[int, tuple[str, ...], str]] = {
    # Data & AI core
    "CO3135": (
        2,
        ("data", "ai", "cs", "se"),
        "Nhẹ–vừa, đúng nhập môn lập trình Python cho AI & Khoa học dữ liệu",
    ),
    "CO3029": (
        3,
        ("data", "ai", "cs"),
        "Vừa sức, môn giao điểm vàng của cả Data (F.1), AI (F.5) và KHMT (F.3)",
    ),
    "CO3057": (
        4,
        ("ai", "cs"),
        "Trung bình–khá nặng, thiên về Thị giác máy tính / xử lý ảnh (Computer Vision)",
    ),
    "CO3117": (
        4,
        ("data", "ai", "cs", "security"),
        "Khá nặng toán tối ưu/XSTK & BTL; nên học sau khi vững Giải tích 2 và XSTK",
    ),
    "CO3021": (
        5,
        ("data", "cs"),
        "Nặng chuyên sâu DBMS (KN Hệ CSDL CO2013); dễ ngợp nếu chưa học CO2013",
    ),
    "CO3133": (
        5,
        ("ai", "cs"),
        "Khó/nặng Deep Learning (KN Nhập môn AI CO3061); không nên nhảy cóc sớm",
    ),
    "CO3137": (
        4,
        ("data", "cs"),
        "Dữ liệu lớn (Big Data, KN Hệ điều hành CO2017)",
    ),
    "CO3061": (3, ("ai", "cs"), "Nhập môn Trí tuệ nhân tạo — nền tảng cho AI/ML"),
    "CO3085": (4, ("ai", "data", "cs"), "Xử lý Ngôn ngữ Tự nhiên (NLP)"),
    # Software Engineering / Security / General CS electives
    "CO3027": (
        2,
        ("data", "cs"),
        "Nhẹ nhất khối F.1, nhưng thiên Thương mại điện tử hơn kỹ thuật Data",
    ),
    "CO3011": (2, ("se", "cs"), "Nhẹ–vừa, thiên quản lý dự án phần mềm"),
    "CO3017": (3, ("se", "cs"), "Vừa sức, thiên kiến trúc hệ thống phần mềm"),
    "CO3065": (3, ("se", "cs"), "Vừa sức, thiên Công nghệ Phần mềm nâng cao"),
    "CO3045": (3, ("ai", "cs"), "Vừa–tốn thời gian BTL Lập trình Game"),
    "CO3151": (4, ("security", "cs"), "Khá nặng thực hành mạng (Quản trị mạng)"),
    "CO3033": (4, ("security", "data", "cs"), "Khá nặng & khuyến nghị đã học Hệ CSDL (CO2013)"),
    # Heavy mandatory CS core
    "CO3005": (
        5,
        ("core",),
        "Bắt buộc cơ sở ngành rất nặng BTL/compiler (Nguyên lý Ngôn ngữ Lập trình)",
    ),
    "CO2013": (4, ("core", "data"), "Bắt buộc Hệ Cơ sở Dữ liệu — nền tảng quan trọng cho Data"),
    "CO2017": (4, ("core",), "Bắt buộc Hệ điều hành — nặng thực hành"),
    "CO2039": (4, ("core",), "Bắt buộc Lập trình Nâng cao — nặng BTL/lab"),
    # Light Management (B.2.3)
    "IM1025": (
        1,
        ("light",),
        "Rất nhẹ, rất hợp kỹ năng quản lý dự án công nghệ",
    ),
    "IM1023": (1, ("light",), "Rất nhẹ, dọn gọn khối Quản lý B.2.3 (3 TC)"),
    "IM1013": (1, ("light",), "Rất nhẹ, lý thuyết kinh tế cơ bản, dọn gọn khối B.2.3"),
    "IM1031": (1, ("light",), "Rất nhẹ, khởi nghiệp & đổi mới sáng tạo"),
    # Light Political Theory (B.1)
    "SP1035": (1, ("light",), "Nhẹ code, bắt buộc Lý luận Chính trị (KN SP1033)"),
    "SP1037": (1, ("light",), "Nhẹ code, bắt buộc Lý luận Chính trị (KN SP1039)"),
    "SP1039": (1, ("light",), "Nhẹ code, bắt buộc Lý luận Chính trị (KN SP1035)"),
    "SP1033": (1, ("light",), "Nhẹ code, bắt buộc Lý luận Chính trị (KN SP1031)"),
    # Math / Science retakes
    "MT1005": (
        2,
        ("retake",),
        "Giải tích 2 (4TC) — học cải thiện nhẹ đầu hơn môn mới, kéo GPA mạnh & ôn toán nền",
    ),
    "PH1003": (3, ("retake",), "Vật lý 1 (4TC) — học cải thiện kéo GPA"),
}


@dataclass(frozen=True, slots=True)
class AcademicStanding:
    earned_credits: int
    active_credits: int
    projected_tctl: int
    year_level: str
    unlocks_3xxx: bool
    unlocks_4xxx: bool
    gpa_4: float | None = None
    gpa_10: float | None = None


def evaluate_standing(
    earned_credits: int,
    active_credits: int,
    assume_current_term_passed: bool = True,
    gpa_4: float | None = None,
    gpa_10: float | None = None,
) -> AcademicStanding:
    """Compute projected TCTL and official HCMUT SV_N1..SV_N4 standing."""
    projected = earned_credits + (active_credits if assume_current_term_passed else 0)
    year_level = "SV_N1"
    for label, threshold in YEAR_THRESHOLDS:
        if projected >= threshold:
            year_level = label
            break
    return AcademicStanding(
        earned_credits=earned_credits,
        active_credits=active_credits,
        projected_tctl=projected,
        year_level=year_level,
        unlocks_3xxx=projected >= 55,
        unlocks_4xxx=projected >= 85,
        gpa_4=gpa_4,
        gpa_10=gpa_10,
    )


def reconcile_earned_credits(
    header_earned: int | None,
    computed_earned: int,
    *,
    total_courses: int = 0,
) -> tuple[int | None, str | None]:
    """Guard against MyBK CTĐT header anomalies (active-term 0 TC or double-counting)."""
    if header_earned is None:
        return (computed_earned if computed_earned > 0 else None, None)
    if header_earned <= 0 and computed_earned > 0:
        return (
            computed_earned,
            (
                f"Đã tự hiệu chỉnh TCTL từ {header_earned} → {computed_earned} TC "
                "(học kỳ hiện tại trên MyBK trả về 0 TC tích lũy)."
            ),
        )
    if computed_earned >= 20 and header_earned == computed_earned * 2:
        return (
            computed_earned,
            (
                f"Đã tự hiệu chỉnh TCTL từ {header_earned} → {computed_earned} TC "
                "(lỗi cộng gấp đôi từ trang CTĐT MyBK)."
            ),
        )
    if total_courses >= 15 and computed_earned >= 15 and header_earned > computed_earned + 12:
        return (
            computed_earned,
            (
                f"Đã tự hiệu chỉnh TCTL từ {header_earned} → {computed_earned} TC "
                "theo tổng các môn đã đạt trong bảng CTĐT."
            ),
        )
    return (header_earned, None)


def check_tctl_gate_with_tag(
    code: str,
    standing: AcademicStanding,
    *,
    program_tctl_gates: dict[str, int] | None = None,
    canonical_category: str = "",
    name: str = "",
    mandatory_term: int | None = None,
    total_credits_required: int = 0,
) -> tuple[str, str] | None:
    """Return (full_reason, short_tag <=30 chars) if projected TCTL is insufficient."""
    upper = code.strip().upper()

    if program_tctl_gates and upper in program_tctl_gates:
        req = int(program_tctl_gates[upper])
        if standing.projected_tctl < req:
            return (
                (
                    f"Học phần {upper} yêu cầu ≥ {req} TC tích lũy theo CTĐT "
                    f"(dự kiến hiện có {standing.projected_tctl} TC)"
                ),
                f"Cần ≥{req} TCTL",
            )
        return None

    if upper in COURSE_TCTL_GATES:
        req, msg = COURSE_TCTL_GATES[upper]
        if standing.projected_tctl < req:
            return (
                f"{msg} (dự kiến hiện có {standing.projected_tctl} TC)",
                f"Cần ≥{req} TCTL",
            )
        return None

    # Proportional graduation defaults for 5-year / dual-degree programs (150–163 TC)
    # when the CTĐT does not provide explicit course-specific tctl_gates.
    is_five_year = int(total_credits_required or 0) >= 150
    capstone_min = round(total_credits_required * 0.78) if is_five_year else 100
    spec_proj_min = round(total_credits_required * 0.66) if is_five_year else 85
    intern_min = round(total_credits_required * 0.62) if is_five_year else 80

    nf = fold_vi(name)
    if any(
        k in nf
        for k in (
            "do an tot nghiep",
            "luan van tot nghiep",
            "khoa luan tot nghiep",
            "capstone",
        )
    ):
        if standing.projected_tctl < capstone_min:
            return (
                (
                    f"Đồ án / Luận văn Tốt nghiệp ({upper}) yêu cầu ≥ {capstone_min} TC tích lũy "
                    f"(dự kiến hiện có {standing.projected_tctl} TC)"
                ),
                f"Cần ≥{capstone_min} TCTL",
            )
        return None
    if "do an chuyen nganh" in nf:
        if standing.projected_tctl < spec_proj_min:
            return (
                (
                    f"Đồ án Chuyên ngành ({upper}) yêu cầu ≥ {spec_proj_min} TC tích lũy "
                    f"(dự kiến hiện có {standing.projected_tctl} TC)"
                ),
                f"Cần ≥{spec_proj_min} TCTL",
            )
        return None
    if any(k in nf for k in ("thuc tap ngoai truong", "thuc tap tot nghiep", "internship")):
        if standing.projected_tctl < intern_min:
            return (
                (
                    f"Thực tập ngoài trường ({upper}) yêu cầu ≥ {intern_min} TC tích lũy "
                    f"(dự kiến hiện có {standing.projected_tctl} TC)"
                ),
                f"Cần ≥{intern_min} TCTL",
            )
        return None
    if canonical_category == "graduation" and standing.projected_tctl < spec_proj_min:
        return (
            (
                f"Học phần tốt nghiệp ({upper}) yêu cầu ≥ {spec_proj_min} TC tích lũy "
                f"(dự kiến hiện có {standing.projected_tctl} TC)"
            ),
            f"Cần ≥{spec_proj_min} TCTL",
        )

    if (
        upper.startswith("SK")
        or is_japanese_language_course(upper, name)
        or is_shcd_schedulable_code(upper)
    ):
        return None

    if (
        re.fullmatch(r"[A-Z]{2}[45]\d{3}", upper)
        and not standing.unlocks_4xxx
        and not (mandatory_term is not None and mandatory_term <= 6)
    ):
        return (
            (
                f"Môn năm 4 ({upper}) yêu cầu bậc SV_N4 (≥ 85 TC tích lũy; "
                f"dự kiến hiện có {standing.projected_tctl} TC)"
            ),
            "Cần bậc SV_N4 (≥85 TC)",
        )
    if (
        re.fullmatch(r"[A-Z]{2}3\d{3}", upper)
        and upper not in B23_MANAGEMENT_CODES
        and canonical_category not in {"management", "foreign_lang"}
        and not upper.startswith("LA")
        and not standing.unlocks_3xxx
        and not (mandatory_term is not None and mandatory_term <= 4)
    ):
        return (
            (
                f"Môn năm 3 ({upper}) yêu cầu bậc SV_N3 (≥ 55 TC tích lũy; "
                f"dự kiến hiện có {standing.projected_tctl} TC)"
            ),
            "Cần bậc SV_N3 (≥55 TC)",
        )
    return None


def check_tctl_gate(
    code: str,
    standing: AcademicStanding,
    *,
    program_tctl_gates: dict[str, int] | None = None,
    canonical_category: str = "",
    name: str = "",
    mandatory_term: int | None = None,
    total_credits_required: int = 0,
) -> str | None:
    """Return a Vietnamese blocking reason if projected TCTL is insufficient for this course."""
    hit = check_tctl_gate_with_tag(
        code,
        standing,
        program_tctl_gates=program_tctl_gates,
        canonical_category=canonical_category,
        name=name,
        mandatory_term=mandatory_term,
        total_credits_required=total_credits_required,
    )
    return hit[0] if hit is not None else None


def is_project_course(code: str, name: str, credits: int, groups: tuple[str, ...]) -> bool:
    """Detect 1-TC project courses (Đồ án E.1/E.2) cleanly for any major."""
    upper = code.upper()
    if any(g in {"E.1", "E.2"} for g in groups) and (
        credits <= 1 or (credits <= 2 and upper.startswith("CO"))
    ):
        return True
    folded = fold_vi(name)
    if credits <= 1 and ("do an" in folded or "project" in folded):
        return True
    return upper in {"CO3009", "CO3099", "CO3101", "CO3103", "CO3105", "CO3107", "CO3109"}


B23_MANAGEMENT_CODES: frozenset[str] = frozenset(
    {"IM1013", "IM1021", "IM1023", "IM1025", "IM1027", "IM1031", "IM3001", "ME1019"}
)


def is_management_b23(
    code: str,
    groups: tuple[str, ...] = (),
    *,
    canonical_category: str = "",
    primary_prefixes: Iterable[str] = (),
) -> bool:
    """Detect HCMUT B.2.3 General Management elective (max 1 course / 3 TC needed).

    Protects Khoa Quản lý Công nghiệp (`"IM"` in `primary_prefixes`) so `IM2xxx`/`IM3xxx`/`IM4xxx`
    major courses are NEVER misclassified as general management B.2.3.
    """
    upper = code.strip().upper()
    prefs = {p.strip().upper() for p in primary_prefixes if p and p.strip()}
    if "IM" in prefs and re.fullmatch(r"IM[234]\d{3}", upper):
        return False
    if canonical_category == "management":
        return True
    if canonical_category and canonical_category != "free_elective":
        return False
    if "B.2.3" in groups:
        return True
    return upper in B23_MANAGEMENT_CODES


def is_non_gpa_category_or_code(
    code: str,
    name: str = "",
    groups: tuple[str, ...] = (),
    *,
    canonical_category: str = "",
) -> bool:
    """Return True if a course is intrinsically non-GPA (GDTC, GDQP, SHCD/grad_condition, CNTN D.3, 0-TC JP/SK/SP/remedial)."""
    if canonical_category in {"pe", "defense", "grad_condition"}:
        return True
    upper = code.strip().upper()
    if upper.startswith(("SK", "SA", "PE", "MI", *NON_COURSE_CERT_PREFIXES)):
        return True
    if (
        is_cntn_d3_code(upper)
        or is_japanese_language_course(upper, name)
        or upper in OISP_ALL_ZERO_SP_CODES
        or upper in REMEDIAL_ENGLISH_CODES
    ):
        return True
    if pe_part(upper, name, groups) is not None:
        return True
    if not canonical_category:
        if any(g in {"J", "K"} or g.startswith("J.") for g in groups):
            return True
        if "I" in groups:
            nf = fold_vi(name)
            if "quoc phong" in nf or "national defense" in nf:
                return True
    return False


def is_non_gpa_course(
    code: str,
    name: str = "",
    credits: int = 0,
    groups: tuple[str, ...] = (),
    *,
    canonical_category: str = "",
) -> bool:
    """Return True for 0-credit or non-GPA courses (PE, Quốc phòng, K, SA/SK, ENG_) across all faculties."""
    if credits <= 0:
        return True
    return is_non_gpa_category_or_code(
        code,
        name,
        groups,
        canonical_category=canonical_category,
    )


def is_retake_eligible_course(
    code: str,
    name: str,
    credits: int,
    groups: tuple[str, ...] = (),
    *,
    canonical_category: str = "",
) -> bool:
    """Return False for 0-credit or non-GPA courses (PE, Quốc phòng, K, SA/SK) across all faculties."""
    return not is_non_gpa_course(
        code,
        name,
        credits,
        groups,
        canonical_category=canonical_category,
    )


@dataclass(frozen=True, slots=True)
class CourseAssessment:
    code: str
    workload: int  # 1 (Rất nhẹ) .. 5 (Rất nặng / quá tải)
    workload_label: str
    workload_score: int  # 0..10 raw rubric points
    workload_factors: tuple[str, ...]
    tier: Literal[1, 2]  # 1 = Bắt buộc; 2 = Tự chọn mới & Học cải thiện (cùng tầng)
    tier_label: str
    reason: str
    is_project: bool
    is_retake: bool
    is_unmet_kn_specialty: bool
    is_political_skip: bool
    specialty_groups: tuple[str, ...]
    focus_tags: tuple[str, ...]
    is_failed_retake: bool = False
    unlocks_codes: tuple[str, ...] = ()
    unlocks_tq_codes: tuple[str, ...] = ()
    canonical_category: str = ""


_WORKLOAD_LABELS = {
    1: "Rất nhẹ",
    2: "Nhẹ",
    3: "Vừa sức",
    4: "Khá nặng",
    5: "Rất nặng",
}

# Verified practical/BTL intensity calibrations (0..4) for curated KHMT courses.
_CURATED_LAB_POINTS: dict[str, tuple[int, str]] = {
    "CO3135": (0, "Nhập môn Python/AI nhẹ (+0đ)"),
    "CO3027": (0, "Thiên lý thuyết Thương mại ĐT (+0đ)"),
    "CO3011": (0, "Quản lý dự án nhẹ code (+0đ)"),
    "CO3029": (1, "BTL Khai phá Dữ liệu vừa sức (+1đ)"),
    "CO3061": (1, "BTL Nhập môn AI vừa sức (+1đ)"),
    "CO3017": (1, "BTL Kiến trúc phần mềm vừa (+1đ)"),
    "CO3065": (1, "BTL CNPM nâng cao vừa (+1đ)"),
    "CO3045": (2, "Tốn giờ làm BTL Game (+2đ)"),
    "CO3057": (3, "Nặng BTL Thị giác máy tính/CV (+3đ)"),
    "CO3117": (3, "Nặng toán tối ưu & BTL Học máy (+3đ)"),
    "CO3137": (3, "Nặng hạ tầng/Lab Big Data (+3đ)"),
    "CO3085": (3, "Nặng mô hình & BTL NLP (+3đ)"),
    "CO3151": (3, "Nặng thực hành/Lab mạng (+3đ)"),
    "CO3033": (3, "Nặng thực hành bảo mật (+3đ)"),
    "CO3021": (3, "Chuyên sâu DBMS & BTL lớn (+3đ)"),
    "CO3133": (3, "Nặng mô hình Deep Learning (+3đ)"),
    "CO3005": (4, "BTL Compiler/PPL cực nặng (+4đ)"),
    "CO2013": (2, "Cơ sở ngành có Lab/BTL CSDL (+2đ)"),
    "CO2017": (3, "Lab/BTL Hệ điều hành nặng (+3đ)"),
    "CO2039": (3, "Lab/BTL Lập trình nâng cao (+3đ)"),
    "MT1005": (1, "Toán giải tích có bài tập (+1đ)"),
    "PH1003": (2, "Vật lý đại cương nặng bài tập (+2đ)"),
    "IM1025": (0, "Quản lý dự án lý thuyết nhẹ (+0đ)"),
    "IM1023": (0, "Quản lý sản xuất nhẹ (+0đ)"),
    "IM1013": (0, "Kinh tế đại cương nhẹ (+0đ)"),
    "IM1031": (0, "Khởi nghiệp nhẹ (+0đ)"),
}


def _score_to_workload_level(raw_score: int) -> int:
    if raw_score <= 1:
        return 1
    if raw_score <= 3:
        return 2
    if raw_score <= 5:
        return 3
    if raw_score <= 7:
        return 4
    return 5


def _infer_fallback_category(
    code: str,
    name: str,
    groups: tuple[str, ...],
    primary_prefixes: Iterable[str] = (),
) -> str:
    """Infer a canonical category when program enrichment did not attach one."""
    upper = code.strip().upper()
    nf = fold_vi(name)
    prefs = {p.strip().upper() for p in primary_prefixes if p and p.strip()}
    if upper.startswith("PE") or pe_part(upper, name, groups) is not None:
        return "pe"
    if upper.startswith("MI") or (
        "I" in groups and not prefs and ("quoc phong" in nf or "national defense" in nf)
    ):
        return "defense"
    if upper.startswith(("SA", *NON_COURSE_CERT_PREFIXES)) or ("K" in groups and not prefs):
        return "grad_condition"
    if upper.startswith("SK") or upper in OISP_ALL_ZERO_SP_CODES:
        return "soft_skills_env"
    if is_cntn_d3_code(upper):
        return "major_core" if upper[2:3] in {"3", "4"} else "major_foundation"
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
    if upper.startswith("LA"):
        return "foreign_lang"
    if upper in _POLITICAL_CODES or "B.1" in groups:
        return "political_law"
    if is_management_b23(upper, groups, primary_prefixes=prefs):
        return "management"
    if any(k in nf for k in ("con nguoi va moi truong", "ky nang chuyen nghiep", "ky nang mem")):
        return "soft_skills_env"
    if any(k in nf for k in ("nhap mon ve ky thuat", "nhap mon dien toan", "nhap mon nganh")):
        return "intro"
    if upper.startswith("MT") or (
        upper.startswith(("PH", "CH")) and upper[:2] not in prefs and upper[2:3] == "1"
    ):
        return "math_science"
    if any(g.startswith("F.") for g in groups):
        return "major_elective"
    if re.fullmatch(r"[A-Z]{2}[34]\d{3}", upper):
        return "major_core"
    if re.fullmatch(r"[A-Z]{2}2\d{3}", upper):
        return "major_foundation"
    return "major_foundation"


def assess_course(
    code: str,
    name: str,
    credits: int,
    groups: tuple[str, ...],
    *,
    is_retake: bool,
    unmet_kn_codes: tuple[str, ...],
    active_or_d1_codes: set[str],
    earned_codes: set[str],
    mandatory_term: int | None = None,
    target_semester: int = 4,
    has_lab_subgroup: bool = False,
    is_failed_retake: bool = False,
    weekly_periods: int = 0,
    unlocks_codes: tuple[str, ...] = (),
    unlocks_tq_codes: tuple[str, ...] = (),
    prereq_tq_ht_count: int = 0,
    canonical_category: str = "",
    primary_prefixes: Iterable[str] = (),
    track_ids: Iterable[str] = (),
    is_mandatory_flag: bool | None = None,
) -> CourseAssessment:
    """Assess course tier (1=Mandatory, 2=Elective/Retake), 6-criterion universal workload, and tags."""
    upper = code.strip().upper()
    prefs = tuple(sorted({p.strip().upper() for p in primary_prefixes if p and p.strip()}))
    eff_cat = canonical_category or _infer_fallback_category(upper, name, groups, prefs)
    # Protect QLCN IM2xxx-4xxx major courses even if caller didn't pass canonical_category
    is_im_major = "IM" in prefs and bool(re.fullmatch(r"IM[234]\d{3}", upper))
    if is_im_major and eff_cat == "management":
        eff_cat = "major_core" if re.fullmatch(r"IM[34]\d{3}", upper) else "major_foundation"

    track_set = {t.strip() for t in track_ids if t and t.strip()}
    f_groups = {g for g in groups if g.startswith("F.")}
    spec_groups = tuple(sorted(track_set | f_groups))
    project = is_project_course(upper, name, credits, groups)

    # Detect political theory jump-ahead vs concurrent study.
    pol_skip = False
    if upper in POLITICAL_CHAIN:
        prev = POLITICAL_CHAIN[upper]
        if prev not in earned_codes and prev not in active_or_d1_codes:
            pol_skip = True

    is_upper_or_major = (
        bool(spec_groups)
        or bool(re.fullmatch(r"[A-Z]{2}[34]\d{3}", upper))
        or eff_cat in {"major_core", "major_elective", "graduation"}
    )
    unmet_kn_spec = bool(unmet_kn_codes) and is_upper_or_major
    concurrent_kn = bool(unmet_kn_codes) and all(c in active_or_d1_codes for c in unmet_kn_codes)

    # 1. Unified 2-Tier Classification (Tier 1 = Mandatory / Failed; Tier 2 = Elective & GPA Retake)
    effective_retake = (
        is_retake
        and not is_failed_retake
        and is_retake_eligible_course(upper, name, credits, groups, canonical_category=eff_cat)
    )
    if is_mandatory_flag is not None:
        is_mandatory_group = is_mandatory_flag and not spec_groups and eff_cat != "free_elective"
    elif canonical_category:
        is_mandatory_group = (
            eff_cat
            in {
                "math_science",
                "political_law",
                "foreign_lang",
                "intro",
                "major_foundation",
                "major_core",
                "graduation",
            }
            and not spec_groups
        )
    else:
        is_mandatory_group = (
            (
                eff_cat == "foreign_lang"
                or (
                    eff_cat not in {"management", "major_elective", "free_elective"}
                    and any(g in {"A", "B.1", "B.2", "B.3", "C", "D", "I"} for g in groups)
                )
            )
            and not spec_groups
            and not project
        )
    is_due_mandatory = (
        mandatory_term is not None
        and mandatory_term <= target_semester
        and eff_cat not in {"major_elective", "free_elective", "management"}
    )
    if is_failed_retake:
        tier: Literal[1, 2] = 1
        tier_label = "Tầng 1 · Học lại (chưa qua)"
    elif effective_retake:
        tier = 2
        tier_label = "Tầng 2 · Cải thiện"
    elif is_due_mandatory or is_mandatory_group:
        tier = 1
        tier_label = "Tầng 1 · Bắt buộc"
    else:
        tier = 2
        tier_label = "Tầng 2 · Tự chọn"

    # 2. Universal 6-Criterion Workload Rubric (0..10 raw points -> 1..5 level)
    factors: list[str] = []
    raw_score = 0
    nf = fold_vi(name)
    is_light_gened_cat = eff_cat in {
        "political_law",
        "foreign_lang",
        "management",
        "soft_skills_env",
        "intro",
    }
    is_noncredit_cat = eff_cat in {"pe", "defense", "grad_condition"}

    # Criterion 1: Credit volume & weekly contact hours (0..+2)
    if credits >= 4:
        raw_score += 2
        factors.append(f"{credits} TC (+2đ)")
    elif credits > 0 and weekly_periods >= 5:
        raw_score += 2
        factors.append(f"{credits} TC · {weekly_periods} tiết/tuần (+2đ)")
    elif credits == 3:
        raw_score += 1
        factors.append("3 TC (+1đ)")
    else:
        factors.append(f"{credits} TC (+0đ)")

    # Criterion 2: Academic level & canonical knowledge block (0..+3)
    if is_noncredit_cat:
        factors.append("Thể chất / GDQP / Điều kiện tốt nghiệp (+0đ)")
    elif is_light_gened_cat and not is_im_major:
        factors.append("Đại cương xã hội / ngoại ngữ / quản lý / nhập môn (+0đ)")
    elif eff_cat == "math_science":
        raw_score += 1
        factors.append("Toán & KHTN đại cương (+1đ)")
    elif eff_cat == "graduation" or re.fullmatch(r"[A-Z]{2}4\d{3}", upper):
        raw_score += 3
        factors.append(
            "Học phần tốt nghiệp / năm 4 (+3đ)"
            if eff_cat == "graduation"
            else "Học phần nâng cao năm 4 (+3đ)"
        )
    elif re.fullmatch(r"[A-Z]{2}3\d{3}", upper) or eff_cat in {"major_core", "major_elective"}:
        raw_score += 2
        factors.append("Chuyên ngành / Bắt buộc ngành năm 3 (+2đ)")
    elif eff_cat == "major_foundation" or re.fullmatch(r"[A-Z]{2}2\d{3}", upper):
        raw_score += 2
        factors.append("Cơ sở ngành năm 2 (+2đ)")
    else:
        raw_score += 1
        factors.append("Học phần cơ sở (+1đ)")

    # Criterion 3: Practical / Lab / Workshop / Project / BTL intensity (0..+3, curated +4)
    is_grad_proj = eff_cat == "graduation" or any(
        k in nf
        for k in (
            "do an tot nghiep",
            "luan van tot nghiep",
            "khoa luan tot nghiep",
            "do an chuyen nganh",
            "capstone",
        )
    )
    is_lab_or_proj_name = any(
        k in nf
        for k in (
            "thi nghiem",
            "thuc tap",
            "thuc hanh",
            "xuong",
            "do an mon hoc",
            "do an thiet ke",
            "thiet ke",
            "do an ",
        )
    )
    if upper in _CURATED_LAB_POINTS and not is_im_major:
        lab_pts, lab_note = _CURATED_LAB_POINTS[upper]
        raw_score += lab_pts
        factors.append(lab_note)
    elif is_noncredit_cat:
        factors.append("Thực hành thể chất / điều kiện tốt nghiệp (+0đ)")
    elif is_light_gened_cat and not is_im_major:
        factors.append("Chủ yếu lý thuyết (+0đ)")
    elif is_grad_proj:
        raw_score += 3
        factors.append("Đồ án Tốt nghiệp / Luận văn / Đồ án Chuyên ngành (+3đ)")
    elif has_lab_subgroup or is_lab_or_proj_name:
        raw_score += 2
        factors.append(
            "Có nhóm Lab / Thực hành riêng (+2đ)"
            if has_lab_subgroup
            else "Có Thí nghiệm / Thực tập / Xưởng / Đồ án (+2đ)"
        )
    elif re.fullmatch(r"[A-Z]{2}[34]\d{3}", upper) or eff_cat in {"major_core", "major_elective"}:
        raw_score += 1
        factors.append("Có BTL / bài tập chuyên ngành (+1đ)")
    else:
        factors.append("Lý thuyết / bài tập cơ bản (+0đ)")

    # Criterion 4: Foundation gap (TQ / HT / KN) (0..+2)
    if unmet_kn_spec and not effective_retake:
        if concurrent_kn:
            raw_score += 1
            factors.append(f"Học song hành KN/HT {', '.join(unmet_kn_codes)} (+1đ)")
        else:
            raw_score += 2
            factors.append(f"Thiếu nền KN/HT {', '.join(unmet_kn_codes)} (+2đ)")

    # Criterion 5: Prerequisite depth & downstream unlock centrality (0..+1)
    clean_unlocks = tuple(sorted({c.strip().upper() for c in unlocks_codes if c.strip()}))
    clean_unlocks_tq = tuple(sorted({c.strip().upper() for c in unlocks_tq_codes if c.strip()}))
    if (
        credits > 0
        and not is_noncredit_cat
        and not (is_light_gened_cat and not is_im_major)
        and (prereq_tq_ht_count >= 2 or len(clean_unlocks) >= 2)
    ):
        raw_score += 1
        if prereq_tq_ht_count >= 2 and len(clean_unlocks) >= 2:
            factors.append(
                f"Chuỗi {prereq_tq_ht_count} TQ/HT & mở khóa {len(clean_unlocks)} môn (+1đ)"
            )
        elif prereq_tq_ht_count >= 2:
            factors.append(f"Chuỗi tiên quyết sâu ({prereq_tq_ht_count} TQ/HT) (+1đ)")
        else:
            factors.append(f"Môn chốt mở khóa {len(clean_unlocks)} học phần (+1đ)")

    # Criterion 6: Familiarity adjustment for retakes (-2..0)
    if effective_retake:
        raw_score -= 2
        factors.append("Học cải thiện — đã quen môn (-2đ)")

    clamped_score = max(0, min(10, raw_score))
    base_w = _score_to_workload_level(clamped_score)

    # Focus tags & plain-Vietnamese summary reason
    if upper in _CURATED_COURSE_META and not is_im_major:
        _legacy_w, tags, reason = _CURATED_COURSE_META[upper]
        if is_failed_retake:
            reason = "Chưa qua môn — cần đăng ký học lại để đủ điều kiện tốt nghiệp"
        elif effective_retake:
            reason = (
                f"Học cải thiện ({credits}TC) — đã học rồi nên nhẹ đầu hơn môn mới & kéo GPA tốt"
            )
        elif unmet_kn_spec:
            reason = f"Chưa học môn khuyến nghị ({', '.join(unmet_kn_codes)}) — rủi ro hổng nền"
    else:
        tags_list: list[str] = []
        if any(k in nf for k in ("du lieu", "data", "khai pha", "thong ke", "co so du lieu")):
            tags_list.append("data")
        if any(k in nf for k in ("tri tue nhan tao", "hoc may", "hoc sau", "thi giac", "nlp")):
            tags_list.append("ai")
        if any(k in nf for k in ("phan mem", "kien truc", "kiem thu", "web")):
            tags_list.append("se")
        if any(k in nf for k in ("bao mat", "an ninh", "mat ma", "mang")):
            tags_list.append("security")
        if spec_groups:
            if "F.1" in spec_groups and "data" not in tags_list:
                tags_list.append("data")
            if "F.5" in spec_groups and "ai" not in tags_list:
                tags_list.append("ai")
            if "F.2" in spec_groups and "se" not in tags_list:
                tags_list.append("se")
            if "F.4" in spec_groups and "security" not in tags_list:
                tags_list.append("security")
            if "F.3" in spec_groups:
                tags_list.append("cs")

        if is_failed_retake:
            reason = "Chưa qua môn — cần đăng ký học lại để đủ điều kiện tốt nghiệp"
        elif effective_retake:
            tags_list.append("retake")
            reason = f"Học cải thiện ({credits}TC) — đã quen cấu trúc môn, tăng GPA"
        elif is_light_gened_cat and not is_im_major:
            tags_list.append("light")
            reason = "Môn đại cương / quản lý — tải nhẹ, dễ cân bằng lịch"
        elif unmet_kn_spec:
            reason = f"Thiếu môn khuyến nghị ({', '.join(unmet_kn_codes)}) — rủi ro hổng nền"
        elif eff_cat == "graduation":
            reason = "Học phần tốt nghiệp / Thực tập cuối khóa"
        elif re.fullmatch(r"[A-Z]{2}4\d{3}", upper):
            reason = "Môn chuyên ngành nâng cao năm 4"
        elif re.fullmatch(r"[A-Z]{2}3\d{3}", upper):
            reason = "Môn chuyên ngành năm 3"
        elif eff_cat == "major_foundation":
            reason = "Môn cơ sở ngành"
        else:
            reason = "Môn cơ sở / đại cương"
        tags = tuple(dict.fromkeys(tags_list))

    return CourseAssessment(
        code=upper,
        workload=base_w,
        workload_label=_WORKLOAD_LABELS[base_w],
        workload_score=clamped_score,
        workload_factors=tuple(factors),
        tier=tier,
        tier_label=tier_label,
        reason=reason,
        is_project=project,
        is_retake=effective_retake,
        is_unmet_kn_specialty=unmet_kn_spec,
        is_political_skip=pol_skip,
        specialty_groups=spec_groups,
        focus_tags=tags,
        is_failed_retake=is_failed_retake,
        unlocks_codes=clean_unlocks,
        unlocks_tq_codes=clean_unlocks_tq,
        canonical_category=eff_cat,
    )


def _sanitize_track_slug(track_id: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", track_id.strip()).strip("_")
    return cleaned[:32]


def build_program_focus_tracks(
    program: dict[str, Any] | None = None,
    *,
    courses_by_code: dict[str, Any] | None = None,
) -> list[dict[str, str]]:
    """Build dynamic focus-track options `[{id, label}]` for ANY HCMUT major."""
    is_khmt = False
    if program is not None:
        pid = str(program.get("id") or program.get("program_id") or "")
        tracks = program.get("tracks") or []
        track_ids = {str(t.get("id") or "") for t in tracks if isinstance(t, dict)}
        if (program.get("faculty_id") == "cse" and "khoa_hoc_may_tinh" in pid) or {
            "F.1",
            "F.2",
            "F.5",
        }.issubset(track_ids):
            is_khmt = True
    elif courses_by_code and any(c in courses_by_code for c in ("CO3029", "CO3135")):
        is_khmt = True

    if is_khmt:
        return [
            {"id": "all", "label": "Tất cả định hướng"},
            {"id": "data", "label": "Dữ liệu & AI (F.1 / Data)"},
            {"id": "ai", "label": "Trí tuệ nhân tạo (F.5 / AI)"},
            {"id": "se", "label": "Công nghệ Phần mềm (F.2 / SE)"},
            {"id": "security", "label": "An ninh hệ thống & mạng (F.4)"},
            {"id": "cs", "label": "KHMT tổng hợp (F.3)"},
            {"id": "no_specialty", "label": "Chưa khóa chuyên ngành (ẩn nhóm F)"},
        ]

    options: list[dict[str, str]] = [{"id": "all", "label": "Tất cả định hướng"}]
    seen_ids: set[str] = {"all"}
    if program is not None:
        for t in program.get("tracks") or []:
            if not isinstance(t, dict):
                continue
            raw_tid = str(t.get("id") or "").strip()
            slug = _sanitize_track_slug(raw_tid)
            if not slug:
                continue
            opt_id = f"track:{slug}"
            if opt_id in seen_ids:
                continue
            seen_ids.add(opt_id)
            raw_lbl = str(t.get("label") or raw_tid).strip()
            label = raw_lbl if raw_tid in raw_lbl else f"{raw_lbl} ({raw_tid})"
            options.append({"id": opt_id, "label": label})

    if len(options) > 1:
        options.append(
            {"id": "no_specialty", "label": "Chưa khóa chuyên ngành (ẩn tự chọn định hướng)"}
        )
    return options


def focus_relevance(assessment: CourseAssessment, focus: FocusTrack) -> int:
    """Return 0..3 relevance score of a course for either legacy or dynamic `track:<id>` focus."""
    if focus == "all":
        return 1
    if focus == "no_specialty":
        return 2 if not assessment.specialty_groups else 0
    if focus.startswith("track:"):
        target_slug = focus.removeprefix("track:")
        norm_groups = {_sanitize_track_slug(g) for g in assessment.specialty_groups}
        if target_slug in norm_groups or target_slug in assessment.specialty_groups:
            return 1 if assessment.is_unmet_kn_specialty else 3
        return 0
    if focus == "data":
        if assessment.code in {"CO3135", "CO3029"}:
            return 3
        if assessment.code == "CO3027":
            return 1
        if "data" in assessment.focus_tags and not assessment.is_unmet_kn_specialty:
            return 2
        if "F.1" in assessment.specialty_groups or "ai" in assessment.focus_tags:
            return 1
        return 0
    if focus == "ai":
        if assessment.code in {"CO3135", "CO3029", "CO3061", "CO3117"}:
            return 3
        if "ai" in assessment.focus_tags or "F.5" in assessment.specialty_groups:
            return 2
        return 0
    if focus == "se":
        if "F.2" in assessment.specialty_groups or "se" in assessment.focus_tags:
            return 3
        return 0
    if focus == "security":
        if "F.4" in assessment.specialty_groups or "security" in assessment.focus_tags:
            return 3
        return 0
    if focus == "cs":
        return 2 if "F.3" in assessment.specialty_groups else 0
    return 0


_JAPANESE_CODES = ALL_JAPANESE_LANGUAGE_CODES
_POLITICAL_CODES = frozenset({"SP1007", "SP1031", "SP1033", "SP1035", "SP1037", "SP1039", "SP1073"})
_MAJOR_MANDATORY_CODES = frozenset({"CO2017", "CO3001", "CO3005", "CO3093"})
_MAJOR_FOUNDATION_CODES = frozenset({"CO1023", "CO1027", "CO2003", "CO2007", "CO2013", "CO2039"})


def course_catalog_label(
    code: str,
    name: str,
    groups: tuple[str, ...] = (),
    raw_catalog: str = "",
    *,
    canonical_category: str = "",
    track_labels: dict[str, str] | None = None,
) -> tuple[str, str]:
    """Return (short_badge, full_catalog_name) prioritizing program tracks & canonical categories."""
    code_u = code.strip().upper()
    name_f = fold_vi(name)
    raw = " ".join(raw_catalog.split()).strip()
    eff_cat = canonical_category.strip()

    # Demo workspaces store canonical keys directly in `raw_catalog`; normalize cleanly.
    if raw in CANONICAL_CATEGORY_LABELS:
        if not eff_cat:
            eff_cat = raw
        raw = ""
    elif raw.lower() == "ctdt" and eff_cat in CANONICAL_CATEGORY_LABELS:
        raw = ""

    # 1. Program track labels (works for any faculty's tracks, including KHMT F.1..F.5)
    if track_labels:
        matched_tracks = sorted(g for g in groups if g in track_labels)
        if matched_tracks:
            if len(matched_tracks) == 1:
                tid = matched_tracks[0]
                return (f"CN {tid}", track_labels[tid])
            if len(matched_tracks) == 2:
                return (
                    f"CN {'/'.join(matched_tracks)}",
                    f"Chuyên ngành {' / '.join(matched_tracks)}",
                )
            return ("Chuyên ngành", f"Tự chọn chuyên ngành ({'/'.join(matched_tracks)})")

    f_groups = sorted(g for g in groups if g in SPECIALTY_LABELS)

    # 2. Live scraped MyBK CTĐT section header (human Vietnamese label)
    if raw:
        rf = fold_vi(raw)
        if "hoc phan tot nghiep" in rf or "tot nghiep" in rf:
            return ("Tốt nghiệp", raw)
        if "ky nang bo tro" in rf or "ky nang mem" in rf:
            return ("Kỹ năng", raw)
        if "tieng nhat" in rf:
            return ("Tiếng Nhật", raw)
        if "van hoa nhat" in rf:
            return ("Văn hóa Nhật", raw)
        if rf == "toan" or rf.startswith("toan "):
            return ("Toán", raw)
        if "khoa hoc tu nhien" in rf:
            return ("KHTN", raw)
        if "chinh tri" in rf or "phap luat" in rf or "xa hoi" in rf:
            return ("Chính trị · XH", raw)
        if "ngoai ngu" in rf:
            return ("Ngoại ngữ", raw)
        if "nhap mon" in rf:
            return ("Nhập môn", raw)
        if "quoc phong" in rf:
            return ("GDQP", raw)
        if "the chat" in rf:
            return ("Thể chất", raw)
        if "quan ly" in rf or "khoi nghiep" in rf:
            return ("Quản lý", raw)
        if "con nguoi va moi truong" in rf or "ky nang nghe nghiep" in rf:
            return ("Kỹ năng NN", raw)
        if "bat buoc co so nganh" in rf or "co so nganh" in rf:
            return ("Cơ sở ngành", raw)
        if "bat buoc nganh" in rf:
            return ("Bắt buộc ngành", raw)
        if "tu chon nganh" in rf:
            return ("TC ngành", raw)
        if "chuyen nganh" in rf:
            if len(f_groups) == 1:
                return (f"CN {f_groups[0]}", raw)
            return ("Chuyên ngành", raw)
        if "tu chon bo sung" in rf or "tu do" in rf:
            return ("Tự chọn TD", raw)
        short = raw if len(raw) <= 16 else raw[:15].rstrip() + "…"
        return (short, raw)

    # 3. Canonical category from universal catalog
    if eff_cat in CANONICAL_CATEGORY_LABELS:
        if is_cntn_d3_code(code_u):
            return ("CNTN D.3", "Học phần mở rộng CNTN (D.3)")
        if is_shcd_schedulable_code(code_u):
            return ("SHCD", "Sinh hoạt công dân")
        if code_u in REMEDIAL_ENGLISH_CODES:
            return ("AV cơ bản", "Anh văn cơ bản (CCAS_0)")
        if code_u in OISP_SOCIAL_SKILL_CODES:
            return ("Kỹ năng XH", "Kỹ năng xã hội OISP")
        if code_u in SK_SUPPLEMENTARY_CODES or code_u.startswith("SK"):
            return ("Kỹ năng", "Kỹ năng bổ trợ")
        if eff_cat == "foreign_lang" and ("tieng nhat" in name_f or code_u in _JAPANESE_CODES):
            return ("Tiếng Nhật", "Tiếng Nhật")
        if eff_cat == "math_science":
            if code_u.startswith("MT"):
                return ("Toán", "Toán")
            if code_u.startswith(("PH", "CH")):
                return ("KHTN", "Khoa học Tự nhiên")
        if eff_cat == "major_elective" and f_groups:
            if len(f_groups) == 1:
                return (f"CN {f_groups[0]}", SPECIALTY_LABELS[f_groups[0]])
            if len(f_groups) == 2:
                return (f"CN {'/'.join(f_groups)}", f"Chuyên ngành {' / '.join(f_groups)}")
            return ("Chuyên ngành", f"Tự chọn chuyên ngành ({'/'.join(f_groups)})")
        if eff_cat == "major_elective" and is_project_course(code_u, name, 1, groups):
            return ("Đồ án", "Tự chọn ngành / Đồ án")
        return CANONICAL_CATEGORY_LABELS[eff_cat]

    # 4. Smart legacy fallback for cached JSON / demo / programs without CTĐT section headers
    if is_cntn_d3_code(code_u):
        return ("CNTN D.3", "Học phần mở rộng CNTN (D.3)")
    if is_shcd_schedulable_code(code_u):
        return ("SHCD", "Sinh hoạt công dân")
    if code_u in REMEDIAL_ENGLISH_CODES:
        return ("AV cơ bản", "Anh văn cơ bản (CCAS_0)")
    if code_u in OISP_SOCIAL_SKILL_CODES:
        return ("Kỹ năng XH", "Kỹ năng xã hội OISP")
    if code_u in SK_SUPPLEMENTARY_CODES or code_u.startswith("SK"):
        return ("Kỹ năng", "Kỹ năng bổ trợ")
    if "tieng nhat" in name_f or code_u in _JAPANESE_CODES:
        return ("Tiếng Nhật", "Tiếng Nhật")
    if code_u == "SP1043" or "van hoa nhat" in name_f:
        return ("Văn hóa Nhật", "Văn hóa Nhật")
    if code_u == "SP1041" or "ky nang mem" in name_f:
        return ("Kỹ năng", "Kỹ năng bổ trợ")
    if code_u == "CO2001" or "ky nang chuyen nghiep" in name_f:
        return ("Kỹ năng NN", "Kỹ năng nghề nghiệp chuyên nghiệp")
    if code_u.startswith("LA") or "B.2" in groups:
        return ("Ngoại ngữ", "Ngoại ngữ")
    if code_u in _POLITICAL_CODES or "B.1" in groups:
        return ("Chính trị · XH", "Kinh tế - Chính trị - Xã hội - Luật")
    if is_management_b23(code_u, groups):
        return ("Quản lý", "Kiến thức quản lý / khởi nghiệp")
    if pe_part(code_u, name, groups) is not None or code_u.startswith("PE"):
        return ("Thể chất", "Giáo dục thể chất")
    if code_u.startswith("MI"):
        return ("GDQP", "Giáo dục quốc phòng")
    if code_u == "CO1005":
        return ("Nhập môn", "Nhập môn")
    if code_u.startswith("MT") or code_u in {"CO1007", "CO2011"}:
        return ("Toán", "Toán")
    if code_u.startswith(("PH", "CH")):
        return ("KHTN", "Khoa học Tự nhiên")
    if code_u in {"CO3335", "CO4029", "CO4337"} or "H" in groups:
        return ("Tốt nghiệp", "Học phần tốt nghiệp")
    if is_project_course(code_u, name, 1, groups) or "E.1" in groups or "E.2" in groups:
        return ("Đồ án", "Tự chọn ngành / Đồ án")
    if f_groups:
        if len(f_groups) == 1:
            return (f"CN {f_groups[0]}", SPECIALTY_LABELS[f_groups[0]])
        if len(f_groups) == 2:
            return (f"CN {'/'.join(f_groups)}", f"Chuyên ngành {' / '.join(f_groups)}")
        return ("Chuyên ngành", f"Tự chọn chuyên ngành ({'/'.join(f_groups)})")
    if code_u in _MAJOR_MANDATORY_CODES or "C" in groups:
        return ("Bắt buộc ngành", "Bắt buộc ngành")
    if (
        code_u in _MAJOR_FOUNDATION_CODES
        or "D" in groups
        or re.fullmatch(r"[A-Z]{2}[12]\d{3}", code_u)
    ):
        return ("Cơ sở ngành", "Bắt buộc cơ sở ngành")
    if re.fullmatch(r"[A-Z]{2}[34]\d{3}", code_u):
        return ("Chuyên ngành", "Chuyên ngành")
    return ("Tự chọn", "Khối kiến thức khác")


# ---------------------------------------------------------------------------
# Rubric 3: Curriculum Progress & Graduation Gates Health Evaluator
# ---------------------------------------------------------------------------


def grade_counts_as_attempted(grade: Any) -> bool:
    """Return True iff a Grade record counts as having attempted/studied the course for HT (prior).

    Withdrawn (``RT``/``W``/``17.0``) and pending/ungraded (``CH``/``I``/``13.0``/``15.0``)
    records NEVER satisfy HT, whereas failed attempts (``F``, ``KD``, ``CT``, ``VT``, numeric
    ``0.0..3.9``) and passed grades DO.
    """
    raw_lt = str(getattr(grade, "letter", None) or "").strip()
    score = getattr(grade, "score", None)
    if not raw_lt and score is None:
        return bool(getattr(grade, "attempted", False))
    return is_grade_attempted(grade)


def _is_qlcn_program(program_id: str) -> bool:
    """Return True if ``program_id`` identifies Khoa Quản lý Công nghiệp (QLCN)."""
    return is_qlcn_program(program_id)


def assess_tctd_warning(
    code: str,
    name: str,
    *,
    outside_ctdt: bool,
    canonical_category: str = "",
    program_id: str = "",
    b23_done: bool = False,
    free_elective_satisfied: bool = False,
    home_category: str = "",
    credits: int = 3,
    taken_codes: Iterable[str] = (),
    ctdt_codes: Iterable[str] = (),
    faculty_name: str = "",
) -> dict[str, str] | None:
    """Assess HCMUT QĐ 2928 + HK222/HK251 eligibility notice for an outside-CTĐT (TCTD) course."""
    if not outside_ctdt:
        return None

    upper = (code or "").strip().upper()
    eff_home = (home_category or "").strip() or _infer_fallback_category(upper, name or "", ())
    ctx = TctdStudentContext(
        program_id=program_id,
        faculty_name=faculty_name,
        ctdt_codes=frozenset(str(c).strip().upper() for c in ctdt_codes if str(c).strip()),
        taken_codes=frozenset(
            str(c).strip().upper()
            for c in taken_codes
            if str(c).strip() and str(c).strip().upper() != upper
        ),
        b23_done=b23_done,
        free_elective_satisfied=free_elective_satisfied,
    )
    verdict = evaluate_tctd_eligibility(
        upper,
        name or "",
        credits=credits,
        home_cat=eff_home,
        ctx=ctx,
        canonical_category=canonical_category,
        strict_b23_block=b23_done,
    )
    return {
        "severity": verdict.severity,
        "message": verdict.note,
    }


__all__ = [
    "B23_MANAGEMENT_CODES",
    "CANONICAL_CATEGORY_LABELS",
    "COURSE_TCTL_GATES",
    "POLITICAL_CHAIN",
    "SPECIALTY_LABELS",
    "YEAR_THRESHOLDS",
    "_CURATED_COURSE_META",
    "_CURATED_LAB_POINTS",
    "_JAPANESE_CODES",
    "_MAJOR_FOUNDATION_CODES",
    "_MAJOR_MANDATORY_CODES",
    "_POLITICAL_CODES",
    "_WORKLOAD_LABELS",
    "AcademicStanding",
    "CourseAssessment",
    "_infer_fallback_category",
    "_is_qlcn_program",
    "_sanitize_track_slug",
    "_score_to_workload_level",
    "assess_course",
    "assess_tctd_warning",
    "build_program_focus_tracks",
    "check_tctl_gate",
    "check_tctl_gate_with_tag",
    "course_catalog_label",
    "evaluate_standing",
    "focus_relevance",
    "grade_counts_as_attempted",
    "is_management_b23",
    "is_non_gpa_category_or_code",
    "is_non_gpa_course",
    "is_project_course",
    "is_retake_eligible_course",
    "reconcile_earned_credits",
]

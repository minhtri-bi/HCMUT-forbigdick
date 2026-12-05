"""HCMUT academic standing, TCTL gates, and course workload/focus intelligence.

Works generically for any HCMUT program scraped from MyBK CTĐT, and automatically
enriches Computer Science (2024_MT_KHMT) courses with verified specialty blocks
(F.1-F.5), strict prerequisite/recommended tags, and workload assessments when available.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path
from typing import Any, Literal
from unicodedata import combining, normalize

FocusTrack = Literal["data", "ai", "se", "security", "cs", "no_specialty", "all"]
Tier2Mode = Literal["balanced", "prefer_new", "prefer_retake", "new_only", "retake_only"]
RetakeThreshold = Literal["C+", "C", "D+", "D"]
RankMode = Literal["balanced", "max_credits", "keep_d1", "light_load", "gpa_boost", "free_days"]

PLAN_RANKING_WEIGHTS: dict[RankMode, dict[str, int]] = {
    "balanced": {
        "credits_progress": 18,
        "curriculum_unlock": 12,
        "d1_stability": 18,
        "workload_balance": 16,
        "academic_fit": 12,
        "seat_safety": 8,
        "schedule_quality": 8,
        "weekly_rhythm": 8,
    },
    "max_credits": {
        "credits_progress": 28,
        "curriculum_unlock": 16,
        "d1_stability": 14,
        "workload_balance": 12,
        "academic_fit": 10,
        "seat_safety": 8,
        "schedule_quality": 6,
        "weekly_rhythm": 6,
    },
    "keep_d1": {
        "credits_progress": 14,
        "curriculum_unlock": 8,
        "d1_stability": 30,
        "workload_balance": 12,
        "academic_fit": 6,
        "seat_safety": 18,
        "schedule_quality": 6,
        "weekly_rhythm": 6,
    },
    "light_load": {
        "credits_progress": 10,
        "curriculum_unlock": 5,
        "d1_stability": 14,
        "workload_balance": 26,
        "academic_fit": 5,
        "seat_safety": 8,
        "schedule_quality": 14,
        "weekly_rhythm": 18,
    },
    "gpa_boost": {
        "credits_progress": 12,
        "curriculum_unlock": 4,
        "d1_stability": 14,
        "workload_balance": 20,
        "academic_fit": 28,
        "seat_safety": 8,
        "schedule_quality": 6,
        "weekly_rhythm": 8,
    },
    "free_days": {
        "credits_progress": 10,
        "curriculum_unlock": 5,
        "d1_stability": 14,
        "workload_balance": 14,
        "academic_fit": 5,
        "seat_safety": 8,
        "schedule_quality": 16,
        "weekly_rhythm": 28,
    },
}

PLAN_RANKING_LABELS: dict[RankMode, str] = {
    "balanced": "Hợp lý nhất (8 tiêu chí · 100đ)",
    "max_credits": "Đua tiến độ (Đủ TC & Mở khóa)",
    "keep_d1": "An toàn ĐKMH (Giữ Đ1 & Thoáng chỗ)",
    "light_load": "Nhẹ nhàng & Lịch gọn",
    "gpa_boost": "Kéo GPA tối đa (Cải thiện hiệu quả)",
    "free_days": "Gom ngày học (Dư ngày trống BTL)",
}

_PLAN_RANKING_CRITERIA: tuple[tuple[str, str, str], ...] = (
    (
        "credits_progress",
        "Tiến độ tín chỉ & môn bắt buộc",
        "Đạt sát trần tín chỉ mục tiêu và ưu tiên bao gồm các môn Tầng 1 bắt buộc / học lại chưa qua.",
    ),
    (
        "curriculum_unlock",
        "Mở khóa lộ trình & gắn kết CN",
        "Ưu tiên môn mở khóa tiên quyết/khuyến nghị cho các kỳ sau và giữ các môn chuyên ngành F đồng nhất, tránh phân tán Liên chuyên ngành.",
    ),
    (
        "d1_stability",
        "Độ ổn định Đợt 1",
        "Giữ nguyên tối đa các nhóm lớp đã đăng ký ở Đợt 1, giảm rủi ro phải bấm đổi nhóm mất chỗ.",
    ),
    (
        "workload_balance",
        "Sức chịu tải cả kỳ (Đ1 + Đ2)",
        "Cân đối độ nặng trung bình toàn học kỳ (tính cả Đợt 1 + Đợt 2), tránh chồng ≥ 3 môn nặng BTL/Lab cùng kỳ và tránh hổng nền KN.",
    ),
    (
        "academic_fit",
        "Độ khớp mục tiêu & đòn bẩy GPA",
        "Khớp định hướng chuyên ngành, chế độ Tầng 2 (môn mới / cải thiện) và ưu tiên môn cải thiện có đòn bẩy kéo GPA cao.",
    ),
    (
        "seat_safety",
        "An toàn sĩ số lớp",
        "Ưu tiên nhóm lớp còn nhiều chỗ trống, tránh các lớp sát chỗ (≤ 10 suất) hoặc đã đầy.",
    ),
    (
        "schedule_quality",
        "Chất lượng di chuyển & nghỉ trưa",
        "Hạn chế chuyển cơ sở (CS1 ↔ CS2) trong ngày, tránh học liền qua trưa (Tiết 6 → 7) và giảm tiết chờ trống vô ích.",
    ),
    (
        "weekly_rhythm",
        "Nhịp tuần & ngày trống làm BTL",
        "Gom lịch gọn để dư ngày trống T2–T6 làm BTL/tự học, hạn chế học Thứ 7, tránh ngày quá tải (> 7 tiết/ngày) và né ca Tiết 1 / tối muộn.",
    ),
)


def build_plan_ranking_rubric(rank_mode: RankMode = "balanced") -> list[dict[str, Any]]:
    """Return the 8-criterion 100-point plan ranking rubric with active weights for rank_mode."""
    weights = PLAN_RANKING_WEIGHTS.get(rank_mode, PLAN_RANKING_WEIGHTS["balanced"])
    return [
        {
            "key": key,
            "label": label,
            "max_score": weights[key],
            "detail": detail,
        }
        for key, label, detail in _PLAN_RANKING_CRITERIA
    ]


# Transparent 5-criterion HCMUT Workload Rubric (0-10 raw points -> 1..5 level).
WORKLOAD_RUBRIC: tuple[dict[str, str], ...] = (
    {
        "criterion": "1. Quy mô tín chỉ & giờ học",
        "range": "0 đến +2 điểm",
        "detail": "≤ 2 TC (+0đ); 3 TC (+1đ); ≥ 4 TC hoặc học ≥ 5 tiết/tuần (+2đ).",
    },
    {
        "criterion": "2. Cấp độ & độ sâu học phần",
        "range": "0 đến +3 điểm",
        "detail": "Quản lý/Chính trị/Ngoại ngữ (+0đ); Toán/KHTN đại cương (+1đ); Cơ sở ngành năm 2 hoặc Chuyên ngành năm 3 (+2đ); Chuyên ngành nâng cao năm 4 (+3đ).",
    },
    {
        "criterion": "3. Thực hành / BTL / Lab",
        "range": "0 đến +3 điểm",
        "detail": "Chủ yếu lý thuyết (+0đ); Có BTL/bài tập vừa (+1đ); Tách nhóm Lab/TN riêng hoặc tốn giờ BTL (+2đ); Nặng Lab/BTL/Code/Toán chuyên sâu (+3đ); môn lõi cực nặng như Compiler (+4đ).",
    },
    {
        "criterion": "4. Độ hổng nền tảng (KN)",
        "range": "0 đến +2 điểm",
        "detail": "Đủ toàn bộ tiên quyết & khuyến nghị (+0đ); Môn KN đang học song hành kỳ này (+1đ); Chưa học môn KN nền tảng của chuyên ngành (+2đ).",
    },
    {
        "criterion": "5. Độ quen thuộc (Học cải thiện)",
        "range": "-2 đến 0 điểm",
        "detail": "Môn mới hoàn toàn (+0đ); Học cải thiện — đã nắm cấu trúc đề/BTL (-2đ, tối thiểu mức 1/5).",
    },
)

WORKLOAD_SCALE: tuple[dict[str, str], ...] = (
    {
        "level": "1/5",
        "score": "0 – 1đ",
        "label": "Rất nhẹ",
        "example": "Quản lý B.2.3, Lý luận Chính trị",
    },
    {
        "level": "2/5",
        "score": "2 – 3đ",
        "label": "Nhẹ",
        "example": "Học cải thiện, chuyên ngành nhập môn nhẹ",
    },
    {
        "level": "3/5",
        "score": "4 – 5đ",
        "label": "Vừa sức",
        "example": "Chuyên ngành 3 TC đã vững nền tảng",
    },
    {
        "level": "4/5",
        "score": "6 – 7đ",
        "label": "Khá nặng",
        "example": "Môn 4 TC nặng BTL/Lab, AI/ML/Hệ thống",
    },
    {
        "level": "5/5",
        "score": "≥ 8đ",
        "label": "Rất nặng",
        "example": "Môn lõi cực nặng BTL hoặc thiếu KN nền",
    },
)

# Official HCMUT class-group prefixes across programs/faculties.
HCMUT_CLASS_PREFIXES: dict[str, str] = {
    "L": "Đại trà / Chuẩn",
    "CC": "Tiếng Anh / CLC",
    "A": "Định hướng Nhật (ĐHNB)",
    "TN": "Kỹ sư Tài năng",
    "VP": "PFIEV (Việt - Pháp)",
    "CN": "Cử nhân / Quốc tế",
    "DT": "Đào tạo quốc tế",
    "TT": "Tiên tiến",
    "P": "Tăng cường / Dự bị",
    "K": "Khối đặc thù",
}


def summarize_workspace_prefixes(section_groups: Iterable[str]) -> list[dict[str, Any]]:
    """Count official HCMUT class prefixes present in the workspace's open sections."""
    counts: Counter[str] = Counter()
    for grp in section_groups:
        m = re.match(r"^([A-Za-z]+)", grp.strip())
        if not m:
            continue
        pref = m.group(1).upper()
        if pref in HCMUT_CLASS_PREFIXES:
            counts[pref] += 1
    return [
        {"code": code, "label": HCMUT_CLASS_PREFIXES[code], "count": cnt}
        for code, cnt in counts.most_common()
    ]


# Official HCMUT year-level accumulated-credit (TCTL) thresholds.
YEAR_THRESHOLDS = (
    ("SV_N4", 85),
    ("SV_N3", 55),
    ("SV_N2", 28),
    ("SV_N1", 0),
)

# Specific HCMUT graduation/internship minimum accumulated credits.
COURSE_TCTL_GATES: dict[str, tuple[int, str]] = {
    "CO3335": (83, "Thực tập ngoài trường yêu cầu ≥ 83 TC tích lũy"),
    "CO4029": (89, "Đồ án Chuyên ngành yêu cầu ≥ 89 TC tích lũy"),
    "CO4337": (105, "Đồ án Tốt nghiệp yêu cầu ≥ 105 TC tích lũy"),
}

# Political theory standard HCMUT progression (Ministry of Education / CTĐT 2024).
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

# Curated workload (1=Rất nhẹ .. 5=Rất nặng/hổng nền) and domain tags for 2024 KHMT.
# Used as enrichment; unknown courses fall back cleanly to code-level heuristics.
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
        "Giải tích 2 (4TC) — học cải thiện nhẹ đầu hơn môn mới, kéo GPA mạnh & ôn toán nền ML/Data",
    ),
    "PH1003": (3, ("retake",), "Vật lý 1 (4TC) — học cải thiện kéo GPA"),
}


def fold_vi(text: str) -> str:
    """Accent-insensitive lowercase folding for Vietnamese text matching."""
    decomposed = normalize("NFKD", text.casefold()).replace("đ", "d")
    return " ".join("".join(ch for ch in decomposed if not combining(ch)).split())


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
    """Guard against MyBK CTĐT header double-counting (e.g. reporting 80 TC when passed sum is 40)."""
    if header_earned is None:
        return (computed_earned if computed_earned > 0 else None, None)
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


def check_tctl_gate(code: str, standing: AcademicStanding) -> str | None:
    """Return a Vietnamese blocking reason if projected TCTL is insufficient for this course."""
    upper = code.upper()
    if upper in COURSE_TCTL_GATES:
        req, msg = COURSE_TCTL_GATES[upper]
        if standing.projected_tctl < req:
            return f"{msg} (dự kiến hiện có {standing.projected_tctl} TC)"
        return None
    if re.fullmatch(r"[A-Z]{2}4\d{3}", upper) and not standing.unlocks_4xxx:
        return (
            f"Môn năm 4 ({upper}) yêu cầu bậc SV_N4 (≥ 85 TC tích lũy; "
            f"dự kiến hiện có {standing.projected_tctl} TC)"
        )
    if re.fullmatch(r"[A-Z]{2}3\d{3}", upper) and not standing.unlocks_3xxx:
        return (
            f"Môn năm 3 ({upper}) yêu cầu bậc SV_N3 (≥ 55 TC tích lũy; "
            f"dự kiến hiện có {standing.projected_tctl} TC)"
        )
    return None


def is_project_course(code: str, name: str, credits: int, groups: tuple[str, ...]) -> bool:
    """Detect 1-TC project courses (Đồ án E.1/E.2) cleanly for any major."""
    if any(g in {"E.1", "E.2"} for g in groups):
        return True
    folded = fold_vi(name)
    if credits <= 1 and ("do an" in folded or "project" in folded):
        return True
    return code.upper() in {"CO3009", "CO3099", "CO3101", "CO3103", "CO3105", "CO3107", "CO3109"}


def is_management_b23(code: str, groups: tuple[str, ...]) -> bool:
    """Detect HCMUT B.2.3 General Management elective (max 1 course / 3 TC needed)."""
    if "B.2.3" in groups:
        return True
    return code.upper() in {"IM1013", "IM1023", "IM1025", "IM1027", "IM1031", "ME1019"}


# Standard HCMUT Physical Education (Giáo dục Thể chất — Block J) part codes.
_PE_PART1_CODES = frozenset(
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
_PE_PART2_CODES = frozenset(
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
_PE_PART3_CODES = frozenset({"PE1003"})


def pe_part(code: str, name: str, groups: tuple[str, ...]) -> int | None:
    """Return HCMUT Physical Education part number (1, 2, or 3) if the course is PE."""
    upper = code.upper()
    if not upper.startswith("PE") and not any(g == "J" or g.startswith("J.") for g in groups):
        return None
    if "J.1" in groups:
        return 1
    if "J.2" in groups:
        return 2
    if "J.3" in groups:
        return 3
    m = re.search(r"(?:hoc\s+phan|hp|phan)\s*([123])\b", fold_vi(name))
    if m:
        return int(m.group(1))
    if upper in _PE_PART1_CODES:
        return 1
    if upper in _PE_PART2_CODES:
        return 2
    if upper in _PE_PART3_CODES:
        return 3
    return None


def is_retake_eligible_course(code: str, name: str, credits: int, groups: tuple[str, ...]) -> bool:
    """Return False for 0-credit or non-GPA courses (PE, Quốc phòng, K) that never warrant retake."""
    if credits <= 0:
        return False
    upper = code.upper()
    if pe_part(upper, name, groups) is not None:
        return False
    if upper.startswith(("MI", "SA")):
        return False
    return not any(g in {"I", "J", "K"} or g.startswith("J.") for g in groups)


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
) -> CourseAssessment:
    """Assess course tier (1=Mandatory, 2=Elective/Retake), transparent rubric workload, and tags."""
    upper = code.upper()
    spec_groups = tuple(sorted(g for g in groups if g.startswith("F.")))
    project = is_project_course(upper, name, credits, groups)

    # Detect political theory jump-ahead vs concurrent study.
    pol_skip = False
    if upper in POLITICAL_CHAIN:
        prev = POLITICAL_CHAIN[upper]
        if prev not in earned_codes and prev not in active_or_d1_codes:
            pol_skip = True

    unmet_kn_spec = bool(unmet_kn_codes) and (bool(spec_groups) or upper.startswith(("CO3", "CO4")))
    concurrent_kn = bool(unmet_kn_codes) and all(c in active_or_d1_codes for c in unmet_kn_codes)

    # 1. Unified 2-Tier Classification (Tier 1 = Mandatory / Failed; Tier 2 = Elective & GPA Retake)
    effective_retake = (
        is_retake
        and not is_failed_retake
        and is_retake_eligible_course(upper, name, credits, groups)
    )
    is_mandatory_group = any(g in {"A", "B.1", "C", "D", "I"} for g in groups) and not spec_groups
    is_due_mandatory = mandatory_term is not None and mandatory_term <= target_semester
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

    # 2. Transparent 5-Criterion Workload Rubric (0..10 raw points -> 1..5 level)
    factors: list[str] = []
    raw_score = 0

    # Criterion 1: Credit volume & weekly contact hours (0..2)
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

    # Criterion 2: Academic level / depth (0..3)
    if upper.startswith(("PE", "MI")):
        factors.append("Giáo dục thể chất / Quốc phòng (+0đ)")
    elif (
        upper.startswith(("SP", "IM", "LA")) or is_management_b23(upper, groups) or "B.1" in groups
    ):
        factors.append("Đại cương xã hội / quản lý (+0đ)")
    elif upper.startswith(("MT", "PH", "CH")):
        raw_score += 1
        factors.append("Toán / KHTN đại cương (+1đ)")
    elif re.fullmatch(r"[A-Z]{2}4\d{3}", upper):
        raw_score += 3
        factors.append("Chuyên ngành nâng cao năm 4 (+3đ)")
    elif re.fullmatch(r"[A-Z]{2}3\d{3}", upper):
        raw_score += 2
        factors.append("Chuyên ngành năm 3 (+2đ)")
    elif re.fullmatch(r"[A-Z]{2}2\d{3}", upper):
        raw_score += 2
        factors.append("Cơ sở ngành năm 2 (+2đ)")
    else:
        raw_score += 1
        factors.append("Học phần cơ sở (+1đ)")

    # Criterion 3: Practical / BTL / Lab load (0..3)
    if upper in _CURATED_LAB_POINTS:
        lab_pts, lab_note = _CURATED_LAB_POINTS[upper]
        raw_score += lab_pts
        factors.append(lab_note)
    elif upper.startswith(("PE", "MI")):
        factors.append("Thực hành thể chất / điều kiện tốt nghiệp (+0đ)")
    elif upper.startswith(("SP", "IM", "LA")) or is_management_b23(upper, groups):
        factors.append("Chủ yếu lý thuyết (+0đ)")
    elif has_lab_subgroup:
        raw_score += 2
        factors.append("Có nhóm thực hành / Lab riêng (+2đ)")
    elif re.fullmatch(r"[A-Z]{2}[34]\d{3}", upper):
        raw_score += 1
        factors.append("Có BTL / bài tập chuyên ngành (+1đ)")
    else:
        raw_score += 1
        factors.append("Bài tập định kỳ vừa (+1đ)")

    # Criterion 4: Foundation / KN gap (0..2)
    if unmet_kn_spec and not effective_retake:
        if concurrent_kn:
            raw_score += 1
            factors.append(f"KN {', '.join(unmet_kn_codes)} học song hành (+1đ)")
        else:
            raw_score += 2
            factors.append(f"Thiếu KN nền {', '.join(unmet_kn_codes)} (+2đ)")

    # Criterion 5: Familiarity adjustment for retakes (-2..0)
    if effective_retake:
        raw_score -= 2
        factors.append("Học cải thiện — đã quen môn (-2đ)")

    clamped_score = max(0, min(10, raw_score))
    base_w = _score_to_workload_level(clamped_score)

    # Focus tags & plain-Vietnamese summary reason
    if upper in _CURATED_COURSE_META:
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
        folded = fold_vi(name)
        tags_list: list[str] = []
        if any(k in folded for k in ("du lieu", "data", "khai pha", "thong ke", "co so du lieu")):
            tags_list.append("data")
        if any(k in folded for k in ("tri tue nhan tao", "hoc may", "hoc sau", "thi giac", "nlp")):
            tags_list.append("ai")
        if any(k in folded for k in ("phan mem", "kien truc", "kiem thu", "web")):
            tags_list.append("se")
        if any(k in folded for k in ("bao mat", "an ninh", "mat ma", "mang")):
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
        elif upper.startswith(("SP", "IM")) or is_management_b23(upper, groups):
            tags_list.append("light")
            reason = "Môn đại cương / quản lý — tải nhẹ, dễ cân bằng lịch"
        elif unmet_kn_spec:
            reason = f"Thiếu môn khuyến nghị ({', '.join(unmet_kn_codes)}) — rủi ro hổng nền"
        elif re.fullmatch(r"[A-Z]{2}4\d{3}", upper):
            reason = "Môn chuyên ngành nâng cao năm 4"
        elif re.fullmatch(r"[A-Z]{2}3\d{3}", upper):
            reason = "Môn chuyên ngành năm 3"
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
        unlocks_codes=tuple(sorted({c.strip().upper() for c in unlocks_codes if c.strip()})),
    )


def focus_relevance(assessment: CourseAssessment, focus: FocusTrack) -> int:
    """Return 0..3 relevance score of a course for the chosen focus track."""
    if focus == "all":
        return 1
    if focus == "no_specialty":
        return 2 if not assessment.specialty_groups else 0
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


_JAPANESE_CODES = frozenset(
    {
        "LA1045",
        "LA1047",
        "LA2017",
        "LA2019",
        "LA2021",
        "LA2023",
        "LA2025",
        "LA2027",
        "LA3025",
        "LA3027",
        "LA4007",
        "LA4009",
    }
)
_POLITICAL_CODES = frozenset({"SP1007", "SP1031", "SP1033", "SP1035", "SP1037", "SP1039"})
_MAJOR_MANDATORY_CODES = frozenset({"CO2017", "CO3001", "CO3005", "CO3093"})
_MAJOR_FOUNDATION_CODES = frozenset({"CO1023", "CO1027", "CO2003", "CO2007", "CO2013", "CO2039"})


def course_catalog_label(
    code: str,
    name: str,
    groups: tuple[str, ...] = (),
    raw_catalog: str = "",
) -> tuple[str, str]:
    """Return (short_badge, full_catalog_name) from MyBK CTĐT header or HCMUT rules."""
    code_u = code.strip().upper()
    name_f = fold_vi(name)
    f_groups = sorted(g for g in groups if g in SPECIALTY_LABELS)
    raw = " ".join(raw_catalog.split()).strip()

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

    # Smart fallback for cached JSON / demo / programs without CTĐT section headers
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
    pkg_root = Path(__file__).resolve().parents[2]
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

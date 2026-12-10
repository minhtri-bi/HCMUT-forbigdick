"""Universal multi-faculty HCMUT academic rules & 3-Layer Rubric Suite (Layer 1)."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Literal

from ..domain.grade import is_grade_attempted
from ..domain.models import (
    FocusTrack,
    RankMode,
)
from ..domain.text import (
    fold_vi,
    infer_student_intake_year,
    infer_target_semester_for_intake,
    is_summer_term,
)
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
from .tracks import (
    detect_class_prefix_from_progress,
)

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

_BLOCK_DISPLAY_ORDER: tuple[str, ...] = (
    "math_science",
    "political_law",
    "foreign_lang",
    "management",
    "soft_skills_env",
    "intro",
    "major_foundation",
    "major_core",
    "major_elective",
    "free_elective",
    "graduation",
)

# Rubric 2 (v2): 4-Pillar · 12-Criterion · 100-Point Plan Ranking Rubric across 9 student goals.
# Every mode's weights sum to EXACTLY 100.
PLAN_RANKING_PILLARS: tuple[dict[str, str], ...] = (
    {
        "id": "progress",
        "label": "1. Tiến độ & Điều kiện TN",
        "short_label": "Tiến độ & ĐK TN",
    },
    {
        "id": "capstone",
        "label": "2. Đường băng Đồ án & CTĐT",
        "short_label": "Đường băng Đồ án & CTĐT",
    },
    {
        "id": "schedule",
        "label": "3. Quỹ trống tuần & Nhịp học",
        "short_label": "Quỹ trống tuần & Nhịp học",
    },
    {
        "id": "safety",
        "label": "4. Học thuật & An toàn ĐKMH",
        "short_label": "Học thuật & An toàn ĐKMH",
    },
)

_PILLAR_LABEL_MAP: dict[str, str] = {p["id"]: p["label"] for p in PLAN_RANKING_PILLARS}

PLAN_RANKING_WEIGHTS: dict[RankMode, dict[str, int]] = {
    "balanced": {
        "credits_progress": 13,
        "roadmap_timing": 7,
        "zero_credit_compliance": 5,
        "capstone_runway": 9,
        "curriculum_unlock": 9,
        "block_quota_fit": 5,
        "weekly_rhythm": 10,
        "schedule_quality": 6,
        "workload_balance": 11,
        "academic_fit": 8,
        "d1_stability": 10,
        "seat_safety": 7,
    },
    "on_track": {
        "credits_progress": 15,
        "roadmap_timing": 16,
        "zero_credit_compliance": 8,
        "capstone_runway": 12,
        "curriculum_unlock": 14,
        "block_quota_fit": 8,
        "weekly_rhythm": 4,
        "schedule_quality": 4,
        "workload_balance": 6,
        "academic_fit": 4,
        "d1_stability": 5,
        "seat_safety": 4,
    },
    "capstone_prep": {
        "credits_progress": 10,
        "roadmap_timing": 10,
        "zero_credit_compliance": 10,
        "capstone_runway": 20,
        "curriculum_unlock": 15,
        "block_quota_fit": 7,
        "weekly_rhythm": 7,
        "schedule_quality": 4,
        "workload_balance": 6,
        "academic_fit": 4,
        "d1_stability": 4,
        "seat_safety": 3,
    },
    "free_days": {
        "credits_progress": 7,
        "roadmap_timing": 4,
        "zero_credit_compliance": 3,
        "capstone_runway": 6,
        "curriculum_unlock": 4,
        "block_quota_fit": 3,
        "weekly_rhythm": 30,
        "schedule_quality": 13,
        "workload_balance": 10,
        "academic_fit": 4,
        "d1_stability": 9,
        "seat_safety": 7,
    },
    "max_credits": {
        "credits_progress": 22,
        "roadmap_timing": 9,
        "zero_credit_compliance": 5,
        "capstone_runway": 12,
        "curriculum_unlock": 12,
        "block_quota_fit": 7,
        "weekly_rhythm": 4,
        "schedule_quality": 4,
        "workload_balance": 7,
        "academic_fit": 5,
        "d1_stability": 8,
        "seat_safety": 5,
    },
    "keep_d1": {
        "credits_progress": 10,
        "roadmap_timing": 5,
        "zero_credit_compliance": 3,
        "capstone_runway": 5,
        "curriculum_unlock": 5,
        "block_quota_fit": 4,
        "weekly_rhythm": 6,
        "schedule_quality": 6,
        "workload_balance": 8,
        "academic_fit": 5,
        "d1_stability": 27,
        "seat_safety": 16,
    },
    "light_load": {
        "credits_progress": 7,
        "roadmap_timing": 4,
        "zero_credit_compliance": 3,
        "capstone_runway": 5,
        "curriculum_unlock": 4,
        "block_quota_fit": 3,
        "weekly_rhythm": 18,
        "schedule_quality": 13,
        "workload_balance": 21,
        "academic_fit": 5,
        "d1_stability": 10,
        "seat_safety": 7,
    },
    "gpa_boost": {
        "credits_progress": 9,
        "roadmap_timing": 4,
        "zero_credit_compliance": 2,
        "capstone_runway": 5,
        "curriculum_unlock": 4,
        "block_quota_fit": 4,
        "weekly_rhythm": 6,
        "schedule_quality": 5,
        "workload_balance": 16,
        "academic_fit": 28,
        "d1_stability": 10,
        "seat_safety": 7,
    },
    "exam_safe": {
        "credits_progress": 9,
        "roadmap_timing": 5,
        "zero_credit_compliance": 4,
        "capstone_runway": 8,
        "curriculum_unlock": 5,
        "block_quota_fit": 4,
        "weekly_rhythm": 13,
        "schedule_quality": 9,
        "workload_balance": 25,
        "academic_fit": 5,
        "d1_stability": 8,
        "seat_safety": 5,
    },
}

PLAN_RANKING_LABELS: dict[RankMode, str] = {
    "balanced": "Hợp lý nhất (4 trụ cột · 12 tiêu chí · 100đ)",
    "on_track": "Đúng tiến độ ra trường (KHGD & Tiên quyết)",
    "capstone_prep": "Dọn đường Đồ án (Giảm tải năm cuối & Mở khóa)",
    "free_days": "Trống tuần tối đa (Ngày & buổi trống T2–T6)",
    "max_credits": "Đua tiến độ (Đủ TC & Mở khóa)",
    "keep_d1": "An toàn ĐKMH (Giữ Đ1 & Thoáng chỗ)",
    "light_load": "Nhẹ nhàng & Lịch gọn",
    "gpa_boost": "Kéo GPA tối đa (Cải thiện hiệu quả)",
    "exam_safe": "Chống ngợp Đồ án / Lab (Tránh chồng môn nặng)",
}

_PLAN_RANKING_CRITERIA: tuple[tuple[str, str, str, str], ...] = (
    (
        "credits_progress",
        "progress",
        "Tiến độ tín chỉ & môn bắt buộc",
        "Đạt sát trần tín chỉ mục tiêu, giữ sàn ≥ 11 TC/kỳ chính và ưu tiên bao gồm các môn Tầng 1 bắt buộc / học lại chưa qua.",
    ),
    (
        "roadmap_timing",
        "progress",
        "Đúng tiến độ KHGD & nhịp TCTL",
        "Ưu tiên dứt điểm học phần bắt buộc bị trễ hoặc đến hạn trong KHGD và giữ tốc độ tích lũy TCTL bắt kịp chuẩn tốt nghiệp.",
    ),
    (
        "zero_credit_compliance",
        "progress",
        "Hoàn tất mốc 0 TC (GDTC / GDQP / SK / TN)",
        "Xử lý dần các học phần 0 TC bắt buộc còn thiếu (GDTC, GDQP, Kỹ năng bổ trợ, Tiếng Nhật, SHCD) để không bị kẹt điều kiện tốt nghiệp ở năm cuối.",
    ),
    (
        "capstone_runway",
        "capstone",
        "Đường băng Đồ án & Thực tập (4–5 năm)",
        "Giai đoạn sớm/giữa: dọn môn nền/đại cương/tự chọn để giảm tải dự kiến giai đoạn Đồ án (≤ 13 TC/kỳ) và đẩy qua cổng TCTL. Giai đoạn cuối: ưu tiên hoàn tất khối Tốt nghiệp với lịch gọn.",
    ),
    (
        "curriculum_unlock",
        "capstone",
        "Mở khóa chuỗi sâu (TQ/HT/KN) & Đường găng ĐATN",
        "Ưu tiên học phần mở khóa chuỗi Tiên quyết sâu nhiều tầng, chạm đường găng tới Đồ án / Thực tập tốt nghiệp và giữ định hướng chuyên ngành đồng nhất.",
    ),
    (
        "block_quota_fit",
        "capstone",
        "Định mức khối CTĐT & chuẩn TCTD",
        "Lấp đủ các khối kiến thức CTĐT còn thiếu tín chỉ, tránh dư định mức tự chọn và hạn chế học phần TCTD trùng nội dung (QĐ 2928).",
    ),
    (
        "weekly_rhythm",
        "schedule",
        "Quỹ trống tuần T2–T6 (ngày & buổi liền mạch)",
        "Tối ưu ngày trống trọn T2–T6, ưu tiên ngày trống liền nhau, buổi sáng/chiều trống liền mạch, ngày trống hiệu dụng theo tuần thực tế (Lab lệch tuần), né Thứ 7 và quá tải tiết/ngày.",
    ),
    (
        "schedule_quality",
        "schedule",
        "Chất lượng di chuyển, nghỉ trưa & ghép lệch tuần",
        "Hạn chế chuyển CS1 ↔ CS2 trong ngày, tránh học liền P6–P7, giảm tiết chờ vô ích và cộng điểm cho lịch ghép thông minh các môn lệch tuần cùng khung giờ.",
    ),
    (
        "workload_balance",
        "schedule",
        "Sức chịu tải cả kỳ & đỉnh tuần (Đ1 + Đ2)",
        "Cân đối độ nặng toàn học kỳ, tránh chồng ≥ 3 môn nặng BTL/Lab cùng kỳ, kiểm soát đỉnh số tiết trong tuần cao điểm và giảm tải khi các Lab bố trí lệch tuần.",
    ),
    (
        "academic_fit",
        "safety",
        "Độ khớp mục tiêu & đòn bẩy GPA",
        "Khớp định hướng chuyên ngành của CTĐT, chế độ Tầng 2 (môn mới / cải thiện) và ưu tiên môn cải thiện có đòn bẩy kéo GPA cao.",
    ),
    (
        "d1_stability",
        "safety",
        "Độ ổn định Đợt 1",
        "Giữ nguyên tối đa các nhóm lớp đã đăng ký ở Đợt 1, giảm rủi ro phải bấm đổi nhóm mất chỗ.",
    ),
    (
        "seat_safety",
        "safety",
        "An toàn sĩ số lớp",
        "Ưu tiên nhóm lớp còn nhiều suất trống (kết hợp tỷ lệ trống và số suất thực còn lại), tránh lớp đầy hoặc còn ít suất cạnh tranh cao.",
    ),
)


def effective_plan_ranking_weights(
    rank_mode: RankMode = "balanced",
    *,
    has_d1: bool = True,
    has_zero_credit_pending: bool = True,
) -> dict[str, int]:
    """Return active 12-criterion weights summing to EXACTLY 100.

    Any inactive criterion (`d1_stability` when `has_d1=False`; `zero_credit_compliance` when
    `has_zero_credit_pending=False`) is set to 0 and its weight pool is redistributed
    proportionally across all remaining active criteria using deterministic largest-remainder
    integer rounding.
    """
    base = PLAN_RANKING_WEIGHTS.get(rank_mode, PLAN_RANKING_WEIGHTS["balanced"])
    inactive: set[str] = set()
    if not has_d1:
        inactive.add("d1_stability")
    if not has_zero_credit_pending:
        inactive.add("zero_credit_compliance")
    if not inactive:
        return dict(base)

    inactive_pool = sum(base[k] for k in inactive if k in base)
    active_keys = [k for k in base if k not in inactive]
    active_sum = sum(base[k] for k in active_keys)
    if active_sum <= 0:
        return dict(base)

    floors: dict[str, int] = {}
    remainders: list[tuple[float, int, int, str]] = []
    for idx, key in enumerate(active_keys):
        exact = base[key] + inactive_pool * (base[key] / active_sum)
        fl = int(exact)
        floors[key] = fl
        remainders.append((exact - fl, base[key], -idx, key))

    deficit = 100 - sum(floors.values())
    remainders.sort(reverse=True)
    for _, _, _, key in remainders[: max(0, deficit)]:
        floors[key] += 1

    out: dict[str, int] = {}
    for key in base:
        out[key] = 0 if key in inactive else floors[key]
    return out


def build_plan_ranking_rubric(
    rank_mode: RankMode = "balanced",
    *,
    has_d1: bool = True,
    has_tracks: bool = True,
    has_zero_credit_pending: bool = True,
) -> list[dict[str, Any]]:
    """Return the 4-pillar 12-criterion 100-point plan ranking rubric with active weights."""
    weights = effective_plan_ranking_weights(
        rank_mode,
        has_d1=has_d1,
        has_zero_credit_pending=has_zero_credit_pending,
    )
    items: list[dict[str, Any]] = []
    for key, pillar, label, detail in _PLAN_RANKING_CRITERIA:
        active = True
        eff_label = label
        eff_detail = detail
        if key == "d1_stability" and not has_d1:
            active = False
            eff_detail = (
                "Chưa có môn đăng ký Đợt 1 — trọng số Đ1 được tự phân bổ theo tỷ lệ "
                "sang các tiêu chí hoạt động để tổng thang điểm vẫn đúng 100đ."
            )
        elif key == "zero_credit_compliance" and not has_zero_credit_pending:
            active = False
            eff_detail = (
                "Không còn mốc 0 TC cần xếp kỳ này — trọng số được tự phân bổ theo tỷ lệ "
                "sang các tiêu chí hoạt động để tổng thang điểm vẫn đúng 100đ."
            )
        elif key == "curriculum_unlock" and not has_tracks:
            eff_label = "Mở khóa chuỗi sâu (TQ/HT/KN) & Đường găng ĐATN"
            eff_detail = (
                "Ưu tiên học phần mở khóa chuỗi Tiên quyết sâu nhiều tầng và chạm "
                "đường găng dẫn tới Đồ án / Thực tập tốt nghiệp."
            )
        items.append(
            {
                "key": key,
                "pillar": pillar,
                "pillar_label": _PILLAR_LABEL_MAP[pillar],
                "label": eff_label,
                "max_score": weights[key],
                "active": active,
                "detail": eff_detail,
            }
        )
    return items


# Rubric 1: Universal 6-Criterion HCMUT Course Workload Rubric (0-10 raw points -> 1..5 level).
WORKLOAD_RUBRIC: tuple[dict[str, str], ...] = (
    {
        "criterion": "1. Quy mô tín chỉ & mật độ tiết/tuần",
        "range": "0 đến +2 điểm",
        "detail": "≤ 2 TC (+0đ); 3 TC (+1đ); ≥ 4 TC hoặc học ≥ 5 tiết/tuần (+2đ).",
    },
    {
        "criterion": "2. Bậc học phần & Khối kiến thức",
        "range": "0 đến +3 điểm",
        "detail": (
            "Thể chất/GDQP/Chính trị/Ngoại ngữ/Quản lý đại cương/Nhập môn (+0đ); "
            "Toán & KHTN (+1đ); Cơ sở ngành (2xxx) hoặc Chuyên ngành năm 3 (3xxx) (+2đ); "
            "Học phần nâng cao năm 4 (4xxx) / Tốt nghiệp (+3đ)."
        ),
    },
    {
        "criterion": "3. Cường độ Thực hành / Lab / Xưởng / Đồ án / BTL",
        "range": "0 đến +3 điểm",
        "detail": (
            "Lý thuyết đại cương (+0đ); Môn 3xxx/4xxx có BTL/bài tập (+1đ); "
            "Tách nhóm Lab/TN riêng hoặc Thí nghiệm/Thực tập/Xưởng/Đồ án môn học/Thiết kế (+2đ); "
            "Đồ án Tốt nghiệp / Luận văn / Đồ án Chuyên ngành hoặc BTL nặng (+3đ; ngoại lệ đặc thù như CO3005 +4đ)."
        ),
    },
    {
        "criterion": "4. Độ hổng nền tảng (TQ / HT / KN)",
        "range": "0 đến +2 điểm",
        "detail": (
            "Đủ toàn bộ Tiên quyết/Học trước/Khuyến nghị (+0đ); "
            "Học song hành môn KN/HT cùng kỳ (+1đ); "
            "Chưa học môn nền KN/HT của học phần 3xxx/4xxx/chuyên ngành (+2đ)."
        ),
    },
    {
        "criterion": "5. Độ sâu tiên quyết & hệ số mở khóa",
        "range": "0 đến +1 điểm",
        "detail": (
            "Có ≥ 2 học phần Tiên quyết/Học trước (TQ/HT) hoặc là môn chốt mở khóa ≥ 2 học phần kỳ sau (+1đ)."
        ),
    },
    {
        "criterion": "6. Độ quen thuộc (Học cải thiện)",
        "range": "-2 đến 0 điểm",
        "detail": "Môn mới hoàn toàn (+0đ); Học cải thiện — đã nắm cấu trúc đề/BTL/TN (-2đ, tối thiểu mức 1/5).",
    },
)

WORKLOAD_SCALE: tuple[dict[str, str], ...] = (
    {
        "level": "1/5",
        "score": "0 – 1đ",
        "label": "Rất nhẹ",
        "example": "Chính trị (SP1033), Quản lý đại cương (IM1023), Ngoại ngữ",
    },
    {
        "level": "2/5",
        "score": "2 – 3đ",
        "label": "Nhẹ",
        "example": "Học cải thiện (MT1005), Toán/KHTN đại cương, Nhập môn ngành",
    },
    {
        "level": "3/5",
        "score": "4 – 5đ",
        "label": "Vừa sức",
        "example": "Cơ sở/Chuyên ngành 3 TC (QLCN IM3xxx, KHMT CO3029, Xây dựng CI2xxx)",
    },
    {
        "level": "4/5",
        "score": "6 – 7đ",
        "label": "Khá nặng",
        "example": "Môn 4 TC có Lab/Xưởng/Đồ án môn học (Cơ khí ME, Điện EE, Hóa CH, KHMT)",
    },
    {
        "level": "5/5",
        "score": "≥ 8đ",
        "label": "Rất nặng",
        "example": "Đồ án Tốt nghiệp/Chuyên ngành, Compiler (CO3005), môn 4xxx thiếu nền KN",
    },
)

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


def _norm_block_id_key(bid: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", bid.strip().upper())


def _block_id_tokens(bid: str, *, collapse_doubled: bool = False) -> tuple[str, ...]:
    """Split a block ID into hierarchical alpha/numeric tokens (e.g. ``A1`` -> ``('A', '1')``)."""
    toks = tuple(re.findall(r"[A-Z]+|\d+", bid.strip().upper()))
    if collapse_doubled and len(toks) >= 3 and toks[0].isalpha() and (len(toks) - 1) % 2 == 0:
        nums = toks[1:]
        half = len(nums) // 2
        if nums[:half] == nums[half:]:
            return (toks[0], *nums[:half])
    return toks


def _is_child_block_id(parent: str, other: str, *, collapse_doubled: bool = False) -> bool:
    """Return True if block ``other`` is a child of ``parent`` (dotted, dashed, or dotless)."""
    p = parent.strip().upper()
    o = other.strip().upper()
    if not p or not o or p == o:
        return False
    p_toks = _block_id_tokens(p, collapse_doubled=collapse_doubled)
    o_toks = _block_id_tokens(o, collapse_doubled=collapse_doubled)
    if (
        p_toks
        and len(o_toks) > len(p_toks)
        and o_toks[: len(p_toks)] == p_toks
        and not o_toks[len(p_toks)].isalpha()
    ):
        return True
    return bool(
        re.fullmatch(r"[A-Z]\d+", p) and o.startswith(p) and len(o) > len(p) and o[len(p)].isdigit()
    )


_COARSE_GENED_CAPS: tuple[tuple[str, int, int], ...] = (
    ("political_law", 15, 15),
    ("foreign_lang", 24, 15),
    ("intro", 6, 1),
    ("soft_skills_env", 6, 1),
    ("management", 3, 1),
)


def compute_canonical_block_quotas(
    program: dict[str, Any] | None,
    courses_by_code: dict[str, Any],
    *,
    primary_prefixes: Iterable[str] = (),
) -> dict[str, int]:
    """Compute non-double-counted required credits per canonical category for a program."""
    required: dict[str, int] = defaultdict(int)
    mandatory_counted_cats: set[str] = set()
    has_positive_parsed_quotas = False
    covered_course_codes: set[str] = set()
    prog_courses: dict[str, Any] = (
        program["courses"]
        if isinstance(program, dict) and isinstance(program.get("courses"), dict)
        else {}
    )
    is_qlcn = any(str(p).strip().upper() == "IM" for p in primary_prefixes) or (
        isinstance(program, dict)
        and any(
            is_qlcn_program(str(program.get(k) or ""))
            for k in ("id", "program_id", "faculty_id", "faculty")
        )
    )

    def _prog_course_groups(pc: Any) -> tuple[str, ...]:
        if not isinstance(pc, dict):
            return ()
        raw_gs = pc.get("g") or pc.get("groups") or ()
        return tuple(str(g).strip() for g in raw_gs if str(g).strip())

    def _lookup_prog_course(code: str) -> dict[str, Any] | None:
        pc = prog_courses.get(code) or prog_courses.get(str(code).upper())
        return pc if isinstance(pc, dict) else None

    def _resolve_is_mandatory(code: str, raw_mand: bool | None, cat: str) -> bool:
        if raw_mand is None:
            pc = _lookup_prog_course(code)
            if pc is not None:
                if "mandatory" in pc:
                    raw_mand = bool(pc["mandatory"])
                elif "m" in pc:
                    raw_mand = bool(pc["m"])
        if raw_mand is not None:
            return raw_mand is True
        return cat not in {"major_elective", "free_elective", "management"}

    def _course_groups(code: str, c: Any) -> tuple[str, ...]:
        c_gs = tuple(str(g).strip() for g in (getattr(c, "groups", ()) or ()) if str(g).strip())
        if getattr(c, "outside_ctdt", False):
            return c_gs
        p_gs = _prog_course_groups(_lookup_prog_course(code))
        if not c_gs:
            return p_gs
        if not p_gs:
            return c_gs
        merged: list[str] = list(c_gs)
        seen_g = {g.upper() for g in c_gs}
        for g in p_gs:
            gu = g.upper()
            if gu not in seen_g:
                merged.append(g)
                seen_g.add(gu)
        return tuple(merged)

    if program and isinstance(program.get("block_quotas"), dict):
        quotas: dict[str, dict[str, Any]] = program["block_quotas"]
        tracks = program.get("tracks") or []
        track_ids = {str(t.get("id") or "") for t in tracks if isinstance(t, dict) and t.get("id")}
        track_ids_norm = {_norm_block_id_key(tid) for tid in track_ids}
        track_credits: dict[str, int] = {
            str(t.get("id") or ""): int(t.get("credits") or 0)
            for t in tracks
            if isinstance(t, dict) and t.get("id")
        }

        # 1. Deduplicate dot/dotless twin keys (e.g. A.1 and A1 with identical credits),
        #    without discarding distinct misnumbered blocks that happen to normalize identically
        #    (e.g. A1=15 Math vs A.1=2 Design Project).
        dedup_ids: list[str] = []
        seen_norm: dict[str, str] = {}
        twin_aliases: dict[str, str] = {}
        for bid, q_info in quotas.items():
            nb = _norm_block_id_key(bid)
            if nb in seen_norm:
                prev = seen_norm[nb]
                prev_cr = int(quotas[prev].get("credits") or 0)
                cur_cr = int(q_info.get("credits") or 0)
                if cur_cr == prev_cr or cur_cr == 0 or prev_cr == 0:
                    if (prev_cr == 0 and cur_cr > 0) or (
                        "." in bid and "." not in prev and cur_cr == prev_cr
                    ):
                        dedup_ids[dedup_ids.index(prev)] = bid
                        seen_norm[nb] = bid
                        twin_aliases[prev.strip().upper()] = bid
                    else:
                        twin_aliases[bid.strip().upper()] = prev
                    continue
            else:
                seen_norm[nb] = bid
            dedup_ids.append(bid)

        # Detect bilingual PDFs where block IDs double their numeric suffix (e.g. A1.1, B2.2, C1.2.1.2).
        doubled_count = sum(
            1
            for bid in dedup_ids
            if len(_block_id_tokens(bid)) >= 3
            and _block_id_tokens(bid)[0].isalpha()
            and (len(_block_id_tokens(bid)) - 1) % 2 == 0
            and _block_id_tokens(bid)[1 : 1 + (len(_block_id_tokens(bid)) - 1) // 2]
            == _block_id_tokens(bid)[1 + (len(_block_id_tokens(bid)) - 1) // 2 :]
        )
        collapse_doubled = doubled_count >= 4 and (
            doubled_count / max(1, sum(1 for bid in dedup_ids if len(_block_id_tokens(bid)) >= 2))
            >= 0.5
        )

        # Detect misparsed first-child headers like B -> "1 Cơ sở ngành..." when B.1 is absent
        # and B.2+ exist: such blocks are sibling leaves (B.1), NOT containers of B.2+.
        sibling_as_first_child: set[str] = set()
        for bid in dedup_ids:
            if len(bid) == 1 and bid.isalpha():
                title_s = str(quotas[bid].get("title") or "").strip()
                has_b1 = any(
                    _block_id_tokens(o, collapse_doubled=collapse_doubled) == (bid, "1")
                    for o in dedup_ids
                )
                has_b2 = any(
                    _block_id_tokens(o, collapse_doubled=collapse_doubled) == (bid, "2")
                    for o in dedup_ids
                )
                if not has_b1 and has_b2 and re.match(r"^1\b", title_s):
                    sibling_as_first_child.add(bid)

        def _is_parent(parent_id: str, child_id: str) -> bool:
            if parent_id in sibling_as_first_child:
                return False
            # Guard dotless sequential numbering (e.g. A1=15 Math vs A11=0 Defense alongside A2..A9):
            # a 0-credit dotless block must never mask a positive-credit block as an empty container.
            if (
                re.fullmatch(r"[A-Z]\d+", parent_id.strip().upper())
                and "." not in child_id
                and child_id.strip().upper().startswith(parent_id.strip().upper())
                and int((quotas.get(parent_id) or {}).get("credits") or 0) > 0
                and int((quotas.get(child_id) or {}).get("credits") or 0) <= 0
            ):
                return False
            return _is_child_block_id(parent_id, child_id, collapse_doubled=collapse_doubled)

        # Detect cross-root misnumbered orphan sub-blocks immediately following an empty container
        # (e.g. I.2.4=14 followed by A.3.4.1=8, A.3.4.2=3, A.3.4.3=3 where A.3.4 is absent,
        #  or S3=61 followed by III.1=28, III.2=27, III.3=6 where Roman III == Arabic 3).
        _roman_to_digit = {"I": "1", "II": "2", "III": "3", "IV": "4", "V": "5", "VI": "6"}
        dedup_tok_set = {_block_id_tokens(b, collapse_doubled=collapse_doubled) for b in dedup_ids}
        direct_prog_groups = {
            _norm_block_id_key(g) for pc in prog_courses.values() for g in _prog_course_groups(pc)
        }
        cross_root_containers: set[str] = set()
        cross_root_parent_credits: dict[str, int] = {}
        cross_root_children: dict[str, list[str]] = {}
        for idx_b, bid in enumerate(dedup_ids):
            p_cr = int(quotas[bid].get("credits") or 0)
            if p_cr <= 0 or any(_is_parent(bid, o) for o in dedup_ids):
                continue
            b_toks = _block_id_tokens(bid, collapse_doubled=collapse_doubled)
            if not b_toks or idx_b + 2 >= len(dedup_ids):
                continue
            nxt_toks = _block_id_tokens(dedup_ids[idx_b + 1], collapse_doubled=collapse_doubled)
            if len(nxt_toks) < 2 or nxt_toks[0] == b_toks[0]:
                continue
            orphan_parent = nxt_toks[:-1]
            bid_title_f = fold_vi(str(quotas[bid].get("title") or ""))
            is_arabic_roman_pair = (
                orphan_parent not in dedup_tok_set
                and len(nxt_toks) == 2
                and len(b_toks) == 2
                and b_toks[0] == "S"
                and _roman_to_digit.get(orphan_parent[0]) == b_toks[1]
            )
            is_named_group_container = (
                len(nxt_toks) == 2
                and len(orphan_parent) == 1
                and len(orphan_parent[0]) == 1
                and orphan_parent[0].isalpha()
                and _norm_block_id_key(bid) not in direct_prog_groups
                and (
                    f"nhom {orphan_parent[0].lower()}" in bid_title_f
                    or f"group {orphan_parent[0].lower()}" in bid_title_f
                )
            )
            if not is_arabic_roman_pair and not is_named_group_container:
                if orphan_parent in dedup_tok_set:
                    continue
                if _norm_block_id_key(bid) in direct_prog_groups:
                    continue
                if len(nxt_toks) < 3 or orphan_parent[-1] != b_toks[-1]:
                    continue
            run_crs: list[int] = []
            run_bids: list[str] = []
            j = idx_b + 1
            while j < len(dedup_ids):
                jt = _block_id_tokens(dedup_ids[j], collapse_doubled=collapse_doubled)
                if len(jt) == len(nxt_toks) and jt[:-1] == orphan_parent:
                    run_crs.append(int(quotas[dedup_ids[j]].get("credits") or 0))
                    run_bids.append(dedup_ids[j])
                    j += 1
                else:
                    break
            if len(run_crs) >= 2 and all(c > 0 for c in run_crs) and sum(run_crs) == p_cr:
                cross_root_containers.add(bid)
                cross_root_children[bid] = run_bids
                if not is_named_group_container:
                    cross_root_parent_credits[".".join(orphan_parent)] = p_cr

        # 2. Detect mutually exclusive specialty/track alternative (OR) subtrees:
        #    - Parent P with credits C > 0 whose next-level branches (direct kids OR grouped
        #      grandchildren when an intermediate level is absent, e.g. B.2 -> B.2.1.1..B.2.4.2)
        #      have >= 2 heavy branches (>= 75% of C) summing above 1.4 * C.
        #    - Unparented track containers whose sibling branches exceed parent budget or
        #      represent equal-sized heavy specialty tracks (>= 9 TC each).
        #    NEVER prune additive AND-children whose sum fits within parent credits!
        excluded_branches: set[str] = set()

        def _direct_children(parent_id: str, pool: list[str]) -> list[str]:
            kids = [o for o in pool if _is_parent(parent_id, o)]
            return [k for k in kids if not any(_is_parent(other, k) for other in kids)]

        for parent in sorted(dedup_ids, key=lambda s: (len(_block_id_tokens(s)), s.count("."), s)):
            if any(parent == ex or _is_parent(ex, parent) for ex in excluded_branches):
                continue
            p_cr = int(quotas[parent].get("credits") or 0)
            if p_cr <= 0:
                continue
            kids = sorted(_direct_children(parent, dedup_ids))
            pos_kids = [k for k in kids if int(quotas[k].get("credits") or 0) > 0]
            if len(pos_kids) < 2:
                continue
            p_toks = _block_id_tokens(parent, collapse_doubled=collapse_doubled)
            branch_groups: dict[tuple[str, ...], list[str]] = defaultdict(list)
            for k in pos_kids:
                kt = _block_id_tokens(k, collapse_doubled=collapse_doubled)
                bkey = kt[: len(p_toks) + 1] if len(kt) > len(p_toks) else kt
                branch_groups[bkey].append(k)
            if len(branch_groups) >= 2:
                branch_items = sorted(branch_groups.items())
                branch_crs = [
                    sum(int(quotas[k].get("credits") or 0) for k in mems)
                    for _, mems in branch_items
                ]
                heavy_branches = [
                    idx_br
                    for idx_br, c_br in enumerate(branch_crs)
                    if c_br >= max(3, int(p_cr * 0.75))
                ]
                if len(heavy_branches) >= 2 and sum(branch_crs) > p_cr * 1.4:
                    keep_idx = heavy_branches[0]
                    if track_ids:
                        for idx_br in heavy_branches:
                            _, mems = branch_items[idx_br]
                            if any(
                                m in track_ids
                                or _norm_block_id_key(m) in track_ids_norm
                                or any(
                                    _is_parent(m, tid) or _is_parent(tid, m) for tid in track_ids
                                )
                                for m in mems
                            ):
                                keep_idx = idx_br
                                break
                    heavy_set = set(heavy_branches)
                    non_heavy_sum = sum(
                        branch_crs[idx_br]
                        for idx_br in range(len(branch_items))
                        if idx_br not in heavy_set
                    )
                    keep_non_heavy = branch_crs[keep_idx] + non_heavy_sum <= p_cr * 1.15
                    for idx_br, (_, mems) in enumerate(branch_items):
                        if idx_br == keep_idx:
                            continue
                        if idx_br in heavy_set or not keep_non_heavy:
                            excluded_branches.update(mems)
                elif sum(branch_crs) > p_cr * 1.15:
                    # Multi-block OR-tracks inside a single parent budget (e.g. C2=25 containing
                    # C2.1=10 common + OR-pair C2.2.1=9/C2.2.2=9 + OR-pair C2.3.1=6/C2.3.2=6, or
                    # C1.2=26 containing C1.2.1=11 + track pairs (9,9) and (6,6)): prune duplicate
                    # equal-credit OR-siblings only when doing so brings total cleanly into p_cr.
                    cand_excludes: list[str] = []
                    cand_saved = 0
                    for _, mems in branch_items:
                        if len(mems) >= 2:
                            m_crs = [int(quotas[m].get("credits") or 0) for m in mems]
                            if len(set(m_crs)) == 1 and m_crs[0] > 0:
                                cand_excludes.extend(mems[1:])
                                cand_saved += sum(m_crs[1:])
                    if (
                        cand_saved > 0
                        and p_cr * 0.85 <= sum(branch_crs) - cand_saved <= p_cr * 1.15
                    ):
                        excluded_branches.update(cand_excludes)
                    elif not cand_excludes:
                        by_cr_tracks: dict[int, list[str]] = defaultdict(list)
                        for _, mems in branch_items:
                            if len(mems) == 1:
                                m = mems[0]
                                mf = fold_vi(str(quotas[m].get("title") or ""))
                                if (
                                    m in track_ids
                                    or _norm_block_id_key(m) in track_ids_norm
                                    or "nhom " in mf
                                ):
                                    by_cr_tracks[int(quotas[m].get("credits") or 0)].append(m)
                        pair_excludes: list[str] = []
                        pair_saved = 0
                        for cr_k, t_mems in by_cr_tracks.items():
                            if len(t_mems) >= 2 and cr_k > 0:
                                pair_excludes.extend(t_mems[1:])
                                pair_saved += cr_k * (len(t_mems) - 1)
                        if (
                            pair_saved > 0
                            and p_cr * 0.85 <= sum(branch_crs) - pair_saved <= p_cr * 1.15
                        ):
                            excluded_branches.update(pair_excludes)

        def _branch_credit(b_id: str) -> int:
            if b_id in quotas and int(quotas[b_id].get("credits") or 0) > 0:
                return int(quotas[b_id].get("credits") or 0)
            if b_id in track_credits and track_credits[b_id] > 0:
                return track_credits[b_id]
            desc = [
                int(quotas[o].get("credits") or 0)
                for o in dedup_ids
                if _is_parent(b_id, o)
                and not any(_is_parent(o, other) for other in dedup_ids)
                and int(quotas[o].get("credits") or 0) > 0
            ]
            return sum(desc)

        tok_to_bid: dict[tuple[str, ...], str] = {}
        for bid_k in dedup_ids:
            tok_to_bid.setdefault(_block_id_tokens(bid_k, collapse_doubled=collapse_doubled), bid_k)
        by_parent_branch: dict[str, set[str]] = defaultdict(set)
        for tid in track_ids:
            parts = tid.split(".")
            if len(parts) >= 2:
                for depth in range(1, len(parts)):
                    p_anc = ".".join(parts[:depth])
                    branch = ".".join(parts[: depth + 1])
                    by_parent_branch[p_anc].add(branch)
            else:
                t_toks = _block_id_tokens(tid, collapse_doubled=collapse_doubled)
                if len(t_toks) >= 2:
                    p_bid = tok_to_bid.get(t_toks[:-1])
                    if p_bid is not None:
                        by_parent_branch[p_bid].add(tid)
        for p_anc in sorted(by_parent_branch, key=lambda s: (s.count("."), len(s), s)):
            if p_anc in sibling_as_first_child:
                continue
            if any(p_anc == ex or _is_parent(ex, p_anc) for ex in excluded_branches):
                continue
            branches = [
                b
                for b in sorted(by_parent_branch[p_anc])
                if not any(b == ex or _is_parent(ex, b) for ex in excluded_branches)
            ]
            if len(branches) < 2:
                continue
            b_crs = [_branch_credit(b) for b in branches]
            pos_crs = [c for c in b_crs if c > 0]
            if len(pos_crs) < 2:
                continue
            p_cr = int(
                (quotas.get(p_anc) or {}).get("credits") or 0
            ) or cross_root_parent_credits.get(p_anc, 0)
            if p_cr > 0:
                # When every branch is directly a declared specialty track alongside mandatory non-track
                # siblings (e.g. II.1=39 core alongside OR-tracks II.2=25 / II.3=25 inside II=72),
                # subtract non-track siblings so OR-tracks exceeding the remaining budget are pruned cleanly
                # without disturbing intermediate additive containers (e.g. CTTT B.1 / B.2 inside B=24).
                eff_p_cr = p_cr
                if all(b in track_ids for b in branches):
                    branch_set = set(branches)
                    non_track_cr = sum(
                        int(quotas[k].get("credits") or 0)
                        for k in _direct_children(p_anc, dedup_ids)
                        if k not in branch_set
                        and not any(k == ex or _is_parent(ex, k) for ex in excluded_branches)
                        and int(quotas[k].get("credits") or 0) > 0
                    )
                    if 0 < non_track_cr < p_cr:
                        eff_p_cr = p_cr - non_track_cr
                # Additive AND-siblings fit inside eff_p_cr; only prune genuine OR-tracks exceeding eff_p_cr.
                if (
                    sum(pos_crs) > eff_p_cr * 1.15
                    and sum(1 for c in pos_crs if c >= int(eff_p_cr * 0.6)) >= 2
                ) or (
                    sum(pos_crs) > eff_p_cr
                    and len(pos_crs) >= 2
                    and min(pos_crs) >= 9
                    and max(pos_crs) == min(pos_crs)
                ):
                    for b in branches[1:]:
                        excluded_branches.add(b)
            else:
                # Unparented track container: only prune heavy equal/near-equal specialty tracks (>= 9 TC),
                # never small additive elective/core groups like (6, 3) or (3, 3).
                if min(pos_crs) >= 9 and max(pos_crs) <= min(pos_crs) * 1.5 and sum(pos_crs) > 15:
                    for b in branches[1:]:
                        excluded_branches.add(b)

        # Propagate OR-branch exclusions to cross-root child blocks (e.g. C2.2.2 excluded -> B.1/B.2 excluded).
        for cr_parent, cr_kids in cross_root_children.items():
            if any(cr_parent == ex or _is_parent(ex, cr_parent) for ex in excluded_branches):
                excluded_branches.update(cr_kids)

        active_ids = [
            bid
            for bid in dedup_ids
            if bid not in cross_root_containers
            and not any(bid == ex or _is_parent(ex, bid) for ex in excluded_branches)
        ]

        # Track parent containers whose parsed direct children cover strictly less than parent credits
        # (so spilled sibling courses in small child leaves remain recoverable by fallback).
        underparsed_parents: set[str] = set()
        for p_id in active_ids:
            p_cr = int(quotas[p_id].get("credits") or 0)
            if p_cr <= 0:
                continue
            dkids = _direct_children(p_id, active_ids)
            if dkids:
                dk_sum = sum(int(quotas[k].get("credits") or 0) for k in dkids)
                if 0 < dk_sum < p_cr - 3:
                    underparsed_parents.add(p_id)

        # Only treat a leaf major_core container as major_elective when it owns >= 2 alternative
        # specialty tracks (e.g. F -> F.1..F.5), NOT when a mandatory Ngành/Chuyên ngành block D
        # merely contains one elective sub-group D.1.2 alongside mandatory D.1.1 courses.
        tracks_by_root: dict[str, set[str]] = defaultdict(set)
        for tid in track_ids:
            if "." in tid:
                tracks_by_root[tid.split(".", 1)[0]].add(tid)
        multi_track_parents: set[str] = {
            root for root, tids in tracks_by_root.items() if len(tids) >= 2
        }

        # 3. Collect active leaf blocks (skipping containers with active child blocks),
        #    and deduplicate exact identical (title, credits, cat) leaves under different roots
        #    (e.g. A.3.4.2 and B.1.2 both repeating "Tự chọn tự do 9 TC").
        leaf_entries: list[tuple[str, int, str, str]] = []
        dedup_leaf_aliases: dict[str, str] = {}
        seen_cross_root_leaves: dict[tuple[str, int, str], tuple[str, str]] = {}
        for bid in active_ids:
            info = quotas[bid]
            cr = int(info.get("credits") or 0)
            if cr <= 0:
                continue
            if any(
                _is_parent(bid, other) and int(quotas[other].get("credits") or 0) > 0
                for other in active_ids
            ):
                continue
            cat = str(info.get("cat") or "major_foundation")
            title_f = fold_vi(str(info.get("title") or ""))
            if any(k in title_f for k in ("tu chon tu do", "free elective", "free optional")):
                cat = "free_elective"
            elif cat == "intro" and not any(k in title_f for k in ("nhap mon", "introduction to")):
                if any(k in title_f for k in ("tu chon", "elective")):
                    cat = "major_elective"
                elif any(
                    k in title_f
                    for k in ("do an", "design project", "chuyen nganh", "specialit", "specialt")
                ):
                    cat = "major_core"
            elif bid in multi_track_parents and cat == "major_core":
                cat = "major_elective"
            if cat in {"pe", "defense", "grad_condition"}:
                continue
            root_tok = (_block_id_tokens(bid) or (bid,))[0]
            if title_f and len(title_f) >= 12:
                dedup_sig = (title_f, cr, cat)
                prev_info = seen_cross_root_leaves.get(dedup_sig)
                if prev_info is not None and prev_info[0] != root_tok:
                    dedup_leaf_aliases[bid.strip().upper()] = prev_info[1]
                    dedup_leaf_aliases[_norm_block_id_key(bid)] = prev_info[1]
                    continue
                seen_cross_root_leaves[dedup_sig] = (root_tok, bid)
            leaf_entries.append((bid, cr, cat, title_f))
            has_positive_parsed_quotas = True

        # 4. Map courses (workspace + enriched program catalog entries for partial/empty workspaces)
        #    to the active leaf blocks that budget them, then allocate each leaf's exact budget `cr`
        #    (conserving sum == cr) across sub-categories for coarse containers.
        #    Each member tuple: (code, credits, cat, is_mandatory, is_b23, from_workspace, via_subgroup)
        leaf_members: dict[str, list[tuple[str, int, str, bool, bool, bool, bool]]] = defaultdict(
            list
        )
        leaf_exact_map: dict[str, str] = {bid.strip().upper(): bid for bid, _, _, _ in leaf_entries}
        leaf_bid_set = set(leaf_exact_map.values())
        leaf_alias_map: dict[str, str] = {
            k: target_bid
            for k, target_bid in (*twin_aliases.items(), *dedup_leaf_aliases.items())
            if target_bid in leaf_bid_set
        }
        leaf_bids = [bid for bid, _, _, _ in leaf_entries]
        excluded_exact = {ex.strip().upper() for ex in excluded_branches}
        excluded_norm = {_norm_block_id_key(ex) for ex in excluded_branches}

        def _match_course_leaf(c_gs: tuple[str, ...]) -> tuple[str | None, bool, bool]:
            for g in c_gs:
                gu = g.strip().upper()
                if gu in leaf_exact_map:
                    return leaf_exact_map[gu], False, False
                if gu in leaf_alias_map:
                    return leaf_alias_map[gu], False, False
                ng = _norm_block_id_key(g)
                if ng in leaf_alias_map:
                    return leaf_alias_map[ng], False, False
            for g in c_gs:
                for lbid in leaf_bids:
                    if _is_parent(lbid, g):
                        return lbid, True, False
            if excluded_branches and c_gs:
                all_excluded = all(
                    g.strip().upper() in excluded_exact
                    or _norm_block_id_key(g) in excluded_norm
                    or any(_is_parent(ex, g) for ex in excluded_branches)
                    for g in c_gs
                )
                if all_excluded:
                    return None, False, True
            return None, False, False

        ws_codes_upper: set[str] = set()
        for code, c in courses_by_code.items():
            code_u = str(code).strip().upper()
            ws_codes_upper.add(code_u)
            if getattr(c, "outside_ctdt", False):
                continue
            c_gs = _course_groups(code, c)
            if not c_gs:
                continue
            matched_leaf, via_subgroup, in_excluded = _match_course_leaf(c_gs)
            if in_excluded:
                covered_course_codes.add(code)
                continue
            if matched_leaf is None:
                continue
            c_cr = int(getattr(c, "credits", 0) or 0)
            c_cat = getattr(c, "canonical_category", "") or _infer_fallback_category(
                getattr(c, "code", ""),
                getattr(c, "name", ""),
                c_gs,
                primary_prefixes,
            )
            eff_mand = _resolve_is_mandatory(code, getattr(c, "is_mandatory", None), c_cat)
            c_is_b23 = not is_qlcn and is_management_b23(
                getattr(c, "code", ""),
                c_gs,
                primary_prefixes=primary_prefixes,
            )
            leaf_members[matched_leaf].append(
                (code, c_cr, c_cat, eff_mand, c_is_b23, True, via_subgroup)
            )

        # Supplement Step 4 coarse-container members with enriched program catalog courses absent
        # from partial/empty workspaces so coarse blocks (e.g. K2027 B/D) decompose consistently.
        for p_code, pc in prog_courses.items():
            if not isinstance(pc, dict):
                continue
            p_code_u = str(p_code).strip().upper()
            if p_code_u in ws_codes_upper:
                continue
            p_cr = int(pc.get("credits") or 0)
            if p_cr <= 0:
                continue
            p_gs = _prog_course_groups(pc)
            if not p_gs:
                continue
            matched_leaf, via_subgroup, _ = _match_course_leaf(p_gs)
            if matched_leaf is None:
                continue
            p_cat = str(pc.get("category") or pc.get("cat") or "") or _infer_fallback_category(
                p_code_u,
                str(pc.get("name") or ""),
                p_gs,
                primary_prefixes,
            )
            raw_pmand = pc.get("mandatory") if "mandatory" in pc else pc.get("m")
            eff_pmand = (
                bool(raw_pmand)
                if raw_pmand is not None
                else p_cat not in {"major_elective", "free_elective", "management"}
            )
            p_is_b23 = not is_qlcn and is_management_b23(
                p_code_u,
                p_gs,
                primary_prefixes=primary_prefixes,
            )
            leaf_members[matched_leaf].append(
                (p_code, p_cr, p_cat, eff_pmand, p_is_b23, False, via_subgroup)
            )

        has_major_core_leaf = any(lcat == "major_core" for _, _, lcat, _ in leaf_entries)

        for bid, cr, cat, leaf_title_f in leaf_entries:
            leaf_mand = bool((quotas.get(bid) or {}).get("mandatory", True))
            members = leaf_members.get(bid) or []
            if not members:
                required[cat] += cr
                if leaf_mand:
                    mandatory_counted_cats.add(cat)
                continue

            has_subgroups = any(via_sub for _, _, _, _, _, _, via_sub in members)
            is_coarse_container = (
                has_subgroups
                or cat == "major_foundation"
                or (cat == "political_law" and cr >= 20)
                or (cat == "soft_skills_env" and cr >= 9)
                or (cat == "major_core" and cr >= 35 and (bid == "II" or bid.startswith("II.")))
            )
            if not is_coarse_container:
                required[cat] += cr
                if leaf_mand:
                    mandatory_counted_cats.add(cat)
                for m_code, _, m_cat, m_mand, m_b23, from_ws, _ in members:
                    if not from_ws:
                        continue
                    if cat == "free_elective" and (
                        m_b23
                        or m_cat == "management"
                        or (
                            m_mand
                            and m_cat not in {"free_elective", "pe", "defense", "grad_condition"}
                        )
                    ):
                        continue
                    covered_course_codes.add(m_code)
                continue

            mand_by_cat: dict[str, int] = defaultdict(int)
            elec_by_cat: dict[str, int] = defaultdict(int)
            member_cats: dict[str, str] = {}
            all_cats: set[str] = set()
            for m_code, c_cr, c_cat, m_mand, _, _, _ in members:
                if c_cr <= 0:
                    continue
                if c_cat in {"pe", "defense", "grad_condition"}:
                    continue
                if c_cat == "intro" and cat == "major_elective":
                    c_cat = "major_elective"
                if c_cat == "free_elective" and cat != "free_elective":
                    # Never let workspace free_elective overrides inflate a non-TCTD block's FE quota.
                    continue
                member_cats[m_code] = c_cat
                all_cats.add(c_cat)
                if m_mand:
                    mand_by_cat[c_cat] += c_cr
                else:
                    elec_by_cat[c_cat] += c_cr

            if not all_cats or all_cats == {cat}:
                required[cat] += cr
                if leaf_mand:
                    mandatory_counted_cats.add(cat)
                for m_code, _, _, _, _, from_ws, _ in members:
                    if from_ws:
                        covered_course_codes.add(m_code)
                continue

            if not is_qlcn and mand_by_cat.get("management", 0) > 3:
                mand_by_cat["management"] = 3

            mand_total = sum(mand_by_cat.values())
            if mand_total <= cr:
                rem = cr
                for c_cat, m_cr in mand_by_cat.items():
                    required[c_cat] += m_cr
                    mandatory_counted_cats.add(c_cat)
                    rem -= m_cr
                if rem > 0 and elec_by_cat:
                    if (
                        not is_qlcn
                        and "management" in elec_by_cat
                        and mand_by_cat.get("management", 0) == 0
                    ):
                        alloc = min(3, rem)
                        required["management"] += alloc
                        rem -= alloc
                    if rem > 0:
                        other_elec = [k for k in elec_by_cat if k != "management" or is_qlcn]
                        if len(other_elec) == 1:
                            required[other_elec[0]] += rem
                            rem = 0
                        elif "major_elective" in other_elec:
                            required["major_elective"] += rem
                            rem = 0
                if rem > 0:
                    required[cat] += rem
                for m_code, _, _, _, _, from_ws, _ in members:
                    if from_ws:
                        covered_course_codes.add(m_code)
            else:
                # Overflowing coarse container (choice pool or spilled sibling courses):
                # allocate fitting well-known gen-ed sub-categories within caps, put remainder in `cat`.
                allocated_cats: set[str] = set()
                rem = cr
                for gcat, gcap, min_block_cr in _COARSE_GENED_CAPS:
                    if gcat == cat or cr < min_block_cr:
                        continue
                    g_val = mand_by_cat.get(gcat, 0)
                    if 0 < g_val <= min(gcap, rem):
                        required[gcat] += g_val
                        mandatory_counted_cats.add(gcat)
                        allocated_cats.add(gcat)
                        rem -= g_val
                if (
                    cat == "major_foundation"
                    and not has_major_core_leaf
                    and not any(
                        k in leaf_title_f
                        for k in ("giao duc chung", "general", "dai cuong", "other knowledge")
                    )
                ):
                    mc_val = mand_by_cat.get("major_core", 0)
                    if 0 < mc_val <= rem:
                        required["major_core"] += mc_val
                        mandatory_counted_cats.add("major_core")
                        allocated_cats.add("major_core")
                        rem -= mc_val
                if rem > 0:
                    required[cat] += rem
                    if leaf_mand:
                        mandatory_counted_cats.add(cat)
                    allocated_cats.add(cat)
                has_underparsed_anc = any(_is_parent(p_id, bid) for p_id in underparsed_parents)
                for m_code, _, _, _, _, from_ws, _ in members:
                    if from_ws and (
                        not has_underparsed_anc or member_cats.get(m_code) in allocated_cats
                    ):
                        covered_course_codes.add(m_code)

        # If tracks exist without any quota entry in block_quotas, count max track requirement once.
        unparented_tracks = [
            int(t.get("credits") or 0)
            for t in tracks
            if isinstance(t, dict)
            and str(t.get("id") or "") not in quotas
            and (
                "." not in str(t.get("id") or "")
                or str(t.get("id") or "").split(".", 1)[0] not in quotas
            )
            and int(t.get("credits") or 0) > 0
        ]
        if unparented_tracks and required.get("major_elective", 0) == 0:
            required["major_elective"] += max(unparented_tracks)

    # 5. Supplement missing categories ONLY from courses NOT already covered by counted leaf blocks.
    mandatory_sums: dict[str, int] = defaultdict(int)
    term_scheduled_sums: dict[str, int] = defaultdict(int)
    uncovered_major_elective_credits = 0
    uncovered_major_elective_pool_credits = 0
    uncovered_has_management = False
    for code, c in courses_by_code.items():
        if code in covered_course_codes or getattr(c, "outside_ctdt", False):
            continue
        cr = int(getattr(c, "credits", 0) or 0)
        if cr <= 0:
            continue
        c_gs = _course_groups(code, c)
        cat = getattr(c, "canonical_category", "") or _infer_fallback_category(
            getattr(c, "code", ""),
            getattr(c, "name", ""),
            c_gs,
            primary_prefixes,
        )
        if cat in {"pe", "defense", "grad_condition"}:
            continue
        if cat == "management" or (
            not is_qlcn
            and is_management_b23(
                getattr(c, "code", ""),
                c_gs,
                primary_prefixes=primary_prefixes,
            )
        ):
            uncovered_has_management = True
        if cat == "major_elective":
            if _resolve_is_mandatory(code, getattr(c, "is_mandatory", None), cat):
                uncovered_major_elective_credits += cr
            else:
                uncovered_major_elective_pool_credits += cr
            continue
        if cat == "free_elective":
            continue
        if _resolve_is_mandatory(code, getattr(c, "is_mandatory", None), cat):
            mandatory_sums[cat] += cr
        if getattr(c, "mandatory_term", None) is not None and cat not in {
            "major_elective",
            "free_elective",
            "management",
        }:
            term_scheduled_sums[cat] += cr

    # Management B.2.3 is a 3-TC elective choice block for non-QLCN engineering programs;
    # cap unparsed mandatory-flagged pools at 3 TC (preserve QLCN/IM faculty major credits).
    if not is_qlcn and mandatory_sums.get("management", 0) > 3:
        mandatory_sums["management"] = 3

    prog_total_req = int((program or {}).get("total_credits") or 0)
    parsed_quota_count = len(program.get("block_quotas") or {}) if isinstance(program, dict) else 0
    projected_with_mandatory = sum(required.values()) + sum(
        msum
        for cat, msum in mandatory_sums.items()
        if required.get(cat, 0) == 0 or (cat not in mandatory_counted_cats and cat != "management")
    )
    unparsed_overflow = prog_total_req > 0 and projected_with_mandatory > int(prog_total_req * 1.12)
    fallback_added_cats: set[str] = set()
    for cat, msum in mandatory_sums.items():
        if (
            required.get(cat, 0) == 0 or (cat not in mandatory_counted_cats and cat != "management")
        ) and msum > 0:
            eff_val = msum
            if unparsed_overflow:
                # Legacy 2020-2023 shards without parsed block_quotas mark unscheduled choice-pool
                # courses (`mandatory_term=None`) as mandatory=True; prefer semester-scheduled sum.
                t_val = term_scheduled_sums.get(cat, 0)
                if 0 < t_val < eff_val:
                    eff_val = t_val
                if cat in {"intro", "soft_skills_env"} and eff_val > 6:
                    eff_val = 6
            required[cat] += eff_val
            fallback_added_cats.add(cat)

    # Fallback for Format-2 K26 shards whose PDF block_quotas were empty and mandatory flags
    # defaulted to False: use semester-assigned (mandatory_term != None) non-elective courses
    # when total parsed credits are still below 60% of the program's total_credits.
    if (
        not has_positive_parsed_quotas
        and term_scheduled_sums
        and (prog_total_req <= 0 or sum(required.values()) < prog_total_req * 0.6)
        and (prog_total_req <= 0 or sum(term_scheduled_sums.values()) <= prog_total_req * 1.15)
    ):
        for cat, tsum in term_scheduled_sums.items():
            if required.get(cat, 0) == 0 and tsum > 0:
                required[cat] = tsum
                fallback_added_cats.add(cat)

    # Ensure management B.2.3 defaults to 3 TC when uncovered management courses exist and no quota parsed.
    if required.get("management", 0) == 0 and uncovered_has_management:
        required["management"] = 3

    # Allocate unparsed major_elective pool from remaining degree credit budget rather than
    # summing every course in a 30-50 course choice pool. When a full-course curriculum lacks
    # parsed major block_quotas (e.g. Format-2 K2026 or legacy dual-degree shards) and total
    # quotas remain below 70% of total_credits with uncovered major_elective pool courses,
    # fill the remaining degree budget from that pool as well.
    eff_uncovered_me = uncovered_major_elective_credits
    if (
        eff_uncovered_me == 0
        and uncovered_major_elective_pool_credits > 0
        and prog_total_req > 0
        and sum(required.values()) < prog_total_req * 0.70
    ):
        eff_uncovered_me = uncovered_major_elective_pool_credits
    if required.get("major_elective", 0) == 0 and eff_uncovered_me > 0:
        if prog_total_req > 0:
            rem_me = max(0, prog_total_req - sum(required.values()))
            if rem_me > 0:
                required["major_elective"] = min(eff_uncovered_me, rem_me)
        elif uncovered_major_elective_credits > 0 and uncovered_major_elective_credits <= 30:
            required["major_elective"] = uncovered_major_elective_credits

    # Final guard for unparsed legacy shards (<= 1 parsed block) whose multi-track courses all
    # carry semester numbers: clamp overflowing fallback major blocks to the program credit budget.
    if (
        prog_total_req > 0
        and parsed_quota_count <= 1
        and fallback_added_cats
        and sum(required.values()) > prog_total_req + 12
    ):
        excess = sum(required.values()) - prog_total_req
        for trim_cat in ("major_foundation", "major_core"):
            if excess <= 0:
                break
            if trim_cat in fallback_added_cats and required.get(trim_cat, 0) > 12:
                reducible = required[trim_cat] - 12
                take = min(excess, reducible)
                required[trim_cat] -= take
                excess -= take

    return dict(required)


def compute_transitive_unlocks(
    unlocks_tq_sets: Mapping[str, Iterable[str]],
) -> dict[str, tuple[tuple[str, ...], int]]:
    """Compute cycle-safe transitive downstream TQ/HT unlock closure and max acyclic chain depth."""
    adj: dict[str, tuple[str, ...]] = {}
    for src, targets in unlocks_tq_sets.items():
        u = str(src).strip().upper()
        if not u:
            continue
        cleaned = tuple(
            sorted(
                {str(t).strip().upper() for t in targets if str(t).strip().upper() not in {"", u}}
            )
        )
        if cleaned:
            adj[u] = cleaned

    out: dict[str, tuple[tuple[str, ...], int]] = {}
    for start, direct_targets in adj.items():
        # 1. Cycle-safe BFS for complete reachable downstream set (excluding start itself)
        visited: set[str] = {start}
        reachable: set[str] = set()
        queue = list(direct_targets)
        q_idx = 0
        while q_idx < len(queue):
            cur = queue[q_idx]
            q_idx += 1
            if cur in visited:
                continue
            visited.add(cur)
            reachable.add(cur)
            for nxt in adj.get(cur, ()):
                if nxt not in visited:
                    queue.append(nxt)

        # 2. Cycle-safe DFS for true max acyclic chain depth (bounded to avoid exponential blowup)
        max_depth = 0
        steps_budget = 512

        def _dfs(node: str, depth: int, path: set[str]) -> None:
            nonlocal max_depth, steps_budget
            max_depth = max(max_depth, depth)
            if steps_budget <= 0 or depth >= 12:
                return
            for nxt in adj.get(node, ()):
                if nxt in path:
                    continue
                steps_budget -= 1
                path.add(nxt)
                _dfs(nxt, depth + 1, path)
                path.remove(nxt)
                if steps_budget <= 0:
                    return

        _dfs(start, 0, {start})
        out[start] = (tuple(sorted(reachable)), max_depth)
    return out


_FIVE_YEAR_PROGRAM_MARKERS: tuple[str, ...] = (
    "pfiev",
    "viet phap",
    "vp__",
    "kien truc",
    "ky su 5 nam",
    "5 nam",
)

_GRADUATION_NAME_MARKERS: tuple[str, ...] = (
    "do an tot nghiep",
    "luan van tot nghiep",
    "khoa luan tot nghiep",
    "thuc tap ngoai truong",
    "thuc tap tot nghiep",
    "do an chuyen nganh",
    "capstone",
    "thesis",
)


def infer_program_total_terms(
    program: Mapping[str, Any] | None,
    courses_by_code: Mapping[str, Any],
    total_credits_required: int = 0,
    *,
    program_name: str = "",
    program_id: str = "",
) -> int:
    """Infer curriculum horizon (8..12 terms) across all 13 HCMUT faculties (4-year vs 5-year)."""
    if isinstance(program, Mapping):
        raw_sem = program.get("total_semesters")
        if raw_sem is not None:
            try:
                sem_val = int(raw_sem)
                if sem_val > 0:
                    return max(8, min(12, sem_val))
            except (TypeError, ValueError):
                pass
        raw_yrs = program.get("duration_years")
        if raw_yrs is not None:
            try:
                yr_val = float(raw_yrs)
                if yr_val > 0:
                    return max(8, min(12, round(yr_val * 2)))
            except (TypeError, ValueError):
                pass

    max_mandatory_term = 0
    for c_obj in courses_by_code.values():
        mt = getattr(c_obj, "mandatory_term", None)
        if mt is None and isinstance(c_obj, Mapping):
            mt = c_obj.get("mandatory_term")
        if isinstance(mt, int) and mt > max_mandatory_term:
            max_mandatory_term = mt
    if max_mandatory_term >= 9:
        return max(8, min(10, max_mandatory_term))

    marker_parts = [program_name, program_id]
    prog_credits = int(total_credits_required or 0)
    if isinstance(program, Mapping):
        for k in ("id", "program_id", "faculty_id", "faculty", "major", "name"):
            val = program.get(k)
            if val:
                marker_parts.append(str(val))
        prog_credits = max(prog_credits, int(program.get("total_credits") or 0))
    folded_meta = fold_vi(" ".join(marker_parts))
    if prog_credits >= 150 or any(m in folded_meta for m in _FIVE_YEAR_PROGRAM_MARKERS):
        return 10

    if max_mandatory_term >= 8:
        return max(8, min(10, max_mandatory_term))
    return 8


def compute_graduation_critical_path(
    courses_by_code: Mapping[str, Any],
    transitive_unlocks: Mapping[str, tuple[tuple[str, ...], int]],
    *,
    earned_codes: Iterable[str] = (),
) -> set[str]:
    """Identify courses that are Graduation targets or transitively unlock any Graduation target."""
    earned = {str(c).strip().upper() for c in earned_codes if str(c).strip()}
    graduation_targets: set[str] = set()
    for raw_code, c_obj in courses_by_code.items():
        code = str(raw_code).strip().upper()
        if not code or code in earned:
            continue
        cat = (
            str(
                getattr(c_obj, "canonical_category", "")
                if not isinstance(c_obj, Mapping)
                else c_obj.get("canonical_category", "")
            )
            .strip()
            .lower()
        )
        name = str(
            getattr(c_obj, "name", "") if not isinstance(c_obj, Mapping) else c_obj.get("name", "")
        )
        if cat == "graduation" or any(m in fold_vi(name) for m in _GRADUATION_NAME_MARKERS):
            graduation_targets.add(code)

    critical: set[str] = set(graduation_targets)
    if graduation_targets:
        for raw_code, (reachable, _depth) in transitive_unlocks.items():
            code = str(raw_code).strip().upper()
            if code and code not in earned and not graduation_targets.isdisjoint(reachable):
                critical.add(code)
    return critical


def evaluate_curriculum_health(
    program: dict[str, Any] | None,
    courses_by_code: dict[str, Any],
    *,
    earned_codes: set[str],
    active_codes: set[str],
    planned_codes: set[str],
    standing: AcademicStanding,
    target_semester: int = 4,
    program_name: str = "",
    faculty_name: str = "",
    cohort_year: int | None = None,
    primary_prefixes: Iterable[str] = (),
    eligible_codes: set[str] | None = None,
    d1_codes: set[str] | None = None,
    workspace_total_credits: int = 0,
) -> dict[str, Any]:
    """Rubric 3: Evaluate Curriculum Progress, Overdue KHGD, TQ/HT Bottlenecks & TCTL Gates."""
    faculty_str = (
        str(program.get("faculty") or "")
        if program
        else (faculty_name or "Đại học Bách Khoa TP.HCM")
    )
    major_str = str(program.get("major") or "") if program else (program_name or "CTĐT HCMUT")
    cohort_str = (
        str(program.get("cohort") or "")
        if program
        else (f"Khóa {cohort_year}" if cohort_year else "")
    )
    catalog_total_req = int(program.get("total_credits") or 0) if program else 0
    ws_total_req = int(workspace_total_credits or 0)
    if catalog_total_req > 0:
        total_req = catalog_total_req
        total_credits_source = "catalog"
    elif ws_total_req > 0:
        total_req = ws_total_req
        total_credits_source = "mybk"
    else:
        total_req = 128
        total_credits_source = "fallback"

    prefs = tuple(primary_prefixes) or (
        tuple(program.get("primary_prefixes", ())) if program else ()
    )
    quotas = compute_canonical_block_quotas(program, courses_by_code, primary_prefixes=prefs)

    # Downstream TQ/HT unlock graph (shared by per-block course lists & bottleneck table)
    tq_unlocks: dict[str, set[str]] = defaultdict(set)
    for code, c in courses_by_code.items():
        if code in earned_codes:
            continue
        for rule in getattr(c, "rules", ()):
            kind = getattr(rule, "kind", "")
            req_code = str(getattr(rule, "code", "")).upper()
            if kind in {"prerequisite", "prior"} and req_code and req_code != code:
                tq_unlocks[req_code].add(code)

    transitive_tq = compute_transitive_unlocks(tq_unlocks)
    d1_set_norm = {c.upper() for c in d1_codes} if d1_codes is not None else set()
    elig_set_norm = {c.upper() for c in eligible_codes} if eligible_codes is not None else set()

    earned_by_cat: dict[str, int] = defaultdict(int)
    active_by_cat: dict[str, int] = defaultdict(int)
    planned_by_cat: dict[str, int] = defaultdict(int)
    courses_by_cat: dict[str, list[dict[str, Any]]] = defaultdict(list)

    _status_rank = {"earned": 0, "active": 1, "planned": 2, "eligible": 3, "locked": 4}

    for code, c in courses_by_code.items():
        cr = int(getattr(c, "credits", 0) or 0)
        if cr <= 0:
            continue
        cat = getattr(c, "canonical_category", "") or _infer_fallback_category(
            code,
            getattr(c, "name", ""),
            getattr(c, "groups", ()),
            prefs,
        )
        if cat in {"pe", "defense", "grad_condition"}:
            continue
        code_u = str(code).strip().upper()
        if code in earned_codes:
            earned_by_cat[cat] += cr
            c_status = "earned"
        elif code in active_codes:
            active_by_cat[cat] += cr
            c_status = "active"
        elif code in planned_codes:
            planned_by_cat[cat] += cr
            c_status = "planned"
        elif code_u in elig_set_norm:
            c_status = "eligible"
        else:
            c_status = "locked"

        m_term_raw = getattr(c, "mandatory_term", None)
        m_term_val = int(m_term_raw) if m_term_raw is not None else None
        is_mand_raw = getattr(c, "is_mandatory", None)
        trans_codes_for_c = transitive_tq.get(code_u, ((), 0))[0]
        courses_by_cat[cat].append(
            {
                "code": code_u,
                "name": str(getattr(c, "name", code_u) or code_u).strip(),
                "credits": cr,
                "status": c_status,
                "mandatory_term": m_term_val,
                "is_mandatory": bool(is_mand_raw) if is_mand_raw is not None else False,
                "has_open_sections": code_u in elig_set_norm,
                "unlocks_count": len(trans_codes_for_c),
            }
        )

    blocks: list[dict[str, Any]] = []
    for cat in _BLOCK_DISPLAY_ORDER:
        req = quotas.get(cat, 0)
        e_cr = earned_by_cat.get(cat, 0)
        a_cr = active_by_cat.get(cat, 0)
        p_cr = planned_by_cat.get(cat, 0)
        cat_courses = courses_by_cat.get(cat, [])
        if req <= 0 and (e_cr + a_cr + p_cr) <= 0:
            continue
        cat_courses.sort(
            key=lambda item: (
                _status_rank.get(str(item["status"]), 9),
                -int(item["unlocks_count"]) if item["status"] == "eligible" else 0,
                int(item["mandatory_term"]) if item["mandatory_term"] is not None else 99,
                str(item["code"]),
            )
        )
        label = CANONICAL_CATEGORY_LABELS.get(cat, (cat, cat))[0]
        pct = (
            round(min(100.0, 100.0 * (e_cr + a_cr) / req), 1)
            if req > 0
            else (100.0 if (e_cr + a_cr) > 0 else 0.0)
        )
        blocks.append(
            {
                "category": cat,
                "label": label,
                "earned": e_cr,
                "active": a_cr,
                "planned": p_cr,
                "required": req,
                "pct": pct,
                "courses": cat_courses,
            }
        )

    # Overdue mandatory KHGD courses (mandatory_term < target_semester and not earned/active)
    done_or_active = earned_codes | active_codes
    overdue_courses: list[dict[str, Any]] = []
    for code, c in courses_by_code.items():
        if code in done_or_active:
            continue
        cr = int(getattr(c, "credits", 0) or 0)
        m_term = getattr(c, "mandatory_term", None)
        if cr <= 0 or m_term is None or m_term >= target_semester:
            continue
        cat = getattr(c, "canonical_category", "") or _infer_fallback_category(
            code, getattr(c, "name", ""), getattr(c, "groups", ()), prefs
        )
        is_mand = getattr(c, "is_mandatory", None)
        if is_mand is False or cat in {
            "major_elective",
            "free_elective",
            "management",
            "pe",
            "defense",
            "grad_condition",
        }:
            continue
        overdue_courses.append(
            {
                "code": code,
                "name": getattr(c, "name", code),
                "mandatory_term": int(m_term),
                "credits": cr,
            }
        )
    overdue_courses.sort(key=lambda x: (x["mandatory_term"], x["code"]))
    overdue_courses = overdue_courses[:12]

    # Downstream TQ/HT bottleneck courses (uncompleted courses blocking >=1 uncompleted course via TQ/HT)
    bottlenecks: list[dict[str, Any]] = []
    for req_code, targets in tq_unlocks.items():
        if req_code in done_or_active or req_code not in courses_by_code:
            continue
        c_obj = courses_by_code[req_code]
        cr_val = int(getattr(c_obj, "credits", 0) or 0)
        if cr_val <= 0:
            continue
        sorted_targets = sorted(targets)
        trans_codes, chain_depth = transitive_tq.get(req_code, (tuple(sorted_targets), 1))
        if req_code in d1_set_norm:
            b_status = "d1"
        elif req_code in elig_set_norm:
            b_status = "eligible"
        else:
            b_status = "locked"
        bottlenecks.append(
            {
                "code": req_code,
                "name": getattr(c_obj, "name", req_code),
                "credits": cr_val,
                "unlocks_tq_count": len(sorted_targets),
                "unlocks_codes": sorted_targets,
                "transitive_unlocks_tq_count": len(trans_codes),
                "transitive_unlocks_tq_codes": list(trans_codes[:12]),
                "chain_depth": chain_depth,
                "status": b_status,
            }
        )
    bottlenecks.sort(
        key=lambda x: (
            -x["transitive_unlocks_tq_count"],
            -x["unlocks_tq_count"],
            getattr(courses_by_code.get(x["code"]), "mandatory_term", None) or 99,
            x["code"],
        )
    )
    bottlenecks = bottlenecks[:12]

    # Graduation & academic standing TCTL gates
    gates_map: dict[str, tuple[str, int]] = {
        "SV_N3": ("Bậc Năm 3 (mở môn 3xxx)", 55),
        "SV_N4": ("Bậc Năm 4 (mở môn 4xxx)", 85),
    }
    prog_gates = (program.get("tctl_gates") or {}) if program else {}
    for g_code, req_tc in prog_gates.items():
        gu = str(g_code).upper()
        g_name = (
            getattr(courses_by_code[gu], "name", gu) if gu in courses_by_code else f"Học phần {gu}"
        )
        gates_map[gu] = (g_name, int(req_tc))

    for code, c in courses_by_code.items():
        if code in gates_map:
            continue
        if code in COURSE_TCTL_GATES:
            req_tc, _ = COURSE_TCTL_GATES[code]
            gates_map[code] = (getattr(c, "name", code), req_tc)
            continue
        nf = fold_vi(getattr(c, "name", ""))
        if any(
            k in nf
            for k in (
                "do an tot nghiep",
                "luan van tot nghiep",
                "khoa luan tot nghiep",
                "capstone",
            )
        ):
            gates_map[code] = (getattr(c, "name", code), 100)
        elif "do an chuyen nganh" in nf:
            gates_map[code] = (getattr(c, "name", code), 85)
        elif any(k in nf for k in ("thuc tap ngoai truong", "thuc tap tot nghiep", "internship")):
            gates_map[code] = (getattr(c, "name", code), 80)

    tctl_gates = [
        {
            "code": g_code,
            "name": g_name,
            "required_tc": req_tc,
            "current_tc": standing.projected_tctl,
            "unlocked": standing.projected_tctl >= req_tc,
        }
        for g_code, (g_name, req_tc) in sorted(gates_map.items(), key=lambda kv: (kv[1][1], kv[0]))
    ]

    return {
        "faculty": faculty_str,
        "major": major_str,
        "cohort": cohort_str,
        "total_credits_required": total_req,
        "total_required": total_req,
        "total_credits_source": total_credits_source,
        "earned_credits": standing.earned_credits,
        "total_earned": standing.earned_credits,
        "active_credits": standing.active_credits,
        "total_active": standing.active_credits,
        "projected_tctl": standing.projected_tctl,
        "blocks": blocks,
        "overdue_courses": overdue_courses,
        "bottlenecks": bottlenecks,
        "tctl_gates": tctl_gates,
    }


_GEN_ED_CODE_PREFIXES = frozenset(
    {"MT", "PH", "CH", "SP", "LA", "PE", "MI", "SA", "SK", "EN", "IM"}
)


def _parse_term_pair(term: str) -> tuple[int, int] | None:
    """Parse an HCMUT term token such as ``20261``, ``HK262``, or ``261`` into ``(year, sem)``."""
    compact = re.sub(r"[\s_-]+", "", (term or "").strip().upper())
    if not compact:
        return None
    m4 = re.search(r"(?:HK)?(20\d{2})([123])", compact)
    if m4:
        return int(m4.group(1)), int(m4.group(2))
    m2 = re.search(r"(?:HK)?(\d{2})([123])", compact)
    if m2:
        return 2000 + int(m2.group(1)), int(m2.group(2))
    return None


def _term_step_ahead(active_term: str, planning_term: str, has_active_courses: bool) -> int:
    """Return 1 when ``planning_term`` is at least one main term ahead of ``active_term``."""
    ap = _parse_term_pair(active_term)
    pp = _parse_term_pair(planning_term)
    if ap is not None and pp is not None:
        ay, as_ = ap
        py, ps = pp
        delta = (py - ay) * 2 + (min(2, ps) - min(2, as_))
        return 1 if delta >= 1 else 0
    return 1 if has_active_courses else 0


def infer_student_semesters(
    *,
    courses_by_code: Mapping[str, Any],
    active_codes: Iterable[str],
    registered_d1: Iterable[str] | Mapping[str, str],
    earned_credits: int,
    active_credits: int,
    term: str = "HK262",
    active_term: str = "",
    target_semester: int | None = 4,
    program_name: str = "",
    student_class: str = "",
) -> tuple[int | None, int]:
    """Infer ``(current_semester, planning_semester)`` without misreading CTĐT edition years."""
    active_set = {str(c).strip().upper() for c in active_codes if str(c).strip()}
    if isinstance(registered_d1, Mapping):
        d1_set = {str(c).strip().upper() for c in registered_d1 if str(c).strip()}
    else:
        d1_set = {str(c).strip().upper() for c in registered_d1 if str(c).strip()}

    verified_intake = infer_student_intake_year(
        student_class=student_class,
        program_name=program_name,
    )
    step_ahead = _term_step_ahead(active_term, term, bool(active_set))

    def _lower_median_term(codes: set[str]) -> int | None:
        terms: list[int] = []
        for code in codes:
            course_obj = courses_by_code.get(code)
            if course_obj is None:
                continue
            cr = int(getattr(course_obj, "credits", 0) or 0)
            mt = getattr(course_obj, "mandatory_term", None)
            if cr > 0 and mt is not None:
                terms.append(int(mt))
        if not terms:
            return None
        terms.sort()
        return terms[(len(terms) - 1) // 2]

    active_sem = _lower_median_term(active_set)
    d1_sem = _lower_median_term(d1_set)

    if verified_intake is not None:
        planning_sem = infer_target_semester_for_intake(term, verified_intake)
        if _parse_term_pair(active_term) is not None:
            current_sem: int | None = infer_target_semester_for_intake(active_term, verified_intake)
        elif active_set and step_ahead == 1 and planning_sem > 1:
            current_sem = planning_sem - 1
        else:
            current_sem = active_sem
        return current_sem, planning_sem

    if active_sem is not None:
        current_sem = max(1, min(8, active_sem))
        planning_sem = max(1, min(8, current_sem + step_ahead))
        return current_sem, planning_sem

    if target_semester is not None and 1 <= int(target_semester) <= 8:
        planning_sem = int(target_semester)
        current_sem = (
            planning_sem - 1 if (active_set and step_ahead == 1 and planning_sem > 1) else None
        )
        return current_sem, planning_sem

    if d1_sem is not None:
        planning_sem = max(1, min(8, d1_sem))
        current_sem = (
            planning_sem - 1 if (active_set and step_ahead == 1 and planning_sem > 1) else None
        )
        return current_sem, planning_sem

    planning_sem = max(1, min(8, round((int(earned_credits) + int(active_credits)) / 16.5) + 1))
    current_sem = (
        planning_sem - 1 if (active_set and step_ahead == 1 and planning_sem > 1) else None
    )
    return current_sem, planning_sem


def infer_student_registration_profile(
    *,
    program: dict[str, Any] | None,
    applicable_label: str = "",
    courses_by_code: Mapping[str, Any],
    assessments: Mapping[str, CourseAssessment],
    standing: AcademicStanding,
    curriculum_health: Mapping[str, Any],
    earned_codes: set[str],
    active_codes: set[str],
    failed_codes: set[str],
    improvable: Mapping[str, Any],
    registered_d1: Mapping[str, str],
    section_groups: Iterable[str],
    term: str = "HK262",
    active_term: str = "",
    target_semester: int = 4,
    program_name: str = "",
    student_class: str = "",
    detected_prefix: str = "",
    focus_tracks: Iterable[Mapping[str, str]] = (),
) -> dict[str, Any]:
    """Infer comprehensive student academic profile and 1-click recommended registration presets."""
    # 1. Program detection confidence & explanation
    prog_id = str(program.get("program_id") or program.get("id") or "") if program else ""
    fac_id = str(program.get("faculty_id") or "") if program else ""
    fac_name = (
        str(program.get("faculty") or "")
        if program
        else str(curriculum_health.get("faculty") or "")
    )
    maj_name = (
        str(program.get("major") or "")
        if program
        else (program_name or str(curriculum_health.get("major") or "CTĐT HCMUT"))
    )
    coh_label = (
        str(program.get("cohort") or "") if program else str(curriculum_health.get("cohort") or "")
    )
    raw_cy = program.get("cohort_year") if program else None
    coh_year = int(raw_cy) if raw_cy else None
    eff_app_label = applicable_label or coh_label or (f"Khóa {coh_year}" if coh_year else "")

    history_codes = earned_codes | active_codes | set(registered_d1)
    student_all_codes = history_codes | set(courses_by_code)
    if program is not None:
        prog_courses_map = program.get("courses") or {}
        primary_prefs = list(program.get("primary_prefixes") or [])
        major_student_codes = {
            c
            for c in student_all_codes
            if re.fullmatch(r"[A-Z]{2}\d{3}[0-9A-Z]", c)
            and (c[:2] in primary_prefs or c[:2] not in _GEN_ED_CODE_PREFIXES)
        }
        matched_major_cnt = sum(1 for c in major_student_codes if c in prog_courses_map)
        total_major_cnt = len(major_student_codes)
        overlap = (matched_major_cnt / total_major_cnt) if total_major_cnt > 0 else 0.0
        pcode = str(program.get("program_code") or "").upper()
        exact_code_hit = bool(pcode and pcode in (program_name or "").upper())
        if exact_code_hit:
            prog_conf = 98
        elif total_major_cnt > 0:
            prog_conf = max(68, min(97, round(58 + 39 * overlap)))
        else:
            prog_conf = 75
        pref_tag = f"{primary_prefs[0]}*" if primary_prefs else "chuyên ngành"
        if total_major_cnt > 0:
            prog_reason = (
                f"Khớp {matched_major_cnt}/{total_major_cnt} môn {pref_tag} · {eff_app_label}"
                if eff_app_label
                else f"Khớp {matched_major_cnt}/{total_major_cnt} môn {pref_tag}"
            )
        else:
            prog_reason = f"Khớp CTĐT {maj_name}" + (f" · {eff_app_label}" if eff_app_label else "")
    else:
        prog_conf = 0
        prog_reason = "Chưa khớp CTĐT trong danh mục 13 Khoa — đang áp dụng luật chung HCMUT"

    program_detection = {
        "program_id": prog_id,
        "faculty": fac_name,
        "major": maj_name,
        "cohort": coh_label,
        "cohort_year": coh_year,
        "applicable_label": eff_app_label,
        "confidence_pct": prog_conf,
        "reason": prog_reason,
    }

    # 2. Multi-signal class prefix detection
    class_detection = detect_class_prefix_from_progress(
        registered_d1=registered_d1,
        course_codes=student_all_codes,
        course_names=[getattr(c, "name", "") for c in courses_by_code.values()],
        program_name=program_name,
        student_class=student_class,
        faculty_id=fac_id,
        section_groups=section_groups,
        fallback_prefix=(detected_prefix if detected_prefix != "A" else ""),
    )

    # 3. Learning progress summary
    current_semester, effective_semester = infer_student_semesters(
        courses_by_code=courses_by_code,
        active_codes=active_codes,
        registered_d1=registered_d1,
        earned_credits=standing.earned_credits,
        active_credits=standing.active_credits,
        term=term,
        active_term=active_term,
        target_semester=target_semester,
        program_name=program_name,
        student_class=student_class,
    )

    failed_count = len(failed_codes)
    overdue_count = len(curriculum_health.get("overdue_courses") or ())
    bottleneck_count = len(curriculum_health.get("bottlenecks") or ())
    retake_leverage_count = sum(
        1
        for code in improvable
        if code in courses_by_code and int(getattr(courses_by_code[code], "credits", 0) or 0) >= 3
    )
    if retake_leverage_count == 0 and improvable:
        retake_leverage_count = len(improvable)
    d1_heavy_count = sum(
        1 for code in registered_d1 if code in assessments and assessments[code].workload >= 4
    )

    expected_tc = max(0, (effective_semester - 1) * 16)
    if (
        failed_count > 0
        or overdue_count >= 2
        or (expected_tc >= 32 and standing.projected_tctl < expected_tc - 10)
    ):
        pace_status = "Trễ kỳ chuẩn"
    elif expected_tc >= 16 and standing.projected_tctl >= expected_tc + 15 and overdue_count == 0:
        pace_status = "Học vượt"
    else:
        pace_status = "Đúng tiến độ"

    summer_term = is_summer_term(term)
    probation_cap = standing.gpa_4 is not None and 0.0 < standing.gpa_4 < 2.0
    if summer_term:
        credit_cap_policy: dict[str, Any] = {
            "kind": "summer",
            "max_credits": 8,
            "min_credits": 0,
            "reason": "Học kỳ hè (HK3): giới hạn đăng ký tối đa 8 TC, không áp dụng sàn 11 TC.",
        }
    elif probation_cap:
        credit_cap_policy = {
            "kind": "probation",
            "max_credits": 14,
            "min_credits": 11,
            "reason": f"Cảnh báo học vụ (GPA {standing.gpa_4:.2f} < 2.0): giới hạn đăng ký tối đa 14 TC/HK.",
        }
    else:
        credit_cap_policy = {
            "kind": "standard",
            "max_credits": 18,
            "min_credits": 11,
            "reason": "",
        }

    progress_summary = {
        "current_semester": current_semester,
        "effective_semester": effective_semester,
        "active_term": active_term,
        "planning_term": term,
        "pace_status": pace_status,
        "earned_credits": standing.earned_credits,
        "active_credits": standing.active_credits,
        "projected_tctl": standing.projected_tctl,
        "gpa_4": standing.gpa_4,
        "failed_count": failed_count,
        "overdue_count": overdue_count,
        "bottleneck_count": bottleneck_count,
        "retake_leverage_count": retake_leverage_count,
        "d1_heavy_count": d1_heavy_count,
        "credit_cap_policy": credit_cap_policy,
    }

    # 4. Inferred focus track from actual completed/enrolled/offered courses
    valid_track_ids = [str(t.get("id") or "") for t in focus_tracks if t.get("id")]
    inferred_focus_track = "all"
    has_khmt_tracks = "data" in valid_track_ids
    if has_khmt_tracks:
        khmt_map = {"F.1": "data", "F.5": "ai", "F.2": "se", "F.4": "security", "F.3": "cs"}
        hist_track_votes: Counter[str] = Counter()
        for code in history_codes:
            c_obj = courses_by_code.get(code)
            if c_obj is None:
                continue
            for grp in getattr(c_obj, "groups", ()):
                if grp in khmt_map:
                    hist_track_votes[khmt_map[grp]] += 1
        if hist_track_votes:
            inferred_focus_track = hist_track_votes.most_common(1)[0][0]
    elif program and program.get("tracks"):
        track_votes: Counter[str] = Counter()
        for t in program["tracks"]:
            if not isinstance(t, dict) or not t.get("id"):
                continue
            slug = _sanitize_track_slug(str(t["id"]))
            opt_id = f"track:{slug}"
            if valid_track_ids and opt_id not in valid_track_ids:
                continue
            t_codes = {str(c).upper() for c in t.get("codes", ())}
            hits = len(history_codes & t_codes)
            if hits > 0:
                track_votes[opt_id] += hits
        if track_votes:
            inferred_focus_track = track_votes.most_common(1)[0][0]

    # 5. Build 5 strategy presets and select 1 recommended + 2 alternatives
    rec_prefs = list(class_detection["recommended_prefixes"])
    gpa_4 = standing.gpa_4
    gpa_retake_thresh = "C" if (gpa_4 is not None and gpa_4 < 2.5) else "C+"

    on_track_tokens: list[str] = []
    if failed_count > 0:
        on_track_tokens.append(f"{failed_count} môn chưa qua")
    if overdue_count > 0:
        on_track_tokens.append(f"{overdue_count} trễ KHGD")
    if bottleneck_count > 0:
        on_track_tokens.append(f"{bottleneck_count} môn chốt TQ")
    on_track_short = " · ".join(on_track_tokens) or "Ưu tiên tiến độ & tiên quyết"

    gpa_short = (
        f"GPA {gpa_4:.2f} · {retake_leverage_count} môn cải thiện"
        if gpa_4 is not None
        else (
            f"{retake_leverage_count} môn cải thiện đòn bẩy cao"
            if retake_leverage_count > 0
            else "Ưu tiên kéo GPA tích lũy"
        )
    )
    exam_max_wl = 2 if d1_heavy_count >= 3 else 3
    exam_short = (
        f"{d1_heavy_count} môn nặng Đ1 · tải ≤ {exam_max_wl}/5"
        if d1_heavy_count > 0
        else "Lịch vừa sức · né chồng Lab/Đồ án"
    )
    d2_keep_short = (
        f"Giữ {len(registered_d1)} môn Đ1 · đổi nhóm ≤ 1 lần"
        if registered_d1
        else "Ưu tiên lớp thoáng chỗ"
    )
    balanced_term_tok = (
        f"HK {current_semester}→{effective_semester}"
        if current_semester is not None and current_semester < effective_semester
        else f"HK {effective_semester}"
    )
    balanced_short = f"{pace_status} · {balanced_term_tok} · cân bằng tải"

    presets: dict[str, dict[str, Any]] = {
        "on_track_recovery": {
            "id": "on_track_recovery",
            "title": "Bám sát KHGD & gỡ môn chốt",
            "badge": "Ưu tiên tiến độ",
            "rationale": (
                f"Có {failed_count} môn chưa qua, {overdue_count} môn trễ KHGD, "
                f"{bottleneck_count} môn chốt TQ/HT — nên dứt điểm sớm để không kẹt đồ án."
            ),
            "rationale_short": on_track_short,
            "filter_patch": {
                "allowed_prefixes": rec_prefs,
                "focus_track": inferred_focus_track,
                "rank_mode": "on_track",
                "min_credits": 14,
                "max_credits": 18,
                "max_workload": 4,
                "tier2_mode": "prefer_new",
                "allow_retake": True,
                "retake_min_grade": "C+",
                "max_d1_edits": 2,
            },
        },
        "gpa_boost_plan": {
            "id": "gpa_boost_plan",
            "title": "Kéo GPA bằng cải thiện trọng tâm",
            "badge": "Tăng GPA",
            "rationale": (
                f"GPA {gpa_4:.2f}/4.0 với {retake_leverage_count} môn cải thiện đòn bẩy cao "
                f"— ưu tiên cải thiện từ {gpa_retake_thresh} trở xuống."
                if gpa_4 is not None
                else "Tận dụng môn cải thiện đòn bẩy cao để nâng nhanh GPA tích lũy."
            ),
            "rationale_short": gpa_short,
            "filter_patch": {
                "allowed_prefixes": rec_prefs,
                "focus_track": inferred_focus_track,
                "rank_mode": "gpa_boost",
                "min_credits": 14,
                "max_credits": 17,
                "max_workload": 3,
                "tier2_mode": "prefer_retake",
                "allow_retake": True,
                "retake_min_grade": gpa_retake_thresh,
                "max_d1_edits": 2,
            },
        },
        "exam_safe_balance": {
            "id": "exam_safe_balance",
            "title": "Chống ngợp Đồ án / Lab",
            "badge": "An toàn tải",
            "rationale": (
                f"Đợt 1 đã có {d1_heavy_count} môn nặng (≥ 4/5) — giữ tổng TC vừa phải "
                "và né chồng thêm môn nặng Lab/BTL."
                if d1_heavy_count > 0
                else "Ưu tiên lịch vừa sức, tránh chồng nhiều môn nặng Lab/Đồ án cùng kỳ."
            ),
            "rationale_short": exam_short,
            "filter_patch": {
                "allowed_prefixes": rec_prefs,
                "focus_track": inferred_focus_track,
                "rank_mode": "exam_safe",
                "min_credits": 12,
                "max_credits": 16,
                "max_workload": exam_max_wl,
                "tier2_mode": "balanced",
                "allow_retake": True,
                "retake_min_grade": "C+",
                "max_d1_edits": 1,
            },
        },
        "d2_safe_keep": {
            "id": "d2_safe_keep",
            "title": "Giữ chắc lớp Đợt 1",
            "badge": "An toàn ĐKMH",
            "rationale": (
                f"Đã giữ {len(registered_d1)} môn Đợt 1 — hạn chế tối đa đổi nhóm (≤ 1 lần) "
                "và chọn lớp còn nhiều suất trống."
                if registered_d1
                else "Ưu tiên lớp thoáng chỗ và giữ ổn định lịch đăng ký."
            ),
            "rationale_short": d2_keep_short,
            "filter_patch": {
                "allowed_prefixes": rec_prefs,
                "focus_track": inferred_focus_track,
                "rank_mode": "keep_d1",
                "min_credits": 14,
                "max_credits": 18,
                "max_workload": 3,
                "tier2_mode": "balanced",
                "allow_retake": True,
                "retake_min_grade": "C+",
                "max_d1_edits": 1,
            },
        },
        "balanced_progress": {
            "id": "balanced_progress",
            "title": "Cân bằng 10 tiêu chí HCMUT",
            "badge": "Đề xuất chuẩn",
            "rationale": (
                f"Tiến độ {pace_status.lower()} ("
                + (
                    f"đang HK {current_semester}, xếp HK {effective_semester}"
                    if current_semester is not None and current_semester < effective_semester
                    else f"HK {effective_semester}"
                )
                + ") — cân bằng tín chỉ, mở khóa tiên quyết, tải BTL và ngày trống hợp lý."
            ),
            "rationale_short": balanced_short,
            "filter_patch": {
                "allowed_prefixes": rec_prefs,
                "focus_track": inferred_focus_track,
                "rank_mode": "balanced",
                "min_credits": 14,
                "max_credits": 18,
                "max_workload": 5,
                "tier2_mode": "prefer_new",
                "allow_retake": True,
                "retake_min_grade": "C+",
                "max_d1_edits": 2,
            },
        },
    }

    if summer_term or probation_cap:
        policy_max = int(credit_cap_policy["max_credits"])
        policy_min_cap = 3 if summer_term else 11
        for p_cfg in presets.values():
            fp = p_cfg["filter_patch"]
            fp["max_credits"] = min(int(fp["max_credits"]), policy_max)
            fp["min_credits"] = min(int(fp["min_credits"]), policy_min_cap, int(fp["max_credits"]))

    triggered: list[str] = []
    if failed_count > 0 or overdue_count >= 2 or bottleneck_count >= 2:
        triggered.append("on_track_recovery")
    if gpa_4 is not None and gpa_4 < 2.85 and retake_leverage_count >= 1:
        triggered.append("gpa_boost_plan")
    if d1_heavy_count >= 2:
        triggered.append("exam_safe_balance")
    if len(registered_d1) >= 3:
        triggered.append("d2_safe_keep")

    primary_id = triggered[0] if triggered else "balanced_progress"
    alt_candidates = [
        pid
        for pid in [
            *triggered[1:],
            "balanced_progress",
            "exam_safe_balance",
            "d2_safe_keep",
            "gpa_boost_plan",
            "on_track_recovery",
        ]
        if pid != primary_id
    ]
    alt_ids = list(dict.fromkeys(alt_candidates))[:2]

    return {
        "program_detection": program_detection,
        "class_detection": class_detection,
        "progress_summary": progress_summary,
        "inferred_focus_track": inferred_focus_track,
        "recommended_preset": presets[primary_id],
        "alternative_presets": [presets[aid] for aid in alt_ids],
    }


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

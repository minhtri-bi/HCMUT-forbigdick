"""Universal multi-faculty HCMUT academic rubric & Layer 1 rules facade.

Core plan-ranking & workload rubrics live here; decomposed domain modules own:
- ``rules/standing.py``: academic standing, TCTL gates, course workload assessment, focus tracks
- ``rules/quotas.py``: canonical block-quota resolution across all 13 HCMUT faculties
- ``rules/roadmap.py``: transitive unlocks, critical path, and curriculum health evaluator
- ``rules/registration_profile.py``: semester inference & personalized registration presets
"""

from __future__ import annotations

from typing import Any

from ..domain.models import RankMode
from .quotas import (
    _COARSE_GENED_CAPS,
    _block_id_tokens,
    _is_child_block_id,
    _norm_block_id_key,
    compute_canonical_block_quotas,
)
from .registration_profile import (
    _GEN_ED_CODE_PREFIXES,
    _parse_term_pair,
    _term_step_ahead,
    infer_student_registration_profile,
    infer_student_semesters,
)
from .roadmap import (
    _BLOCK_DISPLAY_ORDER,
    _FIVE_YEAR_PROGRAM_MARKERS,
    _GRADUATION_NAME_MARKERS,
    compute_graduation_critical_path,
    compute_transitive_unlocks,
    evaluate_curriculum_health,
    infer_program_total_terms,
)
from .standing import (
    _CURATED_COURSE_META,
    _CURATED_LAB_POINTS,
    _JAPANESE_CODES,
    _MAJOR_FOUNDATION_CODES,
    _MAJOR_MANDATORY_CODES,
    _POLITICAL_CODES,
    _WORKLOAD_LABELS,
    B23_MANAGEMENT_CODES,
    CANONICAL_CATEGORY_LABELS,
    COURSE_TCTL_GATES,
    POLITICAL_CHAIN,
    SPECIALTY_LABELS,
    YEAR_THRESHOLDS,
    AcademicStanding,
    CourseAssessment,
    _infer_fallback_category,
    _is_qlcn_program,
    _sanitize_track_slug,
    _score_to_workload_level,
    assess_course,
    assess_tctd_warning,
    build_program_focus_tracks,
    check_tctl_gate,
    check_tctl_gate_with_tag,
    course_catalog_label,
    evaluate_standing,
    focus_relevance,
    grade_counts_as_attempted,
    is_management_b23,
    is_non_gpa_category_or_code,
    is_non_gpa_course,
    is_project_course,
    is_retake_eligible_course,
    reconcile_earned_credits,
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


# Preserve the existing criterion IDs. Grouped by summer objective: progression
# 40, workload and fit 25, timetable 25, registration stability 10.
_SUMMER_BALANCED = {
    "credits_progress": 9,
    "roadmap_timing": 7,
    "zero_credit_compliance": 3,
    "capstone_runway": 7,
    "curriculum_unlock": 11,
    "block_quota_fit": 3,
    "weekly_rhythm": 12,
    "schedule_quality": 13,
    "workload_balance": 17,
    "academic_fit": 8,
    "d1_stability": 6,
    "seat_safety": 4,
}


def effective_plan_ranking_weights(
    rank_mode: RankMode = "balanced",
    *,
    has_d1: bool = True,
    has_zero_credit_pending: bool = True,
    is_summer: bool = False,
) -> dict[str, int]:
    """Return active 12-criterion weights summing to EXACTLY 100.

    Any inactive criterion (`d1_stability` when `has_d1=False`; `zero_credit_compliance` when
    `has_zero_credit_pending=False`) is set to 0 and its weight pool is redistributed
    proportionally across all remaining active criteria using deterministic largest-remainder
    integer rounding.
    """
    base = PLAN_RANKING_WEIGHTS.get(rank_mode, PLAN_RANKING_WEIGHTS["balanced"])
    if is_summer and rank_mode == "balanced":
        base = _SUMMER_BALANCED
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
    is_summer: bool = False,
) -> list[dict[str, Any]]:
    """Return the 4-pillar 12-criterion 100-point plan ranking rubric with active weights."""
    weights = effective_plan_ranking_weights(
        rank_mode,
        has_d1=has_d1,
        has_zero_credit_pending=has_zero_credit_pending,
        is_summer=is_summer,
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
        elif is_summer and key == "credits_progress":
            eff_label = "Tín chỉ tích lũy mới"
            eff_detail = (
                "Học lại môn chưa đạt có thể tăng tín chỉ tích lũy. Học cải thiện không cộng lại."
            )
        elif is_summer and key == "curriculum_unlock":
            eff_label = "Môn có thể học tiếp"
            eff_detail = (
                "Xét cả tổ hợp môn, điều kiện tiên quyết, học trước và mốc tín chỉ tích lũy."
            )
        elif is_summer and key == "workload_balance":
            eff_detail = "Xét tuần cao điểm, số tiết liền nhau và các môn nặng học cùng tuần."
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

__all__ = [
    "B23_MANAGEMENT_CODES",
    "CANONICAL_CATEGORY_LABELS",
    "COURSE_TCTL_GATES",
    "PLAN_RANKING_LABELS",
    "PLAN_RANKING_PILLARS",
    "PLAN_RANKING_WEIGHTS",
    "POLITICAL_CHAIN",
    "SPECIALTY_LABELS",
    "WORKLOAD_RUBRIC",
    "WORKLOAD_SCALE",
    "YEAR_THRESHOLDS",
    "_BLOCK_DISPLAY_ORDER",
    "_COARSE_GENED_CAPS",
    "_CURATED_COURSE_META",
    "_CURATED_LAB_POINTS",
    "_FIVE_YEAR_PROGRAM_MARKERS",
    "_GEN_ED_CODE_PREFIXES",
    "_GRADUATION_NAME_MARKERS",
    "_JAPANESE_CODES",
    "_MAJOR_FOUNDATION_CODES",
    "_MAJOR_MANDATORY_CODES",
    "_PILLAR_LABEL_MAP",
    "_PLAN_RANKING_CRITERIA",
    "_POLITICAL_CODES",
    "_WORKLOAD_LABELS",
    "AcademicStanding",
    "CourseAssessment",
    "_block_id_tokens",
    "_infer_fallback_category",
    "_is_child_block_id",
    "_is_qlcn_program",
    "_norm_block_id_key",
    "_parse_term_pair",
    "_sanitize_track_slug",
    "_score_to_workload_level",
    "_term_step_ahead",
    "assess_course",
    "assess_tctd_warning",
    "build_plan_ranking_rubric",
    "build_program_focus_tracks",
    "check_tctl_gate",
    "check_tctl_gate_with_tag",
    "compute_canonical_block_quotas",
    "compute_graduation_critical_path",
    "compute_transitive_unlocks",
    "course_catalog_label",
    "effective_plan_ranking_weights",
    "evaluate_curriculum_health",
    "evaluate_standing",
    "focus_relevance",
    "grade_counts_as_attempted",
    "infer_program_total_terms",
    "infer_student_registration_profile",
    "infer_student_semesters",
    "is_management_b23",
    "is_non_gpa_category_or_code",
    "is_non_gpa_course",
    "is_project_course",
    "is_retake_eligible_course",
    "reconcile_earned_credits",
]

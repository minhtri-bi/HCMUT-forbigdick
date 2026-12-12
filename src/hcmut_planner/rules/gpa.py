"""Official HCMUT GPA calculation, flexible course-target solver, and projection engine (Layer 1)."""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

from ..domain.grade import extract_grade_letter_and_score, is_grade_withdrawn
from .standing import (
    CANONICAL_CATEGORY_LABELS,
    _infer_fallback_category,
    assess_course,
    course_catalog_label,
    is_non_gpa_course,
    reconcile_earned_credits,
)

if TYPE_CHECKING:
    from ..domain.models import WorkspaceCourse, WorkspaceData, WorkspaceSection

# Official HCMUT 10-point -> Letter -> 4.0 GPA conversion scale (descending order).
HCMUT_GRADE_SCALE: tuple[dict[str, Any], ...] = (
    {"letter": "A+", "min_score": 9.5, "max_score": 10.0, "gpa4": 4.0, "label": "Xuất sắc"},
    {"letter": "A", "min_score": 8.5, "max_score": 9.4, "gpa4": 4.0, "label": "Giỏi"},
    {"letter": "B+", "min_score": 8.0, "max_score": 8.4, "gpa4": 3.5, "label": "Khá giỏi"},
    {"letter": "B", "min_score": 7.0, "max_score": 7.9, "gpa4": 3.0, "label": "Khá"},
    {"letter": "C+", "min_score": 6.5, "max_score": 6.9, "gpa4": 2.5, "label": "TB khá"},
    {"letter": "C", "min_score": 5.5, "max_score": 6.4, "gpa4": 2.0, "label": "Trung bình"},
    {"letter": "D+", "min_score": 5.0, "max_score": 5.4, "gpa4": 1.5, "label": "TB yếu"},
    {"letter": "D", "min_score": 4.0, "max_score": 4.9, "gpa4": 1.0, "label": "Yếu (đạt)"},
    {"letter": "F", "min_score": 0.0, "max_score": 3.9, "gpa4": 0.0, "label": "Không đạt"},
)

_SCALE_BY_LETTER: dict[str, dict[str, Any]] = {row["letter"]: row for row in HCMUT_GRADE_SCALE}

_LETTER_RANK: dict[str, int] = {
    row["letter"]: idx for idx, row in enumerate(reversed(HCMUT_GRADE_SCALE))
}

# Realistic representative 10-point scores used for target-letter GPA10 projections.
REPRESENTATIVE_SCORES: dict[str, float] = {
    "A+": 9.6,
    "A": 8.8,
    "B+": 8.2,
    "B": 7.5,
    "C+": 6.7,
    "C": 6.0,
    "D+": 5.2,
    "D": 4.5,
    "F": 2.0,
}

_EXEMPT_LETTER_CANONICAL: dict[str, str] = {
    "MT": "MT",
    "M": "MT",
    "MIỄN": "MT",
    "MIEN": "MT",
    "DT": "DT",
    "Đ": "DT",
    "ĐẠT": "DT",
    "DAT": "DT",
}
_EXEMPT_LETTERS: frozenset[str] = frozenset(_EXEMPT_LETTER_CANONICAL)
_HARD_FAIL_NON_GPA_LETTERS: frozenset[str] = frozenset({"KD", "KĐ", "CT", "V", "VT"})
_WITHDRAWN_LETTERS: frozenset[str] = frozenset({"RT", "W"})
_NON_GPA_FAIL_LETTERS: frozenset[str] = _HARD_FAIL_NON_GPA_LETTERS | _WITHDRAWN_LETTERS
_ALL_FAILED_LETTERS: frozenset[str] = frozenset({"F"}) | _HARD_FAIL_NON_GPA_LETTERS
_RETAKE_CANDIDATE_LETTERS: frozenset[str] = (
    frozenset({"F", "D", "D+", "C", "C+", "B"}) | _HARD_FAIL_NON_GPA_LETTERS
)
_RETAKE_TARGET_LETTERS: tuple[str, ...] = ("B", "B+", "A", "A+")
_MATRIX_TARGET_LETTERS: tuple[str, ...] = ("D", "C", "C+", "B", "B+", "A", "A+")

_GPA4_TIERS_ASC: tuple[tuple[str, float], ...] = (
    ("Trung bình", 2.0),
    ("Khá", 2.5),
    ("Giỏi", 3.2),
    ("Xuất sắc", 3.6),
)


def default_course_components() -> list[dict[str, Any]]:
    """Return a fresh copy of the default 3-component HCMUT grading template."""
    return [
        {"name": "BTL / Bài tập", "weight": 20, "score": None},
        {"name": "Giữa kỳ", "weight": 30, "score": None},
        {"name": "Cuối kỳ", "weight": 50, "score": None},
    ]


def round_score_1(score: float) -> float:
    """Round a 10-point score half-up to 1 decimal place, clamped to [0.0, 10.0]."""
    clamped = max(0.0, min(10.0, float(score)))
    rounded = math.floor(clamped * 10.0 + 0.5 + 1e-9) / 10.0
    return max(0.0, min(10.0, rounded))


def score_to_grade(score: float) -> dict[str, Any]:
    """Map a 10-point numeric score (using HCMUT half-up 1-decimal rounding) to its grade row."""
    rounded = round_score_1(score)
    for row in HCMUT_GRADE_SCALE:
        if rounded >= float(row["min_score"]) - 1e-9:
            return dict(row)
    return dict(HCMUT_GRADE_SCALE[-1])


def classify_gpa4(gpa4: float) -> str:
    """Classify cumulative 4.0-scale GPA according to official HCMUT academic standing bands."""
    val = float(gpa4)
    if val >= 3.60 - 1e-9:
        return "Xuất sắc"
    if val >= 3.20 - 1e-9:
        return "Giỏi"
    if val >= 2.50 - 1e-9:
        return "Khá"
    if val >= 2.00 - 1e-9:
        return "Trung bình"
    return "Yếu / Cảnh báo"


def next_gpa_tier(gpa4: float) -> tuple[str | None, float | None]:
    """Return (next_tier_label, next_tier_threshold) above gpa4, or (None, None) at Xuất sắc."""
    val = float(gpa4)
    for label, threshold in _GPA4_TIERS_ASC:
        if val < threshold - 1e-9:
            return (label, threshold)
    return (None, None)


def _target_status_for_required(required: float) -> str:
    if required <= 1e-9:
        return "guaranteed"
    if required <= 8.5 + 1e-9:
        return "feasible"
    if required <= 10.0 + 1e-9:
        return "stretch"
    return "impossible"


def _required_avg_for_cutoff(known_points: float, rem_ratio: float, target_min: float) -> float:
    """Solve minimal 2-decimal remaining score `x` such that round_score_1(known + rem*x) >= target_min."""
    if round_score_1(known_points) >= target_min - 1e-9:
        return 0.0
    eff_target = max(0.0, target_min - 0.05)
    raw = (eff_target - known_points) / rem_ratio
    if raw <= 1e-9:
        return 0.0
    req = math.ceil(raw * 100.0 - 1e-9) / 100.0
    while req <= 10.0 + 1e-9 and round_score_1(known_points + req * rem_ratio) < target_min - 1e-9:
        req = round(req + 0.01, 2)
    return req


def calculate_course_target(
    components: Sequence[dict[str, Any]],
    target_letter: str = "B+",
) -> dict[str, Any]:
    """Solve required remaining average score across 1..10 flexible weighted course components."""
    letter_key = str(target_letter).strip().upper()
    if letter_key not in _SCALE_BY_LETTER:
        raise ValueError(f"Hạng mục tiêu không hợp lệ: '{target_letter}'.")
    target_row = _SCALE_BY_LETTER[letter_key]
    target_min = float(target_row["min_score"])

    if len(components) > 10:
        raise ValueError("Mỗi môn chỉ hỗ trợ tối đa 10 thành phần điểm.")

    weight_sum = 0.0
    known_points = 0.0
    remaining_weight = 0.0
    remaining_names: list[str] = []
    weights_non_negative = len(components) >= 1

    for idx, comp in enumerate(components, start=1):
        name = str(comp.get("name") or "").strip() or f"Thành phần {idx}"
        raw_weight = comp.get("weight", 0.0)
        try:
            weight = float(raw_weight)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Trọng số không hợp lệ ở '{name}'.") from exc
        if not math.isfinite(weight) or weight < 0.0:
            weights_non_negative = False
            continue
        weight_sum += weight

        raw_score = comp.get("score")
        if raw_score is not None and raw_score != "":
            try:
                score = float(raw_score)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"Điểm không hợp lệ ở '{name}'.") from exc
            if not math.isfinite(score) or score < 0.0 or score > 10.0:
                raise ValueError(f"Điểm thành phần '{name}' phải nằm trong [0, 10].")
            known_points += (weight / 100.0) * score
        else:
            remaining_weight += weight
            remaining_names.append(name)

    weight_valid = weights_non_negative and abs(weight_sum - 100.0) <= 0.01

    if not weight_valid:
        return {
            "target_letter": letter_key,
            "target_min_score": target_min,
            "target_gpa4": float(target_row["gpa4"]),
            "weight_sum": round(weight_sum, 2),
            "weight_valid": False,
            "known_points": round(known_points, 4),
            "remaining_weight": round(remaining_weight, 2),
            "remaining_names": remaining_names,
            "required_avg": None,
            "max_possible_score": None,
            "max_possible_letter": None,
            "completed_score": None,
            "completed_letter": None,
            "completed_gpa4": None,
            "status": "invalid_weights",
            "targets_matrix": [],
        }

    if remaining_weight <= 1e-9:
        completed_score = round_score_1(known_points)
        comp_grade = score_to_grade(completed_score)
        targets_matrix = [
            {
                "letter": lt,
                "min_score": float(_SCALE_BY_LETTER[lt]["min_score"]),
                "gpa4": float(_SCALE_BY_LETTER[lt]["gpa4"]),
                "required_avg": (
                    0.0
                    if completed_score >= float(_SCALE_BY_LETTER[lt]["min_score"]) - 1e-9
                    else None
                ),
                "status": (
                    "guaranteed"
                    if completed_score >= float(_SCALE_BY_LETTER[lt]["min_score"]) - 1e-9
                    else "impossible"
                ),
            }
            for lt in _MATRIX_TARGET_LETTERS
        ]
        return {
            "target_letter": letter_key,
            "target_min_score": target_min,
            "target_gpa4": float(target_row["gpa4"]),
            "weight_sum": round(weight_sum, 2),
            "weight_valid": True,
            "known_points": round(known_points, 4),
            "remaining_weight": 0.0,
            "remaining_names": [],
            "required_avg": 0.0 if completed_score >= target_min - 1e-9 else None,
            "max_possible_score": completed_score,
            "max_possible_letter": str(comp_grade["letter"]),
            "completed_score": completed_score,
            "completed_letter": str(comp_grade["letter"]),
            "completed_gpa4": float(comp_grade["gpa4"]),
            "status": "completed",
            "targets_matrix": targets_matrix,
        }

    rem_ratio = remaining_weight / 100.0
    required_avg = _required_avg_for_cutoff(known_points, rem_ratio, target_min)
    status = _target_status_for_required(required_avg)

    max_possible_score = round_score_1(known_points + 10.0 * rem_ratio)
    max_possible_letter = str(score_to_grade(max_possible_score)["letter"])

    targets_matrix = []
    for lt in _MATRIX_TARGET_LETTERS:
        row = _SCALE_BY_LETTER[lt]
        t_min = float(row["min_score"])
        req = _required_avg_for_cutoff(known_points, rem_ratio, t_min)
        req_status = _target_status_for_required(req)
        targets_matrix.append(
            {
                "letter": lt,
                "min_score": t_min,
                "gpa4": float(row["gpa4"]),
                "required_avg": req,
                "status": req_status,
            }
        )

    return {
        "target_letter": letter_key,
        "target_min_score": target_min,
        "target_gpa4": float(target_row["gpa4"]),
        "weight_sum": round(weight_sum, 2),
        "weight_valid": True,
        "known_points": round(known_points, 4),
        "remaining_weight": round(remaining_weight, 2),
        "remaining_names": remaining_names,
        "required_avg": required_avg,
        "max_possible_score": max_possible_score,
        "max_possible_letter": max_possible_letter,
        "completed_score": None,
        "completed_letter": None,
        "completed_gpa4": None,
        "status": status,
        "targets_matrix": targets_matrix,
    }


def _resolve_target_points(
    item: dict[str, Any],
    *,
    default_letter: str,
) -> tuple[float, float, bool]:
    """Return (target_gpa4, target_score10, is_completed) for an active/retake projection entry."""
    comp_score = item.get("completed_score")
    if comp_score is not None and comp_score != "":
        s10 = round_score_1(float(comp_score))
        g = score_to_grade(s10)
        return (float(g["gpa4"]), s10, True)

    components = item.get("components")
    if isinstance(components, Sequence) and not isinstance(components, (str, bytes)) and components:
        t_lt = (
            str(item.get("target_letter") or item.get("letter") or default_letter).strip().upper()
        )
        if t_lt not in _SCALE_BY_LETTER:
            t_lt = default_letter
        calc = calculate_course_target(components, target_letter=t_lt)
        if calc["status"] == "completed" and calc["completed_score"] is not None:
            return (float(calc["completed_gpa4"]), float(calc["completed_score"]), True)

    is_completed = bool(item.get("completed", False))
    raw_letter = item.get("target_letter") or item.get("letter")
    letter_u = str(raw_letter).strip().upper() if raw_letter else ""
    if letter_u and letter_u not in _SCALE_BY_LETTER:
        raise ValueError(f"Điểm chữ mục tiêu không hợp lệ: '{raw_letter}'.")

    raw_gpa4 = item.get("target_gpa4")
    if raw_gpa4 is None:
        raw_gpa4 = item.get("new_gpa4")
    if raw_gpa4 is None:
        raw_gpa4 = item.get("gpa4")

    raw_score10 = item.get("target_score10")
    if raw_score10 is None:
        raw_score10 = item.get("new_score10")
    if raw_score10 is None:
        raw_score10 = item.get("score10")

    if raw_gpa4 is not None and raw_score10 is not None:
        return (
            max(0.0, min(4.0, float(raw_gpa4))),
            round_score_1(float(raw_score10)),
            is_completed,
        )
    if raw_score10 is not None:
        s10 = round_score_1(float(raw_score10))
        g = score_to_grade(s10)
        return (float(g["gpa4"]), s10, is_completed)
    if letter_u:
        return (
            float(_SCALE_BY_LETTER[letter_u]["gpa4"]),
            REPRESENTATIVE_SCORES[letter_u],
            is_completed,
        )
    if raw_gpa4 is not None:
        g4 = max(0.0, min(4.0, float(raw_gpa4)))
        s10 = round_score_1(g4 / 4.0 * 10.0)
        return (g4, s10, is_completed)

    return (
        float(_SCALE_BY_LETTER[default_letter]["gpa4"]),
        REPRESENTATIVE_SCORES[default_letter],
        is_completed,
    )


def _solve_required_term_avg_gpa4(
    fixed_pts4: float,
    cr_total: int,
    target_cum: float,
    pending_items: Sequence[tuple[int, float]],
) -> tuple[float | None, float, str]:
    """Solve F(x) = fixed_pts4 + sum(cr * max(0, x - floor)) = target_cum * cr_total exactly.

    Each pending item is ``(credits, floor_gpa4)`` where ``floor_gpa4 = 0.0`` for new courses
    and ``clamp(old_gpa4, 0.0, 4.0)`` for retakes (HCMUT keep-highest-grade floor).
    """
    pending_credits = sum(cr for cr, _ in pending_items)
    if pending_credits <= 0 or cr_total <= 0:
        max_achievable_raw = (fixed_pts4 / cr_total) if cr_total > 0 else 0.0
        status = "already_met" if max_achievable_raw >= target_cum - 1e-9 else "impossible"
        return (None, round(max_achievable_raw, 2), status)

    max_pts4 = fixed_pts4 + sum(cr * max(0.0, 4.0 - flr) for cr, flr in pending_items)
    max_achievable_gpa4 = round(max_pts4 / cr_total, 2)
    target_pts4 = target_cum * cr_total
    if target_pts4 <= fixed_pts4 + 1e-9:
        return (0.0, max_achievable_gpa4, "already_met")

    sorted_items = sorted(pending_items, key=lambda it: it[1])
    cur_x = sorted_items[0][1]
    cur_pts = fixed_pts4
    slope = 0
    req_raw: float | None = None
    idx = 0
    n_items = len(sorted_items)
    while idx < n_items:
        x_k = sorted_items[idx][1]
        if x_k > cur_x and slope > 0:
            next_pts = cur_pts + slope * (x_k - cur_x)
            if target_pts4 <= next_pts + 1e-9:
                req_raw = cur_x + (target_pts4 - cur_pts) / slope
                break
            cur_pts = next_pts
        cur_x = x_k
        while idx < n_items and sorted_items[idx][1] <= x_k + 1e-12:
            slope += sorted_items[idx][0]
            idx += 1
    if req_raw is None:
        req_raw = cur_x + (target_pts4 - cur_pts) / slope

    if req_raw <= 1e-9:
        return (0.0, max_achievable_gpa4, "already_met")
    if req_raw <= 4.0 + 1e-9:
        return (round(req_raw, 2), max_achievable_gpa4, "feasible")
    return (round(req_raw, 2), max_achievable_gpa4, "impossible")


def simulate_gpa_projection(
    summary: dict[str, Any],
    retakes: Sequence[dict[str, Any]] = (),
    active_targets: Sequence[dict[str, Any]] = (),
    target_cum_gpa4: float = 3.2,
) -> dict[str, Any]:
    """Project cumulative GPA4/GPA10 combining active courses and retakes without double-counting."""
    cur = summary.get("current", {})
    base_credits = int(cur.get("gpa_credits", 0))
    base_pts4 = float(cur.get("total_points_4", 0.0))
    base_pts10 = float(cur.get("total_points_10", 0.0))
    base_gpa4_raw = (base_pts4 / base_credits) if base_credits > 0 else 0.0

    counted_graded: dict[str, dict[str, Any]] = {}
    for row in summary.get("graded_courses", ()):
        if row.get("counted_in_gpa"):
            counted_graded[str(row["code"]).strip().upper()] = row

    known_credits: dict[str, int] = {}
    for src_key in (
        "active_courses",
        "d1_extra_courses",
        "planned_courses",
        "graded_courses",
        "retake_candidates",
    ):
        for row in summary.get(src_key, ()):
            c_code = str(row.get("code") or "").strip().upper()
            if c_code and c_code not in known_credits and row.get("credits") is not None:
                known_credits[c_code] = int(row["credits"])

    cr_total = base_credits
    pts4 = base_pts4
    pts10 = base_pts10

    # Reverse-solver accumulators: fixed_pts4 is the guaranteed floor (base + standalone retakes
    # + completed active courses); pending_items holds (credits, floor_gpa4) for unfinished courses.
    fixed_pts4 = base_pts4
    pending_credits = 0
    pending_items: list[tuple[int, float]] = []
    seen_codes: set[str] = set()

    # 1. Active courses take precedence when a course appears in both active_targets and retakes.
    for item in active_targets:
        if item.get("included") is False:
            continue
        code_u = str(item.get("code") or "").strip().upper()
        if code_u:
            if code_u in seen_codes:
                continue
            seen_codes.add(code_u)

        cr_val = item.get("credits")
        cr = int(cr_val) if cr_val is not None else known_credits.get(code_u, 0)
        if cr <= 0:
            continue

        prior_row = counted_graded.get(code_u)
        prior_lt_u = str(item.get("prior_letter") or "").strip().upper()
        # CT/VT/V/KD/KĐ were not included in base gpa_credits, so passing them adds new credits
        # to the GPA denominator (unlike F/D/C retakes already in base gpa_credits).
        is_retake_in_denom = prior_row is not None or (
            bool(item.get("is_retake", False)) and prior_lt_u not in _HARD_FAIL_NON_GPA_LETTERS
        )
        old_gpa4 = 0.0
        old_score10 = 0.0
        if is_retake_in_denom:
            raw_old_4 = item.get("prior_gpa4")
            if raw_old_4 is None:
                raw_old_4 = item.get("old_gpa4")
            if raw_old_4 is None and prior_row is not None:
                raw_old_4 = prior_row.get("gpa4")
            old_gpa4 = float(raw_old_4) if raw_old_4 is not None else 0.0

            raw_old_10 = item.get("prior_score")
            if raw_old_10 is None:
                raw_old_10 = item.get("old_score10")
            if raw_old_10 is None and prior_row is not None:
                raw_old_10 = prior_row.get("score")
            old_score10 = float(raw_old_10) if raw_old_10 is not None else 0.0

        new_gpa4, new_score10, is_completed = _resolve_target_points(item, default_letter="B+")

        if is_retake_in_denom:
            # HCMUT keeps the highest grade across retake attempts (non-negative delta).
            delta4 = max(0.0, new_gpa4 - old_gpa4)
            delta10 = max(0.0, new_score10 - old_score10)
            pts4 += cr * delta4
            pts10 += cr * delta10
            if is_completed:
                fixed_pts4 += cr * delta4
            else:
                pending_items.append((cr, max(0.0, min(4.0, old_gpa4))))
                pending_credits += cr
        else:
            cr_total += cr
            pts4 += cr * new_gpa4
            pts10 += cr * new_score10
            if is_completed:
                fixed_pts4 += cr * new_gpa4
            else:
                pending_items.append((cr, 0.0))
                pending_credits += cr

    # 2. Retakes replace prior points without increasing credit denominator (unless prior was
    #    a non-GPA fail like CT/VT/KD not yet in base gpa_credits); skip if already in active.
    for item in retakes:
        if item.get("included") is False:
            continue
        code_u = str(item.get("code") or "").strip().upper()
        if code_u:
            if code_u in seen_codes:
                continue
            seen_codes.add(code_u)

        prior_row = counted_graded.get(code_u)
        prior_lt_u = (
            str(item.get("current_letter") or item.get("prior_letter") or "").strip().upper()
        )
        adds_to_denom = prior_row is None and prior_lt_u in _HARD_FAIL_NON_GPA_LETTERS
        cr_val = item.get("credits")
        cr = int(cr_val) if cr_val is not None else known_credits.get(code_u, 0)
        if cr <= 0:
            continue

        raw_old_4 = item.get("old_gpa4")
        if raw_old_4 is None:
            raw_old_4 = item.get("current_gpa4")
        if raw_old_4 is None and prior_row is not None:
            raw_old_4 = prior_row.get("gpa4")
        old_gpa4 = float(raw_old_4) if raw_old_4 is not None else 0.0

        raw_old_10 = item.get("old_score10")
        if raw_old_10 is None:
            raw_old_10 = item.get("current_score")
        if raw_old_10 is None and prior_row is not None:
            raw_old_10 = prior_row.get("score")
        old_score10 = float(raw_old_10) if raw_old_10 is not None else 0.0

        new_gpa4, new_score10, _ = _resolve_target_points(item, default_letter="A")
        if adds_to_denom:
            cr_total += cr
            pts4 += cr * new_gpa4
            pts10 += cr * new_score10
            fixed_pts4 += cr * new_gpa4
        else:
            delta4 = max(0.0, new_gpa4 - old_gpa4)
            delta10 = max(0.0, new_score10 - old_score10)
            pts4 += cr * delta4
            pts10 += cr * delta10
            fixed_pts4 += cr * delta4

    projected_gpa4_raw = (pts4 / cr_total) if cr_total > 0 else 0.0
    projected_gpa10_raw = (pts10 / cr_total) if cr_total > 0 else 0.0
    projected_gpa4 = round(projected_gpa4_raw, 2)
    projected_gpa10 = round(projected_gpa10_raw, 2)
    delta_gpa4 = round(projected_gpa4_raw - base_gpa4_raw, 2)
    projected_classification = classify_gpa4(projected_gpa4)

    target_cum = max(0.0, min(4.0, float(target_cum_gpa4)))
    required_term_avg_gpa4, max_achievable_gpa4, target_status = _solve_required_term_avg_gpa4(
        fixed_pts4, cr_total, target_cum, pending_items
    )

    return {
        "projected_gpa4": projected_gpa4,
        "projected_gpa10": projected_gpa10,
        "projected_credits": cr_total,
        "delta_gpa4": delta_gpa4,
        "projected_classification": projected_classification,
        "target_cum_gpa4": round(target_cum, 2),
        "pending_credits": pending_credits,
        "required_term_avg_gpa4": required_term_avg_gpa4,
        "max_achievable_gpa4": max_achievable_gpa4,
        "target_status": target_status,
    }


def _retake_priority(letter: str, credits: int) -> tuple[str, str]:
    if letter in _ALL_FAILED_LETTERS:
        return ("must", "Bắt buộc học lại")
    if letter in {"D", "D+"} or (letter == "C" and credits >= 4):
        return ("high", "Nên cải thiện mạnh")
    if letter == "C" or (letter == "C+" and credits >= 4):
        return ("medium", "Đáng cân nhắc")
    return ("optional", "Tùy chọn")


_GRADUATION_HORIZON_TARGETS: tuple[tuple[float, str], ...] = (
    (2.5, "Khá"),
    (3.0, "Mục tiêu 3.0"),
    (3.2, "Giỏi"),
    (3.6, "Xuất sắc"),
)


def build_gpa_workspace_summary(
    workspace: WorkspaceData,
    *,
    courses_by_code: Mapping[str, WorkspaceCourse] | None = None,
    program_enrichment: Mapping[str, Any] | None = None,
    curriculum_health: Mapping[str, Any] | None = None,
    student_profile: Mapping[str, Any] | None = None,
    planned_courses: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build complete HCMUT GPA analytics, CTĐT credit reconciliation, graduation horizon & retake rankings."""
    eff_courses: dict[str, WorkspaceCourse] = {c.code.upper(): c for c in workspace.courses}
    if courses_by_code is not None:
        for raw_k, c_val in courses_by_code.items():
            eff_courses[str(raw_k).strip().upper()] = c_val

    raw_prog_courses = program_enrichment.get("courses") if program_enrichment else None
    prog_course_codes: set[str] = (
        {str(k).strip().upper() for k in raw_prog_courses}
        if isinstance(raw_prog_courses, Mapping)
        else set()
    )
    primary_prefixes: tuple[str, ...] = (
        tuple(str(p).strip().upper() for p in (program_enrichment.get("primary_prefixes") or ()))
        if program_enrichment
        else ()
    )

    sections_by_code: dict[str, list[WorkspaceSection]] = defaultdict(list)
    for sec in workspace.sections:
        sections_by_code[sec.code.upper()].append(sec)

    active_ordered: list[str] = []
    active_seen: set[str] = set()
    for raw_code in workspace.active:
        code_u = raw_code.strip().upper()
        if code_u and code_u not in active_seen:
            active_seen.add(code_u)
            active_ordered.append(code_u)

    d1_map = {k.strip().upper(): v for k, v in workspace.registered_d1.items() if k.strip()}

    def _course_in_ctdt(code_u: str, c_obj: WorkspaceCourse | None) -> bool:
        if c_obj is None:
            return (code_u in prog_course_codes) if prog_course_codes else False
        if c_obj.outside_ctdt:
            return False
        if prog_course_codes:
            return (code_u in prog_course_codes) or bool(c_obj.catalog)
        return True

    gpa_credits = 0
    exempt_credits = 0
    failed_gpa_credits = 0
    non_gpa_excluded_credits = 0
    outside_ctdt_credits = 0
    outside_ctdt_earned_credits = 0
    computed_earned = 0
    total_points_4 = 0.0
    total_points_10 = 0.0
    earned_codes: set[str] = set()
    graded_courses: list[dict[str, Any]] = []
    counted_graded_by_code: dict[str, dict[str, Any]] = {}
    failed_non_gpa_by_code: dict[str, dict[str, Any]] = {}

    seen_grades: set[str] = set()
    for grade in workspace.grades:
        code = grade.code.strip().upper()
        if not code or code in seen_grades:
            continue
        seen_grades.add(code)

        c_obj = eff_courses.get(code)
        credits = c_obj.credits if c_obj is not None else 0
        name = c_obj.name if c_obj is not None else code
        groups = c_obj.groups if c_obj is not None else ()
        raw_catalog = c_obj.catalog if c_obj is not None else ""
        raw_canonical_cat = c_obj.canonical_category if c_obj is not None else ""
        cat_short, _ = course_catalog_label(code, name, groups, raw_catalog)
        category = raw_canonical_cat or _infer_fallback_category(
            code, name, groups, primary_prefixes
        )
        block_label = (
            CANONICAL_CATEGORY_LABELS[category][0]
            if category in CANONICAL_CATEGORY_LABELS
            else cat_short
        )
        non_gpa = is_non_gpa_course(
            code, name, credits, groups, canonical_category=raw_canonical_cat
        )
        in_ctdt = _course_in_ctdt(code, c_obj)
        attempts = max(1, int(getattr(grade, "attempts", 1) or 1))

        norm_letter, norm_score, _raw_num = extract_grade_letter_and_score(grade)
        letter_raw = norm_letter or ""
        valid_score_10 = (
            norm_score if (norm_score is not None and 0.0 <= norm_score <= 10.0) else None
        )
        is_exempt = letter_raw in _EXEMPT_LETTERS
        is_withdrawn = letter_raw in _WITHDRAWN_LETTERS or is_grade_withdrawn(grade)

        if is_exempt:
            letter: str | None = _EXEMPT_LETTER_CANONICAL[letter_raw]
            score: float | None = None
            gpa4: float | None = None
            counted_in_gpa = False
            earned_codes.add(code)
            if non_gpa:
                non_gpa_excluded_credits += credits
                gpa_status = "non_gpa"
            else:
                exempt_credits += credits
                computed_earned += credits
                gpa_status = "exempt"
                if not in_ctdt:
                    outside_ctdt_credits += credits
                    outside_ctdt_earned_credits += credits
        elif letter_raw in _SCALE_BY_LETTER:
            row = _SCALE_BY_LETTER[letter_raw]
            letter = str(row["letter"])
            gpa4 = float(row["gpa4"])
            score = (
                round_score_1(valid_score_10)
                if valid_score_10 is not None
                else REPRESENTATIVE_SCORES[letter]
            )
            if letter != "F":
                earned_codes.add(code)
                if not non_gpa:
                    computed_earned += credits
            counted_in_gpa = not non_gpa
            if counted_in_gpa:
                gpa_credits += credits
                total_points_4 += credits * gpa4
                total_points_10 += credits * score
                if letter == "F":
                    failed_gpa_credits += credits
                    gpa_status = "failed_in_gpa"
                elif not in_ctdt:
                    gpa_status = "outside_ctdt"
                else:
                    gpa_status = "counted"
                if not in_ctdt:
                    outside_ctdt_credits += credits
                    if letter != "F":
                        outside_ctdt_earned_credits += credits
            else:
                non_gpa_excluded_credits += credits
                gpa_status = "non_gpa"
        elif letter_raw in _HARD_FAIL_NON_GPA_LETTERS:
            letter = letter_raw
            score = round_score_1(valid_score_10) if valid_score_10 is not None else 0.0
            gpa4 = 0.0
            counted_in_gpa = False
            if non_gpa:
                non_gpa_excluded_credits += credits
                gpa_status = "non_gpa"
            else:
                gpa_status = "failed_non_gpa"
        elif is_withdrawn:
            letter = letter_raw or "RT"
            score = None
            gpa4 = None
            counted_in_gpa = False
            gpa_status = "withdrawn"
            if non_gpa:
                non_gpa_excluded_credits += credits
        elif not letter_raw and valid_score_10 is not None:
            score = round_score_1(valid_score_10)
            row = score_to_grade(score)
            letter = str(row["letter"])
            gpa4 = float(row["gpa4"])
            if letter != "F":
                earned_codes.add(code)
                if not non_gpa:
                    computed_earned += credits
            counted_in_gpa = not non_gpa
            if counted_in_gpa:
                gpa_credits += credits
                total_points_4 += credits * gpa4
                total_points_10 += credits * score
                if letter == "F":
                    failed_gpa_credits += credits
                    gpa_status = "failed_in_gpa"
                elif not in_ctdt:
                    gpa_status = "outside_ctdt"
                else:
                    gpa_status = "counted"
                if not in_ctdt:
                    outside_ctdt_credits += credits
                    if letter != "F":
                        outside_ctdt_earned_credits += credits
            else:
                non_gpa_excluded_credits += credits
                gpa_status = "non_gpa"
        else:
            continue

        retake_credits = (
            credits * (attempts - 1)
            if ((counted_in_gpa or gpa_status == "failed_non_gpa") and credits > 0 and attempts > 1)
            else 0
        )

        graded_entry = {
            "code": code,
            "name": name,
            "credits": credits,
            "catalog": cat_short,
            "score": score,
            "letter": letter,
            "gpa4": gpa4,
            "counted_in_gpa": counted_in_gpa,
            "is_exempt": is_exempt,
            "in_ctdt": in_ctdt,
            "block_label": block_label,
            "category": category,
            "gpa_status": gpa_status,
            "attempts": attempts,
            "retake_credits": retake_credits,
        }
        graded_courses.append(graded_entry)
        if counted_in_gpa:
            counted_graded_by_code[code] = graded_entry
        elif gpa_status == "failed_non_gpa":
            failed_non_gpa_by_code[code] = graded_entry

    eff_earned, _ = reconcile_earned_credits(
        workspace.earned_credits,
        computed_earned,
        total_courses=len(workspace.courses),
    )
    earned_credits = eff_earned if eff_earned is not None else computed_earned

    base_gpa4_raw = (total_points_4 / gpa_credits) if gpa_credits > 0 else 0.0
    base_gpa10_raw = (total_points_10 / gpa_credits) if gpa_credits > 0 else 0.0
    computed_gpa_4 = round(base_gpa4_raw, 2)
    computed_gpa_10 = round(base_gpa10_raw, 2)
    classification = classify_gpa4(computed_gpa_4)
    next_tier_label, next_tier_gpa4 = next_gpa_tier(computed_gpa_4)

    # Build retake candidates for graded credit-bearing courses with F..B plus hard non-GPA fails (CT/VT/V/KD/KĐ).
    retake_candidates: list[dict[str, Any]] = []
    active_or_d1 = active_seen | set(d1_map)
    for entry in graded_courses:
        is_failed_non_gpa = entry["gpa_status"] == "failed_non_gpa"
        if not entry["counted_in_gpa"] and not is_failed_non_gpa:
            continue
        letter_val = entry["letter"]
        if letter_val not in _RETAKE_CANDIDATE_LETTERS:
            continue
        code = str(entry["code"])
        credits = int(entry["credits"])
        if credits <= 0:
            continue
        current_score = float(entry["score"]) if entry["score"] is not None else 0.0
        current_gpa4 = float(entry["gpa4"]) if entry["gpa4"] is not None else 0.0
        leverage = round(credits * max(0.0, 4.0 - current_gpa4), 2)
        priority, priority_label = _retake_priority(letter_val, credits)
        is_failed_letter = letter_val in _ALL_FAILED_LETTERS

        raw_secs = sections_by_code.get(code, [])
        open_in_term = bool(raw_secs)
        weekly_periods = min(
            (sum(sl.end - sl.start + 1 for sl in s.slots) for s in raw_secs if s.slots),
            default=0,
        )
        c_obj = eff_courses.get(code)
        groups = c_obj.groups if c_obj is not None else ()
        assessment = assess_course(
            code,
            str(entry["name"]),
            credits,
            groups,
            is_retake=(not is_failed_letter),
            unmet_kn_codes=(),
            active_or_d1_codes=active_or_d1,
            earned_codes=earned_codes,
            mandatory_term=c_obj.mandatory_term if c_obj is not None else None,
            target_semester=workspace.target_semester,
            has_lab_subgroup=any("_" in s.group for s in raw_secs),
            is_failed_retake=is_failed_letter,
            weekly_periods=weekly_periods,
        )

        projections: dict[str, dict[str, float]] = {}
        cur_rank = _LETTER_RANK.get(letter_val, -1)
        for t_letter in _RETAKE_TARGET_LETTERS:
            if _LETTER_RANK[t_letter] <= cur_rank:
                continue
            t_gpa4 = float(_SCALE_BY_LETTER[t_letter]["gpa4"])
            t_score10 = REPRESENTATIVE_SCORES[t_letter]
            if not (t_gpa4 > current_gpa4 + 1e-9 or t_score10 > current_score + 1e-9):
                continue
            if is_failed_non_gpa:
                eff_denom = gpa_credits + credits
                if eff_denom > 0:
                    proj_4_raw = (total_points_4 + credits * t_gpa4) / eff_denom
                    proj_10_raw = (total_points_10 + credits * t_score10) / eff_denom
                    delta_4 = round(proj_4_raw - base_gpa4_raw, 2)
                    proj_4 = round(proj_4_raw, 2)
                    proj_10 = round(proj_10_raw, 2)
                else:
                    delta_4 = 0.0
                    proj_4 = 0.0
                    proj_10 = 0.0
            elif gpa_credits > 0:
                proj_4_raw = (
                    total_points_4 + credits * max(0.0, t_gpa4 - current_gpa4)
                ) / gpa_credits
                proj_10_raw = (
                    total_points_10 + credits * max(0.0, t_score10 - current_score)
                ) / gpa_credits
                delta_4 = round(proj_4_raw - base_gpa4_raw, 2)
                proj_4 = round(proj_4_raw, 2)
                proj_10 = round(proj_10_raw, 2)
            else:
                delta_4 = 0.0
                proj_4 = 0.0
                proj_10 = 0.0
            projections[t_letter] = {
                "gpa4": t_gpa4,
                "score10": t_score10,
                "delta_gpa4": delta_4,
                "projected_gpa4": proj_4,
                "projected_gpa10": proj_10,
            }

        retake_candidates.append(
            {
                "code": code,
                "name": entry["name"],
                "credits": credits,
                "catalog": entry["catalog"],
                "current_score": current_score,
                "current_letter": letter_val,
                "current_gpa4": current_gpa4,
                "priority": priority,
                "priority_label": priority_label,
                "leverage": leverage,
                "open_in_term": open_in_term,
                "workload": assessment.workload,
                "projections": projections,
            }
        )

    retake_candidates.sort(
        key=lambda item: (
            item["current_letter"] not in _ALL_FAILED_LETTERS,
            -float(item["leverage"]),
            float(item["current_score"]),
            -int(item["credits"]),
            str(item["code"]),
        )
    )

    def _build_course_card(code: str, source: str) -> dict[str, Any] | None:
        c_obj = eff_courses.get(code)
        if c_obj is None or is_non_gpa_course(
            code,
            c_obj.name,
            c_obj.credits,
            c_obj.groups,
            canonical_category=c_obj.canonical_category,
        ):
            return None
        cat_short, _ = course_catalog_label(code, c_obj.name, c_obj.groups, c_obj.catalog)
        prior = counted_graded_by_code.get(code) or failed_non_gpa_by_code.get(code)
        is_retake = prior is not None
        return {
            "code": code,
            "name": c_obj.name,
            "credits": c_obj.credits,
            "catalog": cat_short,
            "source": source,
            "is_retake": is_retake,
            "prior_letter": prior["letter"] if prior is not None else None,
            "prior_gpa4": prior["gpa4"] if prior is not None else None,
            "prior_score": prior["score"] if prior is not None else None,
            "in_ctdt": _course_in_ctdt(code, c_obj),
            "default_components": default_course_components(),
        }

    active_courses: list[dict[str, Any]] = []
    active_card_codes: set[str] = set()
    for code in active_ordered:
        card = _build_course_card(code, "active")
        if card is not None:
            active_courses.append(card)
            active_card_codes.add(code)

    d1_extra_courses: list[dict[str, Any]] = []
    for code in d1_map:
        if code in active_card_codes:
            continue
        card = _build_course_card(code, "d1")
        if card is not None:
            d1_extra_courses.append(card)

    active_credits = sum(int(c["credits"]) for c in active_courses)
    active_new_credits = sum(int(c["credits"]) for c in active_courses if not c["is_retake"])
    active_retake_credits = sum(int(c["credits"]) for c in active_courses if c["is_retake"])
    active_failed_gpa_retake_credits = sum(
        int(c["credits"]) for c in active_courses if c["is_retake"] and c.get("prior_letter") == "F"
    )
    active_failed_non_gpa_retake_credits = sum(
        int(c["credits"])
        for c in active_courses
        if c["is_retake"] and c.get("prior_letter") in _HARD_FAIL_NON_GPA_LETTERS
    )
    active_failed_retake_credits = (
        active_failed_gpa_retake_credits + active_failed_non_gpa_retake_credits
    )

    planned_courses_out: list[dict[str, Any]] = []
    planned_seen: set[str] = set()
    raw_planned_iter: Sequence[Mapping[str, Any]] = (
        planned_courses if planned_courses is not None else d1_extra_courses
    )
    for p_item in raw_planned_iter:
        p_code = str(p_item.get("code") or "").strip().upper()
        if not p_code or p_code in active_card_codes or p_code in planned_seen:
            continue
        c_obj = eff_courses.get(p_code)
        p_name = str(p_item.get("name") or (c_obj.name if c_obj is not None else p_code)).strip()
        raw_cr = p_item.get("credits")
        p_credits = (
            int(raw_cr) if raw_cr is not None else (c_obj.credits if c_obj is not None else 0)
        )
        p_groups = c_obj.groups if c_obj is not None else ()
        p_cat = c_obj.canonical_category if c_obj is not None else ""
        if is_non_gpa_course(p_code, p_name, p_credits, p_groups, canonical_category=p_cat):
            continue
        prior = counted_graded_by_code.get(p_code) or failed_non_gpa_by_code.get(p_code)
        is_retake_p = prior is not None or bool(p_item.get("is_retake", False))
        p_source = str(p_item.get("source") or ("d1" if p_code in d1_map else "plan"))
        planned_seen.add(p_code)
        planned_courses_out.append(
            {
                "code": p_code,
                "name": p_name,
                "credits": p_credits,
                "is_retake": is_retake_p,
                "prior_letter": (
                    prior["letter"] if prior is not None else (p_item.get("prior_letter") or None)
                ),
                "prior_gpa4": (prior["gpa4"] if prior is not None else p_item.get("prior_gpa4")),
                "in_ctdt": _course_in_ctdt(p_code, c_obj),
                "source": p_source,
            }
        )

    planned_new_credits = sum(int(c["credits"]) for c in planned_courses_out if not c["is_retake"])
    planned_retake_credits = sum(int(c["credits"]) for c in planned_courses_out if c["is_retake"])

    # Resolve program_context with priority: program_enrichment > student_profile / curriculum_health > workspace
    raw_prog_det = (
        student_profile.get("program_detection") if isinstance(student_profile, Mapping) else None
    )
    prog_det: Mapping[str, Any] = raw_prog_det if isinstance(raw_prog_det, Mapping) else {}
    ctx_program_id = (
        str((program_enrichment or {}).get("program_id") or "").strip()
        or str(prog_det.get("program_id") or "").strip()
        or str(workspace.program_id or "").strip()
    )
    ctx_program_code = (
        str(workspace.program_code or "").strip()
        or str((program_enrichment or {}).get("program_code") or "").strip()
    )
    ctx_major = (
        str((program_enrichment or {}).get("major") or "").strip()
        or str(prog_det.get("major") or "").strip()
        or str((curriculum_health or {}).get("major") or "").strip()
        or str(workspace.program_name or "").strip()
        or "CTĐT HCMUT"
    )
    ctx_faculty = (
        str((program_enrichment or {}).get("faculty") or "").strip()
        or str(prog_det.get("faculty") or "").strip()
        or str((curriculum_health or {}).get("faculty") or "").strip()
        or str(workspace.faculty_name or "").strip()
    )
    raw_cy = (
        (program_enrichment or {}).get("cohort_year")
        or prog_det.get("cohort_year")
        or workspace.cohort_year
    )
    ctx_cohort_year = int(raw_cy) if raw_cy else None
    ctx_cohort = (
        str((program_enrichment or {}).get("cohort") or "").strip()
        or str(prog_det.get("cohort") or "").strip()
        or str((curriculum_health or {}).get("cohort") or "").strip()
        or (f"Khóa {ctx_cohort_year}" if ctx_cohort_year else "")
    )
    ctx_applicable_label = str(prog_det.get("applicable_label") or "").strip() or ctx_cohort
    is_manual_override = bool(workspace.manual_program_override)
    if is_manual_override and ctx_program_id:
        ctx_confidence = 100
        ctx_match_source = "manual"
    elif program_enrichment:
        ctx_confidence = int(prog_det.get("confidence_pct") or 95)
        ctx_match_source = "catalog"
    elif workspace.program_name or workspace.program_code:
        ctx_confidence = int(prog_det.get("confidence_pct") or 0)
        ctx_match_source = "mybk"
    else:
        ctx_confidence = 0
        ctx_match_source = "fallback"

    health_req = int((curriculum_health or {}).get("total_credits_required") or 0)
    health_src = str((curriculum_health or {}).get("total_credits_source") or "").strip()
    cat_req = int((program_enrichment or {}).get("total_credits") or 0)
    ws_req = int(workspace.total_credits_required or 0)
    if health_req > 0 and health_src in {"catalog", "mybk", "fallback"}:
        total_required = health_req
        total_credits_source = health_src
    elif cat_req > 0:
        total_required = cat_req
        total_credits_source = "catalog"
    elif ws_req > 0:
        total_required = ws_req
        total_credits_source = "mybk"
    else:
        total_required = 128
        total_credits_source = "fallback"

    program_context = {
        "program_id": ctx_program_id,
        "program_code": ctx_program_code,
        "major": ctx_major,
        "faculty": ctx_faculty,
        "cohort": ctx_cohort,
        "cohort_year": ctx_cohort_year,
        "applicable_label": ctx_applicable_label,
        "confidence_pct": ctx_confidence,
        "match_source": ctx_match_source,
        "is_manual_override": is_manual_override,
        "total_credits_required": total_required,
        "total_credits_source": total_credits_source,
    }

    # Credit reconciliation & HCMUT >5% retake graduation-honors risk
    active_tctl_gain_credits = active_new_credits + active_failed_retake_credits
    remaining_to_graduate_now = max(0, total_required - earned_credits)
    remaining_after_active = max(0, remaining_to_graduate_now - active_tctl_gain_credits)

    retake_from_history = sum(int(g["retake_credits"]) for g in graded_courses)
    unretaken_failed_credits = sum(
        int(g["credits"])
        for g in graded_courses
        if ((g["counted_in_gpa"] and g["letter"] == "F") or g["gpa_status"] == "failed_non_gpa")
        and str(g["code"]) not in active_card_codes
    )
    retake_total_credits = retake_from_history + active_retake_credits + unretaken_failed_credits
    retake_ratio_pct = (
        round(100.0 * retake_total_credits / total_required, 2) if total_required > 0 else 0.0
    )
    retake_exceeds_5pct = retake_ratio_pct > 5.0 + 1e-9

    credit_reconciliation = {
        "total_required": total_required,
        "earned_tctl": earned_credits,
        "gpa_credits": gpa_credits,
        "exempt_credits": exempt_credits,
        "failed_gpa_credits": failed_gpa_credits,
        "non_gpa_excluded_credits": non_gpa_excluded_credits,
        "outside_ctdt_credits": outside_ctdt_credits,
        "outside_ctdt_earned_credits": outside_ctdt_earned_credits,
        "active_new_credits": active_new_credits,
        "active_retake_credits": active_retake_credits,
        "planned_new_credits": planned_new_credits,
        "planned_retake_credits": planned_retake_credits,
        "remaining_to_graduate_now": remaining_to_graduate_now,
        "remaining_after_active": remaining_after_active,
        "retake_total_credits": retake_total_credits,
        "retake_ratio_pct": retake_ratio_pct,
        "retake_exceeds_5pct": retake_exceeds_5pct,
    }

    # Graduation-horizon GPA solver across remaining CTĐT credits
    # Failed (F) courses are already in gpa_credits with 0 points, so passing them fills
    # remaining TCTL without increasing the final graduation GPA credit denominator.
    remaining_gpa_credits_now = remaining_to_graduate_now
    remaining_gpa_credits_after_active = remaining_after_active
    new_gpa_denom_remaining = max(0, remaining_gpa_credits_now - failed_gpa_credits)
    final_gpa_credits = gpa_credits + new_gpa_denom_remaining
    if final_gpa_credits > 0:
        max_possible_grad_raw = min(
            4.0, (total_points_4 + remaining_gpa_credits_now * 4.0) / final_gpa_credits
        )
        max_possible_gpa4_at_graduation = round(max_possible_grad_raw, 2)
    else:
        max_possible_grad_raw = 4.0
        max_possible_gpa4_at_graduation = 4.0

    gpa_credits_after_active = (
        gpa_credits + active_new_credits + active_failed_non_gpa_retake_credits
    )
    remaining_failed_after_active = max(0, failed_gpa_credits - active_failed_gpa_retake_credits)
    new_gpa_denom_after_active = max(
        0, remaining_gpa_credits_after_active - remaining_failed_after_active
    )
    final_gpa_credits_after_active = gpa_credits_after_active + new_gpa_denom_after_active

    horizon_targets: list[dict[str, Any]] = []
    active_assumed_gpa4 = base_gpa4_raw if gpa_credits > 0 else 3.0
    pts_after_active = total_points_4 + active_tctl_gain_credits * active_assumed_gpa4
    for t_val, t_label in _GRADUATION_HORIZON_TARGETS:
        if remaining_gpa_credits_now <= 0:
            req_all: float | None = 0.0 if computed_gpa_4 >= t_val - 1e-9 else None
        else:
            raw_req_all = (t_val * final_gpa_credits - total_points_4) / remaining_gpa_credits_now
            req_all = 0.0 if raw_req_all <= 1e-9 else round(raw_req_all, 2)

        if active_tctl_gain_credits <= 0:
            req_after: float | None = req_all
        elif remaining_gpa_credits_after_active <= 0:
            proj_done = (
                (pts_after_active / gpa_credits_after_active)
                if gpa_credits_after_active > 0
                else 0.0
            )
            req_after = 0.0 if proj_done >= t_val - 1e-9 else None
        else:
            raw_req_after = (
                t_val * final_gpa_credits_after_active - pts_after_active
            ) / remaining_gpa_credits_after_active
            req_after = 0.0 if raw_req_after <= 1e-9 else round(raw_req_after, 2)

        feasible = (
            max_possible_grad_raw >= t_val - 1e-9
            if remaining_gpa_credits_now > 0
            else (computed_gpa_4 >= t_val - 1e-9)
        )
        horizon_targets.append(
            {
                "target_gpa4": t_val,
                "label": t_label,
                "required_avg_gpa4_all_remaining": req_all,
                "required_avg_gpa4_after_active": req_after,
                "feasible": feasible,
            }
        )

    graduation_horizon = {
        "remaining_gpa_credits_now": remaining_gpa_credits_now,
        "remaining_gpa_credits_after_active": remaining_gpa_credits_after_active,
        "max_possible_gpa4_at_graduation": max_possible_gpa4_at_graduation,
        "retake_honors_downgrade_risk": retake_exceeds_5pct,
        "targets": horizon_targets,
    }

    return {
        "scale": [
            {**row, "representative_score": REPRESENTATIVE_SCORES[row["letter"]]}
            for row in HCMUT_GRADE_SCALE
        ],
        "current": {
            "earned_credits": earned_credits,
            "gpa_credits": gpa_credits,
            "exempt_credits": exempt_credits,
            "active_credits": active_credits,
            "active_new_credits": active_new_credits,
            "active_retake_credits": active_retake_credits,
            "failed_gpa_credits": failed_gpa_credits,
            "total_points_4": round(total_points_4, 2),
            "total_points_10": round(total_points_10, 2),
            "computed_gpa_4": computed_gpa_4,
            "computed_gpa_10": computed_gpa_10,
            "mybk_gpa_4": workspace.gpa_4,
            "mybk_gpa_10": workspace.gpa_10,
            "classification": classification,
            "next_tier_label": next_tier_label,
            "next_tier_gpa4": next_tier_gpa4,
        },
        "program_context": program_context,
        "credit_reconciliation": credit_reconciliation,
        "graduation_horizon": graduation_horizon,
        "planned_courses": planned_courses_out,
        "graded_courses": graded_courses,
        "retake_candidates": retake_candidates,
        "active_courses": active_courses,
        "d1_extra_courses": d1_extra_courses,
    }

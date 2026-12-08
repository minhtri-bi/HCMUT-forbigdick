"""Official HCMUT GPA calculation, flexible course-target solver, and cumulative projection engine."""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any
from unicodedata import normalize

from .hcmut_rules import assess_course, course_catalog_label, reconcile_earned_credits

if TYPE_CHECKING:
    from .planner_advanced import WorkspaceData, WorkspaceSection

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
_NON_GPA_FAIL_LETTERS: frozenset[str] = frozenset({"KD", "KĐ", "RT", "CT", "V", "VT"})
_RETAKE_CANDIDATE_LETTERS: frozenset[str] = frozenset({"F", "D", "D+", "C", "C+", "B"})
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
    required_raw = (target_min - known_points) / rem_ratio
    status = _target_status_for_required(required_raw)
    required_avg = 0.0 if required_raw <= 1e-9 else round(required_raw, 2)

    max_possible_score = round_score_1(known_points + 10.0 * rem_ratio)
    max_possible_letter = str(score_to_grade(max_possible_score)["letter"])

    targets_matrix = []
    for lt in _MATRIX_TARGET_LETTERS:
        row = _SCALE_BY_LETTER[lt]
        t_min = float(row["min_score"])
        req = (t_min - known_points) / rem_ratio
        req_status = _target_status_for_required(req)
        targets_matrix.append(
            {
                "letter": lt,
                "min_score": t_min,
                "gpa4": float(row["gpa4"]),
                "required_avg": 0.0 if req <= 1e-9 else round(req, 2),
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
    for src_key in ("active_courses", "d1_extra_courses", "graded_courses", "retake_candidates"):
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
        is_retake = prior_row is not None or bool(item.get("is_retake", False))
        old_gpa4 = 0.0
        old_score10 = 0.0
        if is_retake:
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

        if is_retake:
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

    # 2. Retakes replace prior points without increasing credit denominator; skip if already in active.
    for item in retakes:
        if item.get("included") is False:
            continue
        code_u = str(item.get("code") or "").strip().upper()
        if code_u:
            if code_u in seen_codes:
                continue
            seen_codes.add(code_u)

        prior_row = counted_graded.get(code_u)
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
    if letter == "F":
        return ("must", "Bắt buộc học lại")
    if letter in {"D", "D+"} or (letter == "C" and credits >= 4):
        return ("high", "Nên cải thiện mạnh")
    if letter == "C" or (letter == "C+" and credits >= 4):
        return ("medium", "Đáng cân nhắc")
    return ("optional", "Tùy chọn")


def build_gpa_workspace_summary(workspace: WorkspaceData) -> dict[str, Any]:
    """Build complete HCMUT GPA analytics, retake leverage rankings, and active/D1 course lists."""
    courses_by_code = {c.code.upper(): c for c in workspace.courses}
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

    gpa_credits = 0
    exempt_credits = 0
    computed_earned = 0
    total_points_4 = 0.0
    total_points_10 = 0.0
    earned_codes: set[str] = set()
    graded_courses: list[dict[str, Any]] = []
    counted_graded_by_code: dict[str, dict[str, Any]] = {}

    seen_grades: set[str] = set()
    for grade in workspace.grades:
        code = grade.code.strip().upper()
        if not code or code in seen_grades:
            continue
        seen_grades.add(code)

        c_obj = courses_by_code.get(code)
        credits = c_obj.credits if c_obj is not None else 0
        name = c_obj.name if c_obj is not None else code
        groups = c_obj.groups if c_obj is not None else ()
        raw_catalog = c_obj.catalog if c_obj is not None else ""
        cat_short, _ = course_catalog_label(code, name, groups, raw_catalog)
        is_group_k = "K" in groups

        letter_raw = normalize("NFC", (grade.letter or "").strip()).upper()
        is_exempt = letter_raw in _EXEMPT_LETTERS

        if is_exempt:
            letter: str | None = _EXEMPT_LETTER_CANONICAL[letter_raw]
            score: float | None = None
            gpa4: float | None = None
            counted_in_gpa = False
            if not is_group_k:
                exempt_credits += credits
                computed_earned += credits
                earned_codes.add(code)
        elif letter_raw in _SCALE_BY_LETTER:
            row = _SCALE_BY_LETTER[letter_raw]
            letter = str(row["letter"])
            gpa4 = float(row["gpa4"])
            score = (
                round_score_1(grade.score)
                if grade.score is not None
                else REPRESENTATIVE_SCORES[letter]
            )
            if letter != "F":
                earned_codes.add(code)
                if not is_group_k:
                    computed_earned += credits
            counted_in_gpa = credits > 0 and not is_group_k
            if counted_in_gpa:
                gpa_credits += credits
                total_points_4 += credits * gpa4
                total_points_10 += credits * score
        elif letter_raw in _NON_GPA_FAIL_LETTERS:
            letter = letter_raw
            score = round_score_1(grade.score) if grade.score is not None else None
            gpa4 = 0.0
            counted_in_gpa = False
        elif grade.score is not None:
            score = round_score_1(grade.score)
            row = score_to_grade(score)
            letter = str(row["letter"])
            gpa4 = float(row["gpa4"])
            if letter != "F":
                earned_codes.add(code)
                if not is_group_k:
                    computed_earned += credits
            counted_in_gpa = credits > 0 and not is_group_k
            if counted_in_gpa:
                gpa_credits += credits
                total_points_4 += credits * gpa4
                total_points_10 += credits * score
        else:
            continue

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
        }
        graded_courses.append(graded_entry)
        if counted_in_gpa:
            counted_graded_by_code[code] = graded_entry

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

    # Build retake candidates for graded credit-bearing courses with F..B.
    retake_candidates: list[dict[str, Any]] = []
    active_or_d1 = active_seen | set(d1_map)
    for entry in graded_courses:
        if not entry["counted_in_gpa"]:
            continue
        letter_val = entry["letter"]
        if letter_val not in _RETAKE_CANDIDATE_LETTERS:
            continue
        code = str(entry["code"])
        credits = int(entry["credits"])
        current_score = float(entry["score"]) if entry["score"] is not None else 0.0
        current_gpa4 = float(entry["gpa4"]) if entry["gpa4"] is not None else 0.0
        leverage = round(credits * max(0.0, 4.0 - current_gpa4), 2)
        priority, priority_label = _retake_priority(letter_val, credits)

        raw_secs = sections_by_code.get(code, [])
        open_in_term = bool(raw_secs)
        weekly_periods = min(
            (sum(sl.end - sl.start + 1 for sl in s.slots) for s in raw_secs if s.slots),
            default=0,
        )
        c_obj = courses_by_code.get(code)
        groups = c_obj.groups if c_obj is not None else ()
        assessment = assess_course(
            code,
            str(entry["name"]),
            credits,
            groups,
            is_retake=(letter_val != "F"),
            unmet_kn_codes=(),
            active_or_d1_codes=active_or_d1,
            earned_codes=earned_codes,
            mandatory_term=c_obj.mandatory_term if c_obj is not None else None,
            target_semester=workspace.target_semester,
            has_lab_subgroup=any("_" in s.group for s in raw_secs),
            is_failed_retake=(letter_val == "F"),
            weekly_periods=weekly_periods,
        )

        projections: dict[str, dict[str, float]] = {}
        cur_rank = _LETTER_RANK[letter_val]
        for t_letter in _RETAKE_TARGET_LETTERS:
            if _LETTER_RANK[t_letter] <= cur_rank:
                continue
            t_gpa4 = float(_SCALE_BY_LETTER[t_letter]["gpa4"])
            t_score10 = REPRESENTATIVE_SCORES[t_letter]
            if not (t_gpa4 > current_gpa4 + 1e-9 or t_score10 > current_score + 1e-9):
                continue
            if gpa_credits > 0:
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
            item["current_letter"] != "F",
            -float(item["leverage"]),
            float(item["current_score"]),
            -int(item["credits"]),
            str(item["code"]),
        )
    )

    def _build_course_card(code: str, source: str) -> dict[str, Any] | None:
        c_obj = courses_by_code.get(code)
        if c_obj is None or c_obj.credits <= 0 or "K" in c_obj.groups:
            return None
        cat_short, _ = course_catalog_label(code, c_obj.name, c_obj.groups, c_obj.catalog)
        prior = counted_graded_by_code.get(code)
        is_retake = prior is not None
        return {
            "code": code,
            "name": c_obj.name,
            "credits": c_obj.credits,
            "catalog": cat_short,
            "source": source,
            "is_retake": is_retake,
            "prior_gpa4": prior["gpa4"] if prior is not None else None,
            "prior_score": prior["score"] if prior is not None else None,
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

    return {
        "scale": [dict(row) for row in HCMUT_GRADE_SCALE],
        "current": {
            "earned_credits": earned_credits,
            "gpa_credits": gpa_credits,
            "exempt_credits": exempt_credits,
            "active_credits": active_credits,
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
        "graded_courses": graded_courses,
        "retake_candidates": retake_candidates,
        "active_courses": active_courses,
        "d1_extra_courses": d1_extra_courses,
    }

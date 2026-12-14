"""Student semester inference and personalized registration profile presets (Layer 1)."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Mapping
from typing import Any

from ..domain.text import (
    infer_student_intake_year,
    infer_target_semester_for_intake,
)
from .roadmap import infer_program_total_terms
from .standing import AcademicStanding, CourseAssessment, _sanitize_track_slug
from .term_policy import term_policy
from .tracks import detect_class_prefix_from_progress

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
    max_terms: int | None = None,
    program: Mapping[str, Any] | None = None,
    total_credits_required: int = 0,
    program_id: str = "",
) -> tuple[int | None, int]:
    """Infer ``(current_semester, planning_semester)`` without misreading CTĐT edition years."""
    active_set = {str(c).strip().upper() for c in active_codes if str(c).strip()}
    if isinstance(registered_d1, Mapping):
        d1_set = {str(c).strip().upper() for c in registered_d1 if str(c).strip()}
    else:
        d1_set = {str(c).strip().upper() for c in registered_d1 if str(c).strip()}

    eff_max = (
        max(8, min(12, int(max_terms)))
        if max_terms is not None
        else infer_program_total_terms(
            program,
            courses_by_code,
            total_credits_required,
            program_name=program_name,
            program_id=program_id,
        )
    )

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
        planning_sem = infer_target_semester_for_intake(term, verified_intake, max_terms=eff_max)
        if _parse_term_pair(active_term) is not None:
            current_sem: int | None = infer_target_semester_for_intake(
                active_term, verified_intake, max_terms=eff_max
            )
        elif active_set and step_ahead == 1 and planning_sem > 1:
            current_sem = planning_sem - 1
        else:
            current_sem = active_sem
        return current_sem, planning_sem

    if active_sem is not None:
        current_sem = max(1, min(eff_max, active_sem))
        planning_sem = max(1, min(eff_max, current_sem + step_ahead))
        return current_sem, planning_sem

    if target_semester is not None and 1 <= int(target_semester) <= eff_max:
        planning_sem = int(target_semester)
        current_sem = (
            planning_sem - 1 if (active_set and step_ahead == 1 and planning_sem > 1) else None
        )
        return current_sem, planning_sem

    if d1_sem is not None:
        planning_sem = max(1, min(eff_max, d1_sem))
        current_sem = (
            planning_sem - 1 if (active_set and step_ahead == 1 and planning_sem > 1) else None
        )
        return current_sem, planning_sem

    planning_sem = max(
        1, min(eff_max, round((int(earned_credits) + int(active_credits)) / 16.5) + 1)
    )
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
        fallback_prefix=detected_prefix,
    )

    # 3. Learning progress summary
    total_terms = infer_program_total_terms(
        program,
        courses_by_code,
        int(curriculum_health.get("total_credits_required") or 0),
        program_name=program_name,
        program_id=prog_id,
    )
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
        max_terms=total_terms,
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

    policy = term_policy(term)
    summer_term = policy.is_summer
    probation_cap = standing.gpa_4 is not None and 0.0 < standing.gpa_4 < 2.0
    if summer_term:
        credit_cap_policy: dict[str, Any] = {
            "kind": "summer",
            "max_credits": policy.credit_cap,
            "min_credits": policy.credit_floor,
            "reason": f"Học kỳ hè (HK3): tối đa {policy.credit_cap} TC, không áp dụng sàn kỳ chính.",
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
        "total_terms": total_terms,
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
        policy_min_cap = policy.default_min_credits if summer_term else policy.credit_floor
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


__all__ = [
    "_GEN_ED_CODE_PREFIXES",
    "_parse_term_pair",
    "_term_step_ahead",
    "infer_student_registration_profile",
    "infer_student_semesters",
]

"""Declarative HCMUT Zero-Credit Course & Non-Course Milestone Engine (Layer 1)."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from ..domain.models import (
    ZeroCreditMode,
)
from ..domain.text import fold_vi, is_summer_term
from .config import (
    _CFG,
    _CNTN_CFG,
    _JP_CFG,
    _MILESTONE_CFG,
    _OISP_CFG,
    _REM_CFG,
    _SHCD_CFG,
    _SK_CFG,
    CREDIT_FLOOR_EXCEPTION_NOTE,
    CREDIT_FLOOR_EXCLUDED_CODES,
    CREDIT_FLOOR_MIN_CREDITS,
    CTXH_CODE,
    EXIT_LANGUAGE_ALIASES,
    JP_CTQT_NUT_EE_CODES,
    JP_CTQT_NUT_GENERAL_CODES,
    JP_CULTURE_CODE,
    JP_DHNB_K24_CODES,
    JP_DHNB_K25_KN_CODES,
    JP_DHNB_K25_KT_CODES,
    OISP_SOCIAL_SKILL_CODES,
    OISP_SOFT_SKILL_CODE,
    REMEDIAL_ENGLISH_CODES,
    SHCD_FINAL_YEAR_CODES,
    SK_SUPPLEMENTARY_CODES,
    is_cntn_d3_code,
    is_japanese_language_course,
    is_non_schedulable_grad_condition_code,
    is_shcd_schedulable_code,
    pe_part,
)
from .tracks import StudentTrackProfile

_detect_pe_part = pe_part


@dataclass(frozen=True, slots=True)
class ZeroCreditClassification:
    """Normalized classification for any course regarding zero-credit & non-GPA rules."""

    code: str
    is_zero_credit: bool
    is_non_gpa: bool
    bucket: str  # "" | pe | defense | cntn_d3 | jp_lang | jp_culture | sk_skills | sp_oisp | shcd | remedial_en | grad_condition | other_zero
    subgroup: str
    bucket_label: str
    schedulable: bool
    counts_toward_credit_floor: bool
    mandatory_for_profile: bool
    rule_ref: str = ""


@dataclass(frozen=True, slots=True)
class ZeroCreditSolverPolicy:
    """Pure solver decision for a zero-credit course (eligibility, CP-SAT bonus, and cap group)."""

    exclude: bool = False
    exclude_category: str = ""
    exclude_reason: str = ""
    exclude_tag: str = ""
    allow_in_cp_sat: bool = False
    cp_sat_bonus: int = 0
    cap_group_key: str = ""
    cap_group_limit: int = 1


def classify_zero_credit_course(
    code: str,
    name: str = "",
    *,
    credits: int = 0,
    groups: tuple[str, ...] = (),
    canonical_category: str = "",
    raw_catalog: str = "",
    profile: StudentTrackProfile | None = None,
) -> ZeroCreditClassification:
    """Classify any HCMUT course into its canonical zero-credit bucket and schedulability role."""
    upper = (code or "").strip().upper()
    nf = fold_vi(name)
    cat = (canonical_category or "").strip().lower()

    # 1. Non-schedulable graduation conditions (SA4001, ENG_*, JPN_GC, FRA_GC, CNTTCB, MOS*)
    if is_non_schedulable_grad_condition_code(upper):
        return ZeroCreditClassification(
            code=upper,
            is_zero_credit=True,
            is_non_gpa=True,
            bucket="grad_condition",
            subgroup="ctxh" if upper == CTXH_CODE else "certificate",
            bucket_label="ĐK tốt nghiệp · 0 TC",
            schedulable=False,
            counts_toward_credit_floor=False,
            mandatory_for_profile=True,
            rule_ref="Điều kiện tốt nghiệp HCMUT",
        )

    # 2. Schedulable SHCD / Student Activity courses (SA0001..SA0009)
    if is_shcd_schedulable_code(upper):
        sub = "shcd_final" if upper in SHCD_FINAL_YEAR_CODES else "shcd_periodic"
        lbl = "0 TC · SHCD cuối khóa" if sub == "shcd_final" else "0 TC · SHCD"
        return ZeroCreditClassification(
            code=upper,
            is_zero_credit=True,
            is_non_gpa=True,
            bucket="shcd",
            subgroup=sub,
            bucket_label=lbl,
            schedulable=True,
            counts_toward_credit_floor=False,
            mandatory_for_profile=True,
            rule_ref=str(_SHCD_CFG.get("rule_ref") or "SHCD"),
        )

    # 3. Physical Education (PE*)
    part = _detect_pe_part(upper, name, groups)
    if part is not None or upper.startswith("PE") or cat == "pe":
        sub = f"pe_hp{part}" if part in {1, 2, 3} else "pe_other"
        lbl = f"0 TC · GDTC HP{part}" if part in {1, 2, 3} else "0 TC · GDTC"
        return ZeroCreditClassification(
            code=upper,
            is_zero_credit=True,
            is_non_gpa=True,
            bucket="pe",
            subgroup=sub,
            bucket_label=lbl,
            schedulable=True,
            counts_toward_credit_floor=False,
            mandatory_for_profile=(part in {1, 2, None}),
            rule_ref="GDTC · 1 HP1 + 1 HP2",
        )

    # 4. National Defense (MI1003 / MI*)
    if upper.startswith("MI") or cat == "defense" or "giao duc quoc phong" in nf:
        return ZeroCreditClassification(
            code=upper,
            is_zero_credit=True,
            is_non_gpa=True,
            bucket="defense",
            subgroup="defense",
            bucket_label="0 TC · GDQP",
            schedulable=True,
            counts_toward_credit_floor=False,
            mandatory_for_profile=True,
            rule_ref="GDQP bắt buộc",
        )

    # 5. CNTN D.3 extension courses (^[A-Z]{2}\d{3}[A-Z]$)
    if is_cntn_d3_code(upper):
        return ZeroCreditClassification(
            code=upper,
            is_zero_credit=True,
            is_non_gpa=True,
            bucket="cntn_d3",
            subgroup=f"cntn_d3_{upper[:2]}",
            bucket_label="0 TC · CNTN D.3",
            schedulable=True,
            counts_toward_credit_floor=False,
            mandatory_for_profile=bool(profile is None or profile.requires_cntn_d3),
            rule_ref=str(_CNTN_CFG.get("rule_ref") or "CNTN D.3"),
        )

    # 6. K25+ Supplementary Skills (SK1001..SK4003)
    if upper in SK_SUPPLEMENTARY_CODES or upper.startswith("SK"):
        return ZeroCreditClassification(
            code=upper,
            is_zero_credit=True,
            is_non_gpa=True,
            bucket="sk_skills",
            subgroup="sk_skills",
            bucket_label="0 TC · KN bổ trợ",
            schedulable=True,
            counts_toward_credit_floor=False,
            mandatory_for_profile=bool(profile is None or profile.sk_quota > 0),
            rule_ref=str(_SK_CFG.get("rule_ref") or "QĐ 4705 & 1260"),
        )

    # 7. OISP Skills K<=2024 (SP1041 soft + SP1013..SP1027/SP1045 social)
    if upper == OISP_SOFT_SKILL_CODE:
        return ZeroCreditClassification(
            code=upper,
            is_zero_credit=True,
            is_non_gpa=True,
            bucket="sp_oisp",
            subgroup="sp_soft",
            bucket_label="0 TC · KN mềm OISP",
            schedulable=True,
            counts_toward_credit_floor=False,
            mandatory_for_profile=bool(profile is None or profile.requires_sp_oisp),
            rule_ref=str(_OISP_CFG.get("rule_ref") or "QĐ 1260 PL6"),
        )
    if upper in OISP_SOCIAL_SKILL_CODES:
        return ZeroCreditClassification(
            code=upper,
            is_zero_credit=True,
            is_non_gpa=True,
            bucket="sp_oisp",
            subgroup="sp_social",
            bucket_label="0 TC · KN xã hội",
            schedulable=True,
            counts_toward_credit_floor=False,
            mandatory_for_profile=bool(profile is None or profile.requires_sp_oisp),
            rule_ref=str(_OISP_CFG.get("rule_ref") or "QĐ 1260 PL6"),
        )

    # 8. Japanese Culture (SP1043) — never Japanese Language!
    if upper == JP_CULTURE_CODE or "van hoa nhat" in nf:
        return ZeroCreditClassification(
            code=upper,
            is_zero_credit=True,
            is_non_gpa=True,
            bucket="jp_culture",
            subgroup="jp_culture",
            bucket_label="0 TC · Văn hóa Nhật",
            schedulable=True,
            counts_toward_credit_floor=False,
            mandatory_for_profile=bool(profile is None or profile.requires_jp_culture),
            rule_ref="ĐHNB & CTQT Nhật (NUT EE) · Văn hóa Nhật",
        )

    # 9. Japanese Language (all 34 official LA* codes + JP* / Vietnamese & English title cue)
    if is_japanese_language_course(upper, name, raw_catalog):
        if upper in JP_DHNB_K25_KT_CODES:
            sub = "jp_k25_kt"
        elif upper in JP_DHNB_K25_KN_CODES:
            sub = "jp_k25_kn"
        elif upper in JP_DHNB_K24_CODES:
            sub = "jp_k24"
        elif upper in JP_CTQT_NUT_EE_CODES:
            sub = "jp_nut_ee"
        elif upper in JP_CTQT_NUT_GENERAL_CODES:
            sub = "jp_nut_gen"
        else:
            sub = "jp_other"
        return ZeroCreditClassification(
            code=upper,
            is_zero_credit=True,
            is_non_gpa=True,
            bucket="jp_lang",
            subgroup=sub,
            bucket_label="0 TC · Tiếng Nhật",
            schedulable=True,
            counts_toward_credit_floor=False,
            mandatory_for_profile=bool(profile is None or profile.requires_jp_lang),
            rule_ref=str(_JP_CFG.get("rule_ref") or "Tiếng Nhật ĐHNB / CTQT"),
        )

    # 10. Remedial English (LA0017 / LA0019 for CCAS_0)
    if upper in REMEDIAL_ENGLISH_CODES:
        return ZeroCreditClassification(
            code=upper,
            is_zero_credit=True,
            is_non_gpa=True,
            bucket="remedial_en",
            subgroup="remedial_en",
            bucket_label="0 TC · AV cơ bản",
            schedulable=True,
            counts_toward_credit_floor=False,
            mandatory_for_profile=False,
            rule_ref=str(_REM_CFG.get("rule_ref") or "CCAS_0"),
        )

    # 11. Other 0-credit courses or legacy grad_condition
    if cat == "grad_condition" or (not cat and "K" in groups and credits <= 0):
        return ZeroCreditClassification(
            code=upper,
            is_zero_credit=True,
            is_non_gpa=True,
            bucket="grad_condition",
            subgroup="grad_condition",
            bucket_label="ĐK tốt nghiệp · 0 TC",
            schedulable=False,
            counts_toward_credit_floor=False,
            mandatory_for_profile=True,
            rule_ref="Điều kiện tốt nghiệp HCMUT",
        )
    if credits <= 0:
        return ZeroCreditClassification(
            code=upper,
            is_zero_credit=True,
            is_non_gpa=True,
            bucket="other_zero",
            subgroup="other_zero",
            bucket_label="0 TC",
            schedulable=True,
            counts_toward_credit_floor=False,
            mandatory_for_profile=False,
            rule_ref="",
        )

    return ZeroCreditClassification(
        code=upper,
        is_zero_credit=False,
        is_non_gpa=False,
        bucket="",
        subgroup="",
        bucket_label="",
        schedulable=True,
        counts_toward_credit_floor=upper not in CREDIT_FLOOR_EXCLUDED_CODES,
        mandatory_for_profile=False,
        rule_ref="",
    )


def evaluate_credit_floor_warning(
    *,
    plan_credits: int | None = None,
    d1_credits: int = 0,
    min_credits: int | None = None,
    plan_courses: Iterable[Any] = (),
    term: str = "",
) -> dict[str, Any]:
    """Evaluate HCMUT 11-credit minimum semester floor warning (excluding 0-TC, LA0017/LA0019, and HK3 summer)."""
    floor = CREDIT_FLOOR_MIN_CREDITS
    floor_credits = plan_credits
    plan_items = list(plan_courses)
    if plan_items:
        recomputed = 0
        for item in plan_items:
            if isinstance(item, Mapping):
                c_code = str(item.get("code") or "").strip().upper()
                c_name = str(item.get("name") or "")
                c_cr = int(item.get("credits") or 0)
            else:
                c_code = str(getattr(item, "code", "") or "").strip().upper()
                c_name = str(getattr(item, "name", "") or "")
                c_cr = int(getattr(item, "credits", 0) or 0)
            if c_cr <= 0:
                continue
            zc = classify_zero_credit_course(c_code, c_name, credits=c_cr)
            if zc.counts_toward_credit_floor:
                recomputed += c_cr
        floor_credits = recomputed

    if is_summer_term(term):
        return {
            "min_credits": 0,
            "plan_floor_credits": floor_credits,
            "d1_credits": int(d1_credits),
            "below_floor": False,
            "warning": "",
            "exception_note": "Học kỳ hè (HK3) không áp dụng sàn 11 TC/học kỳ (giới hạn tối đa 8 TC).",
        }

    below_plan = (
        floor_credits is not None
        and floor_credits < floor
        and (floor_credits > 0 or bool(plan_items))
    )
    below_filter = min_credits is not None and 0 < min_credits < floor
    below_floor = below_plan or (floor_credits is None and below_filter)

    warning = ""
    if below_plan and floor_credits is not None:
        warning = (
            f"Phương án hiện có {floor_credits} TC tính sàn (< {floor} TC tối thiểu/HK chính; "
            "môn 0 TC & LA0017/LA0019 không tính vào sàn — ngoại lệ kỳ cuối / lớp dự thính Anh văn theo nhu cầu (1A–4A), học phần liên thông Thạc sĩ)."
        )
    elif below_filter and min_credits is not None:
        warning = (
            f"Ngưỡng tối thiểu đang đặt {min_credits} TC (< {floor} TC tối thiểu/HK chính — "
            "trừ kỳ cuối / lớp dự thính Anh văn theo nhu cầu (1A–4A), học phần liên thông Thạc sĩ)."
        )

    return {
        "min_credits": floor,
        "plan_floor_credits": floor_credits,
        "d1_credits": int(d1_credits),
        "below_floor": below_floor,
        "warning": warning,
        "exception_note": CREDIT_FLOOR_EXCEPTION_NOTE,
    }


def audit_student_requirements(
    *,
    profile: StudentTrackProfile,
    courses_by_code: Mapping[str, Any],
    earned_codes: Iterable[str],
    active_codes: Iterable[str] = (),
    d1_codes: Iterable[str] = (),
    planned_codes: Iterable[str] = (),
    assume_current_term_passed: bool = True,
    block_quotas: Mapping[str, int] | None = None,
    block_done_credits: Mapping[str, int] | None = None,
    plan_credits: int | None = None,
    plan_courses: Iterable[Any] = (),
    d1_credits: int = 0,
    min_credits: int | None = None,
    term: str = "",
) -> dict[str, Any]:
    """Audit all zero-credit buckets, non-course graduation milestones, and 11-TC floor."""
    earned_set = {str(c).strip().upper() for c in earned_codes if str(c).strip()}
    active_set = {str(c).strip().upper() for c in active_codes if str(c).strip()} - earned_set
    d1_set = {str(c).strip().upper() for c in d1_codes if str(c).strip()} - earned_set - active_set
    planned_set = (
        {str(c).strip().upper() for c in planned_codes if str(c).strip()}
        - earned_set
        - active_set
        - d1_set
    )
    eff_active = active_set if assume_current_term_passed else set()
    effective_done_set = earned_set | eff_active | d1_set
    all_known_codes = set(courses_by_code) | earned_set | active_set | d1_set | planned_set

    # Pre-classify all known codes once
    cls_map: dict[str, ZeroCreditClassification] = {}
    for code in all_known_codes:
        c_obj = courses_by_code.get(code)
        cls_map[code] = classify_zero_credit_course(
            code,
            getattr(c_obj, "name", "") if c_obj is not None else "",
            credits=int(getattr(c_obj, "credits", 0) or 0) if c_obj is not None else 0,
            groups=tuple(getattr(c_obj, "groups", ()) or ()) if c_obj is not None else (),
            canonical_category=str(getattr(c_obj, "canonical_category", "") or "")
            if c_obj is not None
            else "",
            raw_catalog=str(getattr(c_obj, "catalog", "") or "") if c_obj is not None else "",
            profile=profile,
        )

    def _codes_in(bucket_id: str, pool: set[str], subgroup: str | None = None) -> list[str]:
        return sorted(
            c
            for c in pool
            if c in cls_map
            and cls_map[c].bucket == bucket_id
            and (subgroup is None or cls_map[c].subgroup == subgroup)
        )

    buckets: list[dict[str, Any]] = []

    # 1. PE (HP1 + HP2)
    pe_parts_earned = {
        p
        for c in earned_set
        if c in cls_map
        and cls_map[c].bucket == "pe"
        and (
            p := _detect_pe_part(
                c,
                getattr(courses_by_code.get(c), "name", ""),
                tuple(getattr(courses_by_code.get(c), "groups", ()) or ()),
            )
        )
        in {1, 2}
    }
    pe_parts_active = {
        p
        for c in eff_active
        if c in cls_map
        and cls_map[c].bucket == "pe"
        and (
            p := _detect_pe_part(
                c,
                getattr(courses_by_code.get(c), "name", ""),
                tuple(getattr(courses_by_code.get(c), "groups", ()) or ()),
            )
        )
        in {1, 2}
    } - pe_parts_earned
    pe_parts_d1 = (
        {
            p
            for c in d1_set
            if c in cls_map
            and cls_map[c].bucket == "pe"
            and (
                p := _detect_pe_part(
                    c,
                    getattr(courses_by_code.get(c), "name", ""),
                    tuple(getattr(courses_by_code.get(c), "groups", ()) or ()),
                )
            )
            in {1, 2}
        }
        - pe_parts_earned
        - pe_parts_active
    )
    pe_parts_planned = (
        {
            p
            for c in planned_set
            if c in cls_map
            and cls_map[c].bucket == "pe"
            and (
                p := _detect_pe_part(
                    c,
                    getattr(courses_by_code.get(c), "name", ""),
                    tuple(getattr(courses_by_code.get(c), "groups", ()) or ()),
                )
            )
            in {1, 2}
        }
        - pe_parts_earned
        - pe_parts_active
        - pe_parts_d1
    )
    pe_done_parts = sorted(pe_parts_earned | pe_parts_active | pe_parts_d1)
    pe_done_parts_all = sorted(
        {
            p
            for c in (earned_set | eff_active | d1_set)
            if c in cls_map
            and cls_map[c].bucket == "pe"
            and (
                p := _detect_pe_part(
                    c,
                    getattr(courses_by_code.get(c), "name", ""),
                    tuple(getattr(courses_by_code.get(c), "groups", ()) or ()),
                )
            )
            in {1, 2, 3}
        }
    )
    pe_missing_parts = [p for p in (1, 2) if p not in pe_done_parts]
    pe_eff = len(pe_done_parts)
    buckets.append(
        {
            "id": "pe",
            "label": "Giáo dục Thể chất (GDTC)",
            "short_label": "GDTC",
            "done": len(pe_parts_earned),
            "active": len(pe_parts_active),
            "d1": len(pe_parts_d1),
            "planned": len(pe_parts_planned),
            "effective_done": pe_eff,
            "quota": 2,
            "remaining": max(0, 2 - pe_eff),
            "status": "satisfied" if pe_eff >= 2 else ("in_progress" if pe_eff > 0 else "needed"),
            "verified_codes": _codes_in("pe", earned_set),
            "pending_codes": _codes_in("pe", eff_active | d1_set | planned_set),
            "done_parts": pe_done_parts_all,
            "missing_parts": pe_missing_parts,
            "pe_prefix_hint": profile.expected_pe_prefix,
            "note": (
                f"Đủ 2 học phần (HP1 + HP2) · nhóm lớp chuẩn {profile.expected_pe_prefix}*"
                if pe_eff >= 2
                else f"Thiếu {', '.join(f'HP{p}' for p in pe_missing_parts)} · ưu tiên nhóm lớp {profile.expected_pe_prefix}*"
            ),
            "applicable": True,
        }
    )

    # 2. National Defense (MI1003)
    def_earned = _codes_in("defense", earned_set)
    def_active = _codes_in("defense", eff_active)
    def_d1 = _codes_in("defense", d1_set)
    def_planned = _codes_in("defense", planned_set)
    def_eff = min(1, len(def_earned) + len(def_active) + len(def_d1))
    buckets.append(
        {
            "id": "defense",
            "label": "Giáo dục Quốc phòng (MI1003)",
            "short_label": "GDQP",
            "done": min(1, len(def_earned)),
            "active": min(1, len(def_active)) if not def_earned else 0,
            "d1": min(1, len(def_d1)) if not (def_earned or def_active) else 0,
            "planned": min(1, len(def_planned)) if def_eff == 0 else 0,
            "effective_done": def_eff,
            "quota": 1,
            "remaining": max(0, 1 - def_eff),
            "status": "satisfied" if def_eff >= 1 else "needed",
            "verified_codes": def_earned,
            "pending_codes": sorted(set(def_active) | set(def_d1) | set(def_planned)),
            "note": "Đã hoàn thành MI1003" if def_eff >= 1 else "Cần hoàn thành MI1003 (0 TC)",
            "applicable": True,
        }
    )

    # 3. K25+ Supplementary Skills (SK1001..SK4003)
    sk_earned = _codes_in("sk_skills", earned_set)
    sk_active = _codes_in("sk_skills", eff_active)
    sk_d1 = _codes_in("sk_skills", d1_set)
    sk_planned = _codes_in("sk_skills", planned_set)
    sk_eff = len(sk_earned) + len(sk_active) + len(sk_d1)
    sk_quota = profile.sk_quota
    sk_required_now = 0
    sk_upcoming_target = 0
    if profile.sk_yearly_milestones:
        for yr, req_n in profile.sk_yearly_milestones:
            if profile.academic_year >= yr:
                sk_required_now = max(sk_required_now, req_n)
        upcoming_sk = [
            req_n for yr, req_n in profile.sk_yearly_milestones if yr > profile.academic_year
        ]
        sk_upcoming_target = (
            min(upcoming_sk) if upcoming_sk else max(sk_required_now, sk_quota or 4)
        )
    if sk_quota > 0 or sk_earned or sk_active or sk_d1 or _codes_in("sk_skills", all_known_codes):
        eff_q = max(1, sk_quota) if sk_quota > 0 else (4 if profile.is_oisp else 1)
        sk_rem = max(0, eff_q - sk_eff)
        if sk_eff >= eff_q:
            sk_status = "satisfied"
        elif sk_required_now > 0 and sk_eff < sk_required_now:
            sk_status = "overdue"
        elif sk_eff > 0 or (profile.sk_yearly_milestones and sk_eff < sk_upcoming_target):
            sk_status = "in_progress"
        else:
            sk_status = "needed"
        ms_note = (
            " · Mốc: Năm 2 (hết N1) ≥ 2 · Năm 3 (hết N2) ≥ 3 · Năm 4 (hết N3) ≥ 4 (chặn TT/TN)"
            if profile.sk_yearly_milestones
            else " · Chọn 1/8 môn SK1001–SK4003"
        )
        buckets.append(
            {
                "id": "sk_skills",
                "label": "Kỹ năng bổ trợ K25+ (SK1001–SK4003)",
                "short_label": "KN bổ trợ",
                "done": len(sk_earned),
                "active": len(sk_active),
                "d1": len(sk_d1),
                "planned": len(sk_planned),
                "effective_done": sk_eff,
                "quota": eff_q,
                "remaining": sk_rem,
                "status": sk_status,
                "verified_codes": sk_earned,
                "pending_codes": sorted(set(sk_active) | set(sk_d1) | set(sk_planned)),
                "yearly_milestones": {str(y): r for y, r in profile.sk_yearly_milestones},
                "required_now": sk_required_now,
                "upcoming_target": sk_upcoming_target,
                "year_target_now": sk_required_now,
                "note": f"Đã đạt/đang học {sk_eff}/{eff_q} môn{ms_note}",
                "applicable": sk_quota > 0,
            }
        )

    # 4. K<=2024 OISP Skills (SP1041 + 1/9 Social Skills)
    sp_soft_earned = _codes_in("sp_oisp", earned_set, "sp_soft")
    sp_soft_active = _codes_in("sp_oisp", eff_active, "sp_soft")
    sp_soft_d1 = _codes_in("sp_oisp", d1_set, "sp_soft")
    sp_soft_pending = sorted(set(sp_soft_active) | set(sp_soft_d1))
    sp_soft_done = bool(sp_soft_earned or sp_soft_pending)
    sp_soc_earned = _codes_in("sp_oisp", earned_set, "sp_social")
    sp_soc_active = _codes_in("sp_oisp", eff_active, "sp_social")
    sp_soc_d1 = _codes_in("sp_oisp", d1_set, "sp_social")
    sp_soc_pending = sorted(set(sp_soc_active) | set(sp_soc_d1))
    sp_soc_done = bool(sp_soc_earned or sp_soc_pending)
    sp_planned = _codes_in("sp_oisp", planned_set)
    if (
        profile.requires_sp_oisp
        or sp_soft_done
        or sp_soc_done
        or _codes_in("sp_oisp", all_known_codes)
    ):
        sp_done_cnt = int(bool(sp_soft_earned)) + int(bool(sp_soc_earned))
        sp_active_cnt = int(not sp_soft_earned and bool(sp_soft_active)) + int(
            not sp_soc_earned and bool(sp_soc_active)
        )
        sp_d1_cnt = int(not sp_soft_earned and not sp_soft_active and bool(sp_soft_d1)) + int(
            not sp_soc_earned and not sp_soc_active and bool(sp_soc_d1)
        )
        sp_eff = int(sp_soft_done) + int(sp_soc_done)
        missing_parts_txt: list[str] = []
        if not sp_soft_done:
            missing_parts_txt.append("SP1041 (Kỹ năng mềm / OISP Camp)")
        if not sp_soc_done:
            missing_parts_txt.append("1/9 Kỹ năng xã hội (SP1013–SP1045)")
        buckets.append(
            {
                "id": "sp_oisp",
                "label": "Kỹ năng OISP K≤24 (SP1041 + 1/9 KNXH)",
                "short_label": "KN OISP",
                "done": sp_done_cnt,
                "active": sp_active_cnt,
                "d1": sp_d1_cnt,
                "planned": min(max(0, 2 - sp_eff), len(sp_planned)),
                "effective_done": sp_eff,
                "quota": 2,
                "remaining": max(0, 2 - sp_eff),
                "status": "satisfied"
                if sp_eff >= 2
                else ("in_progress" if sp_eff > 0 else "needed"),
                "verified_codes": sorted(set(sp_soft_earned) | set(sp_soc_earned)),
                "pending_codes": sorted(
                    set(sp_soft_pending) | set(sp_soc_pending) | set(sp_planned)
                ),
                "soft_done": sp_soft_done,
                "social_done": sp_soc_done,
                "note": (
                    "Đủ SP1041 & 1/9 Kỹ năng xã hội (QĐ 1260 PL6)"
                    if sp_eff >= 2
                    else f"Thiếu: {', '.join(missing_parts_txt)}"
                ),
                "applicable": profile.requires_sp_oisp,
            }
        )

    # 5. Japanese Language (0 TC) & Japanese Culture (SP1043)
    jp_earned = _codes_in("jp_lang", earned_set)
    jp_active = _codes_in("jp_lang", eff_active)
    jp_d1 = _codes_in("jp_lang", d1_set)
    jp_planned = _codes_in("jp_lang", planned_set)
    if (
        profile.requires_jp_lang
        or jp_earned
        or jp_active
        or jp_d1
        or _codes_in("jp_lang", all_known_codes)
    ):
        if profile.jp_curriculum_variant == "dhnb_k25":
            jp_quota = 16
            jp_var_lbl = "ĐHNB K25+ (16 môn ghép KT + KN)"
        elif profile.jp_curriculum_variant == "ctqt_nut_ee":
            jp_quota = 10
            jp_var_lbl = "CTQT Nhật NUT EE (6 chung + 4 chuyên ngành)"
        else:
            jp_quota = 8
            jp_var_lbl = "ĐHNB K≤24 (8 môn Tiếng Nhật 1–8)"
        jp_eff = len(jp_earned) + len(jp_active) + len(jp_d1)
        buckets.append(
            {
                "id": "jp_lang",
                "label": "Tiếng Nhật (0 TC)",
                "short_label": "Tiếng Nhật",
                "done": len(jp_earned),
                "active": len(jp_active),
                "d1": len(jp_d1),
                "planned": len(jp_planned),
                "effective_done": jp_eff,
                "quota": jp_quota,
                "remaining": max(0, jp_quota - jp_eff),
                "status": "satisfied"
                if jp_eff >= jp_quota
                else ("in_progress" if jp_eff > 0 else "needed"),
                "verified_codes": jp_earned,
                "pending_codes": sorted(set(jp_active) | set(jp_d1) | set(jp_planned)),
                "note": f"{jp_var_lbl} · {jp_eff}/{jp_quota} môn",
                "applicable": profile.requires_jp_lang,
            }
        )

    jpc_earned = _codes_in("jp_culture", earned_set)
    jpc_active = _codes_in("jp_culture", eff_active)
    jpc_d1 = _codes_in("jp_culture", d1_set)
    jpc_pending = sorted(set(jpc_active) | set(jpc_d1))
    jpc_planned = _codes_in("jp_culture", planned_set)
    if (
        profile.requires_jp_culture
        or jpc_earned
        or jpc_pending
        or _codes_in("jp_culture", all_known_codes)
    ):
        jpc_eff = min(1, len(jpc_earned) + len(jpc_pending))
        buckets.append(
            {
                "id": "jp_culture",
                "label": "Văn hóa Nhật (SP1043)",
                "short_label": "Văn hóa Nhật",
                "done": min(1, len(jpc_earned)),
                "active": min(1, len(jpc_active)) if not jpc_earned else 0,
                "d1": min(1, len(jpc_d1)) if not (jpc_earned or jpc_active) else 0,
                "planned": min(1, len(jpc_planned)) if jpc_eff == 0 else 0,
                "effective_done": jpc_eff,
                "quota": 1,
                "remaining": max(0, 1 - jpc_eff),
                "status": "satisfied" if jpc_eff >= 1 else "needed",
                "verified_codes": jpc_earned,
                "pending_codes": sorted(set(jpc_pending) | set(jpc_planned)),
                "note": "Đã đạt SP1043"
                if jpc_eff >= 1
                else "Bắt buộc 0 TC cho hệ ĐHNB & CTQT Nhật (NUT EE) (không cộng GPA)",
                "applicable": profile.requires_jp_culture,
            }
        )

    # 6. CNTN D.3 Extension Courses (0 TC)
    cntn_earned = _codes_in("cntn_d3", earned_set)
    cntn_active = _codes_in("cntn_d3", eff_active)
    cntn_d1 = _codes_in("cntn_d3", d1_set)
    cntn_planned = _codes_in("cntn_d3", planned_set)
    cntn_all = _codes_in("cntn_d3", all_known_codes)
    if profile.requires_cntn_d3 or cntn_all:
        cntn_quota = max(len(cntn_all), len(cntn_earned) + len(cntn_active) + len(cntn_d1), 1)
        cntn_eff = len(cntn_earned) + len(cntn_active) + len(cntn_d1)
        buckets.append(
            {
                "id": "cntn_d3",
                "label": "Học phần mở rộng CNTN D.3 (0 TC)",
                "short_label": "CNTN D.3",
                "done": len(cntn_earned),
                "active": len(cntn_active),
                "d1": len(cntn_d1),
                "planned": len(cntn_planned),
                "effective_done": cntn_eff,
                "quota": cntn_quota,
                "remaining": max(0, cntn_quota - cntn_eff),
                "status": (
                    "satisfied"
                    if cntn_all and cntn_eff >= len(cntn_all)
                    else ("in_progress" if cntn_eff > 0 else "needed")
                ),
                "verified_codes": cntn_earned,
                "pending_codes": sorted(set(cntn_active) | set(cntn_d1) | set(cntn_planned)),
                "note": (
                    f"Nhận diện {len(cntn_all)} học phần D.3 (mẫu XX###A) · không tính GPA/TCTL"
                    if cntn_all
                    else "Môn mở rộng bắt buộc 0 TC của hệ CNTN (mẫu XX###A, 7 khoa)"
                ),
                "applicable": profile.requires_cntn_d3,
            }
        )

    # 7. SHCD (SA0001..SA0009, schedulable hall sessions — distinct from SA4001 CTXH)
    shcd_earned = _codes_in("shcd", earned_set)
    shcd_pending = _codes_in("shcd", eff_active | d1_set | planned_set)
    shcd_all = _codes_in("shcd", all_known_codes)
    if shcd_all:
        shcd_eff = len(shcd_earned) + len(_codes_in("shcd", eff_active | d1_set))
        buckets.append(
            {
                "id": "shcd",
                "label": "Sinh hoạt công dân (SA0001–SA0009)",
                "short_label": "SHCD",
                "done": len(shcd_earned),
                "active": len(_codes_in("shcd", eff_active)),
                "d1": len(_codes_in("shcd", d1_set)),
                "planned": len(_codes_in("shcd", planned_set)),
                "effective_done": shcd_eff,
                "quota": len(shcd_all),
                "remaining": max(0, len(shcd_all) - shcd_eff),
                "status": "satisfied" if shcd_eff >= len(shcd_all) else "optional",
                "verified_codes": shcd_earned,
                "pending_codes": shcd_pending,
                "note": "Có lịch hội trường (SA0004 định kỳ, SA0005/07/09 cuối khóa) · tách riêng SA4001 CTXH",
                "applicable": True,
            }
        )

    # 8. Remedial English (LA0017 / LA0019)
    rem_all = _codes_in("remedial_en", all_known_codes)
    if rem_all:
        rem_earned = _codes_in("remedial_en", earned_set)
        rem_eff = len(rem_earned) + len(_codes_in("remedial_en", eff_active | d1_set))
        buckets.append(
            {
                "id": "remedial_en",
                "label": "Anh văn cơ bản CCAS_0 (LA0017/19)",
                "short_label": "AV cơ bản",
                "done": len(rem_earned),
                "active": len(_codes_in("remedial_en", eff_active)),
                "d1": len(_codes_in("remedial_en", d1_set)),
                "planned": len(_codes_in("remedial_en", planned_set)),
                "effective_done": rem_eff,
                "quota": len(rem_all),
                "remaining": max(0, len(rem_all) - rem_eff),
                "status": "satisfied" if rem_eff >= len(rem_all) else "needed",
                "verified_codes": rem_earned,
                "pending_codes": _codes_in("remedial_en", eff_active | d1_set | planned_set),
                "note": "Ngoài CTĐT chuẩn · 0 TC và không tính vào sàn 11 TC/học kỳ",
                "applicable": True,
            }
        )

    # ------------------------------------------------------------------
    # Non-Course Graduation & Progression Milestone Gates
    # ------------------------------------------------------------------
    milestones: list[dict[str, Any]] = []

    # M1: SA4001 CTXH (QĐ 1260 PL3.C from HK1/2026-2027: Y1=0 -> Y2=4 -> Y3=8 -> Y4/ĐATN=12 -> TN=15)
    ctxh_cfg: Mapping[str, Any] = _MILESTONE_CFG.get("ctxh_sa4001") or {}
    raw_ctxh_req: Mapping[str, Any] = ctxh_cfg.get("yearly_days") or {}
    raw_ctxh_up: Mapping[str, Any] = ctxh_cfg.get("end_of_year_target_days") or {}
    ctxh_req_map = {int(k): int(v) for k, v in raw_ctxh_req.items()} or {1: 0, 2: 4, 3: 8, 4: 12}
    ctxh_up_map = {int(k): int(v) for k, v in raw_ctxh_up.items()} or {1: 4, 2: 8, 3: 12, 4: 15}
    ctxh_required_now = ctxh_req_map.get(profile.academic_year, 12)
    ctxh_upcoming_target = ctxh_up_map.get(profile.academic_year, 15)
    ctxh_mybk_ok = CTXH_CODE in earned_set
    if profile.academic_year <= 1:
        ctxh_stage = f"Năm 1: chưa chặn (hết N1 đạt ≥ {ctxh_upcoming_target}/15 ngày)"
    elif profile.academic_year >= 4:
        ctxh_stage = f"Năm 4/ĐATN: ≥ {ctxh_required_now}/15 ngày (TN: {ctxh_upcoming_target} ngày)"
    else:
        ctxh_stage = (
            f"Năm {profile.academic_year}: ≥ {ctxh_required_now}/15 ngày "
            f"(hết N{profile.academic_year}: {ctxh_upcoming_target} ngày)"
        )
    milestones.append(
        {
            "id": "ctxh_sa4001",
            "code": CTXH_CODE,
            "label": "Công tác xã hội (CTXH · 15 ngày)",
            "category": "graduation",
            "status": "verified_mybk" if ctxh_mybk_ok else "self_check",
            "verification_source": "mybk" if ctxh_mybk_ok else "self_check",
            "required_now": ctxh_required_now,
            "upcoming_target": ctxh_upcoming_target,
            "blocks": "Xét tốt nghiệp & mốc năm từ HK1/2026–2027",
            "target_stage": ctxh_stage,
            "progress_label": (
                "Đạt trên MyBK"
                if ctxh_mybk_ok
                else "Năm 2: 4 · Năm 3: 8 · Năm 4/ĐATN: 12 · TN: 15 ngày"
            ),
            "detail": (
                "Đã xác nhận hoàn thành SA4001 trên bảng điểm MyBK."
                if ctxh_mybk_ok
                else "Lộ trình kiểm soát từ HK1/2026–2027 (QĐ 1260 PL3.C): Năm 1 chưa chặn (hết N1 đạt 4 ngày) · Năm 2: 4 · Năm 3: 8 · Năm 4/ĐATN: 12 · TN: 15 ngày. Không xếp lịch trên ĐKMH."
            ),
            "applicable": True,
        }
    )

    # M2: CNTTCB (from K21, blocks SV_N2)
    if profile.cnttcb_required:
        cntt_ok = any(c.startswith("CNTT") for c in earned_set)
        milestones.append(
            {
                "id": "cnttcb",
                "code": "CNTTCB",
                "label": "Chứng chỉ Tin học cơ bản (CNTTCB)",
                "category": "progression",
                "status": "verified_mybk" if cntt_ok else "self_check",
                "verification_source": "mybk" if cntt_ok else "self_check",
                "blocks": "Chặn chuyển bậc SV_N2",
                "target_stage": "Trước Năm 2 (SV_N2)",
                "progress_label": "Đạt trên MyBK" if cntt_ok else "Tự đánh dấu",
                "detail": "Áp dụng từ K21; cần hoàn thành chuẩn CNTT cơ bản để tránh bị chặn bậc SV_N2.",
                "applicable": True,
            }
        )

    # M3: MOS Excel (CTTA/CTTT from K23, DHNB from K24, blocks Capstone/ĐATN)
    if profile.mos_required:
        mos_ok = any(c.startswith("MOS") for c in earned_set)
        milestones.append(
            {
                "id": "mos_excel",
                "code": "MOS_EXCEL",
                "label": "Chứng chỉ MOS Excel",
                "category": "graduation",
                "status": "verified_mybk" if mos_ok else "self_check",
                "verification_source": "mybk" if mos_ok else "self_check",
                "blocks": "Chặn Đồ án tốt nghiệp / Capstone",
                "target_stage": "Trước ĐATN / Capstone",
                "progress_label": "Đạt trên MyBK" if mos_ok else "Tự đánh dấu",
                "detail": (
                    "Bắt buộc cho hệ ĐHNB từ K24 để mở khóa Đồ án tốt nghiệp."
                    if profile.track == "DHNB"
                    else "Bắt buộc cho hệ CTTA / CTTT từ K23 để mở khóa Đồ án tốt nghiệp / Capstone."
                ),
                "applicable": True,
            }
        )

    # M4: Exit language certificate code(s) by track (supports dual requirement e.g. PFIEV ENG_GT_700 + FRA_GC)
    req_exit_codes = profile.exit_lang_codes or (profile.exit_lang_code,)
    matched_exit_codes: list[str] = []
    missing_exit_codes: list[str] = []
    for req_code in req_exit_codes:
        lang_aliases = EXIT_LANGUAGE_ALIASES.get(req_code, frozenset({req_code}))
        if profile.track == "CTQT":
            lang_aliases = lang_aliases | EXIT_LANGUAGE_ALIASES.get("ENG_GE_2", frozenset())
        hits = sorted(lang_aliases & earned_set)
        if hits:
            matched_exit_codes.append(hits[0])
        else:
            missing_exit_codes.append(req_code)

    all_exit_verified = bool(req_exit_codes) and not missing_exit_codes
    if len(req_exit_codes) > 1:
        total_req = len(req_exit_codes)
        done_req = len(matched_exit_codes)
        if all_exit_verified:
            exit_prog = f"Đạt {done_req}/{total_req} ({', '.join(matched_exit_codes)})"
            exit_detail = (
                f"Đã xác nhận đủ {done_req}/{total_req} chuẩn đầu ra "
                f"{', '.join(matched_exit_codes)} trên MyBK."
            )
        elif done_req > 0:
            exit_prog = (
                f"{done_req}/{total_req} · Đạt {', '.join(matched_exit_codes)} "
                f"(thiếu {', '.join(missing_exit_codes)})"
            )
            exit_detail = (
                f"Đã xác nhận {', '.join(matched_exit_codes)} trên MyBK ({done_req}/{total_req}); "
                f"còn thiếu {', '.join(missing_exit_codes)} để đủ chuẩn đầu ra hệ {profile.track_short}."
            )
        else:
            exit_prog = f"0/{total_req} ({profile.exit_lang_code})"
            exit_detail = (
                f"Chuẩn đầu ra song ngữ hệ {profile.track_short}: cần đạt cả "
                f"{' và '.join(req_exit_codes)}."
            )
    else:
        if all_exit_verified:
            exit_prog = f"Đạt {matched_exit_codes[0]}"
            exit_detail = f"Đã xác nhận mã chuẩn đầu ra {', '.join(matched_exit_codes)} trên MyBK."
        else:
            exit_prog = profile.exit_lang_code
            exit_detail = (
                f"Chuẩn đầu ra ngoại ngữ theo hệ {profile.track_short} ({profile.exit_lang_code})."
            )

    milestones.append(
        {
            "id": "exit_language",
            "code": profile.exit_lang_code,
            "required_codes": list(req_exit_codes),
            "matched_codes": matched_exit_codes,
            "missing_codes": missing_exit_codes,
            "label": profile.exit_lang_label,
            "category": "graduation",
            "status": "verified_mybk" if all_exit_verified else "self_check",
            "verification_source": "mybk" if all_exit_verified else "self_check",
            "blocks": "Xét tốt nghiệp",
            "target_stage": "Trước xét tốt nghiệp",
            "progress_label": exit_prog,
            "detail": exit_detail,
            "applicable": True,
        }
    )

    # M5: K25+ OISP SK Yearly Milestones (MyBK-verified! QĐ 1260 PL3.D: Y1=0 -> Y2=2 -> Y3=3 -> Y4=4)
    if profile.sk_yearly_milestones:
        sk_total_target = max(sk_quota or 4, sk_upcoming_target, 4)
        if sk_required_now > 0 and sk_eff < sk_required_now:
            sk_ms_status = "action_needed"
            sk_ms_stage = (
                f"Năm {profile.academic_year} (hết N{profile.academic_year - 1}): "
                f"cần ≥ {sk_required_now}/{sk_total_target} môn"
            )
            sk_ms_prog = f"{sk_eff}/{sk_required_now} môn (tổng {sk_total_target})"
            sk_ms_detail = (
                f"Hiện mới có {sk_eff}/{sk_required_now} môn SK cho Năm {profile.academic_year} "
                "(mốc chuẩn: Năm 2 (hết N1) ≥ 2 · Năm 3 (hết N2) ≥ 3 · Năm 4 (hết N3) ≥ 4)."
            )
        elif sk_eff >= sk_total_target:
            sk_ms_status = "verified_mybk"
            sk_ms_stage = f"Hoàn tất đủ {sk_total_target}/{sk_total_target} môn SK"
            sk_ms_prog = f"{sk_eff}/{sk_total_target} môn (đủ định mức)"
            sk_ms_detail = (
                f"Đã đạt/đang học đủ {sk_eff}/{sk_total_target} môn SK "
                "(đáp ứng trọn bộ mốc Năm 2 (hết N1) ≥ 2 · Năm 3 (hết N2) ≥ 3 · Năm 4 (hết N3) ≥ 4)."
            )
        elif sk_eff >= sk_upcoming_target:
            sk_ms_status = "verified_mybk"
            sk_ms_stage = (
                f"Đạt mục tiêu hết N{profile.academic_year} "
                f"(vào Năm {profile.academic_year + 1}): ≥ {sk_upcoming_target}/{sk_total_target} môn"
            )
            sk_ms_prog = f"{sk_eff}/{sk_total_target} môn (đạt mốc ≥ {sk_upcoming_target})"
            sk_ms_detail = (
                f"Đã đạt/đang học {sk_eff}/{sk_total_target} môn SK — đã đạt mục tiêu hết "
                f"N{profile.academic_year} (≥ {sk_upcoming_target}). "
                "Mốc chuẩn: Năm 2 (hết N1) ≥ 2 · Năm 3 (hết N2) ≥ 3 · Năm 4 (hết N3) ≥ 4."
            )
        else:
            sk_ms_status = "upcoming"
            sk_ms_stage = (
                f"Mục tiêu hết N{profile.academic_year} (vào Năm {profile.academic_year + 1}): "
                f"≥ {sk_upcoming_target}/{sk_total_target} môn"
            )
            sk_ms_prog = f"{sk_eff}/{sk_upcoming_target} môn (tổng {sk_total_target})"
            if sk_required_now == 0:
                sk_ms_detail = (
                    f"Năm 1 chưa bị chặn mốc SK ({sk_eff}/{sk_upcoming_target} môn hướng tới hết N1). "
                    "Mốc chuẩn: Năm 2 (hết N1) ≥ 2 · Năm 3 (hết N2) ≥ 3 · Năm 4 (hết N3) ≥ 4."
                )
            else:
                sk_ms_detail = (
                    f"Đúng tiến độ Năm {profile.academic_year} (đạt yêu cầu ≥ {sk_required_now}); "
                    f"mục tiêu hết N{profile.academic_year} (Năm {profile.academic_year + 1}) "
                    f"đạt ≥ {sk_upcoming_target}/{sk_total_target} môn."
                )
        milestones.append(
            {
                "id": "sk_yearly_milestones",
                "code": "SK_K25",
                "label": "Mốc Kỹ năng bổ trợ theo năm (K25+ OISP)",
                "category": "progression",
                "status": sk_ms_status,
                "verification_source": "mybk",
                "required_now": sk_required_now,
                "upcoming_target": sk_upcoming_target,
                "blocks": "Chặn Thực tập & Tốt nghiệp",
                "target_stage": sk_ms_stage,
                "progress_label": sk_ms_prog,
                "detail": sk_ms_detail,
                "applicable": True,
            }
        )

    # M6 & M7: K24+ GenEd year gates (Intro before Y2; Math/Science + Management before Y4)
    if profile.k24_gened_gates_applicable:
        intro_codes = [
            c
            for c, obj in courses_by_code.items()
            if str(getattr(obj, "canonical_category", "")).lower() == "intro"
            and int(getattr(obj, "credits", 0) or 0) > 0
        ]
        intro_done = any(c in effective_done_set for c in intro_codes)
        if intro_codes:
            intro_status = (
                "verified_mybk"
                if intro_done
                else ("action_needed" if profile.academic_year >= 2 else "upcoming")
            )
            intro_src = "mybk"
            intro_prog = "Đạt trên MyBK" if intro_done else f"Chưa xong ({intro_codes[0]})"
        else:
            intro_status = "self_check"
            intro_src = "self_check"
            intro_prog = "Kiểm tra CTĐT"
        milestones.append(
            {
                "id": "k24_gened_y2",
                "code": "GENED_Y2",
                "label": "Nhập môn ngành trước Năm 2 (K24+)",
                "category": "progression",
                "status": intro_status,
                "verification_source": intro_src,
                "blocks": "Ràng buộc tiến độ chuyển Năm 2",
                "target_stage": "Trước Năm 2",
                "progress_label": intro_prog,
                "detail": "Quy chế K24+ yêu cầu hoàn thành học phần Nhập môn ngành / kỹ thuật trước khi bước sang Năm 2.",
                "applicable": True,
            }
        )

        quotas_m = block_quotas or {}
        done_m = block_done_credits or {}
        ms_req = int(quotas_m.get("math_science", 0) or 0)
        mg_req = int(quotas_m.get("management", 0) or 0)
        ms_done = int(done_m.get("math_science", 0) or 0)
        mg_done = int(done_m.get("management", 0) or 0)
        if ms_req > 0 or mg_req > 0:
            y4_ok = (ms_req == 0 or ms_done >= ms_req) and (mg_req == 0 or mg_done >= mg_req)
            y4_status = (
                "verified_mybk"
                if y4_ok
                else ("action_needed" if profile.academic_year >= 4 else "upcoming")
            )
            y4_src = "mybk"
            y4_parts: list[str] = []
            if ms_req > 0:
                y4_parts.append(f"Toán-KHTN {ms_done}/{ms_req} TC")
            if mg_req > 0:
                y4_parts.append(f"QL {mg_done}/{mg_req} TC")
            y4_prog = " · ".join(y4_parts)
        else:
            y4_status = "self_check"
            y4_src = "self_check"
            y4_prog = "Kiểm tra CTĐT"
        milestones.append(
            {
                "id": "k24_gened_y4",
                "code": "GENED_Y4",
                "label": "Toán–KHTN & Quản lý trước Năm 4 (K24+)",
                "category": "progression",
                "status": y4_status,
                "verification_source": y4_src,
                "blocks": "Ràng buộc tiến độ chuyển Năm 4",
                "target_stage": "Trước Năm 4",
                "progress_label": y4_prog,
                "detail": "Quy chế K24+ yêu cầu hoàn tất khối Toán–Khoa học tự nhiên và Quản lý đại cương (B.2.3) trước Năm 4.",
                "applicable": True,
            }
        )

    # M8 & M9: PFIEV HK4 stage exam & 3 internships
    if profile.track == "PFIEV":
        milestones.append(
            {
                "id": "pfiev_stage_exam",
                "code": "PFIEV_HK4",
                "label": "Kỳ thi chuyển giai đoạn HK4 (PFIEV)",
                "category": "progression",
                "status": "self_check",
                "verification_source": "self_check",
                "blocks": "Chuyển sang giai đoạn Kỹ sư chuyên ngành",
                "target_stage": "Cuối HK4",
                "progress_label": "Tự đánh dấu",
                "detail": "Kỳ thi tổng hợp cuối giai đoạn Đại cương (HK4) bắt buộc của chương trình Việt - Pháp PFIEV.",
                "applicable": True,
            }
        )
        intern_done = [
            c
            for c in effective_done_set
            if c in courses_by_code
            and any(
                k in fold_vi(str(getattr(courses_by_code[c], "name", "")))
                for k in ("thuc tap", "internship", "kien tap")
            )
        ]
        intern_ok = len(intern_done) >= 3
        milestones.append(
            {
                "id": "pfiev_internships",
                "code": "PFIEV_TT3",
                "label": "3 đợt Thực tập PFIEV (Công nhân · Kỹ thuật · Kỹ sư)",
                "category": "graduation",
                "status": "verified_mybk" if intern_ok else "self_check",
                "verification_source": "mybk" if intern_ok else "self_check",
                "blocks": "Xét tốt nghiệp kỹ sư PFIEV",
                "target_stage": "Đủ 3/3 đợt thực tập",
                "progress_label": f"{len(intern_done)}/3 đợt trên MyBK",
                "detail": "Chương trình PFIEV yêu cầu hoàn thành đủ 3 đợt: Thực tập Công nhân, Thực tập Kỹ thuật và Thực tập Kỹ sư.",
                "applicable": True,
            }
        )

    # M10: Lab Safety LMS reminder for lab faculties
    if profile.is_lab_faculty:
        milestones.append(
            {
                "id": "lab_safety_lms",
                "code": "LAB_LMS",
                "label": "An toàn phòng thí nghiệm (LMS)",
                "category": "safety",
                "status": "self_check",
                "verification_source": "self_check",
                "blocks": "Điều kiện vào Lab / Xưởng thực hành",
                "target_stage": "Trước học phần Thí nghiệm / Xưởng",
                "progress_label": "Nhắc nhở LMS",
                "detail": "Sinh viên các khoa có phòng thí nghiệm / xưởng cần hoàn thành bài kiểm tra An toàn PTN trên BKeL/LMS trước khi tham gia thực hành.",
                "applicable": True,
            }
        )

    credit_floor = evaluate_credit_floor_warning(
        plan_credits=plan_credits,
        plan_courses=plan_courses,
        d1_credits=d1_credits,
        min_credits=min_credits,
        term=term,
    )

    applicable_buckets = [b for b in buckets if b.get("applicable")]
    summary = {
        "buckets_done": sum(1 for b in applicable_buckets if b["status"] == "satisfied"),
        "buckets_total": len(applicable_buckets),
        "milestones_verified": sum(
            1
            for m in milestones
            if m["verification_source"] == "mybk" and m["status"] == "verified_mybk"
        ),
        "milestones_self_check": sum(
            1 for m in milestones if m["verification_source"] == "self_check"
        ),
        "milestones_action_needed": sum(1 for m in milestones if m["status"] == "action_needed"),
        "has_urgent_gate": any(m["status"] == "action_needed" for m in milestones)
        or any(b["status"] == "overdue" for b in applicable_buckets),
    }

    return {
        "profile": profile.to_dict(),
        "buckets": buckets,
        "milestones": milestones,
        "credit_floor": credit_floor,
        "summary": summary,
        "bucket_catalog": list(_CFG.get("bucket_catalog") or ()),
    }


def solver_policy_for_course(
    classification: ZeroCreditClassification,
    *,
    profile: StudentTrackProfile,
    requirements_audit: Mapping[str, Any],
    zero_credit_mode: ZeroCreditMode = "auto",
    zero_credit_buckets: Iterable[str] = (),
    is_failed_retake: bool = False,
    is_tier1: bool = False,
    is_pinned: bool = False,
    is_force_included: bool = False,
    is_anchored: bool = False,
) -> ZeroCreditSolverPolicy:
    """Determine eligibility, auto-suppression, CP-SAT bonus, and cap group for a 0-TC course."""
    if not classification.is_zero_credit:
        return ZeroCreditSolverPolicy()

    override = is_pinned or is_force_included
    bucket = classification.bucket
    sub = classification.subgroup

    # 1. Non-schedulable graduation condition (SA4001, ENG_*, JPN_GC, FRA_GC, CNTTCB, MOS*)
    if not classification.schedulable or bucket == "grad_condition":
        return ZeroCreditSolverPolicy(
            exclude=True,
            exclude_category="grad_cond",
            exclude_reason="Điều kiện tốt nghiệp / hoạt động sinh viên (không tính TC)",
            exclude_tag="ĐK tốt nghiệp · 0 TC",
            allow_in_cp_sat=False,
        )

    bucket_map: dict[str, Mapping[str, Any]] = {
        str(b.get("id") or ""): b
        for b in (requirements_audit.get("buckets") or ())
        if isinstance(b, Mapping)
    }

    # 2. Auto-suppress satisfied 0-TC quotas (PE parts, SK quota, SP social quota) unless overridden
    if not override and not is_failed_retake:
        if bucket == "pe" and sub in {"pe_hp1", "pe_hp2", "pe_hp3"}:
            part_num = int(sub[-1])
            pe_b = bucket_map.get("pe") or {}
            done_parts = set(pe_b.get("done_parts") or ())
            if part_num in done_parts:
                return ZeroCreditSolverPolicy(
                    exclude=True,
                    exclude_category="completed",
                    exclude_reason=f"Đã hoàn thành Giáo dục Thể chất (Học phần {part_num})",
                    exclude_tag=f"Đã xong GDTC HP{part_num}",
                )
        elif bucket == "sk_skills":
            sk_b = bucket_map.get("sk_skills") or {}
            sk_quota = int(sk_b.get("quota") or profile.sk_quota or 0)
            sk_done = int(sk_b.get("effective_done") or 0)
            if sk_quota > 0 and sk_done >= sk_quota:
                return ZeroCreditSolverPolicy(
                    exclude=True,
                    exclude_category="completed",
                    exclude_reason=f"Đã đủ định mức Kỹ năng bổ trợ ({sk_done}/{sk_quota} môn SK)",
                    exclude_tag="Đã đủ KN bổ trợ",
                )
        elif bucket == "sp_oisp" and sub == "sp_social":
            sp_b = bucket_map.get("sp_oisp") or {}
            if sp_b.get("social_done"):
                return ZeroCreditSolverPolicy(
                    exclude=True,
                    exclude_category="completed",
                    exclude_reason="Đã đủ định mức Kỹ năng xã hội OISP (1/9 môn SP1013–SP1045)",
                    exclude_tag="Đã đủ KN xã hội",
                )
        elif bucket == "sp_oisp" and sub == "sp_soft":
            sp_b = bucket_map.get("sp_oisp") or {}
            if sp_b.get("soft_done"):
                return ZeroCreditSolverPolicy(
                    exclude=True,
                    exclude_category="completed",
                    exclude_reason="Đã hoàn thành Kỹ năng mềm OISP (SP1041)",
                    exclude_tag="Đã xong SP1041",
                )
        elif bucket == "defense":
            def_b = bucket_map.get("defense") or {}
            if int(def_b.get("effective_done") or 0) >= 1:
                return ZeroCreditSolverPolicy(
                    exclude=True,
                    exclude_category="completed",
                    exclude_reason="Đã hoàn thành Giáo dục Quốc phòng (MI1003)",
                    exclude_tag="Đã xong GDQP",
                )

    # 3. User chose exclude mode -> hide unpinned/unforced 0-TC courses (except failed retakes if forced)
    if zero_credit_mode == "exclude" and not override and not is_anchored:
        return ZeroCreditSolverPolicy(
            exclude=True,
            exclude_category="filtered",
            exclude_reason="Môn 0 TC (đang bật chế độ ẩn môn 0 TC trong bộ lọc)",
            exclude_tag="Đang ẩn môn 0 TC",
        )

    # 4. Per-group CP-SAT cap computation: <= min(remaining_quota, max(0, max_per_term - d1_in_term))
    cap_key = sub or bucket or "other_zero"
    cap_limit = 1
    if bucket == "pe":
        cap_key = sub if sub in {"pe_hp1", "pe_hp2", "pe_hp3"} else "pe_other"
        cap_limit = 1
    elif bucket == "sk_skills":
        sk_b = bucket_map.get("sk_skills") or {}
        raw_rem = sk_b.get("remaining")
        rem = int(raw_rem) if isinstance(raw_rem, (int, float)) else max(1, profile.sk_quota or 1)
        sk_d1 = int(sk_b.get("d1") or 0)
        rem_term = max(0, max(1, profile.sk_max_per_term) - sk_d1)
        cap_key = "sk_skills"
        cap_limit = (
            max(1, min(rem, max(1, profile.sk_max_per_term)))
            if is_failed_retake
            else min(rem, rem_term)
        )
    elif bucket == "sp_oisp":
        cap_key = sub  # sp_soft (<=1) separate from sp_social (<=1)
        cap_limit = 1
    elif bucket == "jp_lang":
        jp_b = bucket_map.get("jp_lang") or {}
        jp_d1 = int(jp_b.get("d1") or 0)
        jp_max = (
            2
            if (profile.jp_curriculum_variant in {"dhnb_k25", "ctqt_nut_ee"} or is_failed_retake)
            else 1
        )
        cap_key = "jp_lang"
        cap_limit = max(1, jp_max - jp_d1) if is_failed_retake else max(0, jp_max - jp_d1)
    elif bucket == "cntn_d3":
        cntn_b = bucket_map.get("cntn_d3") or {}
        cntn_d1 = int(cntn_b.get("d1") or 0)
        cntn_max = int(_CNTN_CFG.get("max_per_term") or 3)
        cap_key = "cntn_d3"
        cap_limit = max(1, cntn_max - cntn_d1) if is_failed_retake else max(0, cntn_max - cntn_d1)
    elif bucket in {"jp_culture", "defense", "shcd", "remedial_en"}:
        b_info = bucket_map.get(bucket) or {}
        b_d1 = int(b_info.get("d1") or 0)
        cap_key = bucket
        cap_limit = max(1, 1 - b_d1) if is_failed_retake else max(0, 1 - b_d1)
    else:
        cap_key = f"zero_{classification.code}"
        cap_limit = 1

    # 5. Decide CP-SAT participation & objective bonus (strictly < credit Tier-1 mandatory!)
    selected_buckets = {str(b).strip().lower() for b in zero_credit_buckets if str(b).strip()}

    if is_force_included:
        return ZeroCreditSolverPolicy(
            allow_in_cp_sat=True,
            cp_sat_bonus=500,
            cap_group_key=cap_key,
            cap_group_limit=max(1, cap_limit),
        )
    if is_pinned or is_anchored:
        return ZeroCreditSolverPolicy(
            allow_in_cp_sat=True,
            cp_sat_bonus=380 if is_failed_retake else 120,
            cap_group_key=cap_key,
            cap_group_limit=max(1, cap_limit),
        )

    if zero_credit_mode == "pin_only":
        return ZeroCreditSolverPolicy(
            allow_in_cp_sat=False,
            cp_sat_bonus=0,
            cap_group_key=cap_key,
            cap_group_limit=cap_limit,
        )

    if cap_limit <= 0 and not is_failed_retake:
        return ZeroCreditSolverPolicy(
            allow_in_cp_sat=False,
            cp_sat_bonus=0,
            cap_group_key=cap_key,
            cap_group_limit=0,
        )

    if is_failed_retake:
        return ZeroCreditSolverPolicy(
            allow_in_cp_sat=True,
            cp_sat_bonus=380,
            cap_group_key=cap_key,
            cap_group_limit=cap_limit,
        )

    # Explicit bucket selection narrows/activates active scheduling for those buckets
    if selected_buckets:
        if bucket in selected_buckets:
            bonus = 340 if is_tier1 else (240 if bucket in {"pe", "cntn_d3", "sk_skills"} else 190)
            return ZeroCreditSolverPolicy(
                allow_in_cp_sat=True,
                cp_sat_bonus=bonus,
                cap_group_key=cap_key,
                cap_group_limit=cap_limit,
            )
        return ZeroCreditSolverPolicy(
            allow_in_cp_sat=False,
            cp_sat_bonus=0,
            cap_group_key=cap_key,
            cap_group_limit=cap_limit,
        )

    if zero_credit_mode == "include":
        if bucket == "other_zero" and not is_tier1:
            return ZeroCreditSolverPolicy(
                allow_in_cp_sat=False,
                cp_sat_bonus=0,
                cap_group_key=cap_key,
                cap_group_limit=cap_limit,
            )
        bonus = 360 if is_tier1 else (240 if bucket in {"pe", "cntn_d3", "sk_skills"} else 180)
        return ZeroCreditSolverPolicy(
            allow_in_cp_sat=True,
            cp_sat_bonus=bonus,
            cap_group_key=cap_key,
            cap_group_limit=cap_limit,
        )

    # Default mode: "auto" — zero anti-stuffing!
    # Auto-schedules Tier-1 mandatory 0-TC (e.g. mandatory JP, MI1003, CNTN D.3 for CNTN),
    # incomplete PE parts (HP1/HP2/HP3), while keeping flexible 0-TC (SP1043, SK, SP social,
    # SHCD, remedial EN) cleanly selectable in picker without auto-stuffing unpinned plans.
    if is_tier1:
        return ZeroCreditSolverPolicy(
            allow_in_cp_sat=True,
            cp_sat_bonus=380,
            cap_group_key=cap_key,
            cap_group_limit=cap_limit,
        )
    if bucket == "pe":
        return ZeroCreditSolverPolicy(
            allow_in_cp_sat=True,
            cp_sat_bonus=220,
            cap_group_key=cap_key,
            cap_group_limit=cap_limit,
        )
    if bucket == "cntn_d3" and profile.requires_cntn_d3:
        return ZeroCreditSolverPolicy(
            allow_in_cp_sat=True,
            cp_sat_bonus=260,
            cap_group_key=cap_key,
            cap_group_limit=cap_limit,
        )
    return ZeroCreditSolverPolicy(
        allow_in_cp_sat=False,
        cp_sat_bonus=0,
        cap_group_key=cap_key,
        cap_group_limit=cap_limit,
    )

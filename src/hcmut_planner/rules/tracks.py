"""HCMUT program track, cohort, class-prefix, and ĐHNB Japanese group rules (Layer 1)."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from ..domain.models import (
    EXTENDED_CLASS_PREFIX_LABELS,
    HCMUT_CLASS_PREFIXES,
    CohortBand,
    TrackId,
)
from ..domain.text import fold_vi, infer_student_intake_year
from .config import (
    _CFG,
    ALL_JAPANESE_LANGUAGE_CODES,
    JP_CTQT_NUT_ALL_CODES,
    JP_CULTURE_CODE,
    JP_DHNB_K24_CODES,
    JP_DHNB_K25_CODES,
    LAB_SAFETY_FACULTIES,
    OISP_SOCIAL_SKILL_CODES,
    OISP_SOFT_SKILL_CODE,
    SK_SUPPLEMENTARY_CODES,
    is_cntn_d3_code,
)

# Canonical multi-prefix presets per HCMUT program track (major + gen-ed/TCTD class groups).
TRACK_PREFIX_PRESETS: dict[TrackId, tuple[str, ...]] = {
    "CQ": ("L",),
    "CNTN": ("TN", "L"),
    "CTTA": ("CC",),
    "CTTT": ("TT", "CC"),
    "DHNB": ("A",),
    "CTQT": ("CN", "DT", "CC"),
    "PFIEV": ("VP",),
    "SN": ("L", "K"),
}

_PRIMARY_PREFIX_TO_FACULTY: dict[str, str] = {
    "CO": "cse",
    "EE": "ee",
    "ME": "ck",
    "CH": "ch",
    "CI": "xd",
    "IM": "im",
    "AS": "as",
    "EN": "mt",
    "GE": "ge",
    "TR": "gt",
    "MA": "ma",
}

_FRENCH_LANG_CODES = frozenset({"LA1011", "LA1013", "LA1015", "LA1017", "LA3021", "LA3023"})
_DHNB_JP_DETECT_CODES = JP_DHNB_K24_CODES | JP_DHNB_K25_CODES | frozenset({JP_CULTURE_CODE})
_JP_DETECT_CODES = ALL_JAPANESE_LANGUAGE_CODES | frozenset({JP_CULTURE_CODE})

_CLASS_CODE_LEAD_TRACK_RE = re.compile(r"(?:^|[\s_-])(VP|TN|DT|CN|TT|CC|NB)\d")
# Require 0 or 2..3 major letters before the track token so 3-letter CQ major codes like
# CK24CDT01 (C + DT = Cơ điện tử) are never split into a fake CTQT "DT" suffix.
_CLASS_CODE_TAIL_TRACK_RE = re.compile(
    r"(?:^|[\s_-])[A-Z]{2,4}\d{2}(?:[A-Z]{2,3})?(VP|TN|DT|CN|TT|CC|NB)(?:\d+[A-Z]?$|$)"
)
# Known HCMUT standard (CQ) faculty+major class codes whose 2-letter major suffix collides with
# track tokens (CN = Công nghệ / QLCN, TT = Tàu thủy, CDT = Cơ điện tử, KTDT = KT Điện tử).
_CQ_MAJOR_CLASS_COLLISION_RE = re.compile(
    r"(?:^|[\s_-])(?:CH\d{2}CN|CK\d{2}CN|QL\d{2}CN|IM\d{2}CN|GT\d{2}TT|CK\d{2}CDT|ME\d{2}CDT|DD\d{2}KTDT|EE\d{2}KTDT)\d*[A-Z]?(?:$|[\s_-])"
)
# Tail tokens directly after FAC+YY (e.g. DD24DT01) can be either a track code or a CQ major code
# (Điện tử); when the student has explicit L*-only D1 major registrations and no non-CQ markers,
# D1 evidence should win over this ambiguous tail token.
_AMBIGUOUS_TAIL_CLASS_RE = re.compile(
    r"(?:^|[\s_-])[A-Z]{2,3}\d{2}(DT|CN|TT|TN)\d+[A-Z]?(?:$|[\s_-])"
)
_CLASS_TOKEN_TO_TRACK: dict[str, TrackId] = {
    "VP": "PFIEV",
    "TN": "CNTN",
    "DT": "CTQT",
    "CN": "CTQT",
    "TT": "CTTT",
    "CC": "CTTA",
    "NB": "DHNB",
}


def _is_shared_gened_code(code: str) -> bool:
    u = str(code or "").strip().upper()
    if not u:
        return False
    return u.startswith(("SP", "PE", "MI", "SK", "SA", "MT10", "PH10", "LA100", "IM10")) or u in {
        "CH1003",
        "EN1003",
    }


def class_prefix_label(prefix: str) -> str:
    """Return human Vietnamese label for any official or MyBK dynamic class-group prefix."""
    pref = (prefix or "").strip().upper()
    if pref in HCMUT_CLASS_PREFIXES:
        return HCMUT_CLASS_PREFIXES[pref]
    if pref in EXTENDED_CLASS_PREFIX_LABELS:
        return EXTENDED_CLASS_PREFIX_LABELS[pref]
    return f"Nhóm {pref}" if pref else "Tất cả nhóm lớp"


def get_track_prefix_presets() -> list[dict[str, Any]]:
    """Return UI-ready track multi-prefix presets across all 8 HCMUT tracks."""
    tracks_cfg: Mapping[str, Any] = _CFG.get("tracks") or {}
    out: list[dict[str, Any]] = []
    for tid, prefs in TRACK_PREFIX_PRESETS.items():
        t_cfg = tracks_cfg.get(tid) or {}
        short = str(t_cfg.get("short_label") or tid)
        label = str(t_cfg.get("label") or tid)
        out.append(
            {
                "track": tid,
                "short": short,
                "label": label,
                "prefixes": list(prefs),
                "display": f"{short}: {'+'.join(prefs)}",
            }
        )
    return out


def match_student_class_track(student_class: str) -> TrackId | None:
    """Detect HCMUT program track from a student class code (supports MT24KHTN, CC24KHM1, etc.)."""
    cls_u = (student_class or "").strip().upper()
    if not cls_u:
        return None
    if _CQ_MAJOR_CLASS_COLLISION_RE.search(cls_u):
        return None
    m_tail = _CLASS_CODE_TAIL_TRACK_RE.search(cls_u)
    if m_tail:
        return _CLASS_TOKEN_TO_TRACK.get(m_tail.group(1))
    m_lead = _CLASS_CODE_LEAD_TRACK_RE.search(cls_u)
    if m_lead:
        return _CLASS_TOKEN_TO_TRACK.get(m_lead.group(1))
    if re.search(r"NB\d*[A-Z]?$", cls_u):
        return "DHNB"
    return None


def group_matches_prefixes(group: str, allowed_prefixes: Iterable[str]) -> bool:
    """Exact alpha-prefix boundary match so ``L`` matches ``L01`` but never ``LA01``."""
    allowed_cf = tuple(str(p).strip().casefold() for p in allowed_prefixes if str(p).strip())
    if not allowed_cf:
        return True
    g_cf = str(group or "").strip().casefold()
    m_lead = re.match(r"^([a-z]+)", g_cf)
    lead = m_lead.group(1) if m_lead else ""
    for pref in allowed_cf:
        if pref.isalpha():
            if lead == pref:
                return True
        elif g_cf.startswith(pref):
            return True
    return False


def _infer_verified_intake_year(student_class: str = "", program_name: str = "") -> int | None:
    return infer_student_intake_year(student_class=student_class, program_name=program_name)


def summarize_workspace_prefixes(section_groups: Iterable[str]) -> list[dict[str, Any]]:
    """Count all real HCMUT class-group prefixes present in the workspace's open sections."""
    counts: Counter[str] = Counter()
    for grp in section_groups:
        m = re.match(r"^([A-Za-z]{1,4})(?:\d|$|[_/\s-])", str(grp).strip())
        if not m:
            continue
        pref = m.group(1).upper()
        counts[pref] += 1
    return [
        {
            "code": code,
            "label": class_prefix_label(code),
            "official": code in HCMUT_CLASS_PREFIXES,
            "count": cnt,
        }
        for code, cnt in counts.most_common()
    ]


def is_khmt_major(
    *,
    program_name: str = "",
    program_id: str = "",
    major_name: str = "",
    student_class: str = "",
    primary_prefixes: Iterable[str] = (),
) -> bool:
    """Return True iff the student's major is Khoa học Máy tính (KHMT), never KTMT or Môi trường."""
    pid_low = (program_id or "").strip().lower()
    major_f = fold_vi(major_name or "")
    prog_f = fold_vi(program_name or "")
    prog_u = (program_name or "").strip().upper()
    cls_u = (student_class or "").strip().upper()

    if pid_low.startswith("cse__ky_thuat_may_tinh"):
        return False
    if pid_low.startswith("cse__khoa_hoc_may_tinh"):
        return True
    if "7480106" in prog_u:
        return False
    if "7480101" in prog_u:
        return True

    # Strip the CSE faculty title ("Khoa Khoa học và Kỹ thuật Máy tính") before KTMT checks.
    cse_faculty_re = r"khoa\s+hoc\s+(?:va|&)\s+ky\s+thuat\s+may\s+tinh"
    clean_major_f = re.sub(cse_faculty_re, " ", major_f)
    clean_prog_f = re.sub(cse_faculty_re, " ", prog_f)
    clean_tokens = set(re.findall(r"[a-z0-9]+", f"{clean_major_f} {clean_prog_f}"))

    if "ky thuat may tinh" in f"{clean_major_f} {clean_prog_f}" or "ktmt" in clean_tokens:
        return False

    if (
        "khoa hoc may tinh" in clean_major_f
        or "khoa hoc may tinh" in clean_prog_f
        or "khmtdhnb" in clean_prog_f.replace(" ", "")
        or "khmt" in clean_tokens
        or bool(re.search(r"KHM", cls_u))
    ):
        return True

    if not pid_low and not major_f and not prog_f:
        return "CO" in {p.strip().upper() for p in primary_prefixes if p and p.strip()}
    return False


def normalize_section_base_group(group: str) -> str:
    """Normalize section group token (e.g. ``A01_A01`` -> ``A01``, ``a2`` -> ``A02``)."""
    raw = (group or "").strip().upper()
    if not raw:
        return ""
    token = re.split(r"[\s_/-]+", raw, maxsplit=1)[0]
    m = re.fullmatch(r"A0?(\d+)", token)
    if m:
        return f"A{int(m.group(1)):02d}"
    return token


def resolve_dhnb_japanese_groups(
    *,
    allowed_prefixes: Iterable[str],
    detected_prefix: str = "",
    program_name: str = "",
    program_id: str = "",
    major_name: str = "",
    student_class: str = "",
    primary_prefixes: Iterable[str] = (),
) -> dict[str, Any] | None:
    """Resolve HCMUT ĐHNB Japanese course group policy (KHMT: A01-A02; other majors: A03-A04)."""
    prefixes_u = {p.strip().upper() for p in allowed_prefixes if p and p.strip()}
    detected_is_dhnb = (
        (detected_prefix or "").strip().upper() == "A"
        or any(k in fold_vi(program_name or "") for k in ("dhnb", "dinh huong nhat", "nhat ban"))
        or bool(re.search(r"NB\d*$", (student_class or "").strip().upper()))
    )
    if not ("A" in prefixes_u or (not prefixes_u and detected_is_dhnb)):
        return None

    if is_khmt_major(
        program_name=program_name,
        program_id=program_id,
        major_name=major_name,
        student_class=student_class,
        primary_prefixes=primary_prefixes,
    ):
        return {
            "active": True,
            "is_khmt": True,
            "allowed_groups": ("A01", "A02"),
            "cohort_label": "KHMT ĐHNB",
            "reason": "KHMT ĐHNB chỉ đăng ký Tiếng Nhật nhóm A01, A02",
        }
    return {
        "active": True,
        "is_khmt": False,
        "allowed_groups": ("A03", "A04"),
        "cohort_label": "ĐHNB ngoài KHMT",
        "reason": "Các ngành ĐHNB khác chỉ đăng ký Tiếng Nhật nhóm A03, A04",
    }


def section_matches_dhnb_japanese_rule(group: str, allowed_groups: Iterable[str]) -> bool:
    """Return True if a section group conforms to the ĐHNB Japanese group allowlist."""
    base = normalize_section_base_group(group)
    if not base.startswith("A"):
        return True
    return base in {normalize_section_base_group(g) for g in allowed_groups}


def detect_class_prefix_from_progress(
    *,
    registered_d1: Mapping[str, str] | None = None,
    course_codes: Iterable[str] = (),
    course_names: Iterable[str] = (),
    program_name: str = "",
    student_class: str = "",
    faculty_id: str = "",
    section_groups: Iterable[str] = (),
    fallback_prefix: str = "",
) -> dict[str, Any]:
    """Unified multi-signal HCMUT track & class-prefix detection (supports multi-prefix tracks).

    Never blindly defaults to 'A'; separates CTQT NUT Japanese (`LA1021..LA3017`) from ĐHNB (`A`),
    matches full class codes like `MT24KHTN`/`CC24KHM1`, avoids misclassifying 'Cử nhân' as `CN`,
    and recommends track-aligned multi-prefix sets when present in open sections.
    """
    open_counts: Counter[str] = Counter()
    for grp in section_groups:
        m = re.match(r"^([A-Za-z]{1,4})(?:\d|$|[_/\s-])", str(grp).strip())
        if m:
            open_counts[m.group(1).upper()] += 1

    d1_counts: Counter[str] = Counter()
    for grp in (registered_d1 or {}).values():
        m = re.match(r"^([A-Za-z]{1,4})(?:\d|$|[_/\s-])", str(grp).strip())
        if m:
            d1_counts[m.group(1).upper()] += 1

    folded_prog = fold_vi(program_name or "")
    upper_cls = (student_class or "").strip().upper()
    upper_codes = {str(c).strip().upper() for c in course_codes if str(c).strip()}
    folded_names = " ".join(fold_vi(str(n)) for n in course_names if n)
    fac_low = (faculty_id or "").strip().lower()
    fb_pref = (fallback_prefix or "").strip().upper()

    cls_track = match_student_class_track(upper_cls)
    has_cntn_d3 = any(is_cntn_d3_code(c) for c in upper_codes)
    has_ctqt_nut_jp = bool(upper_codes & JP_CTQT_NUT_ALL_CODES)
    has_dhnb_jp = bool(upper_codes & _DHNB_JP_DETECT_CODES)
    has_jp_title = (
        "tieng nhat" in folded_names
        or "van hoa nhat" in folded_names
        or bool(re.search(r"\bjapanese\b", folded_names))
    )
    has_french = bool(upper_codes & _FRENCH_LANG_CODES) or any(
        k in folded_names for k in ("phap van", "tieng phap")
    )

    def _prefix_to_track(pref_code: str) -> TrackId | None:
        if pref_code == "VP":
            return "PFIEV"
        if pref_code == "TN":
            return "CNTN"
        if pref_code in {"CN", "DT", "DTQ"}:
            return "CTQT"
        if pref_code == "A":
            return "DHNB"
        if pref_code == "TT":
            return "CTTT"
        if pref_code in {"CC", "CCQ"}:
            return "CTTA"
        if pref_code == "K":
            return "SN"
        if pref_code == "L":
            return "CQ"
        return None

    # Resolve canonical track from student identity signals first (never demote a multi-prefix
    # track like CNTN/CTTT/CTQT/SN simply because Đợt 1 happened to register gen-ed L or CC!).
    # Mirror resolve_student_track_profile: when explicit L*-only D1 major registrations exist
    # alongside an uncorroborated ambiguous 2-letter class tail (e.g. MT24TN01 / DD24DT01),
    # do not let the class tail override CQ enrollment.
    d1_keys_all = [str(k).strip().upper() for k in (registered_d1 or {}) if str(k).strip()]
    if (
        cls_track is not None
        and d1_counts
        and set(d1_counts) == {"L"}
        and any(not _is_shared_gened_code(k) for k in d1_keys_all)
        and _AMBIGUOUS_TAIL_CLASS_RE.search(upper_cls)
    ):
        cls_track = None

    identity_track: TrackId | None = None
    identity_prefix = "L"
    identity_confidence = 78
    identity_reason = "Chương trình tiêu chuẩn / Đại trà HCMUT → nhóm lớp L"

    if (
        fac_low == "vp"
        or cls_track == "PFIEV"
        or any(k in folded_prog for k in ("viet phap", "pfiev", "_vp_"))
        or has_french
    ):
        identity_track = "PFIEV"
        identity_prefix = "VP"
        identity_confidence = 94
        identity_reason = "Chương trình Kỹ sư chất lượng cao Việt - Pháp (PFIEV) → nhóm lớp VP"
    elif (
        has_cntn_d3
        or cls_track == "CNTN"
        or any(k in folded_prog for k in ("tai nang", "kstn", "cntn", "_tn_"))
    ):
        identity_track = "CNTN"
        identity_prefix = "TN"
        identity_confidence = 92
        identity_reason = "Chương trình Kỹ sư Tài năng (CNTN / KSTN) → nhóm lớp TN + L"
    elif (
        has_ctqt_nut_jp
        or cls_track == "CTQT"
        or any(
            k in folded_prog
            for k in ("chuyen tiep quoc te", "ctqt", "dao tao quoc te", "nagaoka", "_dt_", "_cn_")
        )
    ):
        identity_track = "CTQT"
        if "_cn_" in folded_prog or (upper_cls and re.search(r"CN\d", upper_cls)):
            identity_prefix = "CN"
        else:
            identity_prefix = "DT"
        identity_confidence = 90
        identity_reason = (
            "Chương trình Chuyển tiếp / Đào tạo Quốc tế (CTQT) → nhóm lớp CN + DT + CC"
        )
    elif (
        cls_track == "DHNB"
        or has_dhnb_jp
        or has_jp_title
        or any(k in folded_prog for k in ("dhnb", "dinh huong nhat", "nhat ban"))
    ):
        identity_track = "DHNB"
        identity_prefix = "A"
        identity_confidence = 94
        identity_reason = "Phát hiện học phần Tiếng Nhật / Văn hóa Nhật hoặc hệ ĐHNB → nhóm lớp A"
    elif (
        fac_low == "tt"
        or cls_track == "CTTT"
        or any(k in folded_prog for k in ("tien tien", "cttt", "_tt_"))
    ):
        identity_track = "CTTT"
        identity_prefix = "TT"
        identity_confidence = 92
        identity_reason = "Chương trình Tiên tiến (CTTT) → nhóm lớp TT + CC"
    elif cls_track == "CTTA" or any(
        k in folded_prog
        for k in (
            "chat luong cao",
            "clc",
            "oisp",
            "giang day bang tieng anh",
            "ctta",
            "_cc_",
            "dh_cc",
        )
    ):
        identity_track = "CTTA"
        identity_prefix = "CC"
        identity_confidence = 90
        identity_reason = "Chương trình Giảng dạy bằng Tiếng Anh / CLC (OISP) → nhóm lớp CC"
    elif any(k in folded_prog for k in ("song nganh", "_sn_")):
        identity_track = "SN"
        identity_prefix = "L"
        identity_confidence = 88
        identity_reason = "Chương trình Song ngành (SN) → nhóm lớp L + K"

    track: TrackId = "CQ"
    prefix = "L"
    confidence = 78
    reason = identity_reason
    custom_unmapped_prefix = False

    if d1_counts:
        top_d1, top_cnt = d1_counts.most_common(1)[0]
        total_d1 = sum(d1_counts.values())
        prefix = top_d1
        confidence = 96 if top_cnt == total_d1 else 88
        reason = (
            f"Phát hiện trực tiếp từ {top_cnt}/{total_d1} môn đã đăng ký Đợt 1 (nhóm {top_d1}*)"
        )
        d1_track = _prefix_to_track(top_d1)
        if top_d1 in {"VP", "TN", "CN", "DT", "DTQ", "A", "TT", "K"} and d1_track is not None:
            track = d1_track
        elif top_d1 in {"CC", "CCQ"}:
            # Preserve CTTT / CTQT when D1 happened to register shared OISP CC courses
            track = identity_track if identity_track in {"CTTT", "CTQT"} else "CTTA"
        elif top_d1 == "L":
            # Preserve CNTN / SN always, and preserve strongly established non-CQ tracks
            # (PFIEV / DHNB / CTTT / CTQT / CTTA) when D1 only contains shared gen-ed L courses
            # (e.g. SP1031 L01) rather than CQ major courses.
            d1_keys = [str(k).strip().upper() for k in (registered_d1 or {}) if str(k).strip()]
            d1_all_gened = bool(d1_keys) and all(_is_shared_gened_code(k) for k in d1_keys)
            if identity_track in {"CNTN", "SN"}:
                track = identity_track
            elif (
                identity_track is not None
                and identity_track != "CQ"
                and d1_all_gened
                and not (cls_track == identity_track and _AMBIGUOUS_TAIL_CLASS_RE.search(upper_cls))
            ):
                track = identity_track
                prefix = identity_prefix
                confidence = identity_confidence
                reason = identity_reason
            else:
                track = "CQ"
        else:
            track = identity_track or "CQ"
            custom_unmapped_prefix = identity_track is None
    elif identity_track is not None:
        track = identity_track
        prefix = identity_prefix
        confidence = identity_confidence
        reason = identity_reason
    elif fb_pref and re.fullmatch(r"[A-Z]{1,4}", fb_pref):
        prefix = fb_pref
        fb_track = _prefix_to_track(fb_pref)
        if fb_track is not None:
            track = fb_track
        else:
            track = "CQ"
            custom_unmapped_prefix = True
        confidence = 82
        reason = f"Nhận diện từ nhóm lớp Thời khóa biểu hiện hành ({fb_pref}*)"

    if custom_unmapped_prefix:
        track_preset = [prefix]
    else:
        track_preset = list(TRACK_PREFIX_PRESETS.get(track, (prefix,)))
        if prefix not in track_preset:
            track_preset.insert(0, prefix)

    if open_counts:
        available = open_counts.get(prefix, 0) > 0
        # For multi-prefix tracks (CNTN: TN+L, CTTT: TT+CC, CTQT: CN+DT+CC, SN: L+K),
        # keep every preset prefix that actually has open sections in this workspace.
        open_preset = [p for p in track_preset if open_counts.get(p, 0) > 0]
        if available:
            recommended_prefixes = open_preset or [prefix]
        elif open_preset:
            recommended_prefixes = open_preset
        else:
            top_open, top_open_cnt = open_counts.most_common(1)[0]
            total_open = sum(open_counts.values())
            if len(open_counts) == 1 or (top_open_cnt / total_open >= 0.70):
                recommended_prefixes = [top_open]
            else:
                recommended_prefixes = []
    else:
        available = False
        recommended_prefixes = []

    return {
        "prefix": prefix,
        "track": track,
        "track_prefixes": track_preset,
        "label": class_prefix_label(prefix),
        "confidence_pct": confidence,
        "reason": reason,
        "available_in_sections": available,
        "recommended_prefixes": recommended_prefixes,
    }


def _infer_edition_year(text: str) -> int | None:
    m = re.search(r"(201\d|202\d)", text or "")
    return int(m.group(1)) if m else None


def _infer_faculty_short_id(
    *,
    faculty_id: str = "",
    program_id: str = "",
    faculty_name: str = "",
    program_name: str = "",
    primary_prefixes: Iterable[str] = (),
) -> str:
    raw_fid = (faculty_id or "").strip().lower()
    if re.fullmatch(r"[a-z]{2,4}", raw_fid):
        return raw_fid
    pid = (program_id or "").strip().lower()
    if "__" in pid:
        head = pid.split("__", 1)[0].strip()
        if re.fullmatch(r"[a-z]{2,4}", head):
            return head
    slug = fold_vi(f"{faculty_name} {program_name}")
    if "viet phap" in slug or "pfiev" in slug:
        return "vp"
    if "tien tien" in slug or "cttt" in slug:
        return "tt"
    if "hoa hoc" in slug or "thuc pham" in slug or "sinh hoc" in slug:
        return "ch"
    if "co khi" in slug or "det may" in slug or "co dien tu" in slug:
        return "ck"
    if "dien" in slug or "vi mach" in slug or "tu dong hoa" in slug:
        return "ee"
    if "xay dung" in slug or "kien truc" in slug:
        return "xd"
    if "giao thong" in slug or "hang khong" in slug or "tau thuy" in slug or "o to" in slug:
        return "gt"
    if "vat lieu" in slug:
        return "ma"
    if "moi truong" in slug or "tai nguyen" in slug:
        return "mt"
    if "dia chat" in slug or "dau khi" in slug:
        return "ge"
    if "khoa hoc ung dung" in slug or "co ky thuat" in slug or "vat ly ky thuat" in slug:
        return "as"
    if "quan ly cong nghiep" in slug or "qlcn" in slug or "logistics" in slug:
        return "im"
    if "may tinh" in slug or "khmt" in slug or "ktmt" in slug:
        return "cse"
    for p in primary_prefixes:
        pu = str(p).strip().upper()
        if pu in _PRIMARY_PREFIX_TO_FACULTY:
            return _PRIMARY_PREFIX_TO_FACULTY[pu]
    return ""


@dataclass(frozen=True, slots=True)
class StudentTrackProfile:
    """Resolved HCMUT program track, cohort band, and applicable zero-credit policy profile."""

    track: TrackId
    track_label: str
    track_short: str
    cohort_year: int | None
    cohort_band: CohortBand
    is_oisp: bool
    faculty_id: str
    is_lab_faculty: bool
    expected_pe_prefix: str
    sk_quota: int
    sk_max_per_term: int
    sk_yearly_milestones: tuple[tuple[int, int], ...]
    requires_sp_oisp: bool
    requires_cntn_d3: bool
    requires_jp_lang: bool
    requires_jp_culture: bool
    jp_curriculum_variant: str  # dhnb_k24 | dhnb_k25 | ctqt_nut_ee | none
    exit_lang_code: str
    exit_lang_codes: tuple[str, ...]
    exit_lang_label: str
    academic_year: int
    mos_required: bool
    cnttcb_required: bool
    k24_gened_gates_applicable: bool
    confidence_note: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "track": self.track,
            "track_label": self.track_label,
            "track_short": self.track_short,
            "cohort_year": self.cohort_year,
            "cohort_band": self.cohort_band,
            "is_oisp": self.is_oisp,
            "faculty_id": self.faculty_id,
            "is_lab_faculty": self.is_lab_faculty,
            "expected_pe_prefix": self.expected_pe_prefix,
            "sk_quota": self.sk_quota,
            "sk_max_per_term": self.sk_max_per_term,
            "sk_yearly_milestones": {str(y): req for y, req in self.sk_yearly_milestones},
            "requires_sp_oisp": self.requires_sp_oisp,
            "requires_cntn_d3": self.requires_cntn_d3,
            "requires_jp_lang": self.requires_jp_lang,
            "requires_jp_culture": self.requires_jp_culture,
            "jp_curriculum_variant": self.jp_curriculum_variant,
            "exit_lang_code": self.exit_lang_code,
            "exit_lang_codes": list(self.exit_lang_codes),
            "exit_lang_label": self.exit_lang_label,
            "academic_year": self.academic_year,
            "mos_required": self.mos_required,
            "cnttcb_required": self.cnttcb_required,
            "k24_gened_gates_applicable": self.k24_gened_gates_applicable,
            "confidence_note": self.confidence_note,
        }


def _extract_d1_prefixes(registered_d1: Mapping[str, str] | None) -> set[str]:
    prefixes: set[str] = set()
    for grp in (registered_d1 or {}).values():
        m = re.match(r"^([A-Za-z]+)", str(grp).strip())
        if m:
            prefixes.add(m.group(1).upper())
    return prefixes


def _resolve_effective_class_track(
    upper_cls: str,
    registered_d1: Mapping[str, str] | None,
    d1_prefixes: set[str],
) -> tuple[TrackId | None, bool]:
    cls_track = match_student_class_track(upper_cls)
    explicit_cq_d1 = "L" in d1_prefixes and not (d1_prefixes - {"L"})
    # When a student has explicit L*-only D1 major registrations and a class code with an ambiguous
    # 2-letter major/track tail (e.g. DD24DT01 = Điện - Điện tử CQ vs CTQT), do not let the
    # uncorroborated class tail override explicit CQ L* enrollment.
    d1_major_cq = explicit_cq_d1 and any(
        not _is_shared_gened_code(str(k)) for k in (registered_d1 or {})
    )
    if cls_track is not None and d1_major_cq and _AMBIGUOUS_TAIL_CLASS_RE.search(upper_cls):
        cls_track = None
    return cls_track, explicit_cq_d1


def _fallback_track_from_allowed_prefixes(allow_u: set[str]) -> tuple[TrackId, str]:
    """Infer track from transient ``allowed_prefixes`` filter only when no student identity exists."""
    if "VP" in allow_u:
        return "PFIEV", "Nhận diện hệ Việt - Pháp (PFIEV / VP)"
    if "TN" in allow_u:
        return "CNTN", "Nhận diện hệ Kỹ sư Tài năng (CNTN / D.3)"
    if {"CN", "DT", "DTQ"} & allow_u:
        return "CTQT", "Nhận diện hệ Chuyển tiếp Quốc tế (CTQT)"
    if "A" in allow_u:
        return "DHNB", "Nhận diện hệ Định hướng Nhật Bản (ĐHNB / nhóm A)"
    if "TT" in allow_u:
        return "CTTT", "Nhận diện Chương trình Tiên tiến (CTTT / TT)"
    if allow_u <= {"CC", "CCQ"}:
        return "CTTA", "Nhận diện hệ Giảng dạy bằng Tiếng Anh / CLC (CTTA / CC)"
    if "K" in allow_u:
        return "SN", "Nhận diện hệ Song ngành / Đặc thù (SN)"
    return "CQ", "Hệ Tiêu chuẩn / Đại trà (CQ / L)"


def _resolve_track_from_signals(
    *,
    eff_fid: str,
    cls_track: TrackId | None,
    explicit_cq_d1: bool,
    folded_prog: str,
    upper_prog: str,
    folded_names: str,
    upper_cls: str,
    pref_u: str,
    d1_prefixes: set[str],
    allow_u: set[str],
    has_cntn_d3: bool,
    has_ctqt_nut_jp: bool,
    has_dhnb_jp: bool,
    has_french: bool,
) -> tuple[TrackId, str]:
    """Resolve canonical track (enrolled identity signals first; transient filter only as fallback)."""
    if (
        eff_fid == "vp"
        or cls_track == "PFIEV"
        or any(k in folded_prog for k in ("pfiev", "viet phap", "_vp_"))
        or "_VP_" in upper_prog
        or "VP" in d1_prefixes
        or pref_u == "VP"
        or (has_french and not explicit_cq_d1 and pref_u != "L")
    ):
        return "PFIEV", "Nhận diện hệ Việt - Pháp (PFIEV / VP)"

    if (
        has_cntn_d3
        or cls_track == "CNTN"
        or any(k in folded_prog for k in ("tai nang", "kstn", "cntn", "_tn_"))
        or "_TN_" in upper_prog
        or "TN" in d1_prefixes
        or pref_u == "TN"
    ):
        return "CNTN", "Nhận diện hệ Kỹ sư Tài năng (CNTN / D.3)"

    if (
        has_ctqt_nut_jp
        or cls_track == "CTQT"
        or any(
            k in folded_prog
            for k in ("chuyen tiep quoc te", "ctqt", "dao tao quoc te", "nagaoka", "_dt_", "_cn_")
        )
        or bool({"CN", "DT", "DTQ"} & d1_prefixes)
        or pref_u in {"CN", "DT", "DTQ"}
    ):
        return "CTQT", "Nhận diện hệ Chuyển tiếp Quốc tế (CTQT)"

    has_dhnb_course_cue = (
        has_dhnb_jp
        or "tieng nhat" in folded_names
        or "van hoa nhat" in folded_names
        or bool(re.search(r"\bjapanese\b", folded_names))
    )
    if (
        cls_track == "DHNB"
        or any(k in folded_prog for k in ("dhnb", "dinh huong nhat", "nhat ban"))
        or "A" in d1_prefixes
        or (has_dhnb_course_cue and not explicit_cq_d1 and pref_u != "L")
    ):
        return "DHNB", "Nhận diện hệ Định hướng Nhật Bản (ĐHNB / nhóm A)"

    if (
        eff_fid == "tt"
        or cls_track == "CTTT"
        or any(k in folded_prog for k in ("tien tien", "cttt", "_tt_"))
        or "_TT_" in upper_prog
        or "TT" in d1_prefixes
        or pref_u == "TT"
    ):
        return "CTTT", "Nhận diện Chương trình Tiên tiến (CTTT / TT)"

    if (
        cls_track == "CTTA"
        or any(
            k in folded_prog
            for k in (
                "giang day bang tieng anh",
                "ctta",
                "chat luong cao",
                "clc",
                "oisp",
                "_cc_",
                "dh_cc",
            )
        )
        or "_CC_" in upper_prog
        or bool({"CC", "CCQ"} & d1_prefixes)
        or pref_u in {"CC", "CCQ"}
    ):
        return "CTTA", "Nhận diện hệ Giảng dạy bằng Tiếng Anh / CLC (CTTA / CC)"

    if any(k in folded_prog for k in ("song nganh", "_sn_")) or "K" in d1_prefixes or pref_u == "K":
        return "SN", "Nhận diện hệ Song ngành / Đặc thù (SN)"

    if not upper_cls and not d1_prefixes and pref_u not in {"L", "K"} and allow_u:
        return _fallback_track_from_allowed_prefixes(allow_u)

    return "CQ", "Hệ Tiêu chuẩn / Đại trà (CQ / L)"


def _resolve_cohort_year_and_band(
    *,
    student_class: str,
    program_name: str,
    program_id: str,
    cohort_year: int | None,
    has_sk_codes: bool,
    has_sp_oisp_codes: bool,
    has_jp_k25_codes: bool,
    has_jp_k24_codes: bool,
) -> tuple[int | None, CohortBand]:
    """Resolve cohort year (verified intake > explicit cohort_year > program edition) and band."""
    verified_intake = _infer_verified_intake_year(student_class, program_name)
    resolved_cohort: int | None = None
    if verified_intake is not None:
        resolved_cohort = verified_intake
    elif cohort_year is not None and 2015 <= int(cohort_year) <= 2035:
        resolved_cohort = int(cohort_year)
    else:
        ed = _infer_edition_year(program_name) or _infer_edition_year(program_id)
        if ed is not None and 2015 <= ed <= 2035:
            resolved_cohort = ed

    if resolved_cohort is not None:
        return resolved_cohort, ("k25_plus" if resolved_cohort >= 2025 else "k24_or_earlier")
    if has_sk_codes or has_jp_k25_codes:
        return None, "k25_plus"
    if has_sp_oisp_codes or has_jp_k24_codes:
        return None, "k24_or_earlier"
    return None, "unknown"


def _resolve_sk_policy(
    t_cfg: Mapping[str, Any],
    *,
    cohort_band: CohortBand,
    is_oisp: bool,
    has_sk_codes: bool,
) -> tuple[int, int, tuple[tuple[int, int], ...]]:
    """Resolve K25+ supplementary skills (SK) quota, term cap, and yearly milestones."""
    if cohort_band != "k25_plus" and not has_sk_codes:
        return 0, 1, ()
    sk_quota = int(t_cfg.get("sk_k25_quota") or (4 if is_oisp else 1))
    sk_max_per_term = int(t_cfg.get("sk_k25_max_per_term") or (2 if is_oisp else 1))
    raw_ms: Mapping[str, Any] = t_cfg.get("sk_k25_yearly_milestones") or {}
    sk_yearly_milestones = tuple(sorted((int(y), int(req)) for y, req in raw_ms.items()))
    return sk_quota, sk_max_per_term, sk_yearly_milestones


def _resolve_jp_policy(
    *,
    track: TrackId,
    cohort_band: CohortBand,
    upper_codes: set[str],
    folded_prog: str,
    has_ctqt_nut_jp: bool,
    has_jp_k25_codes: bool,
    has_jp_k24_codes: bool,
) -> tuple[bool, bool, str]:
    """Resolve Japanese language requirement, SP1043 culture requirement, and curriculum variant."""
    if track == "DHNB":
        jp_variant = (
            "dhnb_k25"
            if (cohort_band == "k25_plus" or (has_jp_k25_codes and not has_jp_k24_codes))
            else "dhnb_k24"
        )
        return True, True, jp_variant
    if track == "CTQT" and (
        has_ctqt_nut_jp
        or JP_CULTURE_CODE in upper_codes
        or any(k in folded_prog for k in ("nhat ban", "tieng nhat", "nagaoka", "japan"))
        or bool(re.search(r"\bnut\b", folded_prog))
    ):
        return True, True, "ctqt_nut_ee"
    return False, False, "none"


def _resolve_exit_language(
    track: TrackId,
    t_cfg: Mapping[str, Any],
    jp_variant: str,
) -> tuple[str, tuple[str, ...], str]:
    """Resolve track exit-language certificate code(s) and display label."""
    if track == "CTQT" and jp_variant == "ctqt_nut_ee":
        return "JPN_GC", ("JPN_GC",), "Chuẩn đầu ra Tiếng Nhật CTQT (JPN_GC / ENG_GE_2)"
    raw_exit_codes = t_cfg.get("exit_lang_codes")
    if isinstance(raw_exit_codes, (list, tuple)) and raw_exit_codes:
        exit_lang_codes = tuple(str(c).strip().upper() for c in raw_exit_codes if str(c).strip())
    else:
        exit_lang_codes = (str(t_cfg.get("exit_lang_code") or "ENG_GC_600").strip().upper(),)
    exit_lang_code = str(t_cfg.get("exit_lang_code") or " + ".join(exit_lang_codes))
    exit_lang_label = str(t_cfg.get("exit_lang_label") or "Chuẩn đầu ra Ngoại ngữ")
    return exit_lang_code, exit_lang_codes, exit_lang_label


def _resolve_academic_year(
    target_semester: int,
    projected_tctl: int | None,
    *,
    track: TrackId = "CQ",
    total_terms: int | None = None,
) -> int:
    """Resolve academic year (1..max_year) from ``target_semester`` and optional ``projected_tctl``."""
    max_year = (
        max(4, min(6, (int(total_terms) + 1) // 2))
        if total_terms is not None
        else (5 if track in {"PFIEV", "SN"} else 4)
    )
    sem_year = max(1, min(max_year, (max(1, int(target_semester)) + 1) // 2))
    if projected_tctl is None:
        return sem_year
    if max_year >= 5 and projected_tctl >= 120:
        tctl_year = 5
    elif projected_tctl >= 85:
        tctl_year = 4
    elif projected_tctl >= 55:
        tctl_year = 3
    elif projected_tctl >= 28:
        tctl_year = 2
    else:
        tctl_year = 1
    return max(sem_year, tctl_year) if target_semester <= 1 else sem_year


def _format_cohort_note(resolved_cohort: int | None, cohort_band: CohortBand) -> str:
    if resolved_cohort is not None:
        return f"K{str(resolved_cohort)[-2:]}"
    if cohort_band == "k25_plus":
        return "K25+"
    if cohort_band == "k24_or_earlier":
        return "K≤24"
    return "chưa rõ khóa"


def resolve_student_track_profile(
    *,
    program_name: str = "",
    program_id: str = "",
    program_code: str = "",
    faculty_id: str = "",
    faculty_name: str = "",
    student_class: str = "",
    detected_prefix: str = "",
    allowed_prefixes: Iterable[str] = (),
    cohort_year: int | None = None,
    course_codes: Iterable[str] = (),
    course_names: Iterable[str] = (),
    registered_d1: Mapping[str, str] | None = None,
    target_semester: int = 4,
    projected_tctl: int | None = None,
    primary_prefixes: Iterable[str] = (),
    total_terms: int | None = None,
) -> StudentTrackProfile:
    """Resolve canonical HCMUT program track (`CQ..SN`) and cohort band (`k25_plus` vs `k24_or_earlier`)."""
    tracks_cfg: Mapping[str, Any] = _CFG.get("tracks") or {}

    upper_codes = {str(c).strip().upper() for c in course_codes if str(c).strip()}
    folded_names = " ".join(fold_vi(str(n)) for n in course_names if n)
    folded_prog = fold_vi(f"{program_name} {program_id} {program_code}")
    upper_prog = f"{program_name} {program_id} {program_code}".upper()
    upper_cls = (student_class or "").strip().upper()
    pref_u = (detected_prefix or "").strip().upper()
    allow_u = {str(p).strip().upper() for p in allowed_prefixes if str(p).strip()}

    d1_prefixes = _extract_d1_prefixes(registered_d1)
    eff_fid = _infer_faculty_short_id(
        faculty_id=faculty_id,
        program_id=program_id,
        faculty_name=faculty_name,
        program_name=program_name,
        primary_prefixes=primary_prefixes,
    )

    has_cntn_d3 = any(is_cntn_d3_code(c) for c in upper_codes)
    has_ctqt_nut_jp = bool(upper_codes & JP_CTQT_NUT_ALL_CODES)
    has_dhnb_jp = bool(upper_codes & (JP_DHNB_K24_CODES | JP_DHNB_K25_CODES | {JP_CULTURE_CODE}))
    has_french = bool(upper_codes & _FRENCH_LANG_CODES) or any(
        k in folded_names for k in ("phap van", "tieng phap")
    )
    cls_track, explicit_cq_d1 = _resolve_effective_class_track(
        upper_cls, registered_d1, d1_prefixes
    )

    track, reason = _resolve_track_from_signals(
        eff_fid=eff_fid,
        cls_track=cls_track,
        explicit_cq_d1=explicit_cq_d1,
        folded_prog=folded_prog,
        upper_prog=upper_prog,
        folded_names=folded_names,
        upper_cls=upper_cls,
        pref_u=pref_u,
        d1_prefixes=d1_prefixes,
        allow_u=allow_u,
        has_cntn_d3=has_cntn_d3,
        has_ctqt_nut_jp=has_ctqt_nut_jp,
        has_dhnb_jp=has_dhnb_jp,
        has_french=has_french,
    )

    has_sk_codes = bool(upper_codes & SK_SUPPLEMENTARY_CODES) or any(
        c.startswith("SK") for c in upper_codes
    )
    has_sp_oisp_codes = bool(upper_codes & (OISP_SOCIAL_SKILL_CODES | {OISP_SOFT_SKILL_CODE}))
    has_jp_k25_codes = bool(upper_codes & JP_DHNB_K25_CODES)
    has_jp_k24_codes = bool(upper_codes & JP_DHNB_K24_CODES)

    resolved_cohort, cohort_band = _resolve_cohort_year_and_band(
        student_class=student_class,
        program_name=program_name,
        program_id=program_id,
        cohort_year=cohort_year,
        has_sk_codes=has_sk_codes,
        has_sp_oisp_codes=has_sp_oisp_codes,
        has_jp_k25_codes=has_jp_k25_codes,
        has_jp_k24_codes=has_jp_k24_codes,
    )

    t_cfg: Mapping[str, Any] = tracks_cfg.get(track) or tracks_cfg.get("CQ") or {}
    is_oisp = bool(t_cfg.get("is_oisp", False))
    sk_quota, sk_max_per_term, sk_yearly_milestones = _resolve_sk_policy(
        t_cfg,
        cohort_band=cohort_band,
        is_oisp=is_oisp,
        has_sk_codes=has_sk_codes,
    )
    requires_sp_oisp = bool(
        (is_oisp and cohort_band == "k24_or_earlier")
        or (is_oisp and cohort_band == "unknown" and not has_sk_codes)
        or (has_sp_oisp_codes and cohort_band != "k25_plus")
    )
    requires_jp_lang, requires_jp_culture, jp_variant = _resolve_jp_policy(
        track=track,
        cohort_band=cohort_band,
        upper_codes=upper_codes,
        folded_prog=folded_prog,
        has_ctqt_nut_jp=has_ctqt_nut_jp,
        has_jp_k25_codes=has_jp_k25_codes,
        has_jp_k24_codes=has_jp_k24_codes,
    )
    exit_lang_code, exit_lang_codes, exit_lang_label = _resolve_exit_language(
        track, t_cfg, jp_variant
    )
    academic_year = _resolve_academic_year(
        target_semester, projected_tctl, track=track, total_terms=total_terms
    )

    mos_min = t_cfg.get("mos_min_cohort")
    mos_required = bool(
        mos_min is not None and (resolved_cohort is None or resolved_cohort >= int(mos_min))
    )
    cnttcb_required = bool(resolved_cohort is None or resolved_cohort >= 2021)
    k24_gened_gates_applicable = bool(resolved_cohort is not None and resolved_cohort >= 2024)
    cohort_txt = _format_cohort_note(resolved_cohort, cohort_band)

    return StudentTrackProfile(
        track=track,
        track_label=str(t_cfg.get("label") or track),
        track_short=str(t_cfg.get("short_label") or track),
        cohort_year=resolved_cohort,
        cohort_band=cohort_band,
        is_oisp=is_oisp,
        faculty_id=eff_fid,
        is_lab_faculty=eff_fid in LAB_SAFETY_FACULTIES,
        expected_pe_prefix=str(t_cfg.get("pe_prefix") or "L"),
        sk_quota=sk_quota,
        sk_max_per_term=sk_max_per_term,
        sk_yearly_milestones=sk_yearly_milestones,
        requires_sp_oisp=requires_sp_oisp,
        requires_cntn_d3=(track == "CNTN"),
        requires_jp_lang=requires_jp_lang,
        requires_jp_culture=requires_jp_culture,
        jp_curriculum_variant=jp_variant,
        exit_lang_code=exit_lang_code,
        exit_lang_codes=exit_lang_codes,
        exit_lang_label=exit_lang_label,
        academic_year=academic_year,
        mos_required=mos_required,
        cnttcb_required=cnttcb_required,
        k24_gened_gates_applicable=k24_gened_gates_applicable,
        confidence_note=f"{reason} · {cohort_txt}",
    )

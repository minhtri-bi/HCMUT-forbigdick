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
from pathlib import Path
from typing import Any, Literal
from unicodedata import combining, normalize

FocusTrack = Literal["data", "ai", "se", "security", "cs", "no_specialty", "all"]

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
        ("light", "data", "se", "cs", "ai"),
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
        ("data", "ai", "retake"),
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


@dataclass(frozen=True, slots=True)
class CourseAssessment:
    code: str
    workload: int  # 1 (Rất nhẹ) .. 5 (Rất nặng / hổng nền)
    workload_label: str
    reason: str
    is_project: bool
    is_retake: bool
    is_unmet_kn_specialty: bool
    is_political_skip: bool
    specialty_groups: tuple[str, ...]
    focus_tags: tuple[str, ...]


_WORKLOAD_LABELS = {
    1: "Rất nhẹ",
    2: "Nhẹ–vừa",
    3: "Vừa sức",
    4: "Khá nặng",
    5: "Rất nặng / hổng nền",
}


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
) -> CourseAssessment:
    """Assess course difficulty, project status, KN risks, and specialty focus tags."""
    upper = code.upper()
    spec_groups = tuple(sorted(g for g in groups if g.startswith("F.")))
    project = is_project_course(upper, name, credits, groups)

    # Detect political theory jump-ahead vs concurrent study.
    pol_skip = False
    if upper in POLITICAL_CHAIN:
        prev = POLITICAL_CHAIN[upper]
        # Taking SP1035 alongside SP1033 (concurrent in D1) is normal; jumping over a missing
        # non-active prerequisite (like SP1037 without SP1039) is flagged as political_skip.
        if prev not in earned_codes and prev not in active_or_d1_codes:
            pol_skip = True

    unmet_kn_spec = bool(unmet_kn_codes) and (bool(spec_groups) or upper.startswith(("CO3", "CO4")))

    if upper in _CURATED_COURSE_META:
        base_w, tags, reason = _CURATED_COURSE_META[upper]
        if is_retake:
            base_w = min(base_w, 2)
            reason = (
                f"Học cải thiện ({credits}TC) — đã học rồi nên nhẹ đầu hơn môn mới & kéo GPA mạnh"
            )
        elif unmet_kn_spec:
            base_w = max(base_w, 5)
            reason = f"Chưa học môn khuyến nghị ({', '.join(unmet_kn_codes)}) — rủi ro hổng nền"
    else:
        # Generic HCMUT fallback heuristic for any other department/major.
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

        if is_retake:
            base_w = 2
            tags_list.append("retake")
            reason = f"Học cải thiện ({credits}TC) — nhẹ hơn môn chuyên ngành mới, tăng GPA"
        elif upper.startswith(("SP", "IM")) or is_management_b23(upper, groups):
            base_w = 1
            tags_list.append("light")
            reason = "Môn đại cương / quản lý — tải nhẹ, cân bằng tốt với môn lập trình"
        elif re.fullmatch(r"[A-Z]{2}4\d{3}", upper):
            base_w = 4
            reason = "Môn chuyên ngành nâng cao năm 4"
        elif re.fullmatch(r"[A-Z]{2}3\d{3}", upper):
            base_w = 3
            reason = "Môn chuyên ngành năm 3"
        else:
            base_w = 3 if credits >= 3 else 2
            reason = "Môn cơ sở / đại cương"

        if unmet_kn_spec:
            base_w = min(5, base_w + 2)
            reason = f"Thiếu môn khuyến nghị ({', '.join(unmet_kn_codes)}) — rủi ro hổng nền"
        tags = tuple(dict.fromkeys(tags_list))

    return CourseAssessment(
        code=upper,
        workload=base_w,
        workload_label=_WORKLOAD_LABELS[base_w],
        reason=reason,
        is_project=project,
        is_retake=is_retake,
        is_unmet_kn_specialty=unmet_kn_spec,
        is_political_skip=pol_skip,
        specialty_groups=spec_groups,
        focus_tags=tags,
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


def load_local_khmt_enrichment(root: Path) -> dict[str, dict[str, Any]]:
    """Load local 2024_MT_KHMT catalog enrichment (groups + rules) if present."""
    pkg_root = Path(__file__).resolve().parents[2]
    candidates = [
        root / "data" / "cache" / "catalog.review.json",
        pkg_root / "data" / "cache" / "catalog.review.json",
        root.parent / "hcmut-dkmh-planner-dev" / "data" / "cache" / "catalog.review.json",
        pkg_root.parent / "hcmut-dkmh-planner-dev" / "data" / "cache" / "catalog.review.json",
    ]
    cat_path = next((p for p in candidates if p.exists()), None)
    if cat_path is None:
        return {}
    try:
        cat = json.loads(cat_path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return {}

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

"""Apply an explicit specialty before offering groups to the planner."""

from typing import Any

from .models import Course, Snapshot

_ALLOWED_CATALOG_ISSUES = {
    "specialty_selection_required",
    "open_elective_membership_not_listed",
    "zero_credit_choices_require_review",
    "unresolved_relation",
    "rule_target_not_imported",
}


def build_snapshot(
    catalog: dict[str, Any],
    roadmap: dict[str, Any],
    grades: list,
    active: list,
    sections: list,
    term: str,
    track: str | None,
    extra_courses: list,
    pe_choices: list[str],
) -> Snapshot:
    terms = roadmap["mandatory_terms"]
    groups = catalog.get("groups", {})
    memberships = catalog.get("memberships", {})
    tracks = {k for k in groups if k.startswith("F.")}
    if tracks and track not in tracks:
        raise ValueError(f"choose the official specialty with --track: {', '.join(sorted(tracks))}")
    if track is not None and track not in tracks:
        raise ValueError(f"unknown specialty: {track}")
    unsafe = {i["kind"] for i in catalog.get("issues", [])} - _ALLOWED_CATALOG_ISSUES
    if unsafe:
        raise ValueError(f"catalog has quarantined or ambiguous rows: {', '.join(sorted(unsafe))}")
    blocks = dict(catalog["blocks"])
    if track:
        blocks[track] = groups[track]["credits"]
    courses: list[Course] = []
    excluded: set[str] = set()
    pe_selected: dict[str, str] = {}
    for item in catalog["courses"]:
        code = item["code"]
        member = {r["group"] for r in memberships.get(code, [])}
        if member == {"K"}:
            excluded.add(code)
            continue
        pe = member & {"J.1", "J.2"}
        if pe:
            if code not in pe_choices:
                excluded.add(code)
                continue
            group = next(iter(pe))
            if group in pe_selected:
                raise ValueError(f"select only one reviewed option for {group}")
            pe_selected[group] = code
        if member and member <= tracks and track not in member:
            excluded.add(code)
            continue
        block = track if member and member <= tracks else item.get("block")
        courses.append(
            Course.model_validate(dict(item, mandatory_term=terms.get(code), block=block))
        )
    if set(pe_choices) - set(pe_selected.values()):
        raise ValueError("--pe choices must match a catalog PE option")
    if marks := set(terms) - {c.code for c in courses}:
        raise ValueError(f"mandatory courses missing from catalog: {', '.join(sorted(marks))}")
    courses.extend(Course.model_validate(c) for c in extra_courses)
    return Snapshot.model_validate(
        {
            "schema_version": 1,
            "term": term,
            "courses": courses,
            "grades": grades,
            "active": active,
            "sections": [s for s in sections if s["code"] not in excluded],
            "blocks": blocks,
        }
    )

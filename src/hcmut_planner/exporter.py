"""Independent, Excel-compatible registration and representative-week tables."""

import csv
from pathlib import Path

from .models import Audit, Plan, Result, Slot


def _safe(value: str) -> str:
    # CSV quoting does not prevent spreadsheet formula evaluation.
    return "'" + value if value.lstrip().startswith(("=", "+", "-", "@")) else value


def _meeting(s: Slot) -> str:
    weeks = ",".join(map(str, s.weeks)) if s.weeks else "*"
    return f"D{s.day} P{s.start}-{s.end} {s.room} ({s.campus}) [T:{weeks}]"


def export(plan: Plan, audit: Audit, index: int, folder: Path) -> None:
    courses = {c.course.code: c for c in audit.candidates}
    sun = any(s.day == 8 for section in plan.sections for s in section.slots)
    days = [f"Thứ {i}" for i in range(2, 8)] + (["Chủ nhật"] if sun else [])
    grid: dict[tuple[int, int], list[str]] = {}
    with (folder / f"plan_{index}_registration.csv").open(
        "x", encoding="utf-8-sig", newline=""
    ) as f:
        writer = csv.writer(f)
        writer.writerow(
            [
                "Plan",
                "Priority_Tier",
                "Ma_MH",
                "Ten_MH",
                "So_TC",
                "Loai",
                "Nhom_To",
                "Lich_Hoc",
                "Phong_CoSo",
                "Si_So",
                "Ghi_Chu",
            ]
        )
        for section in plan.sections:
            candidate = courses[section.code]
            course = candidate.course
            group = section.group + ("/" + section.subgroup if section.subgroup else "")
            meetings = [_meeting(s) for s in section.slots]
            capacity = f"{section.registered if section.registered is not None else '?'}/{section.capacity if section.capacity is not None else '?'}"
            writer.writerow(
                [
                    index,
                    candidate.tier,
                    course.code,
                    _safe(course.name),
                    course.credits,
                    "improvement" if candidate.improvement else "new",
                    _safe(group),
                    "; ".join(meetings),
                    _safe("; ".join(f"{s.room} ({s.campus})" for s in section.slots)),
                    capacity,
                    _safe("; ".join(candidate.warnings)),
                ]
            )
            for s, meeting in zip(section.slots, meetings, strict=True):
                label = f"{course.code} - {course.name} | {group} | {meeting}"
                for period in range(s.start, s.end + 1):
                    grid.setdefault((s.day, period), []).append(label)
        for key, value in [
            ("Total_Credits", plan.credits),
            ("CS1_CS2_Switch_Days", plan.switches),
            ("Rank_Proven", plan.optimal),
            ("Warnings", _safe("; ".join(plan.warnings))),
        ]:
            writer.writerow([key, value] + [""] * 9)
    with (folder / f"plan_{index}_grid.csv").open("x", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["Tiết", *days])
        for period in range(1, 17):
            hour = period + 5  # Display convention from the spec; period index governs feasibility.
            writer.writerow(
                [
                    f"Tiết {period} ({hour:02}:00-{hour:02}:50)",
                    *["\n".join(grid.get((d, period), ())) for d in range(2, len(days) + 2)],
                ]
            )


def export_all(result: Result, audit: Audit, folder: Path) -> None:
    import tempfile

    if not result.plans:
        return
    folder.parent.mkdir(parents=True, exist_ok=True)
    if folder.exists():
        raise FileExistsError(
            f"Output directory already exists: {folder}. Choose an unused --out directory."
        )
    # Publish only complete sets. A failed run cannot mix new and stale ranks.
    with tempfile.TemporaryDirectory(dir=folder.parent) as scratch:
        staged = Path(scratch) / "plans"
        staged.mkdir()
        for index, plan in enumerate(result.plans, 1):
            export(plan, audit, index, staged)
        staged.rename(folder)

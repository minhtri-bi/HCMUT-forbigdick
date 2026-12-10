"""Excel-safe CSV exporters for plan details and cluster comparisons (Layer 3)."""

from __future__ import annotations

import csv
import io
from collections import defaultdict
from typing import Any

from ..domain.schedule import PERIOD_TIMES


def _csv_safe(value: Any) -> str:
    text = str(value)
    return "'" + text if text.lstrip().startswith(("=", "+", "-", "@")) else text


def export_plan_detail_csv(plan: dict[str, Any], term: str) -> bytes:
    """Export one chosen plan as UTF-8 BOM Excel CSV: D2 Action Checklist + Mon-Sat Grid."""
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(
        [
            f"KẾ HOẠCH ĐĂNG KÝ {term}",
            f"Tổng TC: {plan['total_credits']}",
            f"Đổi Đ1: {plan['d1_edits_count']}",
            f"Tiết chờ: {plan['idle_periods']}",
            f"Chuyển cơ sở: {plan['campus_switches']}",
            f"Chuyên ngành: {plan['specialty']}",
        ]
    )
    w.writerow([])
    w.writerow(["=== PHẦN 1: DANH SÁCH THAO TÁC ĐĂNG KÝ / ĐỔI NHÓM ĐỢT 2 ==="])
    w.writerow(
        [
            "Thứ tự bấm",
            "Thao tác",
            "Mã môn",
            "Tên môn học",
            "Số TC",
            "Nhóm Đ1",
            "Nhóm Đ2 đích",
            "Sĩ số",
            "Lịch học",
            "Tuần học",
            "Ghi chú",
        ]
    )
    for st in plan["steps"]:
        w.writerow(
            [
                st["step"],
                st["action"],
                st["code"],
                _csv_safe(st["name"]),
                st["credits"],
                _csv_safe(st["from_group"]),
                _csv_safe(st["to_group"]),
                _csv_safe(st["seats"]),
                _csv_safe(st["schedule"]),
                _csv_safe(st["weeks"]),
                _csv_safe(st["note"]),
            ]
        )

    w.writerow([])
    w.writerow(["=== PHẦN 2: THỜI KHÓA BIỂU LƯỚI 1 TUẦN ==="])
    has_sat = "7" in plan["day_schedule"]
    has_sun = "8" in plan["day_schedule"]
    days = list(range(2, 7)) + ([7] if has_sat else []) + ([8] if has_sun else [])
    day_headers = ["Chủ nhật" if d == 8 else f"Thứ {d}" for d in days]
    w.writerow(["Tiết", "Khung giờ", *day_headers])

    cell_entries: dict[tuple[int, int], list[tuple[str, str]]] = defaultdict(list)
    max_p = 12
    for d_str, items in plan["day_schedule"].items():
        d = int(d_str)
        for it in items:
            label = f"{it['name']} ({it['code']} - {it['group']}) | {it['room'] or it['campus']}"
            wk_raw = str(it.get("weeks_raw") or "").strip()
            if not wk_raw and isinstance(it.get("week_list"), list) and it["week_list"]:
                wk_raw = ",".join(str(x) for x in it["week_list"])
            end_p = int(it["end"])
            max_p = max(max_p, end_p)
            for p in range(it["start"], end_p + 1):
                cell_entries[(d, p)].append((label, wk_raw))

    def _fmt_cell(entries: list[tuple[str, str]]) -> str:
        if len(entries) <= 1:
            return entries[0][0] if entries else ""
        return "\n".join(f"{lbl} [Tuần: {wk}]" if wk else lbl for lbl, wk in entries)

    for p in range(1, max(12, max_p) + 1):
        row_cells = [_csv_safe(_fmt_cell(cell_entries.get((d, p), []))) for d in days]
        if p == 1 and not any(row_cells):
            continue
        w.writerow([f"Tiết {p}", PERIOD_TIMES.get(p, ""), *row_cells])

    return buf.getvalue().encode("utf-8-sig")


def export_clusters_csv(result: dict[str, Any]) -> bytes:
    """Export all ranked unique clusters with full Vietnamese course names as UTF-8 BOM CSV."""
    buf = io.StringIO()
    w = csv.writer(buf)
    clusters = result["clusters"]
    has_sat = any("7" in cl.get("day_schedule", {}) for cl in clusters)
    has_sun = any("8" in cl.get("day_schedule", {}) for cl in clusters)
    days = list(range(2, 7)) + ([7] if has_sat else []) + ([8] if has_sun else [])
    day_headers = ["Chủ nhật" if d == 8 else f"Thứ {d}" for d in days]
    w.writerow(
        [
            "Hạng",
            "Tổng TC",
            "Chuyên ngành",
            "Có cải thiện",
            "Độ nặng max",
            "Số đổi Đ1",
            "Chi tiết đổi Đ1",
            "Tiết chờ",
            "Cảnh báo KN",
            "Cảnh báo sĩ số",
            "Cụm môn thêm Đợt 2 (Tên đầy đủ)",
            *day_headers,
        ]
    )
    for cl in clusters:
        added_str = " + ".join(
            f"{c['name']} ({c['code']}, {c['credits']}TC, {c['group']})"
            for c in cl["added_courses"]
        )
        edits_str = (
            "; ".join(f"{e['name']} ({e['code']}): {e['from']}->{e['to']}" for e in cl["d1_edits"])
            if cl["d1_edits"]
            else "Giữ nguyên Đ1"
        )
        days_cols = []
        for d in days:
            items = cl["day_schedule"].get(str(d), [])
            days_cols.append(
                _csv_safe(
                    " | ".join(
                        f"P{it['start']}-{it['end']}: {it['name']} ({it['code']} {it['group']}) {it['room']}"
                        for it in items
                    )
                )
            )
        w.writerow(
            [
                cl["rank"],
                cl["total_credits"],
                cl["specialty"],
                "Có" if cl["has_retake"] else "Không",
                cl["max_workload"],
                cl["d1_edits_count"],
                _csv_safe(edits_str),
                cl["idle_periods"],
                _csv_safe("; ".join(cl["kn_warnings"]) or "Không (0 KN)"),
                _csv_safe("; ".join(cl["tight_warnings"]) or "Thoáng"),
                _csv_safe(added_str),
                *days_cols,
            ]
        )
    return buf.getvalue().encode("utf-8-sig")

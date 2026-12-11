"""End-to-end production workflow tests: MyBK parsers, read-only security gate, CSV export, demo & CLI."""

from __future__ import annotations

import csv
import io

import pytest
from typer.testing import CliRunner

from hcmut_planner.app.state import _load_demo_workspace
from hcmut_planner.cli import app
from hcmut_planner.domain.models import InteractiveFilter
from hcmut_planner.domain.schedule import campus, normalize_mybk_grade, parse_week_mask
from hcmut_planner.mybk.parsers import parse_mybk_ctdt_tables
from hcmut_planner.mybk.security import (
    MYBK_HOST,
    SSO_HOST,
    is_allowed_observer_request,
    is_request_allowed_readonly,
)
from hcmut_planner.planner.export import export_clusters_csv, export_plan_detail_csv
from hcmut_planner.planner.solver import solve_interactive

PORTAL = f"https://{MYBK_HOST}"


def test_mybk_grade_table_parsing_discards_private_columns_and_normalizes() -> None:
    html_table = [
        ["Mã MH", "Tên môn học", "Số TC", "Điểm chữ", "Sinh viên"],
        ["CS1010", "Nhập môn", "3", "B", "PRIVATE_NAME"],
        ["LA1003", "Anh văn 1", "2", "MIỄN", "PRIVATE_NAME"],
    ]
    parsed = parse_mybk_ctdt_tables("", [html_table])
    assert "CS1010" in parsed["grades"]
    assert parsed["grades"]["CS1010"].letter == "B"
    assert "LA1003" in parsed["grades"]
    assert parsed["grades"]["LA1003"].letter == "MT"
    assert "PRIVATE_NAME" not in str(parsed)
    assert normalize_mybk_grade("ĐẠT", None) == ("DT", None)
    assert campus("", "H6-302") == "CS2"
    assert campus("", "B1-204") == "CS1"
    assert campus("", "Web") == "UNKNOWN"
    assert parse_week_mask("1-3,7") == (1, 2, 3, 7)


@pytest.mark.parametrize(
    ("method", "url"),
    [
        ("POST", f"{PORTAL}/dkmh/dangKyMonHoc.action"),
        ("POST", f"{PORTAL}/dkmh/huyDangKyMonHoc.action"),
        ("POST", f"{PORTAL}/dkmh/hieuChinhDangKy.action"),
        ("PUT", f"{PORTAL}/dkmh/home.action"),
        ("DELETE", f"{PORTAL}/dkmh/home.action"),
        ("PATCH", f"{PORTAL}/dkmh/home.action"),
        ("GET", f"{PORTAL}/dkmh/unknown.action"),
        ("POST", f"https://{SSO_HOST}/cas/login?service=https://example.invalid"),
        ("GET", f"https://{MYBK_HOST}.example.invalid/dkmh/home.action"),
    ],
)
def test_readonly_security_guard_blocks_writes_and_untrusted_hosts(method: str, url: str) -> None:
    assert not is_request_allowed_readonly(method, url)
    assert not is_allowed_observer_request(method, url)


def test_readonly_security_guard_allows_only_scoped_mybk_reads() -> None:
    dkmh_home = f"{PORTAL}/dkmh/home.action"
    dkmh_form = f"{PORTAL}/dkmh/dangKyMonHocForm.action"
    assert is_request_allowed_readonly("GET", dkmh_home)
    assert is_request_allowed_readonly("GET", f"{dkmh_form}?ticket=ST-opaque")
    assert is_request_allowed_readonly(
        "POST",
        f"https://{SSO_HOST}/cas/login?service={dkmh_form}",
    )
    assert is_allowed_observer_request("GET", dkmh_home)
    assert is_allowed_observer_request("POST", f"{PORTAL}/dkmh/searchMonHocDangKy.action")
    assert not is_allowed_observer_request("POST", f"{PORTAL}/dkmh/dangKyMonHoc.action")


def test_production_csv_export_neutralizes_formulas_and_formats_sunday_and_weeks() -> None:
    plan = {
        "rank": 1,
        "total_credits": 5,
        "specialty": "Chung",
        "has_retake": False,
        "max_workload": 2,
        "d1_edits_count": 0,
        "d1_edits": [],
        "idle_periods": 0,
        "campus_switches": 0,
        "kn_warnings": [],
        "tight_warnings": [],
        "added_courses": [
            {"code": "AA1001", "name": "=1+2", "credits": 2, "group": "L01"},
            {"code": "BB1001", "name": "Tiếng Nhật, 2", "credits": 3, "group": "L01"},
        ],
        "steps": [
            {
                "step": 1,
                "action": "Đăng ký mới",
                "code": "AA1001",
                "name": "=1+2",
                "credits": 2,
                "from_group": "",
                "to_group": "L01",
                "seats": "5/40",
                "schedule": "CN P7 · H6-304",
                "weeks": "1",
                "note": "",
            },
            {
                "step": 2,
                "action": "Đăng ký mới",
                "code": "BB1001",
                "name": "Tiếng Nhật, 2",
                "credits": 3,
                "from_group": "",
                "to_group": "L01",
                "seats": "5/40",
                "schedule": "CN P7 · H6-304",
                "weeks": "2",
                "note": "",
            },
        ],
        "day_schedule": {
            "8": [
                {
                    "code": "AA1001",
                    "name": "=1+2",
                    "group": "L01",
                    "day": 8,
                    "start": 7,
                    "end": 7,
                    "room": "H6-304",
                    "campus": "CS2",
                    "weeks_raw": "1",
                },
                {
                    "code": "BB1001",
                    "name": "Tiếng Nhật, 2",
                    "group": "L01",
                    "day": 8,
                    "start": 7,
                    "end": 7,
                    "room": "H6-304",
                    "campus": "CS2",
                    "weeks_raw": "2",
                },
            ]
        },
    }
    detail_bytes = export_plan_detail_csv(plan, "HK262")
    assert detail_bytes.startswith(b"\xef\xbb\xbf")
    detail_rows = list(csv.reader(io.StringIO(detail_bytes.decode("utf-8-sig"))))
    assert any("'=1+2" in row for row in detail_rows)
    assert any("Tiếng Nhật, 2" in row for row in detail_rows)
    assert any("Chủ nhật" in cell for row in detail_rows for cell in row)
    assert any("[Tuần: 1]" in cell and "[Tuần: 2]" in cell for row in detail_rows for cell in row)

    clusters_bytes = export_clusters_csv({"clusters": [plan]})
    assert clusters_bytes.startswith(b"\xef\xbb\xbf")
    assert len(list(csv.reader(io.StringIO(clusters_bytes.decode("utf-8-sig"))))) >= 2


def test_demo_workspace_and_cli_expose_only_live_web_command(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from hcmut_planner import cli as cli_mod

    ws = _load_demo_workspace()
    assert ws.term == "DEMO-ONLY"
    res = solve_interactive(
        ws,
        InteractiveFilter(
            min_credits=14,
            max_credits=18,
            allowed_prefixes=("L", "CC"),
            pinned_codes=("JP102",),
            enforce_tctl_gate=False,
        ),
    )
    assert res["status"] == "OPTIMAL"
    assert res["clusters"]
    for cl in res["clusters"]:
        assert 14 <= cl["total_credits"] <= 18
        picked = {c["code"] for c in cl["added_courses"]}
        assert "JP102" in picked
        assert "DM100" not in picked

    captured: list[dict[str, object]] = []
    monkeypatch.setattr(cli_mod, "run_web_server", lambda **kw: captured.append(kw))

    runner = CliRunner()
    help_run = runner.invoke(app, ["--help"])
    assert help_run.exit_code == 0
    assert "Commands" in help_run.output
    assert "web" in help_run.output

    # Real `hcmut-plan web` invocation (matches Dockerfile, Chay-Lich-Bach-Khoa.bat, lemmecum.cmd)
    web_run = runner.invoke(app, ["web", "--host", "127.0.0.1", "--port", "0", "--no-browser"])
    assert web_run.exit_code == 0, web_run.output
    assert len(captured) == 1
    assert captured[0]["host"] == "127.0.0.1"
    assert captured[0]["port"] == 0
    assert captured[0]["open_browser"] is False

    for retired_cmd in ("demo", "plan", "search", "catalog", "roadmap", "capture", "assemble"):
        retired_run = runner.invoke(app, [retired_cmd])
        assert retired_run.exit_code != 0

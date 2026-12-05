import csv

import pytest
from typer.testing import CliRunner

from hcmut_planner.assemble import build_snapshot
from hcmut_planner.browser import PAGES, PORTAL, permitted
from hcmut_planner.cli import app
from hcmut_planner.exporter import export_all
from hcmut_planner.models import Audit, Candidate, Course, Plan, Result, Section, Slot
from hcmut_planner.tables import load_records, parse_tables


def test_passive_grade_html_discards_unrelated_columns(tmp_path):
    p = tmp_path / "grades.html"
    p.write_text(
        "<table><tr><th>Mã MH</th><th>Điểm chữ</th><th>Sinh viên</th></tr>"
        "<tr><td>CS101</td><td>B</td><td>PRIVATE</td></tr></table>",
        encoding="utf-8",
    )
    rows = load_records(p, "grades")
    assert rows == [{"code": "CS101", "letter": "B", "score": None, "attempted": False}]
    with pytest.raises(ValueError, match="no identifiable"):
        load_records(p, "sections")


def test_section_import_preserves_linked_slots_and_rejects_partial_group():
    header = ["Mã MH", "Nhóm", "Tổ", "Thứ", "Tiết BĐ", "Số tiết", "Phòng", "Tuần"]
    rows = [
        ["CO100", "L01", "A", "Thứ 2", "2", "3", "H6-302", "1-3,7"],
        ["CO100", "L01", "A", "CN", "7", "1", "Web", ""],
    ]
    (opt,) = parse_tables([[header, *rows]], "sections")
    assert [(s["day"], s["end"], s["campus"], s["weeks"]) for s in opt["slots"]] == [
        (2, 4, "CS2", [1, 2, 3, 7]),
        (8, 7, "UNKNOWN", []),
    ]
    with pytest.raises(ValueError, match="linkage"):
        parse_tables([[header, *rows, [*rows[0][:2], "", *rows[0][3:]]]], "sections")
    with pytest.raises(ValueError, match="week"):
        parse_tables([[header, [*rows[0][:-1], "2-1"]]], "sections")


@pytest.mark.parametrize(
    "method,url",
    [
        ("POST", PORTAL + PAGES["sections"]),
        ("PATCH", PORTAL + PAGES["sections"]),
        ("PUT", PORTAL + PAGES["sections"]),
        ("DELETE", PORTAL + PAGES["sections"]),
        ("GET", PORTAL + PAGES["sections"] + "?action=save"),
        ("GET", PORTAL + "/dkmh/unknown.action"),
        ("POST", "https://sso.hcmut.edu.vn/cas/login?service=https://example.invalid"),
        ("GET", "https://mybk.hcmut.edu.vn.example.invalid" + PAGES["sections"]),
    ],
)
def test_guard_blocks_unreviewed_operations(method, url):
    assert not permitted(method, url, "sections", True)


def test_guard_allows_only_scoped_service_reads():
    target = PORTAL + PAGES["sections"]
    assert permitted("GET", target, "sections", True)
    assert not permitted("GET", target, "active", True)
    assert permitted("GET", target + "?ticket=ST-opaque", "sections", True)
    assert permitted(
        "POST", "https://sso.hcmut.edu.vn/cas/login?service=" + target, "sections", True
    )


def test_real_edge_context_blocks_writes_and_unreviewed_redirects(monkeypatch):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread

    from playwright.sync_api import sync_playwright

    from hcmut_planner import browser as collector

    hits = []

    class Sink(BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            self.send_response(302)
            self.send_header("Location", "/not-reviewed?private=must-not-appear")
            self.end_headers()

        def do_POST(self):
            hits.append(self.path)
            self.send_response(200)
            self.end_headers()

    with ThreadingHTTPServer(("127.0.0.1", 0), Sink) as server, sync_playwright() as pw:
        entry = f"http://127.0.0.1:{server.server_port}/fixture"
        monkeypatch.setattr(
            collector,
            "permitted",
            lambda method, url, src, main: (
                (method == "GET" and url == entry) or permitted(method, url, src, main)
            ),
        )
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            browser = pw.chromium.launch(channel="msedge", headless=True)
            try:
                context = browser.new_context(service_workers="block")
                denied = []
                collector.guard(
                    context,
                    "sections",
                    lambda _: pytest.fail("unexpected navigation"),
                    denied.append,
                )
                page = context.new_page()
                with page.expect_event("requestfailed") as event:
                    blocked = page.evaluate(
                        """async u => {try{await fetch(u,{method:'POST',mode:'no-cors'});return false}catch{return true}}""",
                        f"http://127.0.0.1:{server.server_port}/dkmh/save",
                    )
                assert event.value.failure == "net::ERR_FAILED" and blocked and not hits
                response = page.goto(entry)
                assert response.status == 403
                assert denied == ["Blocked an insecure HTTP redirect; no snapshot saved."]
                assert page.locator("body").inner_text() == denied[0]
                assert hits == ["/fixture"]
            finally:
                browser.close()
        finally:
            server.shutdown()
            thread.join()


def test_assemble_uses_one_track_and_only_requested_pe():
    courses = [{"code": c, "name": c, "credits": 3} for c in ("BASE", "AI01", "WEB01", "PE01")]
    cat = {
        "courses": courses,
        "blocks": {},
        "groups": {"F.1": {"credits": 15}, "F.2": {"credits": 15}},
        "memberships": {
            c["code"]: [{"group": g}] for c, g in zip(courses, ["C", "F.1", "F.2", "J.1"])
        },
    }
    road = {"mandatory_terms": {"BASE": 5}}
    with pytest.raises(ValueError, match="specialty"):
        build_snapshot(cat, road, [], [], [], "251", None, [], [])
    snap = build_snapshot(cat, road, [], [], [], "251", "F.1", [], [])
    assert [(c.code, c.mandatory_term, c.block) for c in snap.courses] == [
        ("BASE", 5, None),
        ("AI01", None, "F.1"),
    ]
    assert snap.blocks == {"F.1": 15}


def test_export_week_aware_csv_preserves_two_entries_and_quotes(tmp_path):
    cs = [
        Course(code="AA1", name="=1+2", credits=2),
        Course(code="BB1", name="Tiếng Nhật, 2", credits=3),
    ]
    audit = Audit(
        candidates=tuple(Candidate(course=c, tier=1) for c in cs), remaining={}, excluded={}
    )
    sections = tuple(
        Section(
            code=c.code,
            group="L01",
            slots=(Slot(day=8, start=7, end=7, weeks=(i,), room="H6-304"),),
        )
        for i, c in enumerate(cs, 1)
    )
    plan = Plan(sections=sections, credits=5, switches=0, optimal=True)
    result = Result(plans=(plan,), status="OPTIMAL", excluded={})
    folder = tmp_path / "out"
    export_all(result, audit, folder)
    tables = []
    for kind in ("grid", "registration"):
        path = folder / f"plan_1_{kind}.csv"
        assert path.read_bytes().startswith(b"\xef\xbb\xbf")
        with path.open(encoding="utf-8-sig", newline="") as f:
            tables.append(list(csv.reader(f)))
    grid, reg = tables
    assert grid[0][-1] == "Chủ nhật" and "[T:1]" in grid[7][-1] and "[T:2]" in grid[7][-1]
    assert [r[3] for r in reg[1:3]] == ["'=1+2", "Tiếng Nhật, 2"]
    assert all(len(r) == 11 for r in reg) and ["Total_Credits", "5"] == reg[3][:2]
    with pytest.raises(FileExistsError):
        export_all(result, audit, folder)


def test_cli_demo_and_empty_extraction(tmp_path):
    runner = CliRunner()
    out = tmp_path / "demo"
    run = runner.invoke(app, ["demo", "--out", str(out)], catch_exceptions=False)
    assert run.exit_code == 0 and "OPTIMAL" in run.output
    for index in range(1, 6):
        with (out / f"plan_{index}_registration.csv").open(encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))
        picked = [r for r in rows if r["Ma_MH"]]
        assert 14 <= sum(int(r["So_TC"]) for r in picked) <= 18
        assert "JP102" in {r["Ma_MH"] for r in picked} and "DM100" not in {
            r["Ma_MH"] for r in picked
        }
    html = tmp_path / "empty.html"
    html.write_text("<div>Please sign in</div>")
    save = tmp_path / "private.json"
    run = runner.invoke(app, ["capture", "grades", str(save), "--local", str(html)])
    assert run.exit_code == 2 and not save.exists()

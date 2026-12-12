from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from hcmut_planner.catalog import sync
from hcmut_planner.catalog.matcher import match_program_for_workspace
from hcmut_planner.catalog.store import load_local_overlay, save_local_overlay


@pytest.mark.parametrize("reverse", [False, True])
def test_independent_identity_required(reverse: bool) -> None:
    programs = [
        {
            "id": fac,
            "faculty_id": fac,
            "major": major,
            "cohort_year": 2024,
            "program_code": "7480101",
            "courses": {"MT1003": {}, "CO2001": {}},
        }
        for fac, major in [("cse", "Computing"), ("ee", "Electronics")]
    ]
    if reverse:
        programs.reverse()
    catalog = {"programs": {p["id"]: p for p in programs}}
    for name, codes in [("", []), ("K2024", ["MT1003"]), ("7480101", []), ("", ["CO2001"])]:
        assert match_program_for_workspace(name, codes, 2024, catalog=catalog) is None
    assert (
        match_program_for_workspace("Electronics", [], 2024, catalog=catalog)
        == catalog["programs"]["ee"]
    )
    del catalog["programs"]["ee"]
    assert match_program_for_workspace("", ["MT1003"], 2024, catalog=catalog) is None
    assert (
        match_program_for_workspace("7480101", [], 2024, catalog=catalog)
        == catalog["programs"]["cse"]
    )


@pytest.mark.parametrize("kind", ["ctdt", "khgd", "combined"])
@pytest.mark.parametrize("failure", ["download", "parse", "empty"])
def test_atomic_program_sync(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str, failure: str
) -> None:
    key = "ch__synthetic__2027"
    row = {
        "key": key,
        "faculty_id": "ch",
        "faculty": "Chemistry",
        "major": "Synthetic",
        "cohort_year": 2027,
        "file_ids": {kind: "old"},
    }
    remote = {"rows": [row]}
    broken = ""

    def download(fid: str, **kwargs: Any) -> bytes | None:
        return None if fid == broken and failure == "download" else fid.encode()

    def parse(stream: Any, *, hint_kind: str, faculty_id: str) -> dict[str, Any]:
        fid = stream.read().decode()
        if fid == broken:
            return {"status": "invalid" if failure == "parse" else "ok", "courses": {}}
        code = {"combined": "CH3001", "ctdt": "CH3002", "khgd": "CH3003"}[hint_kind]
        return {
            "status": "ok",
            "courses": {code: {"name": fid, "credits": 3, "cat": "major_core", "rules": []}},
            "mandatory_terms": {code: 4},
            "block_quotas": {},
            "tracks": [],
            "tctl_gates": {},
        }

    monkeypatch.setattr(sync, "_download_drive_pdf_bytes_safe", download)
    monkeypatch.setattr(sync, "parse_curriculum_pdf", parse)

    def ingest() -> dict[str, Any]:
        overlay, report = sync.fetch_and_ingest_hcmut_updates(
            [key], overlay=load_local_overlay(tmp_path), remote_index=remote
        )
        if report["ingested"]:
            save_local_overlay(tmp_path, overlay)
        return report

    def current() -> bool:
        return (
            sync.check_hcmut_page_updates(
                overlay=load_local_overlay(tmp_path), remote_index=remote
            )["up_to_date_count"]
            == 1
        )

    broken = "old"
    assert ingest()["skipped"][0]["source"] == kind
    assert not load_local_overlay(tmp_path)["source_file_ids"] and not current()
    broken = ""
    assert ingest()["ingested"][0]["courses_count"] == 1 and current()
    previous = load_local_overlay(tmp_path)
    row["file_ids"] = {k: k for k in (["combined"] if kind == "combined" else ["ctdt", "khgd"])}
    broken = kind
    assert ingest()["skipped"][0]["source"] == kind
    assert load_local_overlay(tmp_path) == previous and not current()
    broken = ""
    assert ingest()["ingested"][0]["courses_count"] == len(row["file_ids"])
    persisted = load_local_overlay(tmp_path)
    assert persisted["source_file_ids"][key] == row["file_ids"] and current()
    assert {
        persisted["courses"][code]["name"] for code in persisted["programs"][key]["courses"]
    } == set(row["file_ids"])

"""Dynamic crawler, resume-safe Google Drive downloader, and catalog builder for HCMUT curricula.

Crawls https://hcmut.edu.vn/bai-viet/chuong-trinh-dao-tao-tu-khoa-2019 dynamically via its
React/webpack SPA bundle (using ``hcmut_planner.catalog.sync`` as single source of truth),
downloads all deduplicated curriculum PDFs (2019-2027) into
``data/hcmut_pdfs_raw/<file_id>.pdf``, parses both Format 1 (CTĐT + KHGD pair) and Format 2
(Từ 2026 combined PDF), and writes the tiered store under ``src/hcmut_planner/curricula/`` plus
``data/cache/hcmut_curricula_audit.json``.
"""

from __future__ import annotations

import argparse
import gzip
import http.cookiejar
import json
import random
import re
import sys
import time
import urllib.error
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from hcmut_planner.catalog import (
    build_catalog_bundle,
    check_hcmut_page_updates,
    extract_drive_confirm_url,
    extract_drive_file_id,
    fetch_and_ingest_hcmut_updates,
    fetch_spa_curriculum_index,
    is_valid_pdf_bytes,
    is_valid_pdf_file,
    load_hcmut_catalog,
    load_local_overlay,
    parse_cohort_year,
    prune_catalog_data,
    save_local_overlay,
    write_tiered_catalog_store,
)
from hcmut_planner.catalog.parser import _atomic_write_bytes, _clean
from hcmut_planner.catalog.sync import (
    HCMUT_INDEX_URL as INDEX_URL,
)
from hcmut_planner.catalog.sync import (
    HCMUT_ROUTE_PATH as ROUTE_PATH,
)
from hcmut_planner.catalog.sync import (
    _safe_https_fetch,
)

PDF_RAW_DIR = REPO_ROOT / "data" / "hcmut_pdfs_raw"
AUDIT_PATH = REPO_ROOT / "data" / "cache" / "hcmut_curricula_audit.json"
INDEX_CACHE_PATH = REPO_ROOT / "data" / "cache" / "hcmut_spa_index.json"
CURRICULA_DIR = SRC_DIR / "hcmut_planner" / "curricula"
LEGACY_CATALOG_PATH = SRC_DIR / "hcmut_planner" / "hcmut_curricula.json.gz"

_RETRYABLE_HTTP_CODES = frozenset({408, 425, 429, 500, 502, 503, 504})
_MAX_BULK_PDF_BYTES = 60 * 1024 * 1024

__all__ = [
    "INDEX_URL",
    "ROUTE_PATH",
    "download_all_pdfs",
    "download_drive_pdf",
    "extract_drive_file_id",
    "fetch_spa_curriculum_index",
    "is_valid_pdf_bytes",
    "is_valid_pdf_file",
    "main",
    "parse_cohort_year",
]


def download_drive_pdf(
    file_id: str,
    dest_dir: Path,
    *,
    timeout: int = 30,
    retries: int = 3,
    force: bool = False,
) -> dict[str, Any]:
    """Download a single Google Drive PDF into ``dest_dir/<file_id>.pdf`` with resume & retries."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{10,120}", file_id):
        return {
            "file_id": file_id,
            "status": "failed",
            "http_status": None,
            "error": f"invalid Google Drive file_id: {file_id!r}",
            "path": str(dest_dir / f"{file_id}.pdf"),
        }

    dest_path = dest_dir / f"{file_id}.pdf"
    if not force and is_valid_pdf_file(dest_path):
        return {
            "file_id": file_id,
            "status": "cached",
            "bytes": dest_path.stat().st_size,
            "path": str(dest_path),
        }

    dest_dir.mkdir(parents=True, exist_ok=True)
    candidate_urls = (
        f"https://drive.usercontent.google.com/download?id={file_id}&export=download&confirm=t",
        f"https://drive.google.com/uc?export=download&id={file_id}",
    )

    last_error = ""
    last_status_code: int | None = None

    for attempt in range(retries):
        cj = http.cookiejar.CookieJar()
        should_retry = False

        for url in candidate_urls:
            try:
                raw, content_type = _safe_https_fetch(
                    url,
                    timeout=timeout,
                    cookie_jar=cj,
                    max_bytes=_MAX_BULK_PDF_BYTES,
                )
                last_status_code = 200

                if is_valid_pdf_bytes(raw):
                    pdf_start = raw.find(b"%PDF-")
                    payload = raw[pdf_start:] if pdf_start > 0 else raw
                    _atomic_write_bytes(dest_path, payload)
                    return {
                        "file_id": file_id,
                        "status": "downloaded",
                        "bytes": len(payload),
                        "path": str(dest_path),
                    }

                if "html" in content_type.lower() or raw[:200].lstrip().startswith(b"<"):
                    html_text = raw.decode("utf-8", errors="replace")
                    try:
                        confirm_url = extract_drive_confirm_url(html_text, file_id)
                    except ValueError as exc:
                        confirm_url = None
                        last_error = f"blocked confirm URL: {exc}"
                    if confirm_url:
                        raw2, _ = _safe_https_fetch(
                            confirm_url,
                            timeout=timeout,
                            cookie_jar=cj,
                            max_bytes=_MAX_BULK_PDF_BYTES,
                        )
                        last_status_code = 200
                        if is_valid_pdf_bytes(raw2):
                            pdf_start = raw2.find(b"%PDF-")
                            payload = raw2[pdf_start:] if pdf_start > 0 else raw2
                            _atomic_write_bytes(dest_path, payload)
                            return {
                                "file_id": file_id,
                                "status": "downloaded",
                                "bytes": len(payload),
                                "path": str(dest_path),
                            }
                    title_m = re.search(
                        r"<title>(.*?)</title>", html_text, re.IGNORECASE | re.DOTALL
                    )
                    title = _clean(title_m.group(1)) if title_m else ""
                    if not last_error.startswith("blocked confirm URL:"):
                        last_error = f"non-PDF HTML response ({content_type}; title={title!r})"
                    if "too many users" in html_text.lower() or "quota" in html_text.lower():
                        should_retry = True
                else:
                    last_error = f"non-PDF payload ({content_type}, {len(raw)} bytes)"
            except urllib.error.HTTPError as exc:
                last_status_code = exc.code
                last_error = f"HTTP {exc.code}: {exc.reason}"
                if exc.code in _RETRYABLE_HTTP_CODES:
                    should_retry = True
                elif exc.code in (401, 403, 404):
                    continue
            except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
                last_error = f"network/validation error: {exc}"
                should_retry = not isinstance(exc, ValueError)

        if not should_retry or attempt + 1 >= retries:
            break
        backoff = (1.5 * (2**attempt)) + random.uniform(0.1, 0.6)
        time.sleep(backoff)

    return {
        "file_id": file_id,
        "status": "failed",
        "http_status": last_status_code,
        "error": last_error or "unknown download failure",
        "path": str(dest_path),
    }


def download_all_pdfs(
    file_ids: list[str],
    dest_dir: Path,
    *,
    max_workers: int = 6,
    timeout: int = 30,
    retries: int = 3,
    force: bool = False,
) -> dict[str, dict[str, Any]]:
    """Download all unique Google Drive file_ids politely in parallel with progress logging."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    results: dict[str, dict[str, Any]] = {}
    total = len(file_ids)
    done = 0
    downloaded = 0
    cached = 0
    failed = 0
    t0 = time.monotonic()

    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        future_map = {
            pool.submit(
                download_drive_pdf,
                fid,
                dest_dir,
                timeout=timeout,
                retries=retries,
                force=force,
            ): fid
            for fid in file_ids
        }
        for fut in as_completed(future_map):
            fid = future_map[fut]
            try:
                res = fut.result()
            except Exception as exc:  # noqa: BLE001  # pragma: no cover - defensive batch guard
                res = {"file_id": fid, "status": "failed", "error": repr(exc)}
            results[fid] = res
            done += 1
            st = res.get("status")
            if st == "downloaded":
                downloaded += 1
            elif st == "cached":
                cached += 1
            else:
                failed += 1
            if done % 50 == 0 or done == total:
                elapsed = time.monotonic() - t0
                print(
                    f"[download] {done}/{total} "
                    f"(downloaded={downloaded}, cached={cached}, failed={failed}) "
                    f"in {elapsed:.1f}s",
                    flush=True,
                )
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Harvest all HCMUT curriculum PDFs (2019-2027).")
    parser.add_argument(
        "--download-only",
        action="store_true",
        help="Only fetch SPA index and download PDFs without building the catalog bundle.",
    )
    parser.add_argument(
        "--reuse-index",
        action="store_true",
        help="Reuse cached data/cache/hcmut_spa_index.json if present instead of fetching SPA.",
    )
    parser.add_argument(
        "--skip-download",
        action="store_true",
        help="Skip downloading and parse already-cached PDFs in data/hcmut_pdfs_raw/.",
    )
    parser.add_argument("--workers", type=int, default=6, help="Download concurrency (default: 6).")
    parser.add_argument("--timeout", type=int, default=30, help="HTTP timeout seconds.")
    parser.add_argument(
        "--retries", type=int, default=3, help="Retry attempts on transient errors."
    )
    parser.add_argument(
        "--force-download",
        action="store_true",
        help="Re-download PDFs even if cached locally.",
    )
    parser.add_argument(
        "--min-cohort",
        type=int,
        default=2020,
        help="Minimum cohort year to include in the runtime bundle (default: 2020; prunes older).",
    )
    parser.add_argument(
        "--rebuild-tiered",
        action="store_true",
        help="Rebuild 4-tier curricula/ store (index.json, courses.json.gz, 13 faculty shards) from existing catalog + audit file_ids.",
    )
    parser.add_argument(
        "--check-updates",
        action="store_true",
        help="Check live hcmut.edu.vn curriculum page for new majors, cohorts, or updated PDFs.",
    )
    parser.add_argument(
        "--sync-new",
        action="store_true",
        help="Check live hcmut.edu.vn and selectively ingest any new/updated curricula into local Tier 3 overlay.",
    )
    args = parser.parse_args(argv)

    t_start = time.monotonic()

    if args.check_updates or args.sync_new:
        overlay = load_local_overlay(REPO_ROOT)
        diff = check_hcmut_page_updates(min_cohort=args.min_cohort, overlay=overlay)
        print(
            f"[check-updates] Checked {diff['total_remote_programs']} remote programs "
            f"(>= {args.min_cohort}): {diff['up_to_date_count']} up-to-date, "
            f"{len(diff['updates'])} updates detected.",
            flush=True,
        )
        for upd in diff["updates"][:20]:
            print(
                f"  - [{upd['kind']}] {upd['key']} ({upd['faculty']} / {upd['major']} · {upd['cohort']})",
                flush=True,
            )
        if args.sync_new and diff["updates"]:
            target_keys = [u["key"] for u in diff["updates"]]
            updated_overlay, summary = fetch_and_ingest_hcmut_updates(
                target_keys,
                min_cohort=args.min_cohort,
                overlay=overlay,
                raw_pdf_cache_dir=PDF_RAW_DIR,
            )
            save_local_overlay(REPO_ROOT, updated_overlay)
            print(
                f"[sync-new] Ingested {len(summary['ingested'])}, "
                f"skipped {len(summary['skipped'])}, overlay_count={summary['meta'].get('overlay_count', 0)}.",
                flush=True,
            )
        return 0

    if args.rebuild_tiered:
        if LEGACY_CATALOG_PATH.is_file():
            existing = json.loads(gzip.decompress(LEGACY_CATALOG_PATH.read_bytes()).decode("utf-8"))
        else:
            existing = load_hcmut_catalog()

        all_years = sorted(
            {int(p.get("cohort_year", 0)) for p in existing.get("programs", {}).values()}
        )
        kept_years = [y for y in all_years if y >= args.min_cohort]
        pruned_years = [y for y in all_years if y < args.min_cohort]
        catalog_data = prune_catalog_data(existing, keep_cohorts=kept_years)

        audit_report = (
            json.loads(AUDIT_PATH.read_text(encoding="utf-8")) if AUDIT_PATH.is_file() else {}
        )
        source_fids: dict[str, dict[str, str]] = {}
        known_unparseable: dict[str, dict[str, Any]] = {}
        for p in audit_report.get("programs", []):
            pid = str(p.get("program_id") or "")
            fids = {k: str(v) for k, v in (p.get("file_ids") or {}).items() if v}
            if pid and fids:
                source_fids[pid] = fids
        for p in audit_report.get("empty_programs", []):
            pid = str(p.get("program_id") or "")
            c_yr = int(p.get("cohort_year") or 0)
            fids = {k: str(v) for k, v in (p.get("file_ids") or {}).items() if v}
            if pid and fids and c_yr >= args.min_cohort:
                known_unparseable[pid] = {
                    "file_ids": fids,
                    "statuses": p.get("parse_statuses") or {},
                }

        telemetry = write_tiered_catalog_store(
            CURRICULA_DIR,
            catalog_data,
            source_file_ids_by_program=source_fids,
            known_unparseable=known_unparseable,
        )
        prev_pruned = [int(y) for y in audit_report.get("pruned_cohorts", [])]
        merged_pruned = sorted(set(prev_pruned) | set(pruned_years))
        audit_report["pruned_cohorts"] = merged_pruned
        audit_report["tiered_store"] = telemetry
        AUDIT_PATH.parent.mkdir(parents=True, exist_ok=True)
        AUDIT_PATH.write_text(
            json.dumps(audit_report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        meta = catalog_data["meta"]
        print(
            f"[rebuild-tiered] Wrote {CURRICULA_DIR} "
            f"(index.json={telemetry['index_bytes'] / 1024:.1f} KB, "
            f"courses.json.gz={telemetry['courses_gz_bytes'] / 1024:.1f} KB, "
            f"{len(telemetry['faculty_shards_gz_bytes'])} faculty shards="
            f"{sum(telemetry['faculty_shards_gz_bytes'].values()) / 1024:.1f} KB, "
            f"total={telemetry['total_tiered_bytes'] / 1024:.1f} KB): "
            f"{meta['faculties_count']} faculties, {meta['majors_count']} majors, "
            f"{meta['programs_count']} programs, {meta['unique_courses_count']} courses.",
            flush=True,
        )
        return 0

    if args.reuse_index and INDEX_CACHE_PATH.is_file():
        spa_index = json.loads(INDEX_CACHE_PATH.read_text(encoding="utf-8"))
        print(f"[index] Reused cached SPA index ({spa_index['total_links']} links)", flush=True)
    else:
        spa_index = fetch_spa_curriculum_index(timeout=args.timeout)
        INDEX_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
        INDEX_CACHE_PATH.write_text(
            json.dumps(spa_index, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(
            f"[index] Extracted {spa_index['majors_count']} majors across "
            f"{spa_index['faculties_count']} faculties, {spa_index['total_links']} links "
            f"({spa_index['unique_file_ids_count']} unique PDFs) from {spa_index['chunk_url']}",
            flush=True,
        )

    unique_fids = sorted(
        {
            link["file_id"]
            for row in spa_index["rows"]
            for col in ("combined", "ctdt", "khgd")
            for link in row[col]
            if link.get("file_id")
        }
    )

    if args.skip_download:
        download_results = {
            fid: (
                {
                    "file_id": fid,
                    "status": "cached",
                    "bytes": (PDF_RAW_DIR / f"{fid}.pdf").stat().st_size,
                    "path": str(PDF_RAW_DIR / f"{fid}.pdf"),
                }
                if is_valid_pdf_file(PDF_RAW_DIR / f"{fid}.pdf")
                else {
                    "file_id": fid,
                    "status": "missing",
                    "error": "not cached locally (--skip-download)",
                    "path": str(PDF_RAW_DIR / f"{fid}.pdf"),
                }
            )
            for fid in unique_fids
        }
    else:
        download_results = download_all_pdfs(
            unique_fids,
            PDF_RAW_DIR,
            max_workers=args.workers,
            timeout=args.timeout,
            retries=args.retries,
            force=args.force_download,
        )

    if args.download_only:
        dl_summary = {
            "total_unique": len(unique_fids),
            "ok": sum(
                1 for r in download_results.values() if r["status"] in ("downloaded", "cached")
            ),
            "downloaded": sum(1 for r in download_results.values() if r["status"] == "downloaded"),
            "cached": sum(1 for r in download_results.values() if r["status"] == "cached"),
            "failed": sum(1 for r in download_results.values() if r["status"] == "failed"),
        }
        print(f"[download-only] Summary: {dl_summary}", flush=True)
        failed_items = [r for r in download_results.values() if r["status"] == "failed"]
        if failed_items:
            print(f"[download-only] Failed items ({len(failed_items)}):", flush=True)
            for item in failed_items[:25]:
                print("  ", item, flush=True)
        return 0

    catalog_data, audit_report = build_catalog_bundle(
        spa_index=spa_index,
        pdf_dir=PDF_RAW_DIR,
        download_results=download_results,
    )

    all_years = sorted(
        {int(p.get("cohort_year", 0)) for p in catalog_data.get("programs", {}).values()}
    )
    pruned_years = [y for y in all_years if y < args.min_cohort]
    if pruned_years:
        kept_years = [y for y in all_years if y >= args.min_cohort]
        catalog_data = prune_catalog_data(catalog_data, keep_cohorts=kept_years)
    audit_report["pruned_cohorts"] = pruned_years
    audit_report["catalog_summary"]["pruned_cohorts"] = pruned_years
    audit_report["catalog_summary"]["faculties_count"] = catalog_data["meta"]["faculties_count"]
    audit_report["catalog_summary"]["majors_count"] = catalog_data["meta"]["majors_count"]
    audit_report["catalog_summary"]["programs_count"] = catalog_data["meta"]["programs_count"]
    audit_report["catalog_summary"]["unique_courses_count"] = catalog_data["meta"][
        "unique_courses_count"
    ]
    audit_report["catalog_summary"]["cohorts"] = catalog_data["meta"]["cohorts"]

    source_fids: dict[str, dict[str, str]] = {}
    known_unparseable: dict[str, dict[str, Any]] = {}
    for p in audit_report.get("programs", []):
        pid = str(p.get("program_id") or "")
        fids = {k: str(v) for k, v in (p.get("file_ids") or {}).items() if v}
        if pid and fids:
            source_fids[pid] = fids
    for p in audit_report.get("empty_programs", []):
        pid = str(p.get("program_id") or "")
        c_yr = int(p.get("cohort_year") or 0)
        fids = {k: str(v) for k, v in (p.get("file_ids") or {}).items() if v}
        if pid and fids and c_yr >= args.min_cohort:
            known_unparseable[pid] = {
                "file_ids": fids,
                "statuses": p.get("parse_statuses") or {},
            }

    telemetry = write_tiered_catalog_store(
        CURRICULA_DIR,
        catalog_data,
        source_file_ids_by_program=source_fids,
        known_unparseable=known_unparseable,
    )
    audit_report["tiered_store"] = telemetry
    AUDIT_PATH.parent.mkdir(parents=True, exist_ok=True)
    AUDIT_PATH.write_text(json.dumps(audit_report, ensure_ascii=False, indent=2), encoding="utf-8")

    elapsed = time.monotonic() - t_start
    meta = catalog_data["meta"]
    print(
        f"[done] Built tiered store under {CURRICULA_DIR} "
        f"(total={telemetry['total_tiered_bytes'] / 1024:.1f} KB) in {elapsed:.1f}s: "
        f"{meta['faculties_count']} faculties, {meta['majors_count']} majors, "
        f"{meta['programs_count']} program versions, {meta['unique_courses_count']} unique courses.",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

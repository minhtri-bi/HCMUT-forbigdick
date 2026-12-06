"""Dynamic crawler, resume-safe Google Drive downloader, and catalog builder for HCMUT curricula.

Crawls https://hcmut.edu.vn/bai-viet/chuong-trinh-dao-tao-tu-khoa-2019 dynamically via its
React/webpack SPA bundle, downloads all deduplicated curriculum PDFs (2019-2027) into
`data/hcmut_pdfs_raw/<file_id>.pdf`, parses both Format 1 (CTĐT + KHGD pair) and Format 2
(Từ 2026 combined PDF), and writes:
  - `src/hcmut_planner/hcmut_curricula.json.gz`
  - `data/cache/hcmut_curricula_audit.json`
"""

from __future__ import annotations

import argparse
import gzip
import html
import http.cookiejar
import json
import random
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

INDEX_URL = "https://hcmut.edu.vn/bai-viet/chuong-trinh-dao-tao-tu-khoa-2019"
ROUTE_PATH = "/bai-viet/chuong-trinh-dao-tao-tu-khoa-2019"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

PDF_RAW_DIR = REPO_ROOT / "data" / "hcmut_pdfs_raw"
AUDIT_PATH = REPO_ROOT / "data" / "cache" / "hcmut_curricula_audit.json"
INDEX_CACHE_PATH = REPO_ROOT / "data" / "cache" / "hcmut_spa_index.json"
CURRICULA_DIR = SRC_DIR / "hcmut_planner" / "curricula"
LEGACY_CATALOG_PATH = SRC_DIR / "hcmut_planner" / "hcmut_curricula.json.gz"

_RETRYABLE_HTTP_CODES = frozenset({408, 425, 429, 500, 502, 503, 504})
_DRIVE_ID_PATTERNS = (
    re.compile(r"/file/d/([A-Za-z0-9_-]{10,})"),
    re.compile(r"/d/([A-Za-z0-9_-]{10,})"),
    re.compile(r"[?&]id=([A-Za-z0-9_-]{10,})"),
)


@dataclass(frozen=True, slots=True)
class DriveLink:
    kind: str  # "combined" | "ctdt" | "khgd"
    cohort: str  # e.g. "Từ 2026", "Từ 2024", "2023"
    cohort_year: int
    url: str
    file_id: str


@dataclass(frozen=True, slots=True)
class MajorIndexEntry:
    faculty: str
    major: str
    combined: tuple[DriveLink, ...]
    ctdt: tuple[DriveLink, ...]
    khgd: tuple[DriveLink, ...]


def extract_drive_file_id(url: str) -> str:
    """Extract Google Drive file_id from any standard Drive share/view/download URL."""
    for pat in _DRIVE_ID_PATTERNS:
        m = pat.search(url)
        if m:
            return m.group(1)
    return ""


def parse_cohort_year(label: str) -> int:
    """Extract numeric 4-digit cohort year from labels like 'Từ 2026', 'Từ 2024', '2023'."""
    m = re.search(r"(20\d{2})", label)
    return int(m.group(1)) if m else 0


def _http_get_text(url: str, timeout: int = 30) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def _parse_js_string(source: str, idx: int) -> tuple[str, int]:
    quote = source[idx]
    idx += 1
    out: list[str] = []
    n = len(source)
    while idx < n:
        ch = source[idx]
        if ch == "\\":
            idx += 1
            if idx >= n:
                break
            esc = source[idx]
            if esc == "n":
                out.append("\n")
            elif esc == "t":
                out.append("\t")
            elif esc == "r":
                out.append("\r")
            elif esc == "u" and idx + 4 < n:
                out.append(chr(int(source[idx + 1 : idx + 5], 16)))
                idx += 4
            elif esc == "x" and idx + 2 < n:
                out.append(chr(int(source[idx + 1 : idx + 3], 16)))
                idx += 2
            else:
                out.append(esc)
            idx += 1
        elif ch == quote:
            return "".join(out), idx + 1
        else:
            out.append(ch)
            idx += 1
    raise ValueError("Unterminated JavaScript string literal in SPA chunk")


def _skip_ws(source: str, idx: int) -> int:
    n = len(source)
    while idx < n and source[idx] in " \t\r\n":
        idx += 1
    return idx


def _parse_create_element_expr(source: str, idx: int) -> tuple[Any, int]:
    idx = _skip_ws(source, idx)
    ch = source[idx]
    if ch in ('"', "'"):
        return _parse_js_string(source, idx)
    if source.startswith("null", idx):
        return None, idx + 4
    if source.startswith("void 0", idx):
        return None, idx + 6
    if source.startswith("!0", idx):
        return True, idx + 2
    if source.startswith("!1", idx):
        return False, idx + 2
    if source.startswith("true", idx):
        return True, idx + 4
    if source.startswith("false", idx):
        return False, idx + 5
    if ch == "{":
        idx += 1
        obj: dict[str, Any] = {}
        while True:
            idx = _skip_ws(source, idx)
            if source[idx] == "}":
                return obj, idx + 1
            if source[idx] in ('"', "'"):
                key, idx = _parse_js_string(source, idx)
            else:
                km = re.match(r"[A-Za-z0-9_$]+", source[idx:])
                if km is None:
                    raise ValueError(f"Expected JS object key at {idx}: {source[idx : idx + 40]}")
                key = km.group(0)
                idx += len(key)
            idx = _skip_ws(source, idx)
            if source[idx] != ":":
                raise ValueError(f"Expected ':' at {idx}: {source[idx : idx + 20]}")
            idx += 1
            val, idx = _parse_create_element_expr(source, idx)
            obj[key] = val
            idx = _skip_ws(source, idx)
            if source[idx] == ",":
                idx += 1
    if ch == "[":
        idx += 1
        arr: list[Any] = []
        while True:
            idx = _skip_ws(source, idx)
            if source[idx] == "]":
                return arr, idx + 1
            val, idx = _parse_create_element_expr(source, idx)
            arr.append(val)
            idx = _skip_ws(source, idx)
            if source[idx] == ",":
                idx += 1
    ce = re.match(r"(?:[A-Za-z_$][A-Za-z0-9_$]*\.)?createElement\(", source[idx:])
    if ce:
        idx += len(ce.group(0))
        args: list[Any] = []
        while True:
            idx = _skip_ws(source, idx)
            if source[idx] == ")":
                tag = args[0] if args else ""
                props = args[1] if len(args) > 1 and isinstance(args[1], dict) else {}
                children = args[2:] if len(args) > 2 else []
                return {"tag": tag, "props": props, "children": children}, idx + 1
            arg, idx = _parse_create_element_expr(source, idx)
            args.append(arg)
            idx = _skip_ws(source, idx)
            if source[idx] == ",":
                idx += 1
    num = re.match(r"-?\d+(?:\.\d+)?", source[idx:])
    if num:
        raw = num.group(0)
        return (float(raw) if "." in raw else int(raw)), idx + len(raw)
    raise ValueError(f"Unexpected JS token at {idx}: {source[idx : idx + 50]}")


def _node_text(node: Any) -> str:
    if node is None:
        return ""
    if isinstance(node, str):
        return node
    if isinstance(node, dict):
        if node.get("tag") == "br":
            return " "
        return "".join(_node_text(c) for c in node.get("children", []))
    return str(node)


def _clean_text(text: str) -> str:
    return " ".join(text.replace("\xa0", " ").split()).strip()


def _extract_links_from_td(node: Any, kind: str) -> tuple[DriveLink, ...]:
    out: list[DriveLink] = []

    def walk(cur: Any) -> None:
        if not isinstance(cur, dict):
            return
        if cur.get("tag") == "a":
            href = str(cur.get("props", {}).get("href") or "").strip()
            label = _clean_text(_node_text(cur))
            fid = extract_drive_file_id(href)
            if href and fid:
                out.append(
                    DriveLink(
                        kind=kind,
                        cohort=label or str(parse_cohort_year(label)),
                        cohort_year=parse_cohort_year(label),
                        url=href,
                        file_id=fid,
                    )
                )
            return
        for child in cur.get("children", []):
            walk(child)

    walk(node)
    return tuple(out)


def fetch_spa_curriculum_index(timeout: int = 30) -> dict[str, Any]:
    """Dynamically fetch the HCMUT SPA route chunk and extract all 68 major rows."""
    page_html = _http_get_text(INDEX_URL, timeout=timeout)
    home_match = re.search(r'src=["\'](/js/home/home\.[^"\']+\.js[^"\']*)["\']', page_html)
    if home_match is None:
        raise RuntimeError("Could not locate /js/home/home.*.js in HCMUT curriculum page HTML")
    home_js_url = urllib.parse.urljoin("https://hcmut.edu.vn", home_match.group(1))
    home_js = _http_get_text(home_js_url, timeout=timeout)

    route_idx = home_js.find(ROUTE_PATH)
    if route_idx == -1:
        raise RuntimeError(f"Could not find route {ROUTE_PATH!r} inside {home_js_url}")
    route_window = home_js[route_idx : route_idx + 400]
    chunk_ids = re.findall(r"\.e\((\d+)\)", route_window)
    if not chunk_ids:
        raise RuntimeError(f"Could not locate webpack chunk id for route {ROUTE_PATH!r}")

    # Extract webpack chunk URL prefix and hash map: e=>"js/home/"+e+"."+{...}[e]+".js"
    prefix_match = re.search(r'([A-Za-z0-9_/-]+/)"\s*\+\s*e\s*\+\s*"\."\s*\+\s*\{', home_js)
    chunk_prefix = prefix_match.group(1) if prefix_match else "js/home/"
    if not chunk_prefix.startswith("/"):
        chunk_prefix = "/" + chunk_prefix

    hash_map_start = home_js.find('e+"."+{')
    if hash_map_start == -1:
        raise RuntimeError("Could not locate webpack chunk hash map in home bundle")
    brace_open = home_js.find("{", hash_map_start)
    brace_close = home_js.find("}", brace_open)
    hash_map_raw = home_js[brace_open + 1 : brace_close]
    chunk_hashes = dict(re.findall(r'(\d+)\s*:\s*"([a-f0-9]+)"', hash_map_raw))

    # Pick the chunk id that corresponds to the route page (typically the last chunk in Promise.all)
    chosen_id = ""
    chosen_hash = ""
    chunk_js = ""
    chunk_url = ""
    for cid in reversed(chunk_ids):
        chash = chunk_hashes.get(cid)
        if not chash:
            continue
        candidate_url = f"https://hcmut.edu.vn{chunk_prefix}{cid}.{chash}.js"
        candidate_js = _http_get_text(candidate_url, timeout=timeout)
        if "drive.google.com" in candidate_js and "tbody" in candidate_js:
            chosen_id = cid
            chosen_hash = chash
            chunk_js = candidate_js
            chunk_url = candidate_url
            break
    if not chunk_js:
        raise RuntimeError(f"None of route chunks {chunk_ids} contained the curriculum tbody table")

    tbody_marker = chunk_js.find('"tbody"')
    if tbody_marker == -1:
        tbody_marker = chunk_js.find("'tbody'")
    ce_start = chunk_js.rfind("createElement(", 0, tbody_marker)
    if ce_start == -1:
        raise RuntimeError("Could not locate createElement('tbody', ...) in curriculum chunk")
    tbody_node, _ = _parse_create_element_expr(chunk_js, ce_start)

    entries: list[MajorIndexEntry] = []
    current_faculty = ""
    remaining_span = 0
    for tr in tbody_node.get("children", []):
        if not isinstance(tr, dict) or tr.get("tag") != "tr":
            continue
        tds = [c for c in tr.get("children", []) if isinstance(c, dict) and c.get("tag") == "td"]
        if not tds:
            continue
        if remaining_span <= 0:
            fac_td = tds[0]
            current_faculty = _clean_text(_node_text(fac_td))
            remaining_span = int(fac_td.get("props", {}).get("rowSpan") or 1)
            rest = tds[1:]
        else:
            rest = tds
        remaining_span -= 1
        if len(rest) < 4:
            continue
        major = _clean_text(_node_text(rest[0]))
        combined = _extract_links_from_td(rest[1], "combined")
        ctdt = _extract_links_from_td(rest[2], "ctdt")
        khgd = _extract_links_from_td(rest[3], "khgd")
        entries.append(
            MajorIndexEntry(
                faculty=current_faculty,
                major=major,
                combined=combined,
                ctdt=ctdt,
                khgd=khgd,
            )
        )

    total_links = sum(len(e.combined) + len(e.ctdt) + len(e.khgd) for e in entries)
    unique_fids = sorted(
        {link.file_id for e in entries for link in (*e.combined, *e.ctdt, *e.khgd) if link.file_id}
    )
    return {
        "fetched_at": datetime.now(UTC).isoformat(),
        "index_url": INDEX_URL,
        "home_js_url": home_js_url,
        "chunk_id": chosen_id,
        "chunk_hash": chosen_hash,
        "chunk_url": chunk_url,
        "faculties_count": len({e.faculty for e in entries}),
        "majors_count": len(entries),
        "total_links": total_links,
        "unique_file_ids_count": len(unique_fids),
        "rows": [
            {
                "faculty": e.faculty,
                "major": e.major,
                "combined": [
                    {
                        "cohort": x.cohort,
                        "cohort_year": x.cohort_year,
                        "url": x.url,
                        "file_id": x.file_id,
                    }
                    for x in e.combined
                ],
                "ctdt": [
                    {
                        "cohort": x.cohort,
                        "cohort_year": x.cohort_year,
                        "url": x.url,
                        "file_id": x.file_id,
                    }
                    for x in e.ctdt
                ],
                "khgd": [
                    {
                        "cohort": x.cohort,
                        "cohort_year": x.cohort_year,
                        "url": x.url,
                        "file_id": x.file_id,
                    }
                    for x in e.khgd
                ],
            }
            for e in entries
        ],
    }


def is_valid_pdf_bytes(data: bytes) -> bool:
    """Return True if data begins with a PDF header within the first 1024 bytes."""
    return len(data) >= 16 and b"%PDF-" in data[:1024]


def is_valid_pdf_file(path: Path) -> bool:
    """Return True if a cached file on disk exists and starts with a valid %PDF- header."""
    if not path.is_file() or path.stat().st_size < 16:
        return False
    try:
        with path.open("rb") as fh:
            head = fh.read(1024)
        return b"%PDF-" in head
    except OSError:
        return False


def _extract_drive_confirm_url(html_text: str, file_id: str) -> str | None:
    """Parse Google Drive virus-scan / large-file confirmation form or confirm link."""
    form_match = re.search(
        r'<form[^>]*id=["\']download-form["\'][^>]*action=["\']([^"\']+)["\'][^>]*>(.*?)</form>',
        html_text,
        re.IGNORECASE | re.DOTALL,
    )
    if form_match:
        action = html.unescape(form_match.group(1))
        body = form_match.group(2)
        params: dict[str, str] = {}
        for inp in re.finditer(r"<input\b([^>]+)>", body, re.IGNORECASE):
            attrs = inp.group(1)
            nm = re.search(r'name=["\']([^"\']+)["\']', attrs)
            vm = re.search(r'value=["\']([^"\']*)["\']', attrs)
            if nm:
                params[html.unescape(nm.group(1))] = html.unescape(vm.group(1)) if vm else ""
        if "id" not in params:
            params["id"] = file_id
        if "export" not in params:
            params["export"] = "download"
        sep = "&" if "?" in action else "?"
        return f"{action}{sep}{urllib.parse.urlencode(params)}"

    confirm_m = re.search(r"confirm=([0-9A-Za-z_-]+)", html_text)
    uuid_m = re.search(r"uuid=([0-9A-Za-z_-]+)", html_text)
    if confirm_m:
        qs: dict[str, str] = {
            "id": file_id,
            "export": "download",
            "confirm": confirm_m.group(1),
        }
        if uuid_m:
            qs["uuid"] = uuid_m.group(1)
        return f"https://drive.usercontent.google.com/download?{urllib.parse.urlencode(qs)}"
    return None


def download_drive_pdf(
    file_id: str,
    dest_dir: Path,
    *,
    timeout: int = 30,
    retries: int = 3,
    force: bool = False,
) -> dict[str, Any]:
    """Download a single Google Drive PDF into `dest_dir/<file_id>.pdf` with resume & retries."""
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
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
        opener.addheaders = [
            ("User-Agent", USER_AGENT),
            ("Accept", "application/pdf,application/octet-stream,*/*;q=0.8"),
        ]
        should_retry = False

        for url in candidate_urls:
            try:
                with opener.open(url, timeout=timeout) as resp:
                    last_status_code = getattr(resp, "status", 200)
                    raw = resp.read()
                    content_type = str(resp.headers.get("Content-Type") or "")

                if is_valid_pdf_bytes(raw):
                    pdf_start = raw.find(b"%PDF-")
                    payload = raw[pdf_start:] if pdf_start > 0 else raw
                    tmp_path = dest_dir / f"{file_id}.pdf.tmp"
                    tmp_path.write_bytes(payload)
                    tmp_path.replace(dest_path)
                    return {
                        "file_id": file_id,
                        "status": "downloaded",
                        "bytes": len(payload),
                        "path": str(dest_path),
                    }

                # Check for Google Drive HTML virus-scan confirmation page.
                if "html" in content_type.lower() or raw[:200].lstrip().startswith(b"<"):
                    html_text = raw.decode("utf-8", errors="replace")
                    confirm_url = _extract_drive_confirm_url(html_text, file_id)
                    if confirm_url:
                        with opener.open(confirm_url, timeout=timeout) as resp2:
                            last_status_code = getattr(resp2, "status", 200)
                            raw2 = resp2.read()
                        if is_valid_pdf_bytes(raw2):
                            pdf_start = raw2.find(b"%PDF-")
                            payload = raw2[pdf_start:] if pdf_start > 0 else raw2
                            tmp_path = dest_dir / f"{file_id}.pdf.tmp"
                            tmp_path.write_bytes(payload)
                            tmp_path.replace(dest_path)
                            return {
                                "file_id": file_id,
                                "status": "downloaded",
                                "bytes": len(payload),
                                "path": str(dest_path),
                            }
                    title_m = re.search(
                        r"<title>(.*?)</title>", html_text, re.IGNORECASE | re.DOTALL
                    )
                    title = _clean_text(title_m.group(1)) if title_m else ""
                    last_error = f"non-PDF HTML response ({content_type}; title={title!r})"
                    # Drive quota/rate-limit pages sometimes return 200 HTML with quota message.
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
                    # Try next candidate URL once, don't sleep-retry hard 404/403 unless needed.
                    continue
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                last_error = f"network error: {exc}"
                should_retry = True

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
        from hcmut_planner.curriculum_catalog import (
            check_hcmut_page_updates,
            fetch_and_ingest_hcmut_updates,
            load_local_overlay,
            save_local_overlay,
        )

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
        from hcmut_planner.curriculum_catalog import (
            load_hcmut_catalog,
            prune_catalog_data,
            write_tiered_catalog_store,
        )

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

    from hcmut_planner.curriculum_catalog import (
        build_catalog_bundle,
        prune_catalog_data,
        write_tiered_catalog_store,
    )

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

"""SSRF-allowlisted live HCMUT curriculum index checker and Drive PDF ingester (Layer 2)."""

from __future__ import annotations

import copy
import html
import http.cookiejar
import io
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..domain.text import facade_override
from .parser import (
    _atomic_write_bytes,
    _clean,
    _course_flags,
    _infer_primary_prefixes,
    _is_intrinsic_zero_credit_code,
    faculty_id_for,
    parse_curriculum_pdf,
    slugify,
)
from .store import (
    empty_overlay,
    load_catalog_index,
    merge_program_into_overlay,
)

HCMUT_INDEX_URL = "https://hcmut.edu.vn/bai-viet/chuong-trinh-dao-tao-tu-khoa-2019"
HCMUT_ROUTE_PATH = "/bai-viet/chuong-trinh-dao-tao-tu-khoa-2019"
_SYNC_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)
_ALLOWED_SYNC_HOSTS = frozenset(
    {
        "hcmut.edu.vn",
        "www.hcmut.edu.vn",
        "drive.google.com",
        "drive.usercontent.google.com",
    }
)
_DRIVE_ID_PATTERNS = (
    re.compile(r"/file/d/([A-Za-z0-9_-]{10,})"),
    re.compile(r"/d/([A-Za-z0-9_-]{10,})"),
    re.compile(r"[?&]id=([A-Za-z0-9_-]{10,})"),
)
_MAX_SYNC_FETCH_BYTES = 25 * 1024 * 1024


def _validate_sync_url(url: str) -> str:
    """Strictly validate that `url` uses HTTPS and an exact allowlisted HCMUT / Google Drive host."""
    parsed = urllib.parse.urlsplit(url.strip())
    if parsed.scheme.lower() != "https":
        raise ValueError(f"Blocked non-HTTPS sync URL: {url!r}")
    if parsed.username or parsed.password:
        raise ValueError(f"Blocked sync URL with embedded credentials: {url!r}")
    try:
        port = parsed.port
    except ValueError:
        raise ValueError(f"Blocked sync URL with invalid port: {url!r}") from None
    if port not in (None, 443):
        raise ValueError(f"Blocked non-443 sync port {port!r} in URL: {url!r}")
    host = (parsed.hostname or "").lower()
    if host not in _ALLOWED_SYNC_HOSTS:
        raise ValueError(f"Blocked non-allowlisted sync host {host!r} in URL: {url!r}")
    return url.strip()


class _SafeSyncRedirectHandler(urllib.request.HTTPRedirectHandler):
    """HTTP redirect handler enforcing HTTPS + `_ALLOWED_SYNC_HOSTS` on EVERY redirect hop."""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> urllib.request.Request | None:
        resolved = urllib.parse.urljoin(req.full_url, newurl)
        _validate_sync_url(resolved)
        return super().redirect_request(req, fp, code, msg, headers, resolved)


def _call_safe_https_fetch(*args: Any, **kwargs: Any) -> tuple[bytes, str]:
    fn = facade_override("hcmut_planner.curriculum_catalog", "_safe_https_fetch", _safe_https_fetch)
    return fn(*args, **kwargs)


def _safe_https_fetch(
    url: str,
    *,
    timeout: int = 25,
    cookie_jar: http.cookiejar.CookieJar | None = None,
    max_bytes: int = _MAX_SYNC_FETCH_BYTES,
) -> tuple[bytes, str]:
    """Fetch HTTPS content strictly from `_ALLOWED_SYNC_HOSTS` across initial URL & all redirects."""
    checked_url = _validate_sync_url(url)
    cj = cookie_jar if cookie_jar is not None else http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(
        _SafeSyncRedirectHandler(),
        urllib.request.HTTPCookieProcessor(cj),
    )
    opener.addheaders = [
        ("User-Agent", _SYNC_USER_AGENT),
        (
            "Accept",
            "application/pdf,application/octet-stream,text/html,application/javascript,*/*;q=0.8",
        ),
    ]
    with opener.open(checked_url, timeout=timeout) as resp:
        final_url = str(resp.geturl() or checked_url)
        _validate_sync_url(final_url)
        payload = resp.read(max_bytes + 1)
        if len(payload) > max_bytes:
            raise ValueError(f"Sync response exceeded {max_bytes} byte limit for {final_url!r}")
        content_type = str(resp.headers.get("Content-Type") or "")
    return payload, content_type


def extract_drive_file_id(url: str) -> str:
    """Extract Google Drive file_id from any standard Drive share/view/download URL."""
    for pat in _DRIVE_ID_PATTERNS:
        m = pat.search(url)
        if m:
            return m.group(1)
    return ""


_extract_drive_file_id = extract_drive_file_id


def parse_cohort_year(label: str) -> int:
    """Extract numeric 4-digit cohort year from labels like 'Từ 2026', 'Từ 2024', '2023'."""
    m = re.search(r"(20\d{2})", label)
    return int(m.group(1)) if m else 0


_parse_cohort_year_label = parse_cohort_year


def is_valid_pdf_bytes(data: bytes) -> bool:
    """Return True if ``data`` begins with a PDF header within the first 1024 bytes."""
    return len(data) >= 16 and b"%PDF-" in data[:1024]


def is_valid_pdf_file(path: Path) -> bool:
    """Return True if a cached file on disk exists and starts with a valid ``%PDF-`` header."""
    if not path.is_file() or path.stat().st_size < 16:
        return False
    try:
        with path.open("rb") as fh:
            head = fh.read(1024)
        return b"%PDF-" in head
    except OSError:
        return False


def _parse_js_string_literal(source: str, idx: int) -> tuple[str, int]:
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
    raise ValueError("Unterminated JS string in HCMUT SPA chunk")


def _skip_js_ws(source: str, idx: int) -> int:
    n = len(source)
    while idx < n and source[idx] in " \t\r\n":
        idx += 1
    return idx


def _parse_react_create_element(source: str, idx: int) -> tuple[Any, int]:
    idx = _skip_js_ws(source, idx)
    ch = source[idx]
    if ch in ('"', "'"):
        return _parse_js_string_literal(source, idx)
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
            idx = _skip_js_ws(source, idx)
            if source[idx] == "}":
                return obj, idx + 1
            if source[idx] in ('"', "'"):
                key, idx = _parse_js_string_literal(source, idx)
            else:
                km = re.match(r"[A-Za-z0-9_$]+", source[idx:])
                if km is None:
                    raise ValueError(f"Expected JS key at {idx}")
                key = km.group(0)
                idx += len(key)
            idx = _skip_js_ws(source, idx)
            if source[idx] != ":":
                raise ValueError(f"Expected ':' at {idx}")
            idx += 1
            val, idx = _parse_react_create_element(source, idx)
            obj[key] = val
            idx = _skip_js_ws(source, idx)
            if source[idx] == ",":
                idx += 1
    if ch == "[":
        idx += 1
        arr: list[Any] = []
        while True:
            idx = _skip_js_ws(source, idx)
            if source[idx] == "]":
                return arr, idx + 1
            val, idx = _parse_react_create_element(source, idx)
            arr.append(val)
            idx = _skip_js_ws(source, idx)
            if source[idx] == ",":
                idx += 1
    ce = re.match(r"(?:[A-Za-z_$][A-Za-z0-9_$]*\.)?createElement\(", source[idx:])
    if ce:
        idx += len(ce.group(0))
        args: list[Any] = []
        while True:
            idx = _skip_js_ws(source, idx)
            if source[idx] == ")":
                tag = args[0] if args else ""
                props = args[1] if len(args) > 1 and isinstance(args[1], dict) else {}
                children = args[2:] if len(args) > 2 else []
                return {"tag": tag, "props": props, "children": children}, idx + 1
            arg, idx = _parse_react_create_element(source, idx)
            args.append(arg)
            idx = _skip_js_ws(source, idx)
            if source[idx] == ",":
                idx += 1
    num = re.match(r"-?\d+(?:\.\d+)?", source[idx:])
    if num:
        raw = num.group(0)
        return (float(raw) if "." in raw else int(raw)), idx + len(raw)
    raise ValueError(f"Unexpected JS token at {idx}: {source[idx : idx + 40]}")


def _react_node_text(node: Any) -> str:
    if node is None:
        return ""
    if isinstance(node, str):
        return node
    if isinstance(node, dict):
        if node.get("tag") == "br":
            return " "
        return "".join(_react_node_text(c) for c in node.get("children", []))
    return str(node)


def _extract_td_drive_links(node: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []

    def walk(cur: Any) -> None:
        if not isinstance(cur, dict):
            return
        if cur.get("tag") == "a":
            href = str(cur.get("props", {}).get("href") or "").strip()
            label = _clean(_react_node_text(cur))
            fid = _extract_drive_file_id(href)
            if href and fid:
                out.append(
                    {
                        "cohort": label or str(_parse_cohort_year_label(label)),
                        "cohort_year": _parse_cohort_year_label(label),
                        "url": href,
                        "file_id": fid,
                    }
                )
            return
        for child in cur.get("children", []):
            walk(child)

    walk(node)
    return out


def fetch_spa_curriculum_index(*, timeout: int = 30) -> dict[str, Any]:
    """Dynamically fetch the HCMUT SPA route chunk via strict HTTPS allowlist and extract all major rows."""
    html_bytes, _ = _call_safe_https_fetch(HCMUT_INDEX_URL, timeout=timeout)
    page_html = html_bytes.decode("utf-8", errors="replace")

    home_match = re.search(r'src=["\'](/js/home/home\.[^"\']+\.js[^"\']*)["\']', page_html)
    if home_match is None:
        raise RuntimeError("Could not locate /js/home/home.*.js in HCMUT curriculum page HTML")
    home_js_url = urllib.parse.urljoin("https://hcmut.edu.vn", home_match.group(1))
    home_bytes, _ = _call_safe_https_fetch(home_js_url, timeout=timeout)
    home_js = home_bytes.decode("utf-8", errors="replace")

    route_idx = home_js.find(HCMUT_ROUTE_PATH)
    if route_idx == -1:
        raise RuntimeError(f"Could not find route {HCMUT_ROUTE_PATH!r} inside {home_js_url}")
    chunk_ids = re.findall(r"\.e\((\d+)\)", home_js[route_idx : route_idx + 400])
    if not chunk_ids:
        raise RuntimeError(f"Could not locate webpack chunk id for route {HCMUT_ROUTE_PATH!r}")

    prefix_match = re.search(r'([A-Za-z0-9_/-]+/)"\s*\+\s*e\s*\+\s*"\."\s*\+\s*\{', home_js)
    chunk_prefix = prefix_match.group(1) if prefix_match else "js/home/"
    if not chunk_prefix.startswith("/"):
        chunk_prefix = "/" + chunk_prefix

    hash_map_start = home_js.find('e+"."+{')
    if hash_map_start == -1:
        raise RuntimeError("Could not locate webpack chunk hash map in HCMUT home bundle")
    brace_open = home_js.find("{", hash_map_start)
    brace_close = home_js.find("}", brace_open)
    chunk_hashes = dict(
        re.findall(r'(\d+)\s*:\s*"([a-f0-9]+)"', home_js[brace_open + 1 : brace_close])
    )

    chosen_id = ""
    chosen_hash = ""
    chunk_js = ""
    chunk_url = ""
    for cid in reversed(chunk_ids):
        chash = chunk_hashes.get(cid)
        if not chash:
            continue
        cand_url = f"https://hcmut.edu.vn{chunk_prefix}{cid}.{chash}.js"
        cand_bytes, _ = _call_safe_https_fetch(cand_url, timeout=timeout)
        cand_js = cand_bytes.decode("utf-8", errors="replace")
        if "drive.google.com" in cand_js and "tbody" in cand_js:
            chosen_id = cid
            chosen_hash = chash
            chunk_js = cand_js
            chunk_url = cand_url
            break
    if not chunk_js:
        raise RuntimeError(f"None of route chunks {chunk_ids} contained the curriculum tbody table")

    tbody_marker = chunk_js.find('"tbody"')
    if tbody_marker == -1:
        tbody_marker = chunk_js.find("'tbody'")
    ce_start = chunk_js.rfind("createElement(", 0, tbody_marker)
    if ce_start == -1:
        raise RuntimeError("Could not locate createElement('tbody', ...) in curriculum chunk")
    tbody_node, _ = _parse_react_create_element(chunk_js, ce_start)

    major_rows: list[dict[str, Any]] = []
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
            current_faculty = _clean(_react_node_text(fac_td))
            remaining_span = int(fac_td.get("props", {}).get("rowSpan") or 1)
            rest = tds[1:]
        else:
            rest = tds
        remaining_span -= 1
        if len(rest) < 4:
            continue
        major = _clean(_react_node_text(rest[0]))
        major_rows.append(
            {
                "faculty": current_faculty,
                "major": major,
                "combined": _extract_td_drive_links(rest[1]),
                "ctdt": _extract_td_drive_links(rest[2]),
                "khgd": _extract_td_drive_links(rest[3]),
            }
        )

    total_links = sum(len(r["combined"]) + len(r["ctdt"]) + len(r["khgd"]) for r in major_rows)
    unique_fids = sorted(
        {
            str(link["file_id"])
            for r in major_rows
            for col in ("combined", "ctdt", "khgd")
            for link in r[col]
            if link.get("file_id")
        }
    )
    return {
        "fetched_at": datetime.now(UTC).isoformat(),
        "index_url": HCMUT_INDEX_URL,
        "source_url": HCMUT_INDEX_URL,
        "home_js_url": home_js_url,
        "chunk_id": chosen_id,
        "chunk_hash": chosen_hash,
        "chunk_url": chunk_url,
        "faculties_count": len({r["faculty"] for r in major_rows}),
        "majors_count": len(major_rows),
        "total_links": total_links,
        "unique_file_ids_count": len(unique_fids),
        "rows": major_rows,
    }


def group_spa_index_to_remote_rows(spa_index: dict[str, Any]) -> list[dict[str, Any]]:
    """Group per-major SPA table rows into per-(major, cohort_year) entries with ``file_ids``."""
    rows: list[dict[str, Any]] = []
    for raw in spa_index.get("rows", []):
        current_faculty = str(raw.get("faculty") or "")
        major = str(raw.get("major") or "")
        fac_id = faculty_id_for(current_faculty)
        cohorts_grouped: dict[int, dict[str, Any]] = {}
        for kind in ("combined", "ctdt", "khgd"):
            for item in raw.get(kind, []):
                c_yr = int(item["cohort_year"])
                rec = cohorts_grouped.setdefault(
                    c_yr,
                    {
                        "faculty_id": fac_id,
                        "faculty": current_faculty,
                        "major": major,
                        "cohort": str(item["cohort"]),
                        "cohort_year": c_yr,
                        "file_ids": {},
                    },
                )
                rec["file_ids"][kind] = str(item["file_id"])
        for c_yr, rec in sorted(cohorts_grouped.items(), key=lambda kv: -kv[0]):
            rec["key"] = f"{fac_id}__{slugify(major)}__{c_yr}"
            rows.append(rec)
    return rows


def fetch_remote_hcmut_index(*, timeout: int = 25) -> dict[str, Any]:
    """Dynamically fetch live HCMUT curriculum index from `hcmut.edu.vn` via strict HTTPS allowlist."""
    spa = fetch_spa_curriculum_index(timeout=timeout)
    return {
        "fetched_at": spa["fetched_at"],
        "source_url": spa["source_url"],
        "home_js_url": spa["home_js_url"],
        "chunk_id": spa["chunk_id"],
        "chunk_hash": spa["chunk_hash"],
        "chunk_url": spa["chunk_url"],
        "rows": group_spa_index_to_remote_rows(spa),
    }


def _normalize_remote_rows(
    remote_index: dict[str, Any], *, min_cohort: int
) -> list[dict[str, Any]]:
    """Normalize remote index rows from either `fetch_remote_hcmut_index()` or mocked test dicts."""
    out: list[dict[str, Any]] = []
    for raw in remote_index.get("rows", []):
        c_yr = int(raw.get("cohort_year") or 0)
        if c_yr < min_cohort:
            continue
        fac_name = str(raw.get("faculty") or "")
        fac_id = str(raw.get("faculty_id") or faculty_id_for(fac_name))
        maj_name = str(raw.get("major") or "")
        cohort_lbl = str(raw.get("cohort") or str(c_yr))
        fids = {k: str(v) for k, v in (raw.get("file_ids") or {}).items() if v}
        key = str(raw.get("key") or f"{fac_id}__{slugify(maj_name)}__{c_yr}")
        out.append(
            {
                "key": key,
                "faculty_id": fac_id,
                "faculty": fac_name,
                "major": maj_name,
                "cohort": cohort_lbl,
                "cohort_year": c_yr,
                "file_ids": fids,
            }
        )
    return out


def check_hcmut_page_updates(
    *,
    min_cohort: int = 2020,
    overlay: dict[str, Any] | None = None,
    remote_index: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compare live `hcmut.edu.vn` curriculum index against Tier 0 + Tier 3 `source_file_ids`."""
    _fetch_idx = facade_override(
        "hcmut_planner.curriculum_catalog",
        "fetch_remote_hcmut_index",
        fetch_remote_hcmut_index,
    )
    remote = remote_index if remote_index is not None else _fetch_idx()
    local_idx = load_catalog_index(overlay=overlay)

    known_majors: set[tuple[str, str]] = set()
    local_file_ids: dict[str, dict[str, str]] = {}
    for fac in local_idx.get("faculties", []):
        fid = str(fac["id"])
        for maj in fac.get("majors", []):
            known_majors.add((fid, slugify(str(maj["name"]))))
            for coh in maj.get("cohorts", []):
                pid = str(coh.get("program_id") or "")
                if pid:
                    local_file_ids[pid] = {
                        k: str(v) for k, v in (coh.get("source_file_ids") or {}).items() if v
                    }

    # Include known vector-outlined PDFs so we don't spuriously re-flag unchanged unparseable PDFs,
    # while immediately detecting if HCMUT uploads a new file_id for them.
    known_unparseable_raw: dict[str, Any] = local_idx.get("meta", {}).get("known_unparseable") or {}
    known_unparseable: dict[str, dict[str, str]] = {
        pid: {k: str(v) for k, v in (info.get("file_ids") or {}).items() if v}
        for pid, info in known_unparseable_raw.items()
        if isinstance(info, dict)
    }

    remote_entries = _normalize_remote_rows(remote, min_cohort=min_cohort)
    up_to_date = 0
    updates: list[dict[str, Any]] = []

    for entry in remote_entries:
        key = entry["key"]
        fac_id = entry["faculty_id"]
        maj_slug = slugify(entry["major"])
        remote_fids = entry["file_ids"]

        if key in local_file_ids and local_file_ids[key] == remote_fids:
            up_to_date += 1
            continue
        if (
            key not in local_file_ids
            and key in known_unparseable
            and known_unparseable[key] == remote_fids
        ):
            up_to_date += 1
            continue

        if (fac_id, maj_slug) not in known_majors:
            kind = "new_major"
        elif key not in local_file_ids:
            kind = "new_cohort"
        else:
            kind = "updated_pdf"

        updates.append(
            {
                "key": key,
                "kind": kind,
                "faculty_id": fac_id,
                "faculty": entry["faculty"],
                "major": entry["major"],
                "cohort": entry["cohort"],
                "cohort_year": entry["cohort_year"],
                "file_ids": remote_fids,
            }
        )

    return {
        "checked_at": datetime.now(UTC).isoformat(),
        "source_url": str(remote.get("source_url") or HCMUT_INDEX_URL),
        "chunk_url": str(remote.get("chunk_url") or ""),
        "total_remote_programs": len(remote_entries),
        "up_to_date_count": up_to_date,
        "updates": updates,
    }


def extract_drive_confirm_url(html_text: str, file_id: str) -> str | None:
    """Parse Google Drive virus-scan confirmation form/token and enforce allowlist."""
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
        params.setdefault("id", file_id)
        params.setdefault("export", "download")
        sep = "&" if "?" in action else "?"
        cand = f"{action}{sep}{urllib.parse.urlencode(params)}"
        return _validate_sync_url(cand)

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
        return _validate_sync_url(
            f"https://drive.usercontent.google.com/download?{urllib.parse.urlencode(qs)}"
        )
    return None


_extract_drive_confirm_url_safe = extract_drive_confirm_url


def _download_drive_pdf_bytes_safe(
    file_id: str,
    *,
    raw_pdf_cache_dir: Path | None = None,
    timeout: int = 25,
) -> bytes | None:
    """Download a single Drive PDF strictly via `_safe_https_fetch` (disk-cached only if dir given)."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{10,120}", file_id):
        raise ValueError(f"Invalid Google Drive file_id: {file_id!r}")

    cache_path = (raw_pdf_cache_dir / f"{file_id}.pdf") if raw_pdf_cache_dir is not None else None
    if cache_path is not None and is_valid_pdf_file(cache_path):
        return cache_path.read_bytes()

    urls = (
        f"https://drive.usercontent.google.com/download?id={file_id}&export=download&confirm=t",
        f"https://drive.google.com/uc?export=download&id={file_id}",
    )
    cj = http.cookiejar.CookieJar()
    for url in urls:
        try:
            raw, ctype = _call_safe_https_fetch(url, timeout=timeout, cookie_jar=cj)
        except (urllib.error.URLError, TimeoutError, OSError):
            continue

        if is_valid_pdf_bytes(raw):
            pdf_start = raw.find(b"%PDF-")
            payload = raw[pdf_start:] if pdf_start > 0 else raw
            if cache_path is not None:
                _atomic_write_bytes(cache_path, payload)
            return payload

        if "html" in ctype.lower() or raw[:200].lstrip().startswith(b"<"):
            html_text = raw.decode("utf-8", errors="replace")
            try:
                confirm_url = extract_drive_confirm_url(html_text, file_id)
            except ValueError:
                confirm_url = None
            if confirm_url:
                try:
                    raw2, _ = _call_safe_https_fetch(confirm_url, timeout=timeout, cookie_jar=cj)
                except (urllib.error.URLError, TimeoutError, OSError):
                    continue
                if is_valid_pdf_bytes(raw2):
                    pdf_start = raw2.find(b"%PDF-")
                    payload = raw2[pdf_start:] if pdf_start > 0 else raw2
                    if cache_path is not None:
                        _atomic_write_bytes(cache_path, payload)
                    return payload
    return None


def fetch_and_ingest_hcmut_updates(
    target_keys: list[str],
    *,
    min_cohort: int = 2020,
    overlay: dict[str, Any] | None = None,
    raw_pdf_cache_dir: Path | None = None,
    max_items: int = 8,
    remote_index: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Selectively download, parse, and merge allowlisted remote HCMUT updates into Tier 3 overlay.

    Never accepts arbitrary user URLs: `target_keys` are matched strictly against the live
    `hcmut.edu.vn` curriculum index and capped at `max_items`.
    """
    _fetch_idx = facade_override(
        "hcmut_planner.curriculum_catalog",
        "fetch_remote_hcmut_index",
        fetch_remote_hcmut_index,
    )
    remote = remote_index if remote_index is not None else _fetch_idx()
    remote_by_key = {
        entry["key"]: entry for entry in _normalize_remote_rows(remote, min_cohort=min_cohort)
    }

    updated_overlay = empty_overlay() if overlay is None else copy.deepcopy(overlay)
    ingested: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []

    capped_keys = list(dict.fromkeys(str(k).strip() for k in target_keys if str(k).strip()))[
        : max(1, int(max_items))
    ]
    for key in capped_keys:
        entry = remote_by_key.get(key)
        if entry is None:
            skipped.append({"key": key, "reason": "unknown_key_not_in_hcmut_index"})
            continue

        fac_id = entry["faculty_id"]
        fids: dict[str, str] = entry["file_ids"]
        prog_courses: dict[str, dict[str, Any]] = {}
        mandatory_terms: dict[str, int] = {}
        block_quotas: dict[str, dict[str, Any]] = {}
        tracks: list[dict[str, Any]] = []
        tctl_gates: dict[str, int] = {}
        program_code = ""
        total_credits: int | None = None

        _dl_pdf = facade_override(
            "hcmut_planner.curriculum_catalog",
            "_download_drive_pdf_bytes_safe",
            _download_drive_pdf_bytes_safe,
        )
        _parse_pdf = facade_override(
            "hcmut_planner.curriculum_catalog",
            "parse_curriculum_pdf",
            parse_curriculum_pdf,
        )

        if "combined" in fids:
            pdf_bytes = _dl_pdf(fids["combined"], raw_pdf_cache_dir=raw_pdf_cache_dir)
            if pdf_bytes is None:
                skipped.append({"key": key, "reason": "download_failed"})
                continue
            parsed = _parse_pdf(io.BytesIO(pdf_bytes), hint_kind="combined", faculty_id=fac_id)
            if parsed.get("status") != "ok":
                skipped.append({"key": key, "reason": parsed.get("status", "parse_failed")})
                continue
            prog_courses = copy.deepcopy(parsed["courses"])
            mandatory_terms = dict(parsed["mandatory_terms"])
            block_quotas = dict(parsed["block_quotas"])
            tracks = list(parsed["tracks"])
            tctl_gates = dict(parsed["tctl_gates"])
            program_code = str(parsed.get("program_code") or "")
            total_credits = parsed.get("total_credits")
        else:
            if "ctdt" in fids:
                pdf_bytes = _dl_pdf(fids["ctdt"], raw_pdf_cache_dir=raw_pdf_cache_dir)
                if pdf_bytes is not None:
                    parsed_c = _parse_pdf(
                        io.BytesIO(pdf_bytes), hint_kind="ctdt", faculty_id=fac_id
                    )
                    if parsed_c.get("status") == "ok":
                        prog_courses = copy.deepcopy(parsed_c["courses"])
                        mandatory_terms = dict(parsed_c["mandatory_terms"])
                        block_quotas = dict(parsed_c["block_quotas"])
                        tracks = list(parsed_c["tracks"])
                        tctl_gates = dict(parsed_c["tctl_gates"])
                        program_code = str(parsed_c.get("program_code") or "")
                        total_credits = parsed_c.get("total_credits")
            if "khgd" in fids:
                pdf_bytes = _dl_pdf(fids["khgd"], raw_pdf_cache_dir=raw_pdf_cache_dir)
                if pdf_bytes is not None:
                    parsed_k = _parse_pdf(
                        io.BytesIO(pdf_bytes), hint_kind="khgd", faculty_id=fac_id
                    )
                    if parsed_k.get("status") == "ok":
                        if total_credits is None:
                            total_credits = parsed_k.get("total_credits")
                        for c, term in parsed_k["mandatory_terms"].items():
                            prev = mandatory_terms.get(c)
                            if prev is None or term < prev:
                                mandatory_terms[c] = term
                        for c, gate in parsed_k.get("tctl_gates", {}).items():
                            tctl_gates.setdefault(c, gate)
                        for c, kinfo in parsed_k["courses"].items():
                            if c not in prog_courses:
                                prog_courses[c] = copy.deepcopy(kinfo)
                            else:
                                cur = prog_courses[c]
                                if (not cur.get("name") or cur["name"] == c) and kinfo.get("name"):
                                    cur["name"] = kinfo["name"]
                                if (
                                    int(cur.get("credits") or 0) == 0
                                    and int(kinfo.get("credits") or 0) > 0
                                ):
                                    cur["credits"] = kinfo["credits"]
                                if kinfo["rules"]:
                                    seen_r = {(r[0], r[1]) for r in cur["rules"]}
                                    for r in kinfo["rules"]:
                                        if (r[0], r[1]) not in seen_r:
                                            seen_r.add((r[0], r[1]))
                                            cur["rules"].append(r)

        if not prog_courses:
            skipped.append({"key": key, "reason": "no_courses_extracted"})
            continue

        compact_courses: dict[str, dict[str, Any]] = {}
        new_base_courses: dict[str, dict[str, Any]] = {}
        for code_u, info in sorted(prog_courses.items()):
            name_v = _clean(info["name"]) or code_u
            cred_v = 0 if _is_intrinsic_zero_credit_code(code_u) else int(info["credits"])
            cat_v = str(info["cat"])
            flags = _course_flags(name_v, cred_v, cat_v)
            new_base_courses[code_u] = {
                "name": name_v,
                "credits": cred_v,
                "cat": cat_v,
                "lab": flags["lab"],
                "proj": flags["proj"],
                "intern": flags["intern"],
                "cap": flags["cap"],
            }
            m_term = mandatory_terms.get(code_u)
            compact_courses[code_u] = {
                "g": info.get("groups", []),
                "cat": cat_v,
                "m": bool(info.get("mandatory", m_term is not None)),
                "t": m_term,
                "r": info.get("rules", []),
            }

        prog_obj = {
            "id": key,
            "faculty_id": fac_id,
            "faculty": entry["faculty"],
            "major": entry["major"],
            "cohort": entry["cohort"],
            "cohort_year": entry["cohort_year"],
            "program_code": program_code,
            "total_credits": total_credits or 132,
            "primary_prefixes": _infer_primary_prefixes(compact_courses, fac_id),
            "block_quotas": block_quotas,
            "tracks": tracks,
            "tctl_gates": tctl_gates,
            "courses": compact_courses,
        }
        updated_overlay = merge_program_into_overlay(
            updated_overlay, prog_obj, new_base_courses, fids
        )
        ingested.append(
            {
                "key": key,
                "faculty": entry["faculty"],
                "major": entry["major"],
                "cohort": entry["cohort"],
                "courses_count": len(compact_courses),
            }
        )

    new_meta = load_catalog_index(overlay=updated_overlay)["meta"]
    return updated_overlay, {
        "ingested": ingested,
        "skipped": skipped,
        "meta": new_meta,
    }

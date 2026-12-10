"""4-Tier lazy gzip curriculum store, overlay persistence, and cache APIs (Layer 2)."""

from __future__ import annotations

import copy
import gzip
import json
import re
from collections import Counter, defaultdict
from collections.abc import Iterable
from datetime import UTC, datetime
from functools import lru_cache
from importlib.resources import files
from pathlib import Path
from typing import Any

from ..domain.text import fold_vi
from ..rules.academic import infer_program_total_terms
from .parser import (
    _GEN_ED_PREFIXES,
    _atomic_write_bytes,
    _is_major_course_code,
    faculty_id_for,
    slugify,
)

HCMUT_INDEX_URL = "https://hcmut.edu.vn/bai-viet/chuong-trinh-dao-tao-tu-khoa-2019"


def _infer_catalog_program_total_terms(
    prog: dict[str, Any],
    program_id: str = "",
    major_name: str = "",
) -> int:
    """Infer curriculum horizon (8..12 terms) from a Tier-2/catalog program dict."""
    raw_courses = prog.get("courses")
    mapped = (
        {
            str(code): {"mandatory_term": info.get("t")}
            for code, info in raw_courses.items()
            if isinstance(info, dict)
        }
        if isinstance(raw_courses, dict)
        else {}
    )
    return infer_program_total_terms(
        prog,
        mapped,
        int(prog.get("total_credits") or 0),
        program_name=major_name or str(prog.get("major") or ""),
        program_id=program_id or str(prog.get("id") or ""),
    )


def _infer_tier0_cohort_total_terms(
    coh: dict[str, Any],
    *,
    major_name: str = "",
    faculty_id: str = "",
    faculty_name: str = "",
) -> int:
    """Infer curriculum horizon (8..12 terms) from Tier-0 metadata only (zero shard reads)."""
    raw_tt = coh.get("total_terms")
    if isinstance(raw_tt, int) and not isinstance(raw_tt, bool) and raw_tt > 0:
        return max(8, min(12, raw_tt))
    pid = str(coh.get("program_id") or "")
    total_credits = int(coh.get("total_credits") or 0)
    meta_prog: dict[str, Any] = {
        "id": pid,
        "program_id": pid,
        "faculty_id": str(coh.get("faculty_id") or faculty_id),
        "faculty": faculty_name,
        "major": major_name,
        "total_credits": total_credits,
    }
    return infer_program_total_terms(
        meta_prog,
        {},
        total_credits,
        program_name=major_name,
        program_id=pid,
    )


def _index_missing_total_terms(faculties: Any) -> bool:
    """Return True if any cohort in a Tier-0 faculties tree lacks a valid integer total_terms."""
    if not isinstance(faculties, list):
        return False
    for fac in faculties:
        if not isinstance(fac, dict):
            continue
        for maj in fac.get("majors", ()):
            if not isinstance(maj, dict):
                continue
            for coh in maj.get("cohorts", ()):
                if not isinstance(coh, dict):
                    continue
                raw_tt = coh.get("total_terms")
                if not (isinstance(raw_tt, int) and not isinstance(raw_tt, bool) and raw_tt > 0):
                    return True
    return False


def _populate_tier0_total_terms_inplace(faculties: list[dict[str, Any]]) -> None:
    """Populate missing total_terms fields on a freshly loaded or copied Tier-0 faculties list."""
    for fac in faculties:
        if not isinstance(fac, dict):
            continue
        fid = str(fac.get("id") or "")
        fname = str(fac.get("name") or "")
        for maj in fac.get("majors", ()):
            if not isinstance(maj, dict):
                continue
            mname = str(maj.get("name") or "")
            for coh in maj.get("cohorts", ()):
                if not isinstance(coh, dict):
                    continue
                raw_tt = coh.get("total_terms")
                if not (isinstance(raw_tt, int) and not isinstance(raw_tt, bool) and raw_tt > 0):
                    coh["total_terms"] = _infer_tier0_cohort_total_terms(
                        coh,
                        major_name=mname,
                        faculty_id=fid,
                        faculty_name=fname,
                    )


def _empty_catalog() -> dict[str, Any]:
    return {
        "meta": {
            "schema_version": 1,
            "faculties_count": 0,
            "majors_count": 0,
            "programs_count": 0,
            "unique_courses_count": 0,
            "total_faculties": 0,
            "total_majors": 0,
            "total_program_versions": 0,
            "total_unique_courses": 0,
            "cohorts": [],
        },
        "courses": {},
        "faculties": [],
        "programs": {},
    }


def describe_cohort_applicability(
    cohort_year: int,
    cohort_label: str,
    major_cohort_years: Iterable[int],
) -> dict[str, Any]:
    """Describe which K-cohorts, birth years (2kX), and start term a curriculum frame applies to."""
    intake_from = int(cohort_year)
    next_year = min((int(y) for y in major_cohort_years if int(y) > intake_from), default=None)
    yy_from = intake_from % 100
    by_from = (intake_from - 18) % 100
    start_term = f"HK{yy_from:02d}1"

    is_open_range = cohort_label.startswith("Từ ") or (
        next_year is not None and (next_year - intake_from) >= 2
    )
    intake_to: int | None
    if is_open_range:
        if next_year is not None:
            intake_to = next_year - 1
            if intake_to > intake_from:
                yy_to = intake_to % 100
                by_to = (intake_to - 18) % 100
                k_range = f"K{yy_from}–K{yy_to}"
                birth_years = f"2k{by_from}–2k{by_to}"
            else:
                k_range = f"K{yy_from}"
                birth_years = f"2k{by_from}"
        else:
            intake_to = None
            k_range = f"K{yy_from}+"
            birth_years = f"2k{by_from}+"
    elif next_year is None and intake_from <= 2023:
        intake_to = None
        k_range = f"K{yy_from}+"
        birth_years = f"2k{by_from}+"
    else:
        intake_to = intake_from
        k_range = f"K{yy_from}"
        birth_years = f"2k{by_from}"

    applicable_label = f"{cohort_label} · {k_range} ({birth_years} · từ {start_term})"
    return {
        "applicable_label": applicable_label,
        "k_range": k_range,
        "birth_years": birth_years,
        "start_term": start_term,
        "intake_from": intake_from,
        "intake_to": intake_to,
    }


# ---------------------------------------------------------------------------
# 4-Tier Hierarchical Storage + Tier 3 Overlay + Lazy Runtime APIs
# ---------------------------------------------------------------------------


def _compute_signature_codes(
    programs: dict[str, dict[str, Any]],
    *,
    limit: int = 12,
) -> dict[str, list[str]]:
    """Select up to 12 discriminating non-gen-ed 2xxx/3xxx course codes per program for Tier 0."""
    doc_freq: Counter[str] = Counter()
    for prog in programs.values():
        primary_prefs = set(prog.get("primary_prefixes", []))
        for code in prog.get("courses", {}):
            if _is_major_course_code(code, primary_prefs, levels="23"):
                doc_freq[code] += 1

    sigs: dict[str, list[str]] = {}
    for pid, prog in programs.items():
        courses = prog.get("courses", {})
        primary_prefs = set(prog.get("primary_prefixes", []))
        cands: list[tuple[int, int, int, str]] = []
        for code, pinfo in courses.items():
            if not re.fullmatch(r"[A-Z]{2}[23]\d{3}", code):
                continue
            pref = code[:2]
            if pref in _GEN_ED_PREFIXES and pref not in primary_prefs:
                continue
            in_primary = 0 if pref in primary_prefs else 1
            is_mand = 0 if pinfo.get("m") else 1
            df = doc_freq.get(code, 999)
            cands.append((in_primary, df, is_mand, code))
        cands.sort()
        sigs[pid] = [c[3] for c in cands[:limit]]
    return sigs


def build_tiered_store_payloads(
    catalog_data: dict[str, Any],
    *,
    source_file_ids_by_program: dict[str, dict[str, str]] | None = None,
    known_unparseable: dict[str, dict[str, Any]] | None = None,
) -> tuple[dict[str, Any], dict[str, dict[str, Any]], dict[str, dict[str, dict[str, Any]]]]:
    """Split a full catalog dict into Tier 0 index, Tier 1 shared courses, and Tier 2 faculty shards."""
    programs: dict[str, dict[str, Any]] = catalog_data.get("programs", {})
    courses: dict[str, dict[str, Any]] = catalog_data.get("courses", {})
    src_fids = source_file_ids_by_program or {}
    sigs = _compute_signature_codes(programs, limit=12)

    faculty_shards: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
    faculties_index: list[dict[str, Any]] = []

    for fac in catalog_data.get("faculties", []):
        fac_id = str(fac["id"])
        majors_index: list[dict[str, Any]] = []
        for maj in fac.get("majors", []):
            maj_pids = [pid for pid in maj.get("program_ids", []) if pid in programs]
            major_cohort_years = [int(programs[pid].get("cohort_year", 0)) for pid in maj_pids]
            cohorts_index: list[dict[str, Any]] = []
            for pid in maj_pids:
                prog = programs[pid]
                faculty_shards[fac_id][pid] = prog
                c_year = int(prog.get("cohort_year", 0))
                c_label = str(prog.get("cohort", ""))
                app = describe_cohort_applicability(c_year, c_label, major_cohort_years)
                fids = {
                    k: str(v)
                    for k, v in (src_fids.get(pid) or prog.get("source_file_ids") or {}).items()
                    if v
                }
                cohorts_index.append(
                    {
                        "program_id": pid,
                        "faculty_id": fac_id,
                        "cohort": c_label,
                        "cohort_year": c_year,
                        "applicable_label": app["applicable_label"],
                        "k_range": app["k_range"],
                        "birth_years": app["birth_years"],
                        "start_term": app["start_term"],
                        "intake_from": app["intake_from"],
                        "intake_to": app["intake_to"],
                        "program_code": str(prog.get("program_code") or ""),
                        "total_credits": int(prog.get("total_credits") or 132),
                        "total_terms": int(
                            _infer_catalog_program_total_terms(
                                prog,
                                program_id=pid,
                                major_name=str(maj["name"]),
                            )
                        ),
                        "courses_count": len(prog.get("courses", {})),
                        "tracks_count": len(prog.get("tracks", [])),
                        "primary_prefixes": list(prog.get("primary_prefixes", [])),
                        "signature_codes": sigs.get(pid, []),
                        "source_file_ids": fids,
                    }
                )
            if cohorts_index:
                majors_index.append(
                    {
                        "id": str(maj["id"]),
                        "name": str(maj["name"]),
                        "cohorts": cohorts_index,
                    }
                )
        if majors_index:
            faculties_index.append(
                {
                    "id": fac_id,
                    "name": str(fac["name"]),
                    "majors": majors_index,
                }
            )

    old_meta = catalog_data.get("meta", {})
    fac_cnt = len(faculties_index)
    maj_cnt = sum(len(f["majors"]) for f in faculties_index)
    prog_cnt = sum(len(m["cohorts"]) for f in faculties_index for m in f["majors"])
    course_cnt = len(courses)
    cohorts_all = sorted({int(p.get("cohort_year", 0)) for p in programs.values()}, reverse=True)

    meta_v2: dict[str, Any] = {
        "storage_mode": "tiered_4layer",
        "schema_version": 2,
        "generated_at": old_meta.get("generated_at") or datetime.now(UTC).isoformat(),
        "source_url": old_meta.get("source_url") or HCMUT_INDEX_URL,
        "chunk_url": old_meta.get("chunk_url") or "",
        "total_faculties": fac_cnt,
        "total_majors": maj_cnt,
        "total_program_versions": prog_cnt,
        "total_unique_courses": course_cnt,
        "faculties_count": fac_cnt,
        "majors_count": maj_cnt,
        "programs_count": prog_cnt,
        "unique_courses_count": course_cnt,
        "cohorts": cohorts_all,
        "overlay_count": 0,
    }
    if known_unparseable:
        meta_v2["known_unparseable"] = known_unparseable

    index_payload = {"meta": meta_v2, "faculties": faculties_index}
    return index_payload, courses, dict(faculty_shards)


def write_tiered_catalog_store(
    out_dir: Path,
    catalog_data: dict[str, Any],
    *,
    source_file_ids_by_program: dict[str, dict[str, str]] | None = None,
    known_unparseable: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Write Tier 0 (`index.json`), Tier 1 (`courses.json.gz`), and Tier 2 (`faculties/<fid>.json.gz`)."""
    index_payload, courses_payload, faculty_shards = build_tiered_store_payloads(
        catalog_data,
        source_file_ids_by_program=source_file_ids_by_program,
        known_unparseable=known_unparseable,
    )
    fac_dir = out_dir / "faculties"
    fac_dir.mkdir(parents=True, exist_ok=True)

    index_bytes = json.dumps(index_payload, ensure_ascii=False, separators=(",", ":")).encode(
        "utf-8"
    )
    (out_dir / "index.json").write_bytes(index_bytes)

    courses_raw = json.dumps(courses_payload, ensure_ascii=False, separators=(",", ":")).encode(
        "utf-8"
    )
    courses_gz = gzip.compress(courses_raw, compresslevel=9)
    (out_dir / "courses.json.gz").write_bytes(courses_gz)

    shard_sizes: dict[str, int] = {}
    for fid, shard in sorted(faculty_shards.items()):
        shard_raw = json.dumps(shard, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        shard_gz = gzip.compress(shard_raw, compresslevel=9)
        (fac_dir / f"{fid}.json.gz").write_bytes(shard_gz)
        shard_sizes[fid] = len(shard_gz)

    # Remove any stale shard files not in current faculty_shards
    for old_file in fac_dir.glob("*.json.gz"):
        if old_file.name.removesuffix(".json.gz") not in faculty_shards:
            old_file.unlink(missing_ok=True)

    return {
        "out_dir": str(out_dir),
        "index_bytes": len(index_bytes),
        "courses_gz_bytes": len(courses_gz),
        "faculty_shards_gz_bytes": shard_sizes,
        "total_tiered_bytes": len(index_bytes) + len(courses_gz) + sum(shard_sizes.values()),
    }


# --- Tier 3: Incremental User Overlay (Local atomic gzip OR pure RAM dict in Cloud mode) ---


def empty_overlay() -> dict[str, Any]:
    """Return an empty Tier 3 incremental overlay dict."""
    return {
        "schema_version": 2,
        "updated_at": "",
        "courses": {},
        "programs": {},
        "source_file_ids": {},
    }


def _overlay_cache_path(root_dir: Path) -> Path:
    return root_dir / "data" / "cache" / "curricula_overlay.json.gz"


def load_local_overlay(root_dir: Path) -> dict[str, Any]:
    """Load Tier 3 incremental overlay from `<root_dir>/data/cache/curricula_overlay.json.gz`."""
    path = _overlay_cache_path(root_dir)
    if not path.is_file():
        return empty_overlay()
    try:
        data = json.loads(gzip.decompress(path.read_bytes()).decode("utf-8"))
        if isinstance(data, dict) and isinstance(data.get("programs"), dict):
            return {
                "schema_version": int(data.get("schema_version", 2)),
                "updated_at": str(data.get("updated_at") or ""),
                "courses": dict(data.get("courses") or {}),
                "programs": dict(data.get("programs") or {}),
                "source_file_ids": dict(data.get("source_file_ids") or {}),
            }
    except (OSError, gzip.BadGzipFile, json.JSONDecodeError, ValueError):
        pass
    return empty_overlay()


def save_local_overlay(root_dir: Path, overlay: dict[str, Any]) -> None:
    """Atomically write Tier 3 overlay to `<root_dir>/data/cache/curricula_overlay.json.gz`."""
    path = _overlay_cache_path(root_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema_version": 2,
        "updated_at": str(overlay.get("updated_at") or datetime.now(UTC).isoformat()),
        "courses": dict(overlay.get("courses") or {}),
        "programs": dict(overlay.get("programs") or {}),
        "source_file_ids": dict(overlay.get("source_file_ids") or {}),
    }
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    gz = gzip.compress(raw, compresslevel=6)
    _atomic_write_bytes(path, gz)


def merge_program_into_overlay(
    overlay: dict[str, Any] | None,
    program: dict[str, Any],
    new_courses: dict[str, dict[str, Any]],
    source_file_ids: dict[str, str],
) -> dict[str, Any]:
    """Return an updated Tier 3 overlay containing `program`, its base `new_courses`, and `source_file_ids`."""
    base = empty_overlay() if overlay is None else copy.deepcopy(overlay)
    pid = str(program.get("id") or "")
    if not pid:
        raise ValueError("Overlay program must carry a non-empty 'id'")
    base.setdefault("courses", {}).update(copy.deepcopy(new_courses))
    base.setdefault("programs", {})[pid] = copy.deepcopy(program)
    base.setdefault("source_file_ids", {})[pid] = {
        k: str(v) for k, v in source_file_ids.items() if v
    }
    base["schema_version"] = 2
    base["updated_at"] = datetime.now(UTC).isoformat()
    return base


# --- Tier 0 / Tier 1 / Tier 2 Cached Loaders ---


def _read_packaged_bytes(*parts: str) -> bytes | None:
    """Read packaged resource bytes via importlib.resources with direct filesystem fallback."""
    try:
        res = files("hcmut_planner")
        for part in parts:
            res = res.joinpath(part)
        return res.read_bytes()
    except (OSError, FileNotFoundError):
        local = Path(__file__).resolve().parent.joinpath(*parts)
        if local.is_file():
            try:
                return local.read_bytes()
            except OSError:
                return None
    return None


@lru_cache(maxsize=1)
def _load_tier0_index_cached() -> dict[str, Any] | None:
    raw = _read_packaged_bytes("curricula", "index.json")
    if raw is None:
        return None
    try:
        data = json.loads(raw.decode("utf-8"))
        if isinstance(data, dict) and "faculties" in data and "meta" in data:
            if _index_missing_total_terms(data.get("faculties")):
                _populate_tier0_total_terms_inplace(data["faculties"])
            return data
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    return None


@lru_cache(maxsize=1)
def _tier0_pid_to_faculty_cached() -> dict[str, str]:
    idx = _load_tier0_index_cached()
    if idx is None:
        return {}
    mapping: dict[str, str] = {}
    for fac in idx.get("faculties", []):
        fid = str(fac["id"])
        for maj in fac.get("majors", []):
            for coh in maj.get("cohorts", []):
                pid = str(coh.get("program_id") or "")
                if pid:
                    mapping[pid] = fid
    return mapping


@lru_cache(maxsize=1)
def _load_tier1_courses_cached() -> dict[str, dict[str, Any]]:
    raw_gz = _read_packaged_bytes("curricula", "courses.json.gz")
    if raw_gz is None:
        return {}
    try:
        data = json.loads(gzip.decompress(raw_gz).decode("utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, gzip.BadGzipFile, json.JSONDecodeError):
        return {}


@lru_cache(maxsize=32)
def _load_tier2_faculty_cached(faculty_id: str) -> dict[str, dict[str, Any]]:
    fid = slugify(faculty_id)
    if not fid:
        return {}
    raw_gz = _read_packaged_bytes("curricula", "faculties", f"{fid}.json.gz")
    if raw_gz is None:
        return {}
    try:
        data = json.loads(gzip.decompress(raw_gz).decode("utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, gzip.BadGzipFile, json.JSONDecodeError):
        return {}


@lru_cache(maxsize=1)
def _load_legacy_monolith_cached() -> dict[str, Any] | None:
    raw_gz = _read_packaged_bytes("hcmut_curricula.json.gz")
    if raw_gz is None:
        return None
    try:
        data = json.loads(gzip.decompress(raw_gz).decode("utf-8"))
        if isinstance(data, dict) and "programs" in data and "courses" in data:
            return data
    except (OSError, gzip.BadGzipFile, json.JSONDecodeError):
        return None
    return None


def clear_catalog_caches() -> None:
    """Clear all `@lru_cache` catalog tier loaders cleanly."""
    _load_tier0_index_cached.cache_clear()
    _tier0_pid_to_faculty_cached.cache_clear()
    _load_tier1_courses_cached.cache_clear()
    _load_tier2_faculty_cached.cache_clear()
    _load_legacy_monolith_cached.cache_clear()


def _merge_overlay_into_index(
    base_index: dict[str, Any],
    overlay: dict[str, Any],
) -> dict[str, Any]:
    """Merge Tier 3 overlay programs into a deep copy of the Tier 0 index."""
    overlay_programs: dict[str, dict[str, Any]] = overlay.get("programs") or {}
    overlay_fids: dict[str, dict[str, str]] = overlay.get("source_file_ids") or {}
    if not overlay_programs:
        meta = dict(base_index.get("meta", {}))
        meta["overlay_count"] = 0
        meta["storage_mode"] = "tiered_4layer"
        faculties_raw = base_index.get("faculties", [])
        if _index_missing_total_terms(faculties_raw):
            faculties_copy = copy.deepcopy(faculties_raw)
            _populate_tier0_total_terms_inplace(faculties_copy)
            return {"meta": meta, "faculties": faculties_copy}
        return {"meta": meta, "faculties": faculties_raw}

    faculties: list[dict[str, Any]] = copy.deepcopy(base_index.get("faculties", []))
    if _index_missing_total_terms(faculties):
        _populate_tier0_total_terms_inplace(faculties)
    fac_by_id: dict[str, dict[str, Any]] = {f["id"]: f for f in faculties}
    affected_majors: list[dict[str, Any]] = []

    for pid, prog in overlay_programs.items():
        fac_id = str(prog.get("faculty_id") or faculty_id_for(str(prog.get("faculty") or "")))
        fac_name = str(prog.get("faculty") or fac_id.upper())
        maj_name = str(prog.get("major") or pid)
        maj_id = f"{fac_id}__{slugify(maj_name)}"

        fac_node: dict[str, Any] | None = fac_by_id.get(fac_id)
        if fac_node is None:
            fac_node = {"id": fac_id, "name": fac_name, "majors": []}
            faculties.append(fac_node)
            fac_by_id[fac_id] = fac_node

        majors_list: list[dict[str, Any]] = fac_node["majors"]
        maj_node: dict[str, Any] | None = next((m for m in majors_list if m["id"] == maj_id), None)
        if maj_node is None:
            maj_node = {"id": maj_id, "name": maj_name, "cohorts": []}
            majors_list.append(maj_node)

        cohorts_list: list[dict[str, Any]] = maj_node["cohorts"]
        c_year = int(prog.get("cohort_year") or 0)
        c_label = str(prog.get("cohort") or str(c_year))
        prog_primary = set(prog.get("primary_prefixes", []))
        sig_codes = [
            c
            for c in sorted(prog.get("courses", {}))
            if _is_major_course_code(c, prog_primary, levels="23")
        ][:12]
        fids = {
            k: str(v)
            for k, v in (overlay_fids.get(pid) or prog.get("source_file_ids") or {}).items()
            if v
        }
        entry: dict[str, Any] = {
            "program_id": pid,
            "faculty_id": fac_id,
            "cohort": c_label,
            "cohort_year": c_year,
            "program_code": str(prog.get("program_code") or ""),
            "total_credits": int(prog.get("total_credits") or 132),
            "total_terms": int(
                _infer_catalog_program_total_terms(
                    prog,
                    program_id=pid,
                    major_name=maj_name,
                )
            ),
            "courses_count": len(prog.get("courses", {})),
            "tracks_count": len(prog.get("tracks", [])),
            "primary_prefixes": list(prog.get("primary_prefixes", [])),
            "signature_codes": sig_codes,
            "source_file_ids": fids,
            "from_overlay": True,
        }
        existing_idx = next(
            (i for i, c in enumerate(cohorts_list) if c["program_id"] == pid),
            None,
        )
        if existing_idx is not None:
            cohorts_list[existing_idx] = entry
        else:
            cohorts_list.append(entry)
        if maj_node not in affected_majors:
            affected_majors.append(maj_node)

    # Re-sort & recompute cohort applicability labels for any major touched by overlay
    for maj_node in affected_majors:
        maj_node["cohorts"].sort(key=lambda c: (-int(c.get("cohort_year", 0)), c.get("cohort", "")))
        years = [int(c.get("cohort_year", 0)) for c in maj_node["cohorts"]]
        for coh in maj_node["cohorts"]:
            app = describe_cohort_applicability(
                int(coh.get("cohort_year", 0)),
                str(coh.get("cohort", "")),
                years,
            )
            coh.update(app)

    meta = dict(base_index.get("meta", {}))
    fac_cnt = len(faculties)
    maj_cnt = sum(len(f["majors"]) for f in faculties)
    prog_cnt = sum(len(m["cohorts"]) for f in faculties for m in f["majors"])
    all_cohorts = sorted(
        {
            int(c.get("cohort_year", 0))
            for f in faculties
            for m in f["majors"]
            for c in m["cohorts"]
        },
        reverse=True,
    )
    overlay_courses = overlay.get("courses") or {}
    if overlay_courses:
        base_courses = _load_tier1_courses_cached()
        course_cnt = len(set(base_courses.keys()) | set(overlay_courses.keys()))
    else:
        course_cnt = int(meta.get("unique_courses_count", 0))

    meta["storage_mode"] = "tiered_4layer"
    meta["schema_version"] = 2
    meta["overlay_count"] = len(overlay_programs)
    meta["faculties_count"] = fac_cnt
    meta["majors_count"] = maj_cnt
    meta["programs_count"] = prog_cnt
    meta["unique_courses_count"] = course_cnt
    meta["total_faculties"] = fac_cnt
    meta["total_majors"] = maj_cnt
    meta["total_program_versions"] = prog_cnt
    meta["total_unique_courses"] = course_cnt
    meta["cohorts"] = all_cohorts
    return {"meta": meta, "faculties": faculties}


def load_catalog_index(overlay: dict[str, Any] | None = None) -> dict[str, Any]:
    """Load Tier 0 `index.json` + Tier 3 overlay (<2ms, ZERO faculty shard decompression)."""
    base = _load_tier0_index_cached()
    if base is None:
        legacy = _load_legacy_monolith_cached()
        if legacy is not None:
            base, _, _ = build_tiered_store_payloads(legacy)
        else:
            empty = _empty_catalog()
            empty["meta"]["storage_mode"] = "tiered_4layer"
            empty["meta"]["overlay_count"] = 0
            return {"meta": empty["meta"], "faculties": []}

    if overlay and overlay.get("programs"):
        return _merge_overlay_into_index(base, overlay)

    meta = dict(base.get("meta", {}))
    meta["storage_mode"] = "tiered_4layer"
    meta["overlay_count"] = 0
    faculties_raw = base.get("faculties", [])
    if _index_missing_total_terms(faculties_raw):
        faculties_copy = copy.deepcopy(faculties_raw)
        _populate_tier0_total_terms_inplace(faculties_copy)
        return {"meta": meta, "faculties": faculties_copy}
    return {"meta": meta, "faculties": faculties_raw}


def load_shared_courses(overlay: dict[str, Any] | None = None) -> dict[str, dict[str, Any]]:
    """Load Tier 1 shared course dictionary (`courses.json.gz`) merged with Tier 3 overlay courses."""
    base = _load_tier1_courses_cached()
    if not base:
        legacy = _load_legacy_monolith_cached()
        if legacy is not None:
            base = legacy.get("courses", {})
    overlay_courses = (overlay or {}).get("courses") or {}
    if overlay_courses:
        return {**base, **overlay_courses}
    return base


def load_faculty_shard(
    faculty_id: str,
    overlay: dict[str, Any] | None = None,
) -> dict[str, dict[str, Any]]:
    """Lazy-load ONLY 1 faculty's Tier 2 gzipped shard, merged with Tier 3 overlay for that faculty."""
    fid = slugify(faculty_id)
    shard = _load_tier2_faculty_cached(fid)
    if not shard and _load_tier0_index_cached() is None:
        legacy = _load_legacy_monolith_cached()
        if legacy is not None:
            shard = {
                pid: p
                for pid, p in legacy.get("programs", {}).items()
                if str(p.get("faculty_id") or "") == fid
            }

    overlay_progs = (overlay or {}).get("programs") or {}
    overlay_for_fid = {
        pid: p
        for pid, p in overlay_progs.items()
        if str(p.get("faculty_id") or pid.split("__", 1)[0]) == fid
    }
    if overlay_for_fid:
        return {**shard, **overlay_for_fid}
    return shard


def get_program_by_id(
    program_id: str,
    overlay: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Resolve `program_id` using Tier 0 + ONLY 1 faculty shard (or Tier 3 overlay)."""
    if not program_id:
        return None
    overlay_progs = (overlay or {}).get("programs") or {}
    if program_id in overlay_progs:
        return overlay_progs[program_id]

    pid_map = _tier0_pid_to_faculty_cached()
    fid = pid_map.get(program_id) or (program_id.split("__", 1)[0] if "__" in program_id else "")
    if not fid:
        return None
    return load_faculty_shard(fid, overlay=overlay).get(program_id)


def load_hcmut_catalog(overlay: dict[str, Any] | None = None) -> dict[str, Any]:
    """Assemble full backward-compatible catalog dict from Tier 0+1+2+3 (for legacy callers/tests)."""
    idx = load_catalog_index(overlay=overlay)
    if not idx.get("faculties"):
        return _empty_catalog()

    courses = load_shared_courses(overlay=overlay)
    programs: dict[str, dict[str, Any]] = {}
    faculties_compat: list[dict[str, Any]] = []

    for fac in idx.get("faculties", []):
        fid = str(fac["id"])
        shard = load_faculty_shard(fid, overlay=overlay)
        programs.update(shard)
        majors_compat = [
            {
                "id": maj["id"],
                "name": maj["name"],
                "program_ids": [c["program_id"] for c in maj.get("cohorts", [])],
            }
            for maj in fac.get("majors", [])
        ]
        faculties_compat.append({"id": fid, "name": fac["name"], "majors": majors_compat})

    return {
        "meta": idx["meta"],
        "courses": courses,
        "faculties": faculties_compat,
        "programs": programs,
    }


# Keep backward-compatible `.cache_clear()` attribute on `load_hcmut_catalog` for existing callers/tests
setattr(load_hcmut_catalog, "cache_clear", clear_catalog_caches)  # noqa: B010


def list_faculties_and_programs(
    catalog: dict[str, Any] | None = None,
    *,
    overlay: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return faculty -> major -> cohort hierarchy.

    When `catalog is None`, reads ONLY Tier 0 `index.json` + Tier 3 overlay (ZERO shard decompression).
    """
    if catalog is None:
        return load_catalog_index(overlay=overlay)

    programs = catalog.get("programs", {})
    faculties_out: list[dict[str, Any]] = []

    for fac in catalog.get("faculties", []):
        majors_out: list[dict[str, Any]] = []
        for maj in fac.get("majors", []):
            maj_pids = [pid for pid in maj.get("program_ids", []) if pid in programs]
            major_cohort_years = [int(programs[pid].get("cohort_year", 0)) for pid in maj_pids]
            cohorts_out: list[dict[str, Any]] = []
            for pid in maj_pids:
                prog = programs[pid]
                c_year = int(prog.get("cohort_year", 0))
                c_label = str(prog.get("cohort", ""))
                applicability = describe_cohort_applicability(c_year, c_label, major_cohort_years)
                cohorts_out.append(
                    {
                        "program_id": pid,
                        "faculty_id": str(prog.get("faculty_id") or fac["id"]),
                        "cohort": c_label,
                        "cohort_year": c_year,
                        "applicable_label": applicability["applicable_label"],
                        "k_range": applicability["k_range"],
                        "birth_years": applicability["birth_years"],
                        "start_term": applicability["start_term"],
                        "intake_from": applicability["intake_from"],
                        "intake_to": applicability["intake_to"],
                        "total_credits": prog.get("total_credits", 0),
                        "total_terms": int(
                            _infer_catalog_program_total_terms(
                                prog,
                                program_id=pid,
                                major_name=str(maj["name"]),
                            )
                        ),
                        "courses_count": len(prog.get("courses", {})),
                        "tracks_count": len(prog.get("tracks", [])),
                    }
                )
            if cohorts_out:
                majors_out.append(
                    {
                        "id": maj["id"],
                        "name": maj["name"],
                        "cohorts": cohorts_out,
                    }
                )
        if majors_out:
            faculties_out.append(
                {
                    "id": fac["id"],
                    "name": fac["name"],
                    "majors": majors_out,
                }
            )

    meta_out = dict(catalog.get("meta", {}))
    fac_cnt = len(faculties_out)
    maj_cnt = sum(len(f["majors"]) for f in faculties_out)
    prog_cnt = sum(len(m["cohorts"]) for f in faculties_out for m in f["majors"])
    course_cnt = int(meta_out.get("unique_courses_count", len(catalog.get("courses", {}))))
    meta_out["faculties_count"] = fac_cnt
    meta_out["majors_count"] = maj_cnt
    meta_out["programs_count"] = prog_cnt
    meta_out["unique_courses_count"] = course_cnt
    meta_out["total_faculties"] = fac_cnt
    meta_out["total_majors"] = maj_cnt
    meta_out["total_program_versions"] = prog_cnt
    meta_out["total_unique_courses"] = course_cnt
    meta_out.setdefault("overlay_count", 0)
    meta_out.setdefault("storage_mode", "tiered_4layer")

    return {
        "meta": meta_out,
        "faculties": faculties_out,
    }


def prune_catalog_data(
    catalog_dict: dict[str, Any],
    *,
    keep_cohorts: Iterable[int | str] | None = None,
    exclude_faculties: Iterable[str] | None = None,
) -> dict[str, Any]:
    """Filter a catalog dict by cohort years/labels and/or excluded faculties, pruning unused courses."""
    keep_years: set[int] = set()
    keep_labels: set[str] = set()
    if keep_cohorts is not None:
        for item in keep_cohorts:
            if isinstance(item, int):
                keep_years.add(item)
            else:
                s = str(item).strip()
                if s.isdigit():
                    keep_years.add(int(s))
                else:
                    keep_labels.add(fold_vi(s))
                    ym = re.search(r"(20\d{2})", s)
                    if ym:
                        keep_years.add(int(ym.group(1)))

    excluded_facs: set[str] = set()
    if exclude_faculties is not None:
        for f in exclude_faculties:
            fs = fold_vi(str(f))
            excluded_facs.add(fs)
            excluded_facs.add(faculty_id_for(str(f)))

    old_programs: dict[str, dict[str, Any]] = catalog_dict.get("programs", {})
    new_programs: dict[str, dict[str, Any]] = {}
    used_codes: set[str] = set()

    for pid, prog in old_programs.items():
        fac_id = str(prog.get("faculty_id") or "")
        fac_folded = fold_vi(str(prog.get("faculty") or ""))
        if excluded_facs and (fac_id in excluded_facs or fac_folded in excluded_facs):
            continue
        if keep_cohorts is not None:
            c_year = int(prog.get("cohort_year") or 0)
            c_lbl = fold_vi(str(prog.get("cohort") or ""))
            if c_year not in keep_years and c_lbl not in keep_labels:
                continue
        new_programs[pid] = copy.deepcopy(prog)
        used_codes.update(prog.get("courses", {}).keys())

    old_courses: dict[str, dict[str, Any]] = catalog_dict.get("courses", {})
    new_courses = {c: copy.deepcopy(old_courses[c]) for c in sorted(used_codes) if c in old_courses}

    new_faculties: list[dict[str, Any]] = []
    for fac in catalog_dict.get("faculties", []):
        new_majors: list[dict[str, Any]] = []
        for maj in fac.get("majors", []):
            kept_pids = [pid for pid in maj.get("program_ids", []) if pid in new_programs]
            if kept_pids:
                new_majors.append(
                    {
                        "id": maj["id"],
                        "name": maj["name"],
                        "program_ids": kept_pids,
                    }
                )
        if new_majors:
            new_faculties.append(
                {
                    "id": fac["id"],
                    "name": fac["name"],
                    "majors": new_majors,
                }
            )

    new_meta = dict(catalog_dict.get("meta", {}))
    fac_cnt = len(new_faculties)
    maj_cnt = sum(len(f["majors"]) for f in new_faculties)
    prog_cnt = len(new_programs)
    course_cnt = len(new_courses)
    new_meta["faculties_count"] = fac_cnt
    new_meta["majors_count"] = maj_cnt
    new_meta["programs_count"] = prog_cnt
    new_meta["unique_courses_count"] = course_cnt
    new_meta["total_faculties"] = fac_cnt
    new_meta["total_majors"] = maj_cnt
    new_meta["total_program_versions"] = prog_cnt
    new_meta["total_unique_courses"] = course_cnt
    new_meta["cohorts"] = sorted(
        {int(p.get("cohort_year", 0)) for p in new_programs.values()},
        reverse=True,
    )
    return {
        "meta": new_meta,
        "courses": new_courses,
        "faculties": new_faculties,
        "programs": new_programs,
    }


# ---------------------------------------------------------------------------
# Auto-Diff & On-Demand Live Sync Tool (Strict HTTPS SSRF Allowlist)
# ---------------------------------------------------------------------------

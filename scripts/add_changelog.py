"""CLI helper to prepend a deploy changelog entry to ``src/hcmut_planner/web/changelog.json``.

Usage::

    uv run python scripts/add_changelog.py --title "Gọn giao diện & thêm /docs" \\
        --bullet "Thêm trang hướng dẫn /docs" --bullet "Rút gọn bảng thao tác ĐKMH" --tm
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

_VN_TZ = timezone(timedelta(hours=7))
DEFAULT_CHANGELOG_PATH = (
    Path(__file__).resolve().parents[1] / "src" / "hcmut_planner" / "web" / "changelog.json"
)


def _slugify(text: str, *, max_len: int = 28) -> str:
    """Convert Vietnamese/Unicode text to a concise lowercase ASCII slug."""
    normalized = unicodedata.normalize("NFKD", text.replace("đ", "d").replace("Đ", "D"))
    ascii_only = "".join(ch for ch in normalized if not unicodedata.combining(ch))
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_only.lower()).strip("-")
    if not slug:
        return "update"
    return slug[:max_len].rstrip("-") or "update"


def _unique_entry_id(
    base_date: str,
    title: str,
    existing_ids: set[str],
    custom_id: str | None = None,
) -> str:
    candidate = (
        re.sub(r"[^a-zA-Z0-9._-]+", "-", custom_id.strip()).strip("-")
        if custom_id and custom_id.strip()
        else f"{base_date}-{_slugify(title)}"
    )
    if not candidate:
        candidate = f"{base_date}-update"
    if candidate not in existing_ids:
        return candidate
    suffix = 2
    while f"{candidate}-{suffix}" in existing_ids:
        suffix += 1
    return f"{candidate}-{suffix}"


def add_changelog_entry(
    *,
    title: str,
    bullets: list[str] | None = None,
    updates_tm_script: bool = False,
    entry_id: str | None = None,
    deployed_at: str | None = None,
    path: Path = DEFAULT_CHANGELOG_PATH,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Prepend a new deploy update entry to ``changelog.json`` and return the created entry."""
    clean_title = title.strip()
    if not clean_title:
        raise ValueError("Title must not be empty.")

    clean_bullets = [b.strip() for b in (bullets or []) if b and b.strip()]

    if now is None:
        now_vn = datetime.now(_VN_TZ)
    elif now.tzinfo is None:
        now_vn = now.replace(tzinfo=_VN_TZ)
    else:
        now_vn = now.astimezone(_VN_TZ)
    if deployed_at and deployed_at.strip():
        parsed = datetime.fromisoformat(deployed_at.strip())
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=_VN_TZ)
        deployed_iso = parsed.astimezone(_VN_TZ).isoformat(timespec="seconds")
        base_date = parsed.astimezone(_VN_TZ).strftime("%Y-%m-%d")
    else:
        deployed_iso = now_vn.isoformat(timespec="seconds")
        base_date = now_vn.strftime("%Y-%m-%d")

    existing: list[dict[str, Any]] = []
    if path.exists():
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(raw, list):
            raise ValueError(f"{path} must contain a JSON array.")
        existing = [item for item in raw if isinstance(item, dict)]

    existing_ids = {str(item.get("id") or "").strip() for item in existing}
    final_id = _unique_entry_id(base_date, clean_title, existing_ids, custom_id=entry_id)

    entry: dict[str, Any] = {
        "id": final_id,
        "deployed_at": deployed_iso,
        "title": clean_title,
        "bullets": clean_bullets,
        "updates_tm_script": bool(updates_tm_script),
    }

    updated = [entry, *existing]
    path.parent.mkdir(parents=True, exist_ok=True)
    serialized = json.dumps(updated, ensure_ascii=False, indent=2) + "\n"
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as tf:
            tmp_path = Path(tf.name)
            tf.write(serialized)
            tf.flush()
        os.replace(tmp_path, path)
        tmp_path = None
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
    return entry


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Prepend a new deploy changelog entry (+07:00) to changelog.json.",
    )
    parser.add_argument("--title", required=True, help="Concise Vietnamese release summary title.")
    parser.add_argument(
        "--bullet",
        "-b",
        action="append",
        default=[],
        help="Release note bullet point (repeatable).",
    )
    parser.add_argument(
        "--tm",
        action="store_true",
        help="Mark this deploy as updating the Tampermonkey helper script.",
    )
    parser.add_argument("--id", dest="entry_id", default=None, help="Optional custom entry id.")
    parser.add_argument(
        "--deployed-at",
        default=None,
        help="Optional ISO-8601 timestamp (defaults to current Asia/Ho_Chi_Minh +07:00).",
    )
    parser.add_argument(
        "--path",
        type=Path,
        default=DEFAULT_CHANGELOG_PATH,
        help="Path to changelog.json (default: src/hcmut_planner/web/changelog.json).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        entry = add_changelog_entry(
            title=args.title,
            bullets=args.bullet,
            updates_tm_script=args.tm,
            entry_id=args.entry_id,
            deployed_at=args.deployed_at,
            path=args.path,
        )
    except (ValueError, OSError, json.JSONDecodeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    print(f"Added changelog entry {entry['id']} ({entry['deployed_at']}) -> {args.path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

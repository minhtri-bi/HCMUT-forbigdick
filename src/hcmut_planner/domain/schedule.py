"""Pure schedule, week-mask, campus, and grade-normalization primitives (Layer 0)."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from typing import Literal, Protocol

from .text import norm_alnum

Campus = Literal["CS1", "CS2", "ONLINE", "UNKNOWN"]


class ScheduleSlotLike(Protocol):
    """Minimal structural protocol shared by Layer 0 ``Slot`` and ``WorkspaceSlot``."""

    @property
    def day(self) -> int: ...

    @property
    def start(self) -> int: ...

    @property
    def end(self) -> int: ...

    @property
    def campus(self) -> str: ...

    @property
    def weeks(self) -> Sequence[int]: ...


class ScheduleSectionLike(Protocol):
    """Minimal structural protocol shared by Layer 0 ``Section`` and ``WorkspaceSection``."""

    @property
    def slots(self) -> Sequence[ScheduleSlotLike]: ...


PERIOD_TIMES: dict[int, str] = {
    1: "06:00 - 06:50",
    2: "07:00 - 07:50",
    3: "08:00 - 08:50",
    4: "09:00 - 09:50",
    5: "10:00 - 10:50",
    6: "11:00 - 11:50",
    7: "12:00 - 12:50",
    8: "13:00 - 13:50",
    9: "14:00 - 14:50",
    10: "15:00 - 15:50",
    11: "16:00 - 16:50",
    12: "17:00 - 17:50",
    13: "18:00 - 18:50",
    14: "19:00 - 19:50",
    15: "20:00 - 20:50",
    16: "21:00 - 21:50",
}

PHYSICAL_CAMPUSES: frozenset[str] = frozenset({"CS1", "CS2"})

_EXEMPT_PASS_LETTER_ALIASES: dict[str, str] = {
    "M": "MT",
    "MIỄN": "MT",
    "MIEN": "MT",
    "Đ": "DT",
    "ĐẠT": "DT",
    "DAT": "DT",
}


def _matches_positional_mask_digits(cleaned: str) -> bool:
    """Return True iff every non-dash character in ``cleaned`` matches MyBK's 1-based ``idx % 10``."""
    return 3 <= len(cleaned) <= 53 and all(
        ch == "-" or ch == str(idx % 10) for idx, ch in enumerate(cleaned, 1)
    )


def parse_week_mask(mask: str) -> tuple[int, ...]:
    """Decode MyBK DKMH positional masks, pipe-separated TKB masks, and explicit week ranges."""
    cleaned = mask.strip()
    if not cleaned:
        return ()
    if "|" in cleaned:
        pipe_weeks: set[int] = set()
        for raw_tok in cleaned.split("|"):
            tok = raw_tok.strip()
            if not tok or tok in {"-", "--", "0", "00"}:
                continue
            if not tok.isdigit():
                raise ValueError("unrecognized week notation; review week numbers")
            num = int(tok)
            if not 1 <= num <= 53:
                raise ValueError("invalid week interval")
            pipe_weeks.add(num)
        return tuple(sorted(pipe_weeks))
    if cleaned.isdigit() and _matches_positional_mask_digits(cleaned):
        return tuple(range(1, len(cleaned) + 1))
    if (
        not re.fullmatch(r"[0-9-]+", cleaned)
        or "-" not in cleaned
        or re.fullmatch(r"\d{1,2}-\d{1,2}", cleaned)
        or (
            len(cleaned) < 8
            and "--" not in cleaned
            and cleaned.count("-") < 2
            and not _matches_positional_mask_digits(cleaned)
        )
    ):
        return _weeks(cleaned)
    weeks = tuple(idx for idx, ch in enumerate(cleaned, 1) if ch != "-" and idx <= 53)
    return weeks


def _weeks(value: str) -> tuple[int, ...]:
    if not value:
        return ()
    stripped = value.strip()
    if re.fullmatch(r"[0-9-]{8,}", stripped) and "--" in stripped:
        return parse_week_mask(stripped)
    values: set[int] = set()
    for part in re.split(r"[,;\s]+", stripped):
        match = re.fullmatch(r"(\d+)(?:[-–](\d+))?", part)
        if not match:
            raise ValueError("unrecognized week notation; review week numbers")
        first, last = int(match[1]), int(match[2] or match[1])
        if not 1 <= first <= last <= 53:
            raise ValueError("invalid week interval")
        values.update(range(first, last + 1))
    return tuple(sorted(values))


def safe_parse_week_mask(raw: str) -> tuple[int, ...]:
    """Parse a week mask/range safely, returning () on unrecognized free-text."""
    if not raw:
        return ()
    try:
        return parse_week_mask(raw)
    except ValueError:
        return ()


def slot_week_set(slot: ScheduleSlotLike) -> frozenset[int]:
    """Return canonical active week numbers (1..53) for a slot, or empty when unknown."""
    if slot.weeks:
        return frozenset(int(w) for w in slot.weeks if 1 <= int(w) <= 53)
    raw = str(getattr(slot, "weeks_raw", "") or "")
    if not raw:
        return frozenset()
    return frozenset(safe_parse_week_mask(raw))


def slots_share_week(left: ScheduleSlotLike, right: ScheduleSlotLike) -> bool:
    """Return True iff two slots overlap in at least one week.

    Conservative fallback: if either slot has no parsed week numbers (empty),
    treat it as spanning every week so missing data never produces an illegal clash.
    """
    w_left = slot_week_set(left)
    w_right = slot_week_set(right)
    if not w_left or not w_right:
        return True
    return not w_left.isdisjoint(w_right)


def slots_conflict(
    left: ScheduleSlotLike,
    right: ScheduleSlotLike,
    min_gap: int,
    forbid_switch: bool,
) -> bool:
    """Return True iff two slots conflict on period overlap or CS1<->CS2 travel in a shared week."""
    if left.day != right.day:
        return False
    if not slots_share_week(left, right):
        return False
    gap = max(left.start, right.start) - min(left.end, right.end) - 1
    if gap < 0:
        return True
    return {left.campus, right.campus} == PHYSICAL_CAMPUSES and (forbid_switch or gap < min_gap)


def sections_conflict(
    left: ScheduleSectionLike,
    right: ScheduleSectionLike,
    min_gap: int,
    forbid_switch: bool,
) -> bool:
    """Return True iff any slot pair across two sections conflicts in a shared week."""
    for sl_a in left.slots:
        for sl_b in right.slots:
            if slots_conflict(sl_a, sl_b, min_gap, forbid_switch):
                return True
    return False


def section_schedule_signature(
    sec: ScheduleSectionLike,
) -> tuple[tuple[int, int, int, str, tuple[int, ...]], ...]:
    """Canonical week-aware schedule signature for section deduplication.

    Preserves sections with identical day/period/campus but distinct week sets
    (e.g., alternating even/odd Lab subgroups ``A01_A01`` vs ``A01_A02``).
    """
    return tuple(
        sorted(
            (sl.day, sl.start, sl.end, sl.campus, tuple(sorted(slot_week_set(sl))))
            for sl in sec.slots
        )
    )


def day_has_campus_switch(slots: Sequence[ScheduleSlotLike]) -> bool:
    """Return True iff slots on a single weekday include CS1 and CS2 in at least one shared week."""
    cs1 = [sl for sl in slots if sl.campus == "CS1"]
    cs2 = [sl for sl in slots if sl.campus == "CS2"]
    return any(slots_share_week(a, b) for a in cs1 for b in cs2)


def section_has_campus_switch(sec: ScheduleSectionLike) -> bool:
    """Return True iff ``sec`` visits both CS1 and CS2 on the same weekday in a shared week."""
    by_day: dict[int, list[ScheduleSlotLike]] = {}
    for sl in sec.slots:
        by_day.setdefault(sl.day, []).append(sl)
    return any(day_has_campus_switch(day_slots) for day_slots in by_day.values())


def day_has_lunch_clash(slots: Sequence[ScheduleSlotLike]) -> bool:
    """Return True iff slots on a single weekday occupy P6 and P7 in at least one shared week."""
    p6 = [sl for sl in slots if sl.start <= 6 <= sl.end]
    p7 = [sl for sl in slots if sl.start <= 7 <= sl.end]
    return any(slots_share_week(a, b) for a in p6 for b in p7)


def day_week_period_patterns(slots: Sequence[ScheduleSlotLike]) -> tuple[frozenset[int], ...]:
    """Return deduplicated per-week occupied period sets for a single weekday's slots."""
    if not slots:
        return ()
    entries = [(sl, slot_week_set(sl)) for sl in slots]
    known_weeks = sorted({w for _, ws in entries for w in ws})
    if not known_weeks:
        periods = frozenset(p for sl, _ in entries for p in range(sl.start, sl.end + 1))
        return (periods,) if periods else ()
    seen: set[frozenset[int]] = set()
    patterns: list[frozenset[int]] = []
    for w in known_weeks:
        periods = frozenset(
            p for sl, ws in entries if (not ws or w in ws) for p in range(sl.start, sl.end + 1)
        )
        if periods and periods not in seen:
            seen.add(periods)
            patterns.append(periods)
    return tuple(patterns)


def campus(label: str, room: str) -> Campus:
    """Resolve HCMUT campus identifier from explicit label or room code."""
    mapping: dict[str, Campus] = {
        "1": "CS1",
        "cs1": "CS1",
        "2": "CS2",
        "cs2": "CS2",
        "online": "ONLINE",
    }
    if label:
        return mapping.get(norm_alnum(label), "UNKNOWN")
    if re.fullmatch(r"H[1236][- .]\w+", room.upper()):
        return "CS2"
    if re.fullmatch(r"[ABC]\d{1,2}[- .]\w+", room.upper()):
        return "CS1"
    return "UNKNOWN"


def canonicalize_mybk_grade_letter(letter: str | None) -> str | None:
    """Normalize MyBK grade letter aliases (M/MIỄN/MIEN -> MT, Đ/ĐẠT/DAT -> DT)."""
    raw = unicodedata.normalize("NFC", letter or "").strip().upper()
    if not raw or raw in {"--", "-", "N/A"}:
        return None
    return _EXEMPT_PASS_LETTER_ALIASES.get(raw, raw)


def normalize_mybk_grade(
    letter: str | None, score: str | float | None
) -> tuple[str | None, float | None]:
    """Normalize MyBK CTĐT special numeric codes (12=MT, 21=DT, 13/15/17/--=ungraded) and exempt aliases."""
    raw_letter = unicodedata.normalize("NFC", letter or "").strip().upper()
    is_exempt_alias = raw_letter in _EXEMPT_PASS_LETTER_ALIASES
    clean_letter = canonicalize_mybk_grade_letter(letter)
    if is_exempt_alias:
        return clean_letter, None
    if score is None:
        return clean_letter, None
    raw_score = unicodedata.normalize("NFC", str(score)).strip().replace(",", ".")
    if raw_score in {"", "--", "-", "N/A"}:
        return clean_letter, None
    try:
        numeric = float(raw_score)
    except ValueError:
        upper = raw_score.upper()
        if upper in _EXEMPT_PASS_LETTER_ALIASES:
            return clean_letter or _EXEMPT_PASS_LETTER_ALIASES[upper], None
        if upper in {
            "MT",
            "DT",
            "RT",
            "CH",
            "VT",
            "CT",
            "KD",
            "KĐ",
            "V",
            "A+",
            "A",
            "B+",
            "B",
            "C+",
            "C",
            "D+",
            "D",
            "F",
        }:
            return clean_letter or upper, None
        raise ValueError(f"invalid score value: {score!r}") from None
    if numeric == 12.0:
        return clean_letter or "MT", None
    if numeric == 21.0:
        return clean_letter or "DT", None
    if numeric in {13.0, 15.0, 17.0} or numeric > 10.0:
        return clean_letter, None
    return clean_letter, numeric

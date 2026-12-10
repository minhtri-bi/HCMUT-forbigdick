"""Pure schedule, week-mask, campus, and grade-normalization primitives (Layer 0)."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from itertools import combinations
from typing import Any, Literal, Protocol

from .text import norm_alnum, norm_group_key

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
    if re.fullmatch(r"\d{1,2}-\d{1,2}", cleaned):
        return _weeks(cleaned)
    if _matches_positional_mask_digits(cleaned):
        return tuple(idx for idx, ch in enumerate(cleaned, 1) if ch != "-" and idx <= 53)
    if re.fullmatch(r"[0-9-]+", cleaned) and "-" in cleaned:
        tokens = [tok for tok in re.split(r"-+", cleaned) if tok]
        if (
            len(tokens) >= 2
            and all(1 <= len(tok) <= 2 for tok in tokens)
            and all(1 <= int(tok) <= 53 for tok in tokens)
        ):
            nums = [int(tok) for tok in tokens]
            # Explicit dash-separated ISO week list (e.g. "35-38-41", "--35-36-37--", "35-36---39-40",
            # "35-38-01") vs boolean/positional masks (e.g. "1-1-1-1-1-1-1-1" where digits repeat).
            if len(set(nums)) == len(nums) and (len(nums) >= 3 or any(n >= 10 for n in nums)):
                return tuple(sorted(nums))
        if len(cleaned) >= 8 and (cleaned.count("-") >= 2 or "--" in cleaned):
            return tuple(idx for idx, ch in enumerate(cleaned, 1) if ch != "-" and idx <= 53)
    return _weeks(cleaned)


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
        if 1 <= first <= last <= 53:
            values.update(range(first, last + 1))
        elif 30 <= first <= 53 and 1 <= last <= 15:
            # Cross-year HK1 ISO week rollover (e.g. "45-03" -> weeks 45..52 and 1..3; "53-02" -> 53, 1..2)
            values.update(range(first, max(53, first + 1)))
            values.update(range(1, last + 1))
        else:
            raise ValueError("invalid week interval")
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


def busy_slot_week_set(busy: Any) -> frozenset[int]:
    """Return canonical active week numbers (1..53) for a custom busy slot, or empty for all weeks."""
    raw_weeks = busy.get("weeks") if isinstance(busy, Mapping) else getattr(busy, "weeks", ())
    if isinstance(raw_weeks, str):
        parsed_str = safe_parse_week_mask(raw_weeks)
        if parsed_str:
            return frozenset(parsed_str)
    elif raw_weeks:
        cleaned: set[int] = set()
        for w in raw_weeks:
            if isinstance(w, (bool, float)):
                continue
            try:
                wi = int(w)
            except (TypeError, ValueError):
                continue
            if 1 <= wi <= 53:
                cleaned.add(wi)
        if cleaned:
            return frozenset(cleaned)
    raw_mask = (
        busy.get("weeks_raw", "") if isinstance(busy, Mapping) else getattr(busy, "weeks_raw", "")
    )
    if not raw_mask:
        return frozenset()
    return frozenset(safe_parse_week_mask(str(raw_mask)))


def slot_hits_busy_slot(slot: ScheduleSlotLike, busy: Any) -> bool:
    """Return True iff ``slot`` overlaps ``busy`` in day, period, and at least one shared week.

    Conservative fallback: empty week sets on either ``slot`` or ``busy`` mean every week.
    """
    b_day = int(busy["day"]) if isinstance(busy, Mapping) else int(busy.day)
    if slot.day != b_day:
        return False
    b_start = int(busy["start_period"]) if isinstance(busy, Mapping) else int(busy.start_period)
    b_end = int(busy["end_period"]) if isinstance(busy, Mapping) else int(busy.end_period)
    if not (slot.start <= b_end and b_start <= slot.end):
        return False
    w_slot = slot_week_set(slot)
    w_busy = busy_slot_week_set(busy)
    if not w_slot or not w_busy:
        return True
    return not w_slot.isdisjoint(w_busy)


def section_hits_busy_slots(sec: ScheduleSectionLike, busy_slots: Sequence[Any]) -> bool:
    """Return True iff any meeting slot of ``sec`` overlaps any user-defined busy interval."""
    if not busy_slots:
        return False
    return any(slot_hits_busy_slot(sl, b) for sl in sec.slots for b in busy_slots)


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


def group_label_matches(candidate: str, target: str) -> bool:
    """Canonical HCMUT group/subgroup matching (handles L01 <-> L01_L01, L01-L01, L01/L01).

    Prevents false prefix collisions (L01 never matches L010; L01_L02 never matches L01_L01),
    while symmetrically matching a bare base group against its self/subgroup label.
    """
    c_norm = norm_group_key(candidate)
    t_norm = norm_group_key(target)
    if not c_norm or not t_norm:
        return False
    if c_norm == t_norm:
        return True
    if "_" not in t_norm and c_norm.startswith(f"{t_norm}_"):
        return True
    return "_" not in c_norm and t_norm.startswith(f"{c_norm}_")


def section_matches_group(sec_or_group: Any, target_group: str) -> bool:
    """Return True iff a section (or raw group string) matches ``target_group`` canonically."""
    if not target_group or not str(target_group).strip():
        return False
    if isinstance(sec_or_group, str):
        return group_label_matches(sec_or_group, target_group)
    lbl = str(getattr(sec_or_group, "label", "") or "")
    grp = str(getattr(sec_or_group, "group", "") or "")
    return (bool(lbl) and group_label_matches(lbl, target_group)) or (
        bool(grp) and group_label_matches(grp, target_group)
    )


def find_matching_section_for_group[T](sections: Sequence[T], target_group: str) -> T | None:
    """Find best matching section for ``target_group`` with exact > normalized > self-subgroup > base priority."""
    t_raw = str(target_group or "").strip()
    if not t_raw or not sections:
        return None
    t_up = t_raw.upper()
    t_norm = norm_group_key(t_raw)
    if not t_norm:
        return None

    # Pass 1: exact match on full section label (e.g. L01 -> L01, L01_L02 -> L01_L02)
    for s in sections:
        lbl = str(getattr(s, "label", "") or "").strip().upper()
        if lbl == t_up:
            return s
    # Pass 2: normalized match on full section label (e.g. L01-L02 -> L01_L02)
    for s in sections:
        lbl = norm_group_key(str(getattr(s, "label", "") or ""))
        if lbl == t_norm:
            return s
    # Pass 3: self-doubled lecture+lab label (e.g. L01 -> L01_L01 BEFORE L01_L02!)
    if "_" not in t_norm:
        doubled = f"{t_norm}_{t_norm}"
        for s in sections:
            lbl = norm_group_key(str(getattr(s, "label", "") or ""))
            if lbl == doubled:
                return s
    # Pass 4: base group match (e.g. L01 -> group="L01", subgroup="L02" when L01/L01_L01 absent)
    for s in sections:
        grp = str(getattr(s, "group", "") or "").strip().upper()
        if grp == t_up or norm_group_key(grp) == t_norm:
            return s
    for s in sections:
        if section_matches_group(s, t_raw):
            return s
    return None


def section_has_campus_switch(sec: ScheduleSectionLike) -> bool:
    """Return True iff ``sec`` visits both CS1 and CS2 on the same weekday in a shared week."""
    by_day: dict[int, list[ScheduleSlotLike]] = {}
    for sl in sec.slots:
        by_day.setdefault(sl.day, []).append(sl)
    return any(day_has_campus_switch(day_slots) for day_slots in by_day.values())


def section_has_internal_campus_violation(
    sec: ScheduleSectionLike,
    min_gap: int,
    forbid_switch: bool,
) -> bool:
    """Return True iff two slots inside the SAME section violate CS1<->CS2 travel in a shared week."""
    if len(sec.slots) < 2:
        return False
    for sl_a, sl_b in combinations(sec.slots, 2):
        if sl_a.day != sl_b.day:
            continue
        if not slots_share_week(sl_a, sl_b):
            continue
        if {sl_a.campus, sl_b.campus} == PHYSICAL_CAMPUSES:
            gap = max(sl_a.start, sl_b.start) - min(sl_a.end, sl_b.end) - 1
            if forbid_switch or gap < min_gap:
                return True
    return False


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


@dataclass(frozen=True, slots=True)
class WeekdayFreeMetrics:
    """Week-aware weekday free-time, half-day, peak-load, and week-packing geometry (Layer 0)."""

    study_days: int
    free_weekdays: int
    consecutive_free_weekday_pairs: int
    free_half_days: int
    effective_avg_free_weekdays: float
    effective_avg_free_half_days: float
    avg_weekly_periods: float
    peak_weekly_periods: int
    week_packed_pairs: int
    max_daily_periods: int
    idle_periods: int
    campus_switches: int
    has_saturday: bool
    has_sunday: bool = False


def compute_weekday_free_metrics(
    day_slots_by_day: Mapping[int, Sequence[ScheduleSlotLike]],
    *,
    course_codes_by_day: Mapping[int, Sequence[str]] | None = None,
) -> WeekdayFreeMetrics:
    """Compute canonical week-aware weekday free-time, peak load, and disjoint-week packing metrics.

    Conservative fallback: any slot with an empty week set ``frozenset()`` is treated as active
    in EVERY week of ``term_weeks`` so missing/unparsed week data never inflates free-time scores.
    """
    normalized_by_day: dict[int, list[tuple[ScheduleSlotLike, frozenset[int], str]]] = {}
    all_known_weeks: set[int] = set()
    for day, slots in day_slots_by_day.items():
        if not slots:
            continue
        raw_codes = course_codes_by_day.get(day) if course_codes_by_day is not None else None
        entries: list[tuple[ScheduleSlotLike, frozenset[int], str]] = []
        for idx, sl in enumerate(slots):
            w_set = slot_week_set(sl)
            all_known_weeks.update(w_set)
            c_code = (
                str(raw_codes[idx]).strip().upper()
                if raw_codes is not None and idx < len(raw_codes)
                else ""
            )
            entries.append((sl, w_set, c_code))
        if entries:
            normalized_by_day[int(day)] = entries

    term_weeks: tuple[int, ...] = tuple(sorted(all_known_weeks)) if all_known_weeks else (1,)
    num_weeks = len(term_weeks)

    study_days = sum(1 for entries in normalized_by_day.values() if entries)
    free_weekday_flags = {d: (d not in normalized_by_day) for d in range(2, 7)}
    free_weekdays = sum(1 for is_free in free_weekday_flags.values() if is_free)
    consecutive_free_weekday_pairs = sum(
        1 for d in range(2, 6) if free_weekday_flags[d] and free_weekday_flags[d + 1]
    )

    free_half_days = 0
    for d in range(2, 7):
        entries_d = normalized_by_day.get(d, ())
        has_am = any(sl.start <= 6 and sl.end >= 1 for sl, _, _ in entries_d)
        has_pm = any(sl.start <= 12 and sl.end >= 7 for sl, _, _ in entries_d)
        if not has_am:
            free_half_days += 1
        if not has_pm:
            free_half_days += 1

    eff_free_weekdays_sum = 0
    eff_free_half_days_sum = 0
    weekly_period_totals: list[int] = []
    for w in term_weeks:
        free_wd_w = 0
        free_hd_w = 0
        periods_w = 0
        for d in range(2, 7):
            active_d = [sl for sl, ws, _ in normalized_by_day.get(d, ()) if not ws or w in ws]
            if not active_d:
                free_wd_w += 1
                free_hd_w += 2
            else:
                if not any(sl.start <= 6 and sl.end >= 1 for sl in active_d):
                    free_hd_w += 1
                if not any(sl.start <= 12 and sl.end >= 7 for sl in active_d):
                    free_hd_w += 1
                periods_w += len({p for sl in active_d for p in range(sl.start, sl.end + 1)})
        for d in (7, 8):
            active_d = [sl for sl, ws, _ in normalized_by_day.get(d, ()) if not ws or w in ws]
            if active_d:
                periods_w += len({p for sl in active_d for p in range(sl.start, sl.end + 1)})
        eff_free_weekdays_sum += free_wd_w
        eff_free_half_days_sum += free_hd_w
        weekly_period_totals.append(periods_w)

    effective_avg_free_weekdays = round(eff_free_weekdays_sum / num_weeks, 2)
    effective_avg_free_half_days = round(eff_free_half_days_sum / num_weeks, 2)
    avg_weekly_periods = round(sum(weekly_period_totals) / num_weeks, 1)
    peak_weekly_periods = max(weekly_period_totals, default=0)

    week_packed_keys: set[tuple[int, str, str]] = set()
    week_packed_anonymous = 0
    for d, entries_d in normalized_by_day.items():
        n_ent = len(entries_d)
        for i in range(n_ent):
            sl_i, _ws_i, code_i = entries_d[i]
            for j in range(i + 1, n_ent):
                sl_j, _ws_j, code_j = entries_d[j]
                if code_i and code_j and code_i == code_j:
                    continue
                if (
                    sl_i.start <= sl_j.end
                    and sl_j.start <= sl_i.end
                    and not slots_share_week(sl_i, sl_j)
                ):
                    if code_i and code_j:
                        a_c, b_c = (code_i, code_j) if code_i < code_j else (code_j, code_i)
                        week_packed_keys.add((d, a_c, b_c))
                    else:
                        week_packed_anonymous += 1
    week_packed_pairs = len(week_packed_keys) + week_packed_anonymous

    idle_total = 0
    max_daily_periods = 0
    switches_total = 0
    for slots in day_slots_by_day.values():
        if not slots:
            continue
        patterns = day_week_period_patterns(slots)
        if patterns:
            idle_total += max((max(ps) - min(ps) + 1) - len(ps) for ps in patterns)
            max_daily_periods = max(max_daily_periods, max(len(ps) for ps in patterns))
        if day_has_campus_switch(slots):
            switches_total += 1
    has_saturday = bool(normalized_by_day.get(7))
    has_sunday = bool(normalized_by_day.get(8))

    return WeekdayFreeMetrics(
        study_days=study_days,
        free_weekdays=free_weekdays,
        consecutive_free_weekday_pairs=consecutive_free_weekday_pairs,
        free_half_days=free_half_days,
        effective_avg_free_weekdays=effective_avg_free_weekdays,
        effective_avg_free_half_days=effective_avg_free_half_days,
        avg_weekly_periods=avg_weekly_periods,
        peak_weekly_periods=peak_weekly_periods,
        week_packed_pairs=week_packed_pairs,
        max_daily_periods=max_daily_periods,
        idle_periods=idle_total,
        campus_switches=switches_total,
        has_saturday=has_saturday,
        has_sunday=has_sunday,
    )


def campus(label: str, room: str) -> Campus:
    """Resolve HCMUT campus identifier from explicit label or room code (always falls back to room)."""
    norm_lbl = norm_alnum(label or "")
    if norm_lbl:
        if norm_lbl in {
            "1",
            "cs1",
            "cs 1",
            "bk cs1",
            "bk cs 1",
            "co so 1",
            "coso 1",
            "coso1",
            "ly thuong kiet",
            "ltk",
        } or bool(re.search(r"\b(?:cs\s*1|co\s*so\s*1)\b", norm_lbl)):
            return "CS1"
        if norm_lbl in {
            "2",
            "cs2",
            "cs 2",
            "bk cs2",
            "bk cs 2",
            "co so 2",
            "coso 2",
            "coso2",
            "di an",
            "lang dai hoc",
        } or bool(re.search(r"\b(?:cs\s*2|co\s*so\s*2)\b", norm_lbl)):
            return "CS2"
        if (
            "online" in norm_lbl
            or "truc tuyen" in norm_lbl
            or "elearning" in norm_lbl
            or "e learning" in norm_lbl
        ):
            return "ONLINE"

    room_raw = (room or "").strip()
    room_u = room_raw.upper()
    room_norm = norm_alnum(room_raw)
    if room_norm and (
        "online" in room_norm
        or "truc tuyen" in room_norm
        or "elearning" in room_norm
        or "e learning" in room_norm
    ):
        return "ONLINE"
    if re.fullmatch(r"H[1236][- .]\w+", room_u):
        return "CS2"
    if re.fullmatch(r"[ABC]\d{1,2}[- .]\w+", room_u):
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

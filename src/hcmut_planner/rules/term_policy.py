"""Semester defaults and hard bounds, independent of the registration round."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import Literal

from ..domain.models import InteractiveFilter, WorkspaceData
from ..domain.text import is_summer_term
from .config import CREDIT_FLOOR_MIN_CREDITS


@dataclass(frozen=True, slots=True)
class TermPolicy:
    kind: Literal["summer", "standard", "unknown"]
    credit_floor: int
    credit_cap: int
    default_min_credits: int
    default_max_credits: int

    @property
    def is_summer(self) -> bool:
        return self.kind == "summer"

    def to_dict(self) -> dict[str, str | int]:
        return asdict(self)


# A main-term default is not a hard registration cap. Keep the legacy override range.
_SUMMER = TermPolicy("summer", 0, 8, 0, 8)
_MAIN = TermPolicy("standard", CREDIT_FLOOR_MIN_CREDITS, 30, 14, 18)
_UNKNOWN = TermPolicy("unknown", CREDIT_FLOOR_MIN_CREDITS, 30, 14, 18)


def term_policy(term: str) -> TermPolicy:
    raw = term.strip().upper()
    # An opaque MyBK hocKyId can also end in 3. It is not a term code.
    if raw.startswith("HK_"):
        return _UNKNOWN
    if is_summer_term(raw):
        return _SUMMER
    if re.fullmatch(r"(?:HK)?(?:20)?\d{2}[12](?:[_-](?:D\d+|HC|BS))?", raw):
        return _MAIN
    return _UNKNOWN


def effective_filter(ws: WorkspaceData, flt: InteractiveFilter) -> InteractiveFilter:
    """Normalize old snapshots and direct solver requests, not just the browser defaults."""
    policy = term_policy(ws.term)
    if not policy.is_summer:
        return flt if flt.budget_vnd is None else flt.model_copy(update={"budget_vnd": None})
    high = min(flt.max_credits, policy.credit_cap)
    low = flt.min_credits if flt.min_credits <= high else policy.default_min_credits
    if (low, high) == (flt.min_credits, flt.max_credits):
        return flt
    return flt.model_copy(update={"min_credits": low, "max_credits": high})

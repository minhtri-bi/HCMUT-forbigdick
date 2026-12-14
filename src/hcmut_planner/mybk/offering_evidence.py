"""Public DKMH group evidence and explicit MyBK billing fields (no I/O)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from ..domain.models import OfferingState, WorkspaceSection
from ..domain.text import fold_vi

# MyBK's “Dự thính hè” group table; N01/D1 are not summer demand labels.
SUMMER_DEMAND_GROUPS = frozenset({"N1--", "N2--", "N12-", "N21-"})
BILLABLE_KEYS = (
    "billable_credits",
    "billableCredits",
    "tuitionCredits",
    "numOfTuitionCredits",
    "numOfFeeCredits",
    "feeCredits",
    "soTinChiHocPhi",
    "soTcHocPhi",
    "tcHocPhi",
    "tinChiHocPhi",
    "sotcHP",
    "sotchp",
    "tc_hoc_phi",
)
BILLING_TERM_KEYS = (
    "billing_term",
    "billingTerm",
    "tuitionSemester",
    "hocKyTinhPhi",
    "hocKyHocPhi",
)
BILLING_PROGRAM_KEYS = ("billing_program", "billingProgram", "tuitionProgram", "chuongTrinhHocPhi")
BILLABLE_HEADERS = {
    "tc hoc phi",
    "tin chi hoc phi",
    "so tc hoc phi",
    "so tin chi hoc phi",
    "tc hp",
    "tchp",
    "billable credits",
}


def first_field(source: dict[str, Any], keys: tuple[str, ...]) -> str:
    for key in keys:
        value = source.get(key)
        if type(value) in (str, int, float) and str(value).strip():
            return str(value).strip()
    return ""


def billable_count(raw: str) -> int | None:
    match = re.fullmatch(r"(\d{1,3})(?:[.,]0+)?", raw.strip())
    if match and (value := int(match[1])) <= 128:
        return value
    return None


def demand_notice(text: str) -> bool:
    folded = fold_vi(text)
    return bool(re.search(r"\bnhu cau\b", folded)) and not re.search(
        r"\b(?:khong|chua)(?: co| dang ky| ghi nhan| mo)? nhu cau\b", folded
    )


@dataclass(slots=True)
class DkmhOffering:
    sections: list[WorkspaceSection]
    # None = no evidence. () = demand explicitly observed, no group supplied.
    demand_groups: tuple[str, ...] | None = None

    def __bool__(self) -> bool:
        return bool(self.sections) or self.demand_groups is not None

    @property
    def state(self) -> OfferingState:
        if any(s.slots and not s.has_tba for s in self.sections):
            return "scheduled"
        if self.sections:
            return "tba"
        return "demand" if self.demand_groups is not None else "empty"

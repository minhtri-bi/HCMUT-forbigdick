"""Course choices during a confirmed MyBK demand round. No timetable or seat claims."""

from __future__ import annotations

from time import monotonic
from typing import Any

from ortools.sat.python import cp_model

from ..domain.models import InteractiveFilter, WorkspaceData
from ..rules.tuition import FeeItem, quote_tuition, section_fee
from .constraints import CourseConstraintSpec
from .context import SolveContext


def demand_fees(ws: WorkspaceData, ctx: SolveContext) -> dict[str, FeeItem]:
    if ctx.planning_state != "demand":
        return {}
    return {
        code: section_fee(ws, ctx.courses_by_code[code], ctx.d1_original_sec.get(code))
        for code in ctx.solvable_codes
    }


def recommend_demand(
    ws: WorkspaceData,
    flt: InteractiveFilter,
    ctx: SolveContext,
    spec: CourseConstraintSpec,
    model: cp_model.CpModel,
    take: dict[str, cp_model.IntVar],
    fees: dict[str, FeeItem],
) -> tuple[list[dict[str, Any]], str]:
    """Enumerate the same scored academic model without inventing groups to cover missing times."""
    solver = cp_model.CpSolver()
    solver.parameters.num_search_workers = 1
    deadline = monotonic() + flt.time_limit_seconds
    plans: list[dict[str, Any]] = []
    passed = ctx.effective_passed(flt.assume_current_term_passed)
    while len(plans) < min(12, flt.max_clusters):
        remaining = deadline - monotonic()
        if remaining <= 0:
            return plans, "TIME_LIMIT"
        solver.parameters.max_time_in_seconds = remaining
        status = solver.solve(model)
        if status == cp_model.UNKNOWN:
            return plans, "TIME_LIMIT"
        if status == cp_model.INFEASIBLE:
            break
        if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            raise ValueError("Không thể đánh giá tổ hợp đăng ký nhu cầu.")
        added = {c for c, var in take.items() if solver.boolean_value(var)}
        selected = added | set(ctx.d1_map)
        new = sum(spec.credit_value(c) for c in selected - passed)
        unlocked = ctx.new_unlocks(selected, new)
        codes = sorted(selected)
        plans.append(
            {
                "courses": [
                    {
                        "code": c,
                        "name": ctx.courses_by_code[c].name,
                        "credits": spec.credit_value(c),
                        "reason": "Đã đăng ký nhu cầu"
                        if c in ctx.d1_map
                        else ctx.assessments[c].reason,
                    }
                    for c in codes
                ],
                "total_credits": ctx.d1_credits + sum(spec.credit_value(c) for c in added),
                "term_new_credits": new,
                "unlocks_total": len(unlocked),
                "unlocked_codes": unlocked,
                "tuition": quote_tuition(ws, (fees[c] for c in codes)),
            }
        )
        if not take:
            break
        model.add_bool_or([~v if c in added else v for c, v in take.items()])
    return plans, "DEMAND" if plans else "INFEASIBLE"

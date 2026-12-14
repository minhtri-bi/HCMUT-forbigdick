"""Single write-gate store for per-session workspace, CP-SAT solve memos, and CTĐT binding (Layer 5).

Enforces the invariant that EVERY mutation to ``workspace`` flows through
``WorkspaceStore.set_workspace_locked()``, automatically bumping ``workspace_version``
and invalidating per-session CP-SAT solve & variant LRU memos.
"""

from __future__ import annotations

import copy
import inspect
import re
import secrets
import threading
import zlib
from collections import OrderedDict
from collections.abc import Callable, Sequence
from concurrent.futures import Future
from contextlib import nullcontext
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import Any

from pydantic_core import from_json, to_json

from ..catalog.matcher import (
    build_program_enrichment,
    match_program_for_workspace,
    search_aux_catalog_courses,
    search_tctd_catalog_courses,
)
from ..catalog.store import empty_overlay, get_program_by_id
from ..domain.calendar_math import parse_semester_number
from ..domain.grade import is_grade_passed
from ..domain.models import (
    _VALID_CLASS_PREFIXES,
    CustomBusySlot,
    InteractiveFilter,
    Rule,
    WorkspaceCourse,
    WorkspaceData,
)
from ..planner.repair import repair_plan
from ..planner.solver import solve_interactive
from ..planner.variants import enumerate_cluster_variants
from ..rules.academic import is_non_gpa_category_or_code
from ..rules.tctd import TctdStudentContext
from ..rules.term_policy import effective_filter, term_policy
from ..rules.tracks import (
    detect_class_prefix_from_progress,
    summarize_workspace_prefixes,
)
from ..rules.tuition import tuition_policy_id
from ..rules.zero_credit import classify_zero_credit_course
from .errors import CLOUD_MAX_SOLVE_TIME_SECONDS, StaleWorkspaceError
from .queues import FifoSolveGate


def _fn_accepts_kwarg(fn: Callable[..., Any], kwarg_name: str) -> bool:
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False
    if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
        return True
    return kwarg_name in params


def _update_filter_after_extra_courses(
    cur_flt: InteractiveFilter,
    target_codes: list[str],
    *,
    force_include: bool = False,
) -> tuple[InteractiveFilter, list[str]]:
    """Unhide added/restored codes from excluded_codes and optionally force-include them."""
    target_set = {c.strip().upper() for c in target_codes if c and c.strip()}
    if not target_set:
        return cur_flt, []

    unhidden_codes: list[str] = []
    next_excluded_list: list[str] = []
    for raw_ex in cur_flt.excluded_codes:
        norm_ex = raw_ex.strip().upper()
        if norm_ex in target_set:
            if norm_ex not in unhidden_codes:
                unhidden_codes.append(norm_ex)
        else:
            next_excluded_list.append(raw_ex)

    updates: dict[str, Any] = {}
    next_excluded = tuple(next_excluded_list)
    if next_excluded != cur_flt.excluded_codes:
        updates["excluded_codes"] = next_excluded

    if force_include:
        merged_force = tuple(dict.fromkeys([*cur_flt.force_include_codes, *target_codes]))
        if merged_force != cur_flt.force_include_codes:
            updates["force_include_codes"] = merged_force

    if not updates:
        return cur_flt, unhidden_codes
    return cur_flt.model_copy(update=updates), unhidden_codes


def _workspace_d1_credits(ws: WorkspaceData) -> int:
    """Return total credits across already-registered D1/Đ2 courses present in ``ws``."""
    courses_by_code = {c.code.strip().upper(): c for c in ws.courses if c.code.strip()}
    return sum(
        courses_by_code[code.strip().upper()].credits
        for code in ws.registered_d1
        if code.strip().upper() in courses_by_code
    )


def _same_offering_term(first: str, second: str) -> bool:
    if first.strip().upper() == second.strip().upper():
        return bool(first.strip())
    # A registration round can change without changing the semester.
    if first.upper().startswith("HK_") or second.upper().startswith("HK_"):
        return False
    a = parse_semester_number(first.replace("_", " "), default=0)
    return bool(a and a == parse_semester_number(second.replace("_", " "), default=0))


def _default_credit_max(ws: WorkspaceData) -> int:
    policy = term_policy(ws.term)
    if policy.is_summer:
        return policy.default_max_credits
    return min(policy.credit_cap, max(policy.default_max_credits, _workspace_d1_credits(ws)))


def _filter_key(ws: WorkspaceData, flt: InteractiveFilter) -> bytes:
    data = flt.model_dump_json().encode()
    if term_policy(ws.term).is_summer:
        return tuition_policy_id(ws.term).encode() + b"\0" + data
    return data


def _identify_plans(result: dict[str, Any] | None) -> dict[str, Any] | None:
    """Bind issued IDs to this publication, never to a reusable solver memo."""
    if not result or not result.get("clusters"):
        return result
    return {
        **result,
        "clusters": [
            {**plan, "selection_id": secrets.token_hex(16)} for plan in result["clusters"]
        ],
    }


_SOLVE_MEMO_BYTES = 512 * 1024
_VARIANT_MEMO_BYTES = 1024 * 1024


def _pack_result(result: dict[str, Any]) -> bytes:
    return zlib.compress(to_json(result), level=1)


def _unpack_result(data: bytes) -> dict[str, Any]:
    return from_json(zlib.decompress(data), cache_strings="keys")


@dataclass(frozen=True)
class SolveSnapshot:
    version: int
    revision: int
    flt: InteractiveFilter
    payload: dict[str, Any] | bytes | None

    @cached_property
    def result(self) -> dict[str, Any] | None:
        # Demo sessions share only immutable bytes, never a published plan or its ID.
        if isinstance(self.payload, bytes):
            return _identify_plans(from_json(self.payload))
        return self.payload


class WorkspaceStore:
    """Single write gate for per-session ``workspace``, version tracking, and solver memos."""

    def __init__(
        self,
        *,
        root_dir: Path,
        lock: threading.Lock,
        public_demo: bool = False,
        cloud_mode: bool = False,
        solve_gate: FifoSolveGate | None = None,
        workspace: WorkspaceData | None = None,
        workspace_version: int = 0,
        default_prefixes: tuple[str, ...] = (),
        last_filter: InteractiveFilter | None = None,
        last_result: dict[str, Any] | None = None,
        catalog_overlay: dict[str, Any] | None = None,
        last_catalog_check_at: float = 0.0,
    ) -> None:
        self.root_dir = root_dir
        self.lock = lock
        self.public_demo = public_demo
        self.cloud_mode = cloud_mode
        self.solve_gate = solve_gate

        self._workspace: WorkspaceData | None = workspace
        self.version: int = int(workspace_version)
        # RAM only: an uploaded workspace must never be able to claim a login.
        self.scan_generation: int | None = None
        self.default_prefixes: tuple[str, ...] = tuple(default_prefixes)
        self.closed = False
        self.request_revision = 0
        self.snapshot = SolveSnapshot(
            self.version,
            0,
            self.clamp_filter_for_mode(last_filter or InteractiveFilter()),
            _identify_plans(last_result),
        )
        self.catalog_overlay: dict[str, Any] = (
            catalog_overlay if catalog_overlay is not None else empty_overlay()
        )
        self.last_catalog_check_at: float = float(last_catalog_check_at)
        self._solve_memo: OrderedDict[tuple[int, bytes], bytes] = OrderedDict()
        self._inflight: dict[tuple[int, bytes], Future[bytes]] = {}
        self._variants_memo: OrderedDict[tuple[int, bytes, int, int], dict[str, bytes]] = (
            OrderedDict()
        )
        self._previews: OrderedDict[tuple[int, str], bytes] = OrderedDict()
        self._repairs: OrderedDict[tuple[int, str], bytes] = OrderedDict()
        self._repair_sources: dict[tuple[int, str], bytes] = {}
        self._orig_program_meta: tuple[str, str, str, int | None, int] | None = None
        self._orig_courses: tuple[WorkspaceCourse, ...] | None = None

    @property
    def last_filter(self) -> InteractiveFilter:
        return self.snapshot.flt

    @property
    def last_result(self) -> dict[str, Any] | None:
        return self.snapshot.result

    def require_current_locked(self, version: int, revision: int) -> None:
        if self.closed or self.version != version or self.request_revision != revision:
            raise StaleWorkspaceError()

    def publish_locked(
        self, version: int, revision: int, flt: InteractiveFilter, result: dict[str, Any] | None
    ) -> None:
        self.require_current_locked(version, revision)
        self.snapshot = SolveSnapshot(
            version, revision, self.clamp_filter_for_mode(flt), _identify_plans(result)
        )
        self._variants_memo.clear()
        self._previews.clear()
        self._repairs.clear()
        self._repair_sources.clear()

    @property
    def workspace(self) -> WorkspaceData | None:
        return self._workspace

    @property
    def is_ephemeral(self) -> bool:
        return self.public_demo or self.cloud_mode

    @property
    def cache_path(self) -> Path:
        return self.root_dir / "data" / "cache" / "latest_workspace.json"

    def has_cache(self) -> bool:
        return (not self.is_ephemeral) and self.cache_path.exists()

    def is_demo_workspace(self) -> bool:
        ws = self._workspace
        if ws is None:
            return False
        mode = str(ws.scan_audit.source_mode or "").strip().lower()
        return mode == "demo" or mode.startswith("catalog_demo:")

    def clear_memos_locked(self) -> None:
        """Discard solve, variant and repair memos (caller holds ``self.lock``)."""
        self._solve_memo.clear()
        self._variants_memo.clear()
        self._previews.clear()
        self._repairs.clear()

    def set_workspace_locked(
        self,
        ws: WorkspaceData | None,
        *,
        clear_orig_meta: bool = False,
        clear_memos: bool = True,
        save_cache: bool = False,
        filter_override: InteractiveFilter | None = None,
        default_prefixes: tuple[str, ...] | None = None,
        preserve_baseline: bool = False,
        reuse_unchanged: bool = False,
        demo_result: bytes | None = None,
    ) -> int:
        """Single atomic write gate for ``workspace`` (caller MUST hold ``self.lock``).

        Automatically bumps ``self.version``, invalidates memos, and optionally persists
        the local disk cache when not running in ephemeral cloud/demo mode.
        """
        if self.closed:
            raise StaleWorkspaceError()
        # Only same-login refreshes can carry a memo across versions. Audit timestamps
        # and cache provenance are scan metadata, not solver inputs.
        previous = self._workspace
        if (
            ws is not None
            and previous is not None
            and not _same_offering_term(previous.term, ws.term)
        ):
            preserve_baseline = False
            default_prefixes = default_prefixes or ()
            filter_override = InteractiveFilter.model_validate(
                {
                    "min_credits": term_policy(ws.term).default_min_credits,
                    "max_credits": _default_credit_max(ws),
                    "custom_busy_slots": (filter_override or self.last_filter).custom_busy_slots,
                    "allowed_prefixes": default_prefixes,
                },
                context={"workspace_prefixes": default_prefixes},
            )
        next_filter = self._effective_filter(ws, filter_override or self.last_filter)
        carry = None
        if (
            reuse_unchanged
            and filter_override is not None
            and ws is not None
            and self._workspace is not None
        ):
            filter_key = _filter_key(ws, next_filter)
            cached = self._solve_memo.get((self.version, filter_key))
            if (
                cached is not None
                and self._workspace.scan_audit.failed_codes == ws.scan_audit.failed_codes
                and self._workspace.model_copy(update={"scan_audit": ws.scan_audit}) == ws
            ):
                carry = (filter_key, cached)
        self._workspace = ws
        if clear_orig_meta:
            self._orig_program_meta = None
            self._orig_courses = None
        self.version += 1
        self.request_revision += 1
        if preserve_baseline:
            # Transfer existing compressed variants without keeping a second copy.
            for key, variants in self._variants_memo.items():
                self._repair_sources.update(
                    ((key[2], token), data) for token, data in variants.items()
                )
            self._repair_sources.update(self._repairs)
            size = sum(map(len, self._repair_sources.values()))
            while len(self._repair_sources) > 1 and size > _VARIANT_MEMO_BYTES:
                size -= len(self._repair_sources.pop(next(iter(self._repair_sources))))
        else:
            self._repair_sources.clear()
            self.snapshot = SolveSnapshot(
                self.version,
                self.request_revision,
                next_filter,
                demo_result,
            )
        if clear_memos:
            self.clear_memos_locked()
            if carry is not None:
                self._solve_memo[(self.version, carry[0])] = carry[1]
        else:
            self._previews.clear()
            self._repairs.clear()
        if default_prefixes is not None:
            self.default_prefixes = tuple(default_prefixes)
        if save_cache and ws is not None and not self.is_ephemeral:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            self.cache_path.write_text(ws.model_dump_json(indent=2), encoding="utf-8")
        return self.version

    def merge_live_sections_locked(
        self,
        updated_ws: WorkspaceData,
        fetched_codes: set[str],
    ) -> int | None:
        """Merge refreshed live sections/courses into current workspace via single write gate."""
        cur_ws = self._workspace
        if (
            cur_ws is None
            or not fetched_codes
            or not _same_offering_term(cur_ws.term, updated_ws.term)
        ):
            return None
        new_secs = [s for s in updated_ws.sections if s.code.strip().upper() in fetched_codes]
        fresh_courses = {c.code: c for c in updated_ws.courses if c.code in fetched_codes}
        courses = tuple(fresh_courses.pop(c.code, c) for c in cur_ws.courses) + tuple(
            fresh_courses.values()
        )
        states = cur_ws.offering_states | {
            code: state
            for code, state in updated_ws.offering_states.items()
            if code in fetched_codes
        }
        groups = {
            code: labels
            for code, labels in cur_ws.demand_groups.items()
            if code not in fetched_codes
        }
        groups.update(
            (code, labels)
            for code, labels in updated_ws.demand_groups.items()
            if code in fetched_codes
        )
        old_secs = [s for s in cur_ws.sections if s.code in fetched_codes]
        same_evidence = (
            courses == cur_ws.courses
            and states == cur_ws.offering_states
            and groups == cur_ws.demand_groups
            and cur_ws.billing_program == updated_ws.billing_program
        )
        if same_evidence and new_secs == old_secs:
            return self.version
        kept_secs = [s for s in cur_ws.sections if s.code.strip().upper() not in fetched_codes]
        merged = cur_ws.model_copy(
            update={
                "courses": courses,
                "sections": (*kept_secs, *new_secs),
                "offering_states": states,
                "demand_groups": groups,
                "billing_program": updated_ws.billing_program,
            }
        )
        # A seat change can be repaired; changed summer availability, fees or meetings
        # require a fresh plan. Never present an old timetable as a demand proposal.
        preserve = not term_policy(cur_ws.term).is_summer or (
            same_evidence
            and len(new_secs) == len(old_secs)
            and all(
                a.model_copy(update={"registered": b.registered, "capacity": b.capacity}) == b
                for a, b in zip(old_secs, new_secs, strict=True)
            )
        )
        return self.set_workspace_locked(merged, preserve_baseline=preserve)

    def clear_locked(self) -> int:
        """Reset workspace, filter, result, and memos atomically (caller holds ``self.lock``)."""
        self.scan_generation = None
        ws_ver = self.set_workspace_locked(
            None,
            clear_orig_meta=True,
            clear_memos=True,
            filter_override=InteractiveFilter(),
            default_prefixes=(),
        )
        return ws_ver

    def clamp_filter_for_mode(self, flt: InteractiveFilter) -> InteractiveFilter:
        return self._effective_filter(self._workspace, flt)

    def _effective_filter(
        self, ws: WorkspaceData | None, flt: InteractiveFilter
    ) -> InteractiveFilter:
        if ws is not None:
            flt = effective_filter(ws, flt)
        if (
            self.cloud_mode or self.public_demo
        ) and flt.time_limit_seconds > CLOUD_MAX_SOLVE_TIME_SECONDS:
            return flt.model_copy(update={"time_limit_seconds": CLOUD_MAX_SOLVE_TIME_SECONDS})
        return flt

    def solve_with_gate_and_memo(
        self,
        ws: WorkspaceData,
        flt: InteractiveFilter,
        overlay: dict[str, Any],
        ws_ver: int,
    ) -> dict[str, Any]:
        """Run CP-SAT solve through FifoSolveGate with 4-entry per-session LRU memoization.

        MUST be called WITHOUT holding ``self.lock``.
        """
        eff_flt = self._effective_filter(ws, flt)
        memo_key = (ws_ver, _filter_key(ws, eff_flt))
        with self.lock:
            cached = self._solve_memo.get(memo_key)
            if cached is not None:
                self._solve_memo.move_to_end(memo_key)
            flight = self._inflight.get(memo_key)
            leader = flight is None
            if cached is None and flight is None:
                flight = self._inflight[memo_key] = Future()
            gate = self.solve_gate

        if cached is not None:
            return _unpack_result(cached)
        assert flight is not None
        if not leader:
            return _unpack_result(flight.result())

        try:
            with gate.slot() if gate is not None else nullcontext():
                with self.lock:
                    if self.closed or self.version != ws_ver:
                        raise StaleWorkspaceError()
                result = solve_interactive(ws, eff_flt, catalog_overlay=overlay)
                if "term_policy" in result:
                    result["term_policy"]["default_max_credits"] = _default_credit_max(ws)
            packed = _pack_result(result)
            with self.lock:
                if not self.closed and self.version == ws_ver:
                    memo = self._solve_memo
                    memo[memo_key] = packed
                    while (
                        len(memo) > 4
                        or sum(len(k[1]) + len(v) for k, v in memo.items()) > _SOLVE_MEMO_BYTES
                    ):
                        memo.popitem(last=False)
            flight.set_result(packed)
            return result
        except BaseException as exc:
            flight.set_exception(exc)
            raise
        finally:
            with self.lock:
                del self._inflight[memo_key]

    def get_cluster_variants(
        self,
        rank: int,
        *,
        flt: InteractiveFilter | None = None,
        max_variants: int = 24,
        base_selection_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Enumerate (and LRU-cache) conflict-free variants for one solved cluster rank.

        MUST be called WITHOUT holding ``self.lock``.
        """
        eff_max = max(1, min(30, int(max_variants)))
        with self.lock:
            ws = self._workspace
            snapshot = self.snapshot
            res_snap = self.last_result
            last_flt = self.last_filter
            overlay_snap = self.catalog_overlay
            ws_ver = self.version
            if ws is None or not isinstance(res_snap, dict):
                return []
            target_cluster = next(
                (
                    cl
                    for cl in res_snap.get("clusters", ())
                    if isinstance(cl, dict) and int(cl.get("rank", 0)) == rank
                ),
                None,
            )
            if target_cluster is None:
                return []
            if snapshot.version != ws_ver or (
                base_selection_id is not None
                and target_cluster["selection_id"] != base_selection_id
            ):
                raise StaleWorkspaceError()
            eff_flt = self._effective_filter(ws, flt or last_flt)
            if (
                term_policy(ws.term).is_summer
                and last_flt.budget_vnd is not None
                and (eff_flt.budget_vnd is None or eff_flt.budget_vnd > last_flt.budget_vnd)
            ):
                eff_flt = eff_flt.model_copy(update={"budget_vnd": last_flt.budget_vnd})
            memo_key = (ws_ver, _filter_key(ws, eff_flt), int(rank), eff_max)
            cached = self._variants_memo.get(memo_key)
            if cached is not None:
                self._variants_memo.move_to_end(memo_key)
        if cached is not None:
            return [_unpack_result(plan) for plan in cached.values()]

        variants = enumerate_cluster_variants(
            ws,
            eff_flt,
            copy.deepcopy(target_cluster),
            max_variants=eff_max,
            catalog_overlay=overlay_snap,
        )
        for variant in variants:
            variant["selection_id"] = secrets.token_hex(16)
            variant["matches_base"] = variant["day_schedule"] == target_cluster["day_schedule"]
        packed = {v["selection_id"]: _pack_result(v) for v in variants}
        with self.lock:
            if self.closed or self.version != ws_ver or self.snapshot is not snapshot:
                raise StaleWorkspaceError()
            cached = self._variants_memo.get(memo_key)
            if cached is None:
                memo = self._variants_memo
                memo[memo_key] = packed
                # Keep the latest issued group exportable even if it alone exceeds budget.
                while len(memo) > 1 and (
                    len(memo) > 8
                    or sum(len(k[1]) + sum(map(len, group.values())) for k, group in memo.items())
                    > _VARIANT_MEMO_BYTES
                ):
                    memo.popitem(last=False)
                return variants
        return [_unpack_result(plan) for plan in cached.values()]

    def _repair_source_locked(self, rank: int, selection_id: str) -> dict[str, Any]:
        # A live refresh invalidates exports. Only use the old plan as input to fresh
        # eligibility and conflict checks, never as a replacement solve result.
        if self.snapshot.version == self.version:
            return self.resolve_plan_variant_locked(rank, selection_id)
        if self.last_result:
            for plan in self.last_result.get("clusters", ()):
                if plan["rank"] == rank and plan["selection_id"] == selection_id:
                    return plan
        archived = self._repair_sources.get((rank, selection_id))
        if archived is not None:
            return _unpack_result(archived)
        return self.resolve_plan_variant_locked(rank, selection_id)

    def preview_repairs(
        self,
        rank: int,
        selection_id: str,
        *,
        code: str,
        target_group: str,
        protected_codes: tuple[str, ...],
        full_groups: Callable[[WorkspaceData, dict[str, Any]], frozenset[tuple[str, str]]],
    ) -> list[dict[str, Any]]:
        with self.lock:
            ws = self.workspace
            if self.closed or ws is None:
                raise StaleWorkspaceError()
            base = self._repair_source_locked(rank, selection_id)
            version, revision = self.version, self.request_revision
            snapshot, overlay = self.snapshot, self.catalog_overlay
            gate = self.solve_gate

        with gate.slot() if gate is not None else nullcontext():
            with self.lock:
                self.require_current_locked(version, revision)
            plans = repair_plan(
                ws,
                snapshot.flt,
                base,
                code=code,
                target_group=target_group,
                protected_codes=protected_codes,
                unavailable=full_groups(ws, base),
                catalog_overlay=overlay,
            )
        fields = ("rank", "rubric_score", "total_credits", "idle_periods", "repair", "tuition")
        previews = {secrets.token_hex(16): plan for plan in plans}
        packed = {
            (rank, token): _pack_result({"plan": plan, "protected": protected_codes})
            for token, plan in previews.items()
        }
        with self.lock:
            self.require_current_locked(version, revision)
            if self.snapshot is not snapshot:
                raise StaleWorkspaceError()
            self._previews.update(packed)
            self._trim_repairs(self._previews)
        return [
            {"selection_id": token, **{field: plan[field] for field in fields if field in plan}}
            for token, plan in previews.items()
        ]

    @staticmethod
    def _trim_repairs(memo: OrderedDict[tuple[int, str], bytes]) -> None:
        while len(memo) > 3 and (len(memo) > 9 or sum(map(len, memo.values())) > 128 * 1024):
            memo.popitem(last=False)

    def apply_repair(
        self,
        rank: int,
        selection_id: str,
        *,
        full_groups: Callable[[WorkspaceData, dict[str, Any]], frozenset[tuple[str, str]]],
    ) -> dict[str, Any]:
        with self.lock:
            ws = self.workspace
            packed = self._previews.pop((rank, selection_id), None)
            if self.closed or ws is None or packed is None:
                raise StaleWorkspaceError()
            preview = _unpack_result(packed)
            plan = preview["plan"]
            full = full_groups(ws, plan)
            if any(
                (row["code"], row["group"]) in full
                and row["role"] != "d1_keep"
                and row["code"] not in preview["protected"]
                for meetings in plan["day_schedule"].values()
                for row in meetings
            ):
                raise StaleWorkspaceError()
            plan["selection_id"] = secrets.token_hex(16)
            self._repairs[rank, plan["selection_id"]] = _pack_result(plan)
            self._trim_repairs(self._repairs)
            return plan

    def resolve_plan_variant_locked(self, rank: int, selection_id: str) -> dict[str, Any]:
        """Resolve an issued selection under the same lock as its workspace."""
        if not self.closed and (rank, selection_id) in self._repairs:
            return _unpack_result(self._repairs[rank, selection_id])
        if not self.closed and self.snapshot.version == self.version and self.last_result:
            for plan in self.last_result.get("clusters", ()):
                if plan["selection_id"] == selection_id and plan["rank"] == rank:
                    return plan
            for key, variants in self._variants_memo.items():
                if key[2] == rank and selection_id in variants:
                    return _unpack_result(variants[selection_id])
        raise StaleWorkspaceError()

    def resolve_baseline_cluster_locked(self, baseline_rank: int) -> dict[str, Any] | None:
        if not isinstance(self.last_result, dict):
            return None
        clusters = self.last_result.get("clusters")
        if not isinstance(clusters, list) or not clusters:
            return None
        for cl in clusters:
            if isinstance(cl, dict) and int(cl.get("rank", 0)) == baseline_rank:
                return copy.deepcopy(cl)
        return copy.deepcopy(clusters[0]) if isinstance(clusters[0], dict) else None

    def get_workspace_section_prefixes(self) -> frozenset[str]:
        """Return all real class-group prefixes currently open in ``self._workspace.sections``."""
        with self.lock:
            ws = self._workspace
            if ws is None or not ws.sections:
                return frozenset()
            return frozenset(
                p["code"] for p in summarize_workspace_prefixes(s.group for s in ws.sections)
            )

    def load_workspace(
        self,
        ws: WorkspaceData,
        *,
        save_cache: bool = False,
        custom_busy_slots: tuple[CustomBusySlot, ...] = (),
        expected_auth_gen: int | None = None,
        expected_version: int | None = None,
        expected_revision: int | None = None,
        partial_refresh: bool = False,
        auth_gen_getter: Callable[[], int] | None = None,
        on_workspace_changed_locked: Callable[[], None] | None = None,
        on_after_load: Callable[[], None] | None = None,
    ) -> dict[str, Any]:
        with self.lock:
            if expected_version is not None and self.version != expected_version:
                raise StaleWorkspaceError()
            if expected_revision is not None and self.request_revision != expected_revision:
                raise StaleWorkspaceError()
            if (
                expected_auth_gen is not None
                and auth_gen_getter is not None
                and auth_gen_getter() != expected_auth_gen
            ):
                return {}
            overlay = self.catalog_overlay
            matched_fac_id = ""
            if not ws.program_id or not ws.faculty_name:
                match_name_query = ws.program_name
                if ws.program_code and ws.program_code.upper() not in match_name_query.upper():
                    match_name_query = f"{match_name_query} {ws.program_code}".strip()
                prog = (
                    get_program_by_id(ws.program_id, overlay=overlay)
                    if ws.program_id
                    else match_program_for_workspace(
                        match_name_query,
                        [c.code for c in ws.courses] + list(ws.registered_d1),
                        preferred_cohort=ws.cohort_year,
                        student_class=ws.student_class,
                        overlay=overlay,
                    )
                )
                if prog is not None:
                    matched_fac_id = str(prog.get("faculty_id") or "")
                    ws = ws.model_copy(
                        update={
                            "program_id": ws.program_id or str(prog.get("id") or ""),
                            "program_code": ws.program_code or str(prog.get("program_code") or ""),
                            "faculty_name": ws.faculty_name or str(prog.get("faculty") or ""),
                            "cohort_year": (
                                ws.cohort_year
                                if ws.cohort_year is not None
                                else (int(prog["cohort_year"]) if prog.get("cohort_year") else None)
                            ),
                        }
                    )
            det_pref = ws.detected_prefix.strip().upper() if ws.detected_prefix else ""
            avail_prefixes = {
                p["code"] for p in summarize_workspace_prefixes(s.group for s in ws.sections)
            }
            inferred_cls = detect_class_prefix_from_progress(
                registered_d1=ws.registered_d1,
                course_codes=[c.code for c in ws.courses] + list(ws.registered_d1),
                course_names=[c.name for c in ws.courses],
                program_name=ws.program_name,
                student_class=ws.student_class,
                faculty_id=matched_fac_id,
                section_groups=[s.group for s in ws.sections],
                fallback_prefix=det_pref,
            )
            if (
                det_pref
                and (det_pref in _VALID_CLASS_PREFIXES or det_pref in avail_prefixes)
                and (not avail_prefixes or det_pref in avail_prefixes)
            ):
                rec_prefs = list(inferred_cls.get("recommended_prefixes") or ())
                if len(rec_prefs) > 1 and det_pref in rec_prefs:
                    default_pref: tuple[str, ...] = tuple(rec_prefs)
                else:
                    default_pref = (det_pref,)
            else:
                default_pref = tuple(inferred_cls["recommended_prefixes"])
            verified_refresh = (
                expected_auth_gen is not None
                and self.scan_generation == expected_auth_gen
                and self._workspace is not None
            )
            if verified_refresh and not custom_busy_slots:
                custom_busy_slots = self.last_filter.custom_busy_slots
            policy = term_policy(ws.term)
            if (
                verified_refresh
                and self._workspace is not None
                and _same_offering_term(self._workspace.term, ws.term)
            ):
                changes: dict[str, Any] = {"custom_busy_slots": custom_busy_slots}
                if not policy.is_summer:
                    changes["max_credits"] = min(
                        policy.credit_cap,
                        max(self.last_filter.max_credits, _workspace_d1_credits(ws)),
                    )
                flt_snap = self._effective_filter(ws, self.last_filter.model_copy(update=changes))
            else:
                flt_snap = self._effective_filter(
                    ws,
                    InteractiveFilter.model_validate(
                        {
                            "min_credits": policy.default_min_credits,
                            "max_credits": _default_credit_max(ws),
                            "allowed_prefixes": default_pref,
                            "custom_busy_slots": custom_busy_slots,
                        },
                        context={"workspace_prefixes": avail_prefixes},
                    ),
                )
            ws_ver = self.set_workspace_locked(
                ws,
                clear_orig_meta=True,
                clear_memos=True,
                save_cache=save_cache,
                filter_override=flt_snap,
                default_prefixes=default_pref,
                reuse_unchanged=verified_refresh and partial_refresh,
            )
            self.scan_generation = expected_auth_gen
            revision = self.request_revision
            if on_workspace_changed_locked is not None:
                on_workspace_changed_locked()

        res = self.solve_with_gate_and_memo(ws, flt_snap, overlay, ws_ver)
        with self.lock:
            if (
                expected_auth_gen is not None
                and auth_gen_getter is not None
                and auth_gen_getter() != expected_auth_gen
            ):
                raise StaleWorkspaceError()
            self.publish_locked(ws_ver, revision, flt_snap, res)
            published = self.last_result
            assert published is not None
        if on_after_load is not None:
            on_after_load()
        return published

    def set_workspace_program(
        self,
        program_id: str,
        *,
        on_workspace_changed_locked: Callable[[], None] | None = None,
        on_after_change: Callable[[], None] | None = None,
        state_payload_locked_getter: Callable[[], dict[str, Any]],
    ) -> dict[str, Any]:
        """Re-bind the live workspace to a selected catalog CTĐT (or reset to auto-detect)."""
        clean_pid = str(program_id or "").strip()
        with self.lock:
            ws = self._workspace
            version, revision = self.version, self.request_revision
            if ws is None:
                raise ValueError("Chưa nạp dữ liệu MyBK hoặc workspace.")
            overlay_snap = self.catalog_overlay
            cur_flt = self.last_filter
            orig_meta = self._orig_program_meta
            orig_courses = self._orig_courses
            if orig_meta is None:
                orig_meta = (
                    ws.program_name,
                    ws.program_code,
                    ws.faculty_name,
                    ws.cohort_year,
                    ws.total_credits_required,
                )
            if orig_courses is None:
                orig_courses = ws.courses
            is_demo = self.is_demo_workspace()

        def _rebind_courses(
            base_ws: WorkspaceData,
            prog_enr: dict[str, Any] | None,
        ) -> tuple[WorkspaceCourse, ...]:
            existing_map = {c.code.strip().upper(): c for c in base_ws.courses if c.code.strip()}
            student_codes = (
                {g.code.strip().upper() for g in base_ws.grades if g.code.strip()}
                | {c.strip().upper() for c in base_ws.active if c.strip()}
                | {k.strip().upper() for k in base_ws.registered_d1 if k.strip()}
                | {s.code.strip().upper() for s in base_ws.sections if s.code.strip()}
                | {
                    code
                    for code, state in base_ws.offering_states.items()
                    if state in {"demand", "tba"}
                }
            )
            if prog_enr is None:
                return tuple(existing_map.values())

            rebound: dict[str, WorkspaceCourse] = {}
            enr_courses: dict[str, dict[str, Any]] = prog_enr.get("courses") or {}
            enr_codes_upper = {k.strip().upper() for k in enr_courses}
            english_codes = {"LA1003", "LA1005", "LA1007", "LA1009"}

            for raw_code, meta in enr_courses.items():
                code_u = raw_code.strip().upper()
                valid_rules = tuple(
                    Rule.model_validate(r)
                    for r in meta.get("rules", ())
                    if re.fullmatch(r"^[A-Z][A-Z0-9_]{1,19}$", str(r.get("code", "")))
                )
                eff_cat = (
                    "foreign_lang" if code_u.startswith("LA") else str(meta.get("category") or "")
                )
                meta_mand = bool(meta.get("mandatory", False))
                meta_credits = int(meta.get("credits", 0))
                meta_groups = tuple(meta.get("groups", ()))
                force_zero_non_gpa = meta_credits == 0 and is_non_gpa_category_or_code(
                    code_u,
                    str(meta.get("name") or code_u),
                    meta_groups,
                    canonical_category=eff_cat,
                )
                old = existing_map.get(code_u)
                if old is not None:
                    eff_mand = (
                        (bool(old.is_mandatory) or meta_mand)
                        if code_u in english_codes
                        else meta_mand
                    )
                    eff_credits = (
                        0
                        if force_zero_non_gpa
                        else (
                            old.credits if (old.credits > 0 or meta_credits == 0) else meta_credits
                        )
                    )
                    rebound[code_u] = WorkspaceCourse(
                        code=code_u,
                        name=(
                            old.name
                            if len(old.name) > len(str(meta.get("name") or ""))
                            else str(meta.get("name") or code_u)
                        ),
                        credits=eff_credits,
                        billing_term=old.billing_term,
                        billable_credits=old.billable_credits,
                        credits_estimated=old.credits_estimated and meta_credits != eff_credits,
                        mandatory_term=meta.get("mandatory_term"),
                        groups=meta_groups,
                        rules=valid_rules,
                        catalog=old.catalog,
                        canonical_category=eff_cat,
                        is_mandatory=eff_mand,
                        outside_ctdt=False,
                    )
                else:
                    rebound[code_u] = WorkspaceCourse(
                        code=code_u,
                        name=str(meta.get("name") or code_u),
                        credits=meta_credits,
                        mandatory_term=meta.get("mandatory_term"),
                        groups=meta_groups,
                        rules=valid_rules,
                        canonical_category=eff_cat,
                        is_mandatory=meta_mand,
                        outside_ctdt=False,
                    )

            for code_u in sorted(student_codes - enr_codes_upper):
                old = existing_map.get(code_u)
                if old is None:
                    continue
                if old.canonical_category in {
                    "pe",
                    "defense",
                    "grad_condition",
                    "soft_skills_env",
                    "political_law",
                }:
                    eff_out_cat = old.canonical_category
                elif code_u.startswith("SK"):
                    eff_out_cat = "soft_skills_env"
                elif code_u.startswith("SP"):
                    eff_out_cat = (
                        "soft_skills_env"
                        if classify_zero_credit_course(
                            code_u, old.name, credits=old.credits
                        ).is_zero_credit
                        else "political_law"
                    )
                elif code_u.startswith("LA"):
                    eff_out_cat = "foreign_lang"
                else:
                    eff_out_cat = "free_elective"
                rebound[code_u] = old.model_copy(
                    update={
                        "mandatory_term": None,
                        "is_mandatory": False,
                        "canonical_category": eff_out_cat,
                        "outside_ctdt": True,
                    }
                )
            return tuple(rebound.values())

        if clean_pid:
            prog = get_program_by_id(clean_pid, overlay=overlay_snap)
            if prog is None:
                raise LookupError(f"Không tìm thấy chương trình đào tạo '{clean_pid}'.")
            prog_enr = build_program_enrichment(prog, overlay=overlay_snap)
            major_label = str(prog_enr.get("major") or "").strip()
            cohort_label = str(prog_enr.get("cohort") or "").strip()
            new_prog_name = (
                f"{major_label} ({cohort_label})"
                if (major_label and cohort_label)
                else (major_label or ws.program_name)
            )
            raw_cy = prog_enr.get("cohort_year")
            updated_ws = ws.model_copy(
                update={
                    "program_id": str(prog_enr.get("program_id") or clean_pid),
                    "program_name": new_prog_name,
                    "program_code": str(prog_enr.get("program_code") or ""),
                    "faculty_name": str(prog_enr.get("faculty") or ""),
                    "cohort_year": int(raw_cy) if raw_cy else None,
                    "total_credits_required": int(prog_enr.get("total_credits") or 0),
                    "manual_program_override": True,
                    "courses": _rebind_courses(ws, prog_enr),
                }
            )
        else:
            orig_pname, orig_pcode, orig_fac, orig_cy, orig_total_req = orig_meta
            student_codes_for_match = (
                [g.code for g in ws.grades]
                + list(ws.active)
                + list(ws.registered_d1)
                + [s.code for s in ws.sections]
            )
            if not student_codes_for_match:
                student_codes_for_match = [c.code for c in orig_courses]
            match_query = (
                f"{orig_pname} {orig_pcode}".strip()
                if orig_pcode and orig_pcode.upper() not in orig_pname.upper()
                else orig_pname
            )
            auto_prog = match_program_for_workspace(
                match_query,
                student_codes_for_match,
                preferred_cohort=orig_cy,
                student_class=ws.student_class,
                overlay=overlay_snap,
            )
            orig_codes_upper = {c.code.strip().upper() for c in orig_courses if c.code.strip()}
            open_sec_codes = {s.code.strip().upper() for s in ws.sections if s.code.strip()}
            open_sec_codes.update(
                code for code, state in ws.offering_states.items() if state in {"demand", "tba"}
            )
            extra_fetched = tuple(
                c
                for c in ws.courses
                if c.code.strip().upper() in open_sec_codes
                and c.code.strip().upper() not in orig_codes_upper
            )
            restored_courses = orig_courses + extra_fetched
            if auto_prog is not None:
                prog_enr = build_program_enrichment(auto_prog, overlay=overlay_snap)
                raw_cy = prog_enr.get("cohort_year")
                base_ws_for_rebind = ws.model_copy(update={"courses": restored_courses})
                updated_ws = ws.model_copy(
                    update={
                        "program_id": str(prog_enr.get("program_id") or ""),
                        "program_name": orig_pname or str(prog_enr.get("major") or ""),
                        "program_code": orig_pcode or str(prog_enr.get("program_code") or ""),
                        "faculty_name": str(prog_enr.get("faculty") or "") or orig_fac,
                        "cohort_year": int(raw_cy) if raw_cy else orig_cy,
                        "total_credits_required": orig_total_req,
                        "manual_program_override": False,
                        "courses": _rebind_courses(base_ws_for_rebind, prog_enr),
                    }
                )
            else:
                updated_ws = ws.model_copy(
                    update={
                        "program_id": "",
                        "program_name": orig_pname,
                        "program_code": orig_pcode,
                        "faculty_name": orig_fac,
                        "cohort_year": orig_cy,
                        "total_credits_required": orig_total_req,
                        "manual_program_override": False,
                        "courses": restored_courses,
                    }
                )

        with self.lock:
            self.require_current_locked(version, revision)
            self._orig_program_meta = orig_meta
            self._orig_courses = orig_courses
            ws_ver = self.set_workspace_locked(
                updated_ws,
                clear_orig_meta=False,
                clear_memos=True,
                save_cache=(not is_demo),
                filter_override=cur_flt,
            )
            revision = self.request_revision
            if on_workspace_changed_locked is not None:
                on_workspace_changed_locked()

        res = self.solve_with_gate_and_memo(updated_ws, cur_flt, overlay_snap, ws_ver)
        with self.lock:
            self.publish_locked(ws_ver, revision, cur_flt, res)
            state_payload = state_payload_locked_getter()
        if on_after_change is not None:
            on_after_change()

        return {
            "ok": True,
            "workspace_meta": state_payload["workspace_meta"],
            "workspace_version": ws_ver,
            "solve_revision": revision,
            "result": state_payload["result"],
        }

    def search_tctd_catalog(
        self,
        *,
        query: str = "",
        faculty: str = "",
        mode: str = "all",
        include_ineligible: bool = False,
        limit: int = 40,
        has_mybk_session_locked: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        eff_limit = max(1, min(100, int(limit)))
        raw_mode = (mode or "").strip().lower()
        eff_mode = raw_mode if raw_mode in {"recommended", "aux"} else "all"
        with self.lock:
            ws = self._workspace
            overlay_snap = self.catalog_overlay
            cur_flt = self.last_filter
            inferred_prog_id = ""
            fe_summary: dict[str, Any] | None = None
            projected_tctl: int | None = None
            if isinstance(self.last_result, dict):
                res_meta = self.last_result.get("summary") or self.last_result.get("workspace_meta")
                if isinstance(res_meta, dict):
                    inferred_prog_id = str(res_meta.get("program_id") or "").strip()
                raw_fe = self.last_result.get("free_elective_summary")
                if isinstance(raw_fe, dict):
                    fe_summary = copy.deepcopy(raw_fe)
                raw_st = self.last_result.get("standing")
                if isinstance(raw_st, dict) and raw_st.get("projected_tctl") is not None:
                    projected_tctl = int(raw_st["projected_tctl"])
            program_id = (
                (str(ws.program_id or "").strip() if ws is not None else "")
                or inferred_prog_id
                or (str(ws.faculty_name or "").strip() if ws is not None else "")
                or (str(ws.program_name or "").strip() if ws is not None else "")
            )
            faculty_name = str(ws.faculty_name or "").strip() if ws is not None else ""
            exclude_codes: set[str] = set()
            ctdt_codes: set[str] = set()
            taken_codes: set[str] = set()
            effective_passed_codes: set[str] = set()
            if ws is not None:
                for c in ws.courses:
                    if c.code:
                        cu = c.code.strip().upper()
                        exclude_codes.add(cu)
                        if not c.outside_ctdt and c.canonical_category != "free_elective":
                            ctdt_codes.add(cu)
                for code_act in ws.active:
                    if code_act:
                        cu = code_act.strip().upper()
                        exclude_codes.add(cu)
                        taken_codes.add(cu)
                        if cur_flt.assume_current_term_passed:
                            effective_passed_codes.add(cu)
                for g in ws.grades:
                    if g.code:
                        cu = g.code.strip().upper()
                        exclude_codes.add(cu)
                        if is_grade_passed(g):
                            taken_codes.add(cu)
                            effective_passed_codes.add(cu)
                for d1_code in ws.registered_d1:
                    if d1_code:
                        taken_codes.add(str(d1_code).strip().upper())
            is_demo = self.is_demo_workspace()
            has_live_session = (
                (not is_demo)
                and (not self.public_demo)
                and (has_mybk_session_locked() if has_mybk_session_locked is not None else False)
            )

        if program_id and "__" in program_id:
            matched_prog = get_program_by_id(program_id, overlay=overlay_snap)
            if isinstance(matched_prog, dict):
                for p_code in matched_prog.get("courses") or ():
                    ctdt_codes.add(str(p_code).strip().upper())

        fe_quota = int((fe_summary or {}).get("quota") or 0)
        fe_rem = (
            int(fe_summary["remaining"])
            if isinstance(fe_summary, dict) and fe_summary.get("remaining") is not None
            else None
        )
        fe_sat = bool(fe_summary and fe_summary.get("status") == "satisfied")
        student_ctx = TctdStudentContext(
            program_id=program_id,
            faculty_name=faculty_name,
            ctdt_codes=frozenset(ctdt_codes),
            taken_codes=frozenset(taken_codes),
            effective_passed_codes=frozenset(effective_passed_codes),
            projected_tctl=projected_tctl,
            free_elective_quota=fe_quota,
            free_elective_remaining=fe_rem,
            free_elective_satisfied=fe_sat,
            rank_mode=cur_flt.rank_mode,
        )

        search_kwargs: dict[str, Any] = {
            "query": query,
            "faculty": faculty,
            "exclude_codes": frozenset(exclude_codes),
            "program_id": program_id,
            "include_ineligible": include_ineligible,
            "limit": eff_limit,
        }
        if _fn_accepts_kwarg(search_tctd_catalog_courses, "overlay"):
            search_kwargs["overlay"] = overlay_snap
        if _fn_accepts_kwarg(search_tctd_catalog_courses, "mode"):
            search_kwargs["mode"] = eff_mode
        if _fn_accepts_kwarg(search_tctd_catalog_courses, "student_context"):
            search_kwargs["student_context"] = student_ctx

        if eff_mode == "aux":
            aux_res = search_aux_catalog_courses(
                query=query,
                bucket=faculty,
                exclude_codes=frozenset(exclude_codes),
                limit=eff_limit,
                overlay=overlay_snap,
            )
            return {
                **aux_res,
                "audit": fe_summary,
                "is_demo": is_demo,
                "has_live_session": has_live_session,
                "public_demo": self.public_demo,
            }

        res = search_tctd_catalog_courses(**search_kwargs)
        return {
            **res,
            "audit": fe_summary,
            "is_demo": is_demo,
            "has_live_session": has_live_session,
            "public_demo": self.public_demo,
        }

    def run_solve(
        self,
        flt: InteractiveFilter,
        *,
        on_result_applied_locked: Callable[[bool], Any] | None = None,
        on_after_solve: Callable[[WorkspaceData, InteractiveFilter, dict[str, Any], int, Any], None]
        | None = None,
    ) -> dict[str, Any]:
        with self.lock:
            if self._workspace is None:
                raise ValueError("Chưa nạp dữ liệu MyBK.")
            ws = self._workspace
            eff_flt = self._effective_filter(ws, flt)
            overlay = self.catalog_overlay
            ws_ver = self.version
            filter_changed = eff_flt != self.last_filter or self.snapshot.version != ws_ver
            self.request_revision += 1
            revision = self.request_revision
        res = self.solve_with_gate_and_memo(ws, eff_flt, overlay, ws_ver)
        hook_ctx: Any = None
        with self.lock:
            self.publish_locked(ws_ver, revision, eff_flt, res)
            published = self.last_result
            assert published is not None
            if on_result_applied_locked is not None:
                hook_ctx = on_result_applied_locked(filter_changed)
        if on_after_solve is not None and hook_ctx is not None:
            on_after_solve(ws, eff_flt, overlay, ws_ver, hook_ctx)
        return published

    def check_roadmap_sat_candidates(
        self,
        codes: Sequence[str],
        flt: InteractiveFilter | None = None,
    ) -> dict[str, Any]:
        """Probe CP-SAT feasibility for adding each candidate course to the current filter."""
        with self.lock:
            if self._workspace is None:
                raise ValueError("Chưa nạp dữ liệu MyBK.")
            ws = self._workspace
            overlay = self.catalog_overlay
            base_flt = self.clamp_filter_for_mode(flt or self.last_filter)
            ws_ver = self.version
        policy = term_policy(ws.term)
        scheduled = (
            {s.code for s in ws.sections if s.slots and not s.has_tba}
            if policy.is_summer
            else set()
        )

        credits_map: dict[str, int] = {
            c.code.strip().upper(): int(c.credits or 0) for c in ws.courses
        }

        def _probe_once(probe_flt: InteractiveFilter) -> dict[str, Any]:
            return self.solve_with_gate_and_memo(ws, probe_flt, overlay, ws_ver)

        def _extract_match(res: dict[str, Any], target_code: str) -> dict[str, Any] | None:
            clusters = res.get("clusters") or []
            if not clusters:
                return None
            top = clusters[0]
            group = ""
            schedule = ""
            seats = ""
            for st in top.get("steps") or ():
                if str(st.get("code") or "").strip().upper() == target_code:
                    group = str(st.get("to_group") or st.get("group") or "").strip()
                    schedule = str(st.get("schedule") or "").strip()
                    seats = str(st.get("seats") or "").strip()
                    break
            if not group:
                return None
            return {
                "plans_count": len(clusters),
                "total_credits": int(top.get("total_credits") or 0),
                "score": float(top.get("score") or 0.0),
                "group": group,
                "schedule": schedule,
                "seats": seats,
            }

        items: dict[str, dict[str, Any]] = {}
        for raw_code in codes:
            code = str(raw_code).strip().upper()
            if not code or code in items:
                continue
            blocked = {
                "code": code,
                "feasible": False,
                "needs_cap_raise": False,
                "needed_max_credits": base_flt.max_credits,
            }
            if policy.is_summer and (
                ws.offering_states.get(code) in {"demand", "tba", "failed", "empty"}
                or code not in scheduled
            ):
                state = ws.offering_states.get(code)
                reason = {
                    "demand": "Môn đang nhận đăng ký nhu cầu, chưa có lịch học.",
                    "failed": "Chưa đọc được dữ liệu lớp từ MyBK.",
                    "empty": "Chưa có lớp mở trong học kỳ này.",
                }.get(state or "", "Chưa có đủ lịch học để kiểm tra.")
                items[code] = {**blocked, "reason": reason}
                continue
            pinned = tuple(dict.fromkeys((*base_flt.pinned_codes, code)))
            excluded = tuple(c for c in base_flt.excluded_codes if c.strip().upper() != code)
            probe_flt = base_flt.model_copy(
                update={
                    "pinned_codes": pinned,
                    "excluded_codes": excluded,
                    "max_clusters": 5,
                    "time_limit_seconds": 1.0,
                }
            )
            res = _probe_once(probe_flt)
            matched = _extract_match(res, code)
            if matched is not None:
                items[code] = {
                    "code": code,
                    "feasible": True,
                    "needs_cap_raise": False,
                    "needed_max_credits": base_flt.max_credits,
                    **matched,
                }
                continue

            if base_flt.budget_vnd is not None and res.get("budget_issue"):
                reason = {
                    "over": "Học phí ước tính vượt ngân sách đã đặt.",
                    "unknown": "Thiếu dữ liệu học phí để kiểm tra ngân sách.",
                }.get(res["budget_issue"], "Chưa xác nhận được phương án trong ngân sách.")
                items[code] = {**blocked, "reason": reason}
                continue
            course_cr = max(1, credits_map.get(code, 3))
            raised_cap = min(
                policy.credit_cap, max(base_flt.max_credits + course_cr, base_flt.min_credits)
            )
            if raised_cap > base_flt.max_credits:
                cap_flt = probe_flt.model_copy(update={"max_credits": raised_cap})
                cap_res = _probe_once(cap_flt)
                cap_match = _extract_match(cap_res, code)
                if cap_match is not None:
                    needed = max(base_flt.max_credits + 1, int(cap_match["total_credits"]))
                    items[code] = {
                        "code": code,
                        "feasible": True,
                        "needs_cap_raise": True,
                        "needed_max_credits": min(policy.credit_cap, needed),
                        **cap_match,
                    }
                    continue

            items[code] = {
                **blocked,
                "reason": "Trùng lịch hoặc không thỏa ràng buộc lọc hiện tại",
            }

        return {"ok": True, "results": items}

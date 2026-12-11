"""Canonical HCMUT curriculum block-quota solver across all 13 faculties (Layer 1)."""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable
from typing import Any

from ..domain.text import fold_vi
from .standing import (
    _infer_fallback_category,
    is_management_b23,
)
from .tctd import is_qlcn_program


def _norm_block_id_key(bid: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", bid.strip().upper())


def _block_id_tokens(bid: str, *, collapse_doubled: bool = False) -> tuple[str, ...]:
    """Split a block ID into hierarchical alpha/numeric tokens (e.g. ``A1`` -> ``('A', '1')``)."""
    toks = tuple(re.findall(r"[A-Z]+|\d+", bid.strip().upper()))
    if collapse_doubled and len(toks) >= 3 and toks[0].isalpha() and (len(toks) - 1) % 2 == 0:
        nums = toks[1:]
        half = len(nums) // 2
        if nums[:half] == nums[half:]:
            return (toks[0], *nums[:half])
    return toks


def _is_child_block_id(parent: str, other: str, *, collapse_doubled: bool = False) -> bool:
    """Return True if block ``other`` is a child of ``parent`` (dotted, dashed, or dotless)."""
    p = parent.strip().upper()
    o = other.strip().upper()
    if not p or not o or p == o:
        return False
    p_toks = _block_id_tokens(p, collapse_doubled=collapse_doubled)
    o_toks = _block_id_tokens(o, collapse_doubled=collapse_doubled)
    if (
        p_toks
        and len(o_toks) > len(p_toks)
        and o_toks[: len(p_toks)] == p_toks
        and not o_toks[len(p_toks)].isalpha()
    ):
        return True
    return bool(
        re.fullmatch(r"[A-Z]\d+", p) and o.startswith(p) and len(o) > len(p) and o[len(p)].isdigit()
    )


_COARSE_GENED_CAPS: tuple[tuple[str, int, int], ...] = (
    ("political_law", 15, 15),
    ("foreign_lang", 24, 15),
    ("intro", 6, 1),
    ("soft_skills_env", 6, 1),
    ("management", 3, 1),
)


def compute_canonical_block_quotas(
    program: dict[str, Any] | None,
    courses_by_code: dict[str, Any],
    *,
    primary_prefixes: Iterable[str] = (),
) -> dict[str, int]:
    """Compute non-double-counted required credits per canonical category for a program."""
    required: dict[str, int] = defaultdict(int)
    mandatory_counted_cats: set[str] = set()
    has_positive_parsed_quotas = False
    covered_course_codes: set[str] = set()
    prog_courses: dict[str, Any] = (
        program["courses"]
        if isinstance(program, dict) and isinstance(program.get("courses"), dict)
        else {}
    )
    is_qlcn = any(str(p).strip().upper() == "IM" for p in primary_prefixes) or (
        isinstance(program, dict)
        and any(
            is_qlcn_program(str(program.get(k) or ""))
            for k in ("id", "program_id", "faculty_id", "faculty")
        )
    )

    def _prog_course_groups(pc: Any) -> tuple[str, ...]:
        if not isinstance(pc, dict):
            return ()
        raw_gs = pc.get("g") or pc.get("groups") or ()
        return tuple(str(g).strip() for g in raw_gs if str(g).strip())

    def _lookup_prog_course(code: str) -> dict[str, Any] | None:
        pc = prog_courses.get(code) or prog_courses.get(str(code).upper())
        return pc if isinstance(pc, dict) else None

    def _resolve_is_mandatory(code: str, raw_mand: bool | None, cat: str) -> bool:
        if raw_mand is None:
            pc = _lookup_prog_course(code)
            if pc is not None:
                if "mandatory" in pc:
                    raw_mand = bool(pc["mandatory"])
                elif "m" in pc:
                    raw_mand = bool(pc["m"])
        if raw_mand is not None:
            return raw_mand is True
        return cat not in {"major_elective", "free_elective", "management"}

    def _course_groups(code: str, c: Any) -> tuple[str, ...]:
        c_gs = tuple(str(g).strip() for g in (getattr(c, "groups", ()) or ()) if str(g).strip())
        if getattr(c, "outside_ctdt", False):
            return c_gs
        p_gs = _prog_course_groups(_lookup_prog_course(code))
        if not c_gs:
            return p_gs
        if not p_gs:
            return c_gs
        merged: list[str] = list(c_gs)
        seen_g = {g.upper() for g in c_gs}
        for g in p_gs:
            gu = g.upper()
            if gu not in seen_g:
                merged.append(g)
                seen_g.add(gu)
        return tuple(merged)

    if program and isinstance(program.get("block_quotas"), dict):
        quotas: dict[str, dict[str, Any]] = program["block_quotas"]
        tracks = program.get("tracks") or []
        track_ids = {str(t.get("id") or "") for t in tracks if isinstance(t, dict) and t.get("id")}
        track_ids_norm = {_norm_block_id_key(tid) for tid in track_ids}
        track_credits: dict[str, int] = {
            str(t.get("id") or ""): int(t.get("credits") or 0)
            for t in tracks
            if isinstance(t, dict) and t.get("id")
        }

        # 1. Deduplicate dot/dotless twin keys (e.g. A.1 and A1 with identical credits),
        #    without discarding distinct misnumbered blocks that happen to normalize identically
        #    (e.g. A1=15 Math vs A.1=2 Design Project).
        dedup_ids: list[str] = []
        seen_norm: dict[str, str] = {}
        twin_aliases: dict[str, str] = {}
        for bid, q_info in quotas.items():
            nb = _norm_block_id_key(bid)
            if nb in seen_norm:
                prev = seen_norm[nb]
                prev_cr = int(quotas[prev].get("credits") or 0)
                cur_cr = int(q_info.get("credits") or 0)
                if cur_cr == prev_cr or cur_cr == 0 or prev_cr == 0:
                    if (prev_cr == 0 and cur_cr > 0) or (
                        "." in bid and "." not in prev and cur_cr == prev_cr
                    ):
                        dedup_ids[dedup_ids.index(prev)] = bid
                        seen_norm[nb] = bid
                        twin_aliases[prev.strip().upper()] = bid
                    else:
                        twin_aliases[bid.strip().upper()] = prev
                    continue
            else:
                seen_norm[nb] = bid
            dedup_ids.append(bid)

        # Detect bilingual PDFs where block IDs double their numeric suffix (e.g. A1.1, B2.2, C1.2.1.2).
        doubled_count = sum(
            1
            for bid in dedup_ids
            if len(_block_id_tokens(bid)) >= 3
            and _block_id_tokens(bid)[0].isalpha()
            and (len(_block_id_tokens(bid)) - 1) % 2 == 0
            and _block_id_tokens(bid)[1 : 1 + (len(_block_id_tokens(bid)) - 1) // 2]
            == _block_id_tokens(bid)[1 + (len(_block_id_tokens(bid)) - 1) // 2 :]
        )
        collapse_doubled = doubled_count >= 4 and (
            doubled_count / max(1, sum(1 for bid in dedup_ids if len(_block_id_tokens(bid)) >= 2))
            >= 0.5
        )

        # Detect misparsed first-child headers like B -> "1 Cơ sở ngành..." when B.1 is absent
        # and B.2+ exist: such blocks are sibling leaves (B.1), NOT containers of B.2+.
        sibling_as_first_child: set[str] = set()
        for bid in dedup_ids:
            if len(bid) == 1 and bid.isalpha():
                title_s = str(quotas[bid].get("title") or "").strip()
                has_b1 = any(
                    _block_id_tokens(o, collapse_doubled=collapse_doubled) == (bid, "1")
                    for o in dedup_ids
                )
                has_b2 = any(
                    _block_id_tokens(o, collapse_doubled=collapse_doubled) == (bid, "2")
                    for o in dedup_ids
                )
                if not has_b1 and has_b2 and re.match(r"^1\b", title_s):
                    sibling_as_first_child.add(bid)

        def _is_parent(parent_id: str, child_id: str) -> bool:
            if parent_id in sibling_as_first_child:
                return False
            # Guard dotless sequential numbering (e.g. A1=15 Math vs A11=0 Defense alongside A2..A9):
            # a 0-credit dotless block must never mask a positive-credit block as an empty container.
            if (
                re.fullmatch(r"[A-Z]\d+", parent_id.strip().upper())
                and "." not in child_id
                and child_id.strip().upper().startswith(parent_id.strip().upper())
                and int((quotas.get(parent_id) or {}).get("credits") or 0) > 0
                and int((quotas.get(child_id) or {}).get("credits") or 0) <= 0
            ):
                return False
            return _is_child_block_id(parent_id, child_id, collapse_doubled=collapse_doubled)

        # Detect cross-root misnumbered orphan sub-blocks immediately following an empty container
        # (e.g. I.2.4=14 followed by A.3.4.1=8, A.3.4.2=3, A.3.4.3=3 where A.3.4 is absent,
        #  or S3=61 followed by III.1=28, III.2=27, III.3=6 where Roman III == Arabic 3).
        _roman_to_digit = {"I": "1", "II": "2", "III": "3", "IV": "4", "V": "5", "VI": "6"}
        dedup_tok_set = {_block_id_tokens(b, collapse_doubled=collapse_doubled) for b in dedup_ids}
        direct_prog_groups = {
            _norm_block_id_key(g) for pc in prog_courses.values() for g in _prog_course_groups(pc)
        }
        cross_root_containers: set[str] = set()
        cross_root_parent_credits: dict[str, int] = {}
        cross_root_children: dict[str, list[str]] = {}
        for idx_b, bid in enumerate(dedup_ids):
            p_cr = int(quotas[bid].get("credits") or 0)
            if p_cr <= 0 or any(_is_parent(bid, o) for o in dedup_ids):
                continue
            b_toks = _block_id_tokens(bid, collapse_doubled=collapse_doubled)
            if not b_toks or idx_b + 2 >= len(dedup_ids):
                continue
            nxt_toks = _block_id_tokens(dedup_ids[idx_b + 1], collapse_doubled=collapse_doubled)
            if len(nxt_toks) < 2 or nxt_toks[0] == b_toks[0]:
                continue
            orphan_parent = nxt_toks[:-1]
            bid_title_f = fold_vi(str(quotas[bid].get("title") or ""))
            is_arabic_roman_pair = (
                orphan_parent not in dedup_tok_set
                and len(nxt_toks) == 2
                and len(b_toks) == 2
                and b_toks[0] == "S"
                and _roman_to_digit.get(orphan_parent[0]) == b_toks[1]
            )
            is_named_group_container = (
                len(nxt_toks) == 2
                and len(orphan_parent) == 1
                and len(orphan_parent[0]) == 1
                and orphan_parent[0].isalpha()
                and _norm_block_id_key(bid) not in direct_prog_groups
                and (
                    f"nhom {orphan_parent[0].lower()}" in bid_title_f
                    or f"group {orphan_parent[0].lower()}" in bid_title_f
                )
            )
            if not is_arabic_roman_pair and not is_named_group_container:
                if orphan_parent in dedup_tok_set:
                    continue
                if _norm_block_id_key(bid) in direct_prog_groups:
                    continue
                if len(nxt_toks) < 3 or orphan_parent[-1] != b_toks[-1]:
                    continue
            run_crs: list[int] = []
            run_bids: list[str] = []
            j = idx_b + 1
            while j < len(dedup_ids):
                jt = _block_id_tokens(dedup_ids[j], collapse_doubled=collapse_doubled)
                if len(jt) == len(nxt_toks) and jt[:-1] == orphan_parent:
                    run_crs.append(int(quotas[dedup_ids[j]].get("credits") or 0))
                    run_bids.append(dedup_ids[j])
                    j += 1
                else:
                    break
            if len(run_crs) >= 2 and all(c > 0 for c in run_crs) and sum(run_crs) == p_cr:
                cross_root_containers.add(bid)
                cross_root_children[bid] = run_bids
                if not is_named_group_container:
                    cross_root_parent_credits[".".join(orphan_parent)] = p_cr

        # 2. Detect mutually exclusive specialty/track alternative (OR) subtrees:
        #    - Parent P with credits C > 0 whose next-level branches (direct kids OR grouped
        #      grandchildren when an intermediate level is absent, e.g. B.2 -> B.2.1.1..B.2.4.2)
        #      have >= 2 heavy branches (>= 75% of C) summing above 1.4 * C.
        #    - Unparented track containers whose sibling branches exceed parent budget or
        #      represent equal-sized heavy specialty tracks (>= 9 TC each).
        #    NEVER prune additive AND-children whose sum fits within parent credits!
        excluded_branches: set[str] = set()

        def _direct_children(parent_id: str, pool: list[str]) -> list[str]:
            kids = [o for o in pool if _is_parent(parent_id, o)]
            return [k for k in kids if not any(_is_parent(other, k) for other in kids)]

        for parent in sorted(dedup_ids, key=lambda s: (len(_block_id_tokens(s)), s.count("."), s)):
            if any(parent == ex or _is_parent(ex, parent) for ex in excluded_branches):
                continue
            p_cr = int(quotas[parent].get("credits") or 0)
            if p_cr <= 0:
                continue
            kids = sorted(_direct_children(parent, dedup_ids))
            pos_kids = [k for k in kids if int(quotas[k].get("credits") or 0) > 0]
            if len(pos_kids) < 2:
                continue
            p_toks = _block_id_tokens(parent, collapse_doubled=collapse_doubled)
            branch_groups: dict[tuple[str, ...], list[str]] = defaultdict(list)
            for k in pos_kids:
                kt = _block_id_tokens(k, collapse_doubled=collapse_doubled)
                bkey = kt[: len(p_toks) + 1] if len(kt) > len(p_toks) else kt
                branch_groups[bkey].append(k)
            if len(branch_groups) >= 2:
                branch_items = sorted(branch_groups.items())
                branch_crs = [
                    sum(int(quotas[k].get("credits") or 0) for k in mems)
                    for _, mems in branch_items
                ]
                heavy_branches = [
                    idx_br
                    for idx_br, c_br in enumerate(branch_crs)
                    if c_br >= max(3, int(p_cr * 0.75))
                ]
                if len(heavy_branches) >= 2 and sum(branch_crs) > p_cr * 1.4:
                    keep_idx = heavy_branches[0]
                    if track_ids:
                        for idx_br in heavy_branches:
                            _, mems = branch_items[idx_br]
                            if any(
                                m in track_ids
                                or _norm_block_id_key(m) in track_ids_norm
                                or any(
                                    _is_parent(m, tid) or _is_parent(tid, m) for tid in track_ids
                                )
                                for m in mems
                            ):
                                keep_idx = idx_br
                                break
                    heavy_set = set(heavy_branches)
                    non_heavy_sum = sum(
                        branch_crs[idx_br]
                        for idx_br in range(len(branch_items))
                        if idx_br not in heavy_set
                    )
                    keep_non_heavy = branch_crs[keep_idx] + non_heavy_sum <= p_cr * 1.15
                    for idx_br, (_, mems) in enumerate(branch_items):
                        if idx_br == keep_idx:
                            continue
                        if idx_br in heavy_set or not keep_non_heavy:
                            excluded_branches.update(mems)
                elif sum(branch_crs) > p_cr * 1.15:
                    # Multi-block OR-tracks inside a single parent budget (e.g. C2=25 containing
                    # C2.1=10 common + OR-pair C2.2.1=9/C2.2.2=9 + OR-pair C2.3.1=6/C2.3.2=6, or
                    # C1.2=26 containing C1.2.1=11 + track pairs (9,9) and (6,6)): prune duplicate
                    # equal-credit OR-siblings only when doing so brings total cleanly into p_cr.
                    cand_excludes: list[str] = []
                    cand_saved = 0
                    for _, mems in branch_items:
                        if len(mems) >= 2:
                            m_crs = [int(quotas[m].get("credits") or 0) for m in mems]
                            if len(set(m_crs)) == 1 and m_crs[0] > 0:
                                cand_excludes.extend(mems[1:])
                                cand_saved += sum(m_crs[1:])
                    if (
                        cand_saved > 0
                        and p_cr * 0.85 <= sum(branch_crs) - cand_saved <= p_cr * 1.15
                    ):
                        excluded_branches.update(cand_excludes)
                    elif not cand_excludes:
                        by_cr_tracks: dict[int, list[str]] = defaultdict(list)
                        for _, mems in branch_items:
                            if len(mems) == 1:
                                m = mems[0]
                                mf = fold_vi(str(quotas[m].get("title") or ""))
                                if (
                                    m in track_ids
                                    or _norm_block_id_key(m) in track_ids_norm
                                    or "nhom " in mf
                                ):
                                    by_cr_tracks[int(quotas[m].get("credits") or 0)].append(m)
                        pair_excludes: list[str] = []
                        pair_saved = 0
                        for cr_k, t_mems in by_cr_tracks.items():
                            if len(t_mems) >= 2 and cr_k > 0:
                                pair_excludes.extend(t_mems[1:])
                                pair_saved += cr_k * (len(t_mems) - 1)
                        if (
                            pair_saved > 0
                            and p_cr * 0.85 <= sum(branch_crs) - pair_saved <= p_cr * 1.15
                        ):
                            excluded_branches.update(pair_excludes)

        def _branch_credit(b_id: str) -> int:
            if b_id in quotas and int(quotas[b_id].get("credits") or 0) > 0:
                return int(quotas[b_id].get("credits") or 0)
            if b_id in track_credits and track_credits[b_id] > 0:
                return track_credits[b_id]
            desc = [
                int(quotas[o].get("credits") or 0)
                for o in dedup_ids
                if _is_parent(b_id, o)
                and not any(_is_parent(o, other) for other in dedup_ids)
                and int(quotas[o].get("credits") or 0) > 0
            ]
            return sum(desc)

        tok_to_bid: dict[tuple[str, ...], str] = {}
        for bid_k in dedup_ids:
            tok_to_bid.setdefault(_block_id_tokens(bid_k, collapse_doubled=collapse_doubled), bid_k)
        by_parent_branch: dict[str, set[str]] = defaultdict(set)
        for tid in track_ids:
            parts = tid.split(".")
            if len(parts) >= 2:
                for depth in range(1, len(parts)):
                    p_anc = ".".join(parts[:depth])
                    branch = ".".join(parts[: depth + 1])
                    by_parent_branch[p_anc].add(branch)
            else:
                t_toks = _block_id_tokens(tid, collapse_doubled=collapse_doubled)
                if len(t_toks) >= 2:
                    p_bid = tok_to_bid.get(t_toks[:-1])
                    if p_bid is not None:
                        by_parent_branch[p_bid].add(tid)
        for p_anc in sorted(by_parent_branch, key=lambda s: (s.count("."), len(s), s)):
            if p_anc in sibling_as_first_child:
                continue
            if any(p_anc == ex or _is_parent(ex, p_anc) for ex in excluded_branches):
                continue
            branches = [
                b
                for b in sorted(by_parent_branch[p_anc])
                if not any(b == ex or _is_parent(ex, b) for ex in excluded_branches)
            ]
            if len(branches) < 2:
                continue
            b_crs = [_branch_credit(b) for b in branches]
            pos_crs = [c for c in b_crs if c > 0]
            if len(pos_crs) < 2:
                continue
            p_cr = int(
                (quotas.get(p_anc) or {}).get("credits") or 0
            ) or cross_root_parent_credits.get(p_anc, 0)
            if p_cr > 0:
                # When every branch is directly a declared specialty track alongside mandatory non-track
                # siblings (e.g. II.1=39 core alongside OR-tracks II.2=25 / II.3=25 inside II=72),
                # subtract non-track siblings so OR-tracks exceeding the remaining budget are pruned cleanly
                # without disturbing intermediate additive containers (e.g. CTTT B.1 / B.2 inside B=24).
                eff_p_cr = p_cr
                if all(b in track_ids for b in branches):
                    branch_set = set(branches)
                    non_track_cr = sum(
                        int(quotas[k].get("credits") or 0)
                        for k in _direct_children(p_anc, dedup_ids)
                        if k not in branch_set
                        and not any(k == ex or _is_parent(ex, k) for ex in excluded_branches)
                        and int(quotas[k].get("credits") or 0) > 0
                    )
                    if 0 < non_track_cr < p_cr:
                        eff_p_cr = p_cr - non_track_cr
                # Additive AND-siblings fit inside eff_p_cr; only prune genuine OR-tracks exceeding eff_p_cr.
                if (
                    sum(pos_crs) > eff_p_cr * 1.15
                    and sum(1 for c in pos_crs if c >= int(eff_p_cr * 0.6)) >= 2
                ) or (
                    sum(pos_crs) > eff_p_cr
                    and len(pos_crs) >= 2
                    and min(pos_crs) >= 9
                    and max(pos_crs) == min(pos_crs)
                ):
                    for b in branches[1:]:
                        excluded_branches.add(b)
            else:
                # Unparented track container: only prune heavy equal/near-equal specialty tracks (>= 9 TC),
                # never small additive elective/core groups like (6, 3) or (3, 3).
                if min(pos_crs) >= 9 and max(pos_crs) <= min(pos_crs) * 1.5 and sum(pos_crs) > 15:
                    for b in branches[1:]:
                        excluded_branches.add(b)

        # Propagate OR-branch exclusions to cross-root child blocks (e.g. C2.2.2 excluded -> B.1/B.2 excluded).
        for cr_parent, cr_kids in cross_root_children.items():
            if any(cr_parent == ex or _is_parent(ex, cr_parent) for ex in excluded_branches):
                excluded_branches.update(cr_kids)

        active_ids = [
            bid
            for bid in dedup_ids
            if bid not in cross_root_containers
            and not any(bid == ex or _is_parent(ex, bid) for ex in excluded_branches)
        ]

        # Track parent containers whose parsed direct children cover strictly less than parent credits
        # (so spilled sibling courses in small child leaves remain recoverable by fallback).
        underparsed_parents: set[str] = set()
        for p_id in active_ids:
            p_cr = int(quotas[p_id].get("credits") or 0)
            if p_cr <= 0:
                continue
            dkids = _direct_children(p_id, active_ids)
            if dkids:
                dk_sum = sum(int(quotas[k].get("credits") or 0) for k in dkids)
                if 0 < dk_sum < p_cr - 3:
                    underparsed_parents.add(p_id)

        # Only treat a leaf major_core container as major_elective when it owns >= 2 alternative
        # specialty tracks (e.g. F -> F.1..F.5), NOT when a mandatory Ngành/Chuyên ngành block D
        # merely contains one elective sub-group D.1.2 alongside mandatory D.1.1 courses.
        tracks_by_root: dict[str, set[str]] = defaultdict(set)
        for tid in track_ids:
            if "." in tid:
                tracks_by_root[tid.split(".", 1)[0]].add(tid)
        multi_track_parents: set[str] = {
            root for root, tids in tracks_by_root.items() if len(tids) >= 2
        }

        # 3. Collect active leaf blocks (skipping containers with active child blocks),
        #    and deduplicate exact identical (title, credits, cat) leaves under different roots
        #    (e.g. A.3.4.2 and B.1.2 both repeating "Tự chọn tự do 9 TC").
        leaf_entries: list[tuple[str, int, str, str]] = []
        dedup_leaf_aliases: dict[str, str] = {}
        seen_cross_root_leaves: dict[tuple[str, int, str], tuple[str, str]] = {}
        for bid in active_ids:
            info = quotas[bid]
            cr = int(info.get("credits") or 0)
            if cr <= 0:
                continue
            if any(
                _is_parent(bid, other) and int(quotas[other].get("credits") or 0) > 0
                for other in active_ids
            ):
                continue
            cat = str(info.get("cat") or "major_foundation")
            title_f = fold_vi(str(info.get("title") or ""))
            if any(k in title_f for k in ("tu chon tu do", "free elective", "free optional")):
                cat = "free_elective"
            elif cat == "intro" and not any(k in title_f for k in ("nhap mon", "introduction to")):
                if any(k in title_f for k in ("tu chon", "elective")):
                    cat = "major_elective"
                elif any(
                    k in title_f
                    for k in ("do an", "design project", "chuyen nganh", "specialit", "specialt")
                ):
                    cat = "major_core"
            elif bid in multi_track_parents and cat == "major_core":
                cat = "major_elective"
            if cat in {"pe", "defense", "grad_condition"}:
                continue
            root_tok = (_block_id_tokens(bid) or (bid,))[0]
            if title_f and len(title_f) >= 12:
                dedup_sig = (title_f, cr, cat)
                prev_info = seen_cross_root_leaves.get(dedup_sig)
                if prev_info is not None and prev_info[0] != root_tok:
                    dedup_leaf_aliases[bid.strip().upper()] = prev_info[1]
                    dedup_leaf_aliases[_norm_block_id_key(bid)] = prev_info[1]
                    continue
                seen_cross_root_leaves[dedup_sig] = (root_tok, bid)
            leaf_entries.append((bid, cr, cat, title_f))
            has_positive_parsed_quotas = True

        # 4. Map courses (workspace + enriched program catalog entries for partial/empty workspaces)
        #    to the active leaf blocks that budget them, then allocate each leaf's exact budget `cr`
        #    (conserving sum == cr) across sub-categories for coarse containers.
        #    Each member tuple: (code, credits, cat, is_mandatory, is_b23, from_workspace, via_subgroup)
        leaf_members: dict[str, list[tuple[str, int, str, bool, bool, bool, bool]]] = defaultdict(
            list
        )
        leaf_exact_map: dict[str, str] = {bid.strip().upper(): bid for bid, _, _, _ in leaf_entries}
        leaf_bid_set = set(leaf_exact_map.values())
        leaf_alias_map: dict[str, str] = {
            k: target_bid
            for k, target_bid in (*twin_aliases.items(), *dedup_leaf_aliases.items())
            if target_bid in leaf_bid_set
        }
        leaf_bids = [bid for bid, _, _, _ in leaf_entries]
        excluded_exact = {ex.strip().upper() for ex in excluded_branches}
        excluded_norm = {_norm_block_id_key(ex) for ex in excluded_branches}

        def _match_course_leaf(c_gs: tuple[str, ...]) -> tuple[str | None, bool, bool]:
            for g in c_gs:
                gu = g.strip().upper()
                if gu in leaf_exact_map:
                    return leaf_exact_map[gu], False, False
                if gu in leaf_alias_map:
                    return leaf_alias_map[gu], False, False
                ng = _norm_block_id_key(g)
                if ng in leaf_alias_map:
                    return leaf_alias_map[ng], False, False
            for g in c_gs:
                for lbid in leaf_bids:
                    if _is_parent(lbid, g):
                        return lbid, True, False
            if excluded_branches and c_gs:
                all_excluded = all(
                    g.strip().upper() in excluded_exact
                    or _norm_block_id_key(g) in excluded_norm
                    or any(_is_parent(ex, g) for ex in excluded_branches)
                    for g in c_gs
                )
                if all_excluded:
                    return None, False, True
            return None, False, False

        ws_codes_upper: set[str] = set()
        for code, c in courses_by_code.items():
            code_u = str(code).strip().upper()
            ws_codes_upper.add(code_u)
            if getattr(c, "outside_ctdt", False):
                continue
            c_gs = _course_groups(code, c)
            if not c_gs:
                continue
            matched_leaf, via_subgroup, in_excluded = _match_course_leaf(c_gs)
            if in_excluded:
                covered_course_codes.add(code)
                continue
            if matched_leaf is None:
                continue
            c_cr = int(getattr(c, "credits", 0) or 0)
            c_cat = getattr(c, "canonical_category", "") or _infer_fallback_category(
                getattr(c, "code", ""),
                getattr(c, "name", ""),
                c_gs,
                primary_prefixes,
            )
            eff_mand = _resolve_is_mandatory(code, getattr(c, "is_mandatory", None), c_cat)
            c_is_b23 = not is_qlcn and is_management_b23(
                getattr(c, "code", ""),
                c_gs,
                primary_prefixes=primary_prefixes,
            )
            leaf_members[matched_leaf].append(
                (code, c_cr, c_cat, eff_mand, c_is_b23, True, via_subgroup)
            )

        # Supplement Step 4 coarse-container members with enriched program catalog courses absent
        # from partial/empty workspaces so coarse blocks (e.g. K2027 B/D) decompose consistently.
        for p_code, pc in prog_courses.items():
            if not isinstance(pc, dict):
                continue
            p_code_u = str(p_code).strip().upper()
            if p_code_u in ws_codes_upper:
                continue
            p_cr = int(pc.get("credits") or 0)
            if p_cr <= 0:
                continue
            p_gs = _prog_course_groups(pc)
            if not p_gs:
                continue
            matched_leaf, via_subgroup, _ = _match_course_leaf(p_gs)
            if matched_leaf is None:
                continue
            p_cat = str(pc.get("category") or pc.get("cat") or "") or _infer_fallback_category(
                p_code_u,
                str(pc.get("name") or ""),
                p_gs,
                primary_prefixes,
            )
            raw_pmand = pc.get("mandatory") if "mandatory" in pc else pc.get("m")
            eff_pmand = (
                bool(raw_pmand)
                if raw_pmand is not None
                else p_cat not in {"major_elective", "free_elective", "management"}
            )
            p_is_b23 = not is_qlcn and is_management_b23(
                p_code_u,
                p_gs,
                primary_prefixes=primary_prefixes,
            )
            leaf_members[matched_leaf].append(
                (p_code, p_cr, p_cat, eff_pmand, p_is_b23, False, via_subgroup)
            )

        has_major_core_leaf = any(lcat == "major_core" for _, _, lcat, _ in leaf_entries)

        for bid, cr, cat, leaf_title_f in leaf_entries:
            leaf_mand = bool((quotas.get(bid) or {}).get("mandatory", True))
            members = leaf_members.get(bid) or []
            if not members:
                required[cat] += cr
                if leaf_mand:
                    mandatory_counted_cats.add(cat)
                continue

            has_subgroups = any(via_sub for _, _, _, _, _, _, via_sub in members)
            is_coarse_container = (
                has_subgroups
                or cat == "major_foundation"
                or (cat == "political_law" and cr >= 20)
                or (cat == "soft_skills_env" and cr >= 9)
                or (cat == "major_core" and cr >= 35 and (bid == "II" or bid.startswith("II.")))
            )
            if not is_coarse_container:
                required[cat] += cr
                if leaf_mand:
                    mandatory_counted_cats.add(cat)
                for m_code, _, m_cat, m_mand, m_b23, from_ws, _ in members:
                    if not from_ws:
                        continue
                    if cat == "free_elective" and (
                        m_b23
                        or m_cat == "management"
                        or (
                            m_mand
                            and m_cat not in {"free_elective", "pe", "defense", "grad_condition"}
                        )
                    ):
                        continue
                    covered_course_codes.add(m_code)
                continue

            mand_by_cat: dict[str, int] = defaultdict(int)
            elec_by_cat: dict[str, int] = defaultdict(int)
            member_cats: dict[str, str] = {}
            all_cats: set[str] = set()
            for m_code, c_cr, c_cat, m_mand, _, _, _ in members:
                if c_cr <= 0:
                    continue
                if c_cat in {"pe", "defense", "grad_condition"}:
                    continue
                if c_cat == "intro" and cat == "major_elective":
                    c_cat = "major_elective"
                if c_cat == "free_elective" and cat != "free_elective":
                    # Never let workspace free_elective overrides inflate a non-TCTD block's FE quota.
                    continue
                member_cats[m_code] = c_cat
                all_cats.add(c_cat)
                if m_mand:
                    mand_by_cat[c_cat] += c_cr
                else:
                    elec_by_cat[c_cat] += c_cr

            if not all_cats or all_cats == {cat}:
                required[cat] += cr
                if leaf_mand:
                    mandatory_counted_cats.add(cat)
                for m_code, _, _, _, _, from_ws, _ in members:
                    if from_ws:
                        covered_course_codes.add(m_code)
                continue

            if not is_qlcn and mand_by_cat.get("management", 0) > 3:
                mand_by_cat["management"] = 3

            mand_total = sum(mand_by_cat.values())
            if mand_total <= cr:
                rem = cr
                for c_cat, m_cr in mand_by_cat.items():
                    required[c_cat] += m_cr
                    mandatory_counted_cats.add(c_cat)
                    rem -= m_cr
                if rem > 0 and elec_by_cat:
                    if (
                        not is_qlcn
                        and "management" in elec_by_cat
                        and mand_by_cat.get("management", 0) == 0
                    ):
                        alloc = min(3, rem)
                        required["management"] += alloc
                        rem -= alloc
                    if rem > 0:
                        other_elec = [k for k in elec_by_cat if k != "management" or is_qlcn]
                        if len(other_elec) == 1:
                            required[other_elec[0]] += rem
                            rem = 0
                        elif "major_elective" in other_elec:
                            required["major_elective"] += rem
                            rem = 0
                if rem > 0:
                    required[cat] += rem
                for m_code, _, _, _, _, from_ws, _ in members:
                    if from_ws:
                        covered_course_codes.add(m_code)
            else:
                # Overflowing coarse container (choice pool or spilled sibling courses):
                # allocate fitting well-known gen-ed sub-categories within caps, put remainder in `cat`.
                allocated_cats: set[str] = set()
                rem = cr
                for gcat, gcap, min_block_cr in _COARSE_GENED_CAPS:
                    if gcat == cat or cr < min_block_cr:
                        continue
                    g_val = mand_by_cat.get(gcat, 0)
                    if 0 < g_val <= min(gcap, rem):
                        required[gcat] += g_val
                        mandatory_counted_cats.add(gcat)
                        allocated_cats.add(gcat)
                        rem -= g_val
                if (
                    cat == "major_foundation"
                    and not has_major_core_leaf
                    and not any(
                        k in leaf_title_f
                        for k in ("giao duc chung", "general", "dai cuong", "other knowledge")
                    )
                ):
                    mc_val = mand_by_cat.get("major_core", 0)
                    if 0 < mc_val <= rem:
                        required["major_core"] += mc_val
                        mandatory_counted_cats.add("major_core")
                        allocated_cats.add("major_core")
                        rem -= mc_val
                if rem > 0:
                    required[cat] += rem
                    if leaf_mand:
                        mandatory_counted_cats.add(cat)
                    allocated_cats.add(cat)
                has_underparsed_anc = any(_is_parent(p_id, bid) for p_id in underparsed_parents)
                for m_code, _, _, _, _, from_ws, _ in members:
                    if from_ws and (
                        not has_underparsed_anc or member_cats.get(m_code) in allocated_cats
                    ):
                        covered_course_codes.add(m_code)

        # If tracks exist without any quota entry in block_quotas, count max track requirement once.
        unparented_tracks = [
            int(t.get("credits") or 0)
            for t in tracks
            if isinstance(t, dict)
            and str(t.get("id") or "") not in quotas
            and (
                "." not in str(t.get("id") or "")
                or str(t.get("id") or "").split(".", 1)[0] not in quotas
            )
            and int(t.get("credits") or 0) > 0
        ]
        if unparented_tracks and required.get("major_elective", 0) == 0:
            required["major_elective"] += max(unparented_tracks)

    # 5. Supplement missing categories ONLY from courses NOT already covered by counted leaf blocks.
    mandatory_sums: dict[str, int] = defaultdict(int)
    term_scheduled_sums: dict[str, int] = defaultdict(int)
    uncovered_major_elective_credits = 0
    uncovered_major_elective_pool_credits = 0
    uncovered_has_management = False
    for code, c in courses_by_code.items():
        if code in covered_course_codes or getattr(c, "outside_ctdt", False):
            continue
        cr = int(getattr(c, "credits", 0) or 0)
        if cr <= 0:
            continue
        c_gs = _course_groups(code, c)
        cat = getattr(c, "canonical_category", "") or _infer_fallback_category(
            getattr(c, "code", ""),
            getattr(c, "name", ""),
            c_gs,
            primary_prefixes,
        )
        if cat in {"pe", "defense", "grad_condition"}:
            continue
        if cat == "management" or (
            not is_qlcn
            and is_management_b23(
                getattr(c, "code", ""),
                c_gs,
                primary_prefixes=primary_prefixes,
            )
        ):
            uncovered_has_management = True
        if cat == "major_elective":
            if _resolve_is_mandatory(code, getattr(c, "is_mandatory", None), cat):
                uncovered_major_elective_credits += cr
            else:
                uncovered_major_elective_pool_credits += cr
            continue
        if cat == "free_elective":
            continue
        if _resolve_is_mandatory(code, getattr(c, "is_mandatory", None), cat):
            mandatory_sums[cat] += cr
        if getattr(c, "mandatory_term", None) is not None and cat not in {
            "major_elective",
            "free_elective",
            "management",
        }:
            term_scheduled_sums[cat] += cr

    # Management B.2.3 is a 3-TC elective choice block for non-QLCN engineering programs;
    # cap unparsed mandatory-flagged pools at 3 TC (preserve QLCN/IM faculty major credits).
    if not is_qlcn and mandatory_sums.get("management", 0) > 3:
        mandatory_sums["management"] = 3

    prog_total_req = int((program or {}).get("total_credits") or 0)
    parsed_quota_count = len(program.get("block_quotas") or {}) if isinstance(program, dict) else 0
    projected_with_mandatory = sum(required.values()) + sum(
        msum
        for cat, msum in mandatory_sums.items()
        if required.get(cat, 0) == 0 or (cat not in mandatory_counted_cats and cat != "management")
    )
    unparsed_overflow = prog_total_req > 0 and projected_with_mandatory > int(prog_total_req * 1.12)
    fallback_added_cats: set[str] = set()
    for cat, msum in mandatory_sums.items():
        if (
            required.get(cat, 0) == 0 or (cat not in mandatory_counted_cats and cat != "management")
        ) and msum > 0:
            eff_val = msum
            if unparsed_overflow:
                # Legacy 2020-2023 shards without parsed block_quotas mark unscheduled choice-pool
                # courses (`mandatory_term=None`) as mandatory=True; prefer semester-scheduled sum.
                t_val = term_scheduled_sums.get(cat, 0)
                if 0 < t_val < eff_val:
                    eff_val = t_val
                if cat in {"intro", "soft_skills_env"} and eff_val > 6:
                    eff_val = 6
            required[cat] += eff_val
            fallback_added_cats.add(cat)

    # Fallback for Format-2 K26 shards whose PDF block_quotas were empty and mandatory flags
    # defaulted to False: use semester-assigned (mandatory_term != None) non-elective courses
    # when total parsed credits are still below 60% of the program's total_credits.
    if (
        not has_positive_parsed_quotas
        and term_scheduled_sums
        and (prog_total_req <= 0 or sum(required.values()) < prog_total_req * 0.6)
        and (prog_total_req <= 0 or sum(term_scheduled_sums.values()) <= prog_total_req * 1.15)
    ):
        for cat, tsum in term_scheduled_sums.items():
            if required.get(cat, 0) == 0 and tsum > 0:
                required[cat] = tsum
                fallback_added_cats.add(cat)

    # Ensure management B.2.3 defaults to 3 TC when uncovered management courses exist and no quota parsed.
    if required.get("management", 0) == 0 and uncovered_has_management:
        required["management"] = 3

    # Allocate unparsed major_elective pool from remaining degree credit budget rather than
    # summing every course in a 30-50 course choice pool. When a full-course curriculum lacks
    # parsed major block_quotas (e.g. Format-2 K2026 or legacy dual-degree shards) and total
    # quotas remain below 70% of total_credits with uncovered major_elective pool courses,
    # fill the remaining degree budget from that pool as well.
    eff_uncovered_me = uncovered_major_elective_credits
    if (
        eff_uncovered_me == 0
        and uncovered_major_elective_pool_credits > 0
        and prog_total_req > 0
        and sum(required.values()) < prog_total_req * 0.70
    ):
        eff_uncovered_me = uncovered_major_elective_pool_credits
    if required.get("major_elective", 0) == 0 and eff_uncovered_me > 0:
        if prog_total_req > 0:
            rem_me = max(0, prog_total_req - sum(required.values()))
            if rem_me > 0:
                required["major_elective"] = min(eff_uncovered_me, rem_me)
        elif uncovered_major_elective_credits > 0 and uncovered_major_elective_credits <= 30:
            required["major_elective"] = uncovered_major_elective_credits

    # Final guard for unparsed legacy shards (<= 1 parsed block) whose multi-track courses all
    # carry semester numbers: clamp overflowing fallback major blocks to the program credit budget.
    if (
        prog_total_req > 0
        and parsed_quota_count <= 1
        and fallback_added_cats
        and sum(required.values()) > prog_total_req + 12
    ):
        excess = sum(required.values()) - prog_total_req
        for trim_cat in ("major_foundation", "major_core"):
            if excess <= 0:
                break
            if trim_cat in fallback_added_cats and required.get(trim_cat, 0) > 12:
                reducible = required[trim_cat] - 12
                take = min(excess, reducible)
                required[trim_cat] -= take
                excess -= take

    return dict(required)


__all__ = [
    "_COARSE_GENED_CAPS",
    "_block_id_tokens",
    "_is_child_block_id",
    "_norm_block_id_key",
    "compute_canonical_block_quotas",
]

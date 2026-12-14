"""Unified read-only DKMH batch scraper pipeline for full scans and quick seat refreshes.

Consolidates the producer-consumer ``ThreadPoolExecutor`` prefix/section pipeline,
Struts2 session re-priming, contention fallback, bounded partial-failure recovery,
sequential fallback, and guarded exact-code rescue into a single Layer 4 owner.
"""

from __future__ import annotations

import logging
import threading
from collections import deque
from collections.abc import Callable, Iterable, Sequence
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from typing import Any, Literal
from urllib.error import HTTPError, URLError

from ..domain.models import OfferingState, WorkspaceSection
from ..rules.term_policy import term_policy
from .enrichment import _compute_truncation_subprefixes
from .http_client import (
    _SHARED_DKMH_CACHE,
    _SHARED_MONHOC_ID_CACHE,
    ScanProgress,
    _is_sso_login_response,
    _ReadOnlyHttpClient,
)
from .offering_evidence import DkmhOffering
from .parsers import (
    _extract_real_hocky_ids,
    _parse_dkmh_offering,
    _parse_dkmh_search_all_ids,
    _parse_dkmh_search_quick_ids,
    _scrub_sections_for_shared_cache,
    parse_dkmh_semester_map,
)
from .security import URL_DKMH_HOME

logger = logging.getLogger(__name__)

CourseMetaTriple = tuple[str, str, int]
ProgressPhase = Literal["concurrent", "retry", "sequential"]
CourseProgressCallback = Callable[[str, int, int, ProgressPhase], None]
ExtraOpenSelector = Callable[[dict[str, CourseMetaTriple]], list[str]]
RescueSelector = Callable[[dict[str, CourseMetaTriple], set[str]], tuple[list[str], bool]]


def resolve_dkmh_hocky_ids(
    http: _ReadOnlyHttpClient,
    form_page_html: str,
    *,
    context_label: str,
) -> tuple[list[str], dict[str, str]]:
    """Extract numeric ``hocKyId`` list and semester map from DKMH HTML with ``URL_DKMH_HOME`` fallback."""
    semester_map = parse_dkmh_semester_map(form_page_html)
    real_hocky_ids = _extract_real_hocky_ids(form_page_html)
    if not real_hocky_ids:
        try:
            st_home, url_home, home_html = http.get(URL_DKMH_HOME)
            if not _is_sso_login_response(url_home, home_html, st_home):
                home_hk_ids = _extract_real_hocky_ids(home_html)
                if home_hk_ids:
                    real_hocky_ids = home_hk_ids
                for k_sem, v_hk in parse_dkmh_semester_map(home_html).items():
                    semester_map.setdefault(k_sem, v_hk)
        except (HTTPError, URLError, TimeoutError, OSError, ValueError):
            pass
    if not real_hocky_ids:
        logger.warning(
            "%s found no numeric hocKyId in DKMH HTML; falling back to default hocKyId=710.",
            context_label,
        )
        return ["710"], semester_map
    return real_hocky_ids, semester_map


@dataclass
class DkmhBatchResult:
    """Outcome of a unified DKMH prefix + section batch scrape."""

    found_ids: dict[str, CourseMetaTriple] = field(default_factory=dict)
    sections_by_code: dict[str, list[WorkspaceSection]] = field(default_factory=dict)
    offering_states: dict[str, OfferingState] = field(default_factory=dict)
    demand_groups: dict[str, tuple[str, ...]] = field(default_factory=dict)
    scheduled_courses: set[str] = field(default_factory=set)
    failed_codes: set[str] = field(default_factory=set)
    cached_codes: set[str] = field(default_factory=set)
    searched_prefixes: set[str] = field(default_factory=set)
    attempted_ops: int = 0
    failed_ops: int = 0
    shared_cache_hits: int = 0


class DkmhBatchScraper:
    """Producer-consumer DKMH batch scraper shared by full scan and quick seat refresh.

    Executes strictly read-only ``searchMonHocDangKy.action`` and
    ``getThongTinNhomLopMonHoc.action`` requests with shared RAM TTL caching,
    adaptive truncation sub-prefix expansion, Struts2 re-prime recovery, and
    guarded exact-code rescue.
    """

    def __init__(
        self,
        *,
        selected_hk_id: str,
        selected_dot_id: str,
        public_seats_term: str,
        workers: int,
        section_timeout: float,
        cache_ttl: float,
        stale_ttl: float = 0.0,
        ensure_dkmh_form: Callable[[], str],
        post_with_retry: Callable[..., str],
        on_public_seats: Callable[[str, str, str, tuple[WorkspaceSection, ...]], None]
        | None = None,
        quick_codes_fallback: Sequence[str] = (),
        only_track_target_codes: bool = False,
        demand_round: bool = False,
    ) -> None:
        self.selected_hk_id = str(selected_hk_id)
        self.selected_dot_id = str(selected_dot_id)
        self.public_seats_term = str(public_seats_term)
        self._summer = term_policy(self.public_seats_term).is_summer
        self._demand_round = self._summer and demand_round
        self._cache_scope = (
            (self.public_seats_term, self.selected_hk_id, self.selected_dot_id)
            if self._summer
            else (self.selected_dot_id,)
        )
        self.workers = max(1, int(workers))
        self.section_timeout = float(section_timeout)
        self.cache_ttl = float(cache_ttl)
        self.stale_ttl = float(stale_ttl)
        self._ensure_dkmh_form = ensure_dkmh_form
        self._post_with_retry = post_with_retry
        self._on_public_seats = on_public_seats
        self._quick_codes_fallback = tuple(quick_codes_fallback)
        self._only_track_target_codes = bool(only_track_target_codes)
        self._cache_hits_lock = threading.Lock()
        self._shared_cache_hits = 0
        self._cached_codes: set[str] = set()
        self._states: dict[str, OfferingState] = {}
        self._demand: dict[str, tuple[str, ...]] = {}

    @property
    def shared_cache_hits(self) -> int:
        with self._cache_hits_lock:
            return self._shared_cache_hits

    def _inc_cache_hits(self) -> None:
        with self._cache_hits_lock:
            self._shared_cache_hits += 1

    def pre_resolve_monhoc_ids(
        self,
        codes: Iterable[str],
        *,
        require_full_triple: bool = True,
    ) -> tuple[dict[str, CourseMetaTriple], set[str]]:
        """Resolve any requested courses already indexed in ``_SHARED_MONHOC_ID_CACHE``."""
        found_ids: dict[str, CourseMetaTriple] = {}
        pre_resolved: set[str] = set()
        for code in sorted({c.strip().upper() for c in codes if isinstance(c, str) and c.strip()}):
            hit_mh, cached_mh = _SHARED_MONHOC_ID_CACHE.get(("monhoc_id", *self._cache_scope, code))
            if not (hit_mh and isinstance(cached_mh, tuple) and cached_mh):
                continue
            if require_full_triple:
                if len(cached_mh) != 3:
                    continue
                found_ids[code] = (str(cached_mh[0]), str(cached_mh[1]), int(cached_mh[2]))
            elif len(cached_mh) >= 3:
                found_ids[code] = (str(cached_mh[0]), str(cached_mh[1]), int(cached_mh[2]))
            else:
                found_ids[code] = (str(cached_mh[0]), code, -1)
            pre_resolved.add(code)
            self._inc_cache_hits()
        return found_ids, pre_resolved

    def fetch_prefix(self, pref: str, *, bypass: bool = False) -> dict[str, CourseMetaTriple]:
        """Search DKMH courses matching ``pref`` via shared TTL cache."""

        def _load() -> dict[str, CourseMetaTriple]:
            s_html = self._post_with_retry(
                "searchMonHocDangKy.action",
                {"msmh": pref},
                timeout=self.section_timeout,
            )
            parsed_all = _parse_dkmh_search_all_ids(s_html)
            if self._quick_codes_fallback:
                for q_code, q_mhid in _parse_dkmh_search_quick_ids(
                    s_html, self._quick_codes_fallback
                ).items():
                    parsed_all.setdefault(q_code, (q_mhid, q_code, -1))
            return parsed_all

        parsed_map, from_cache = _SHARED_DKMH_CACHE.get_or_fetch(
            ("prefix", *self._cache_scope, pref.upper()),
            _load,
            ttl_seconds=self.cache_ttl,
            stale_ttl_seconds=self.stale_ttl,
            bypass_cache=bypass,
            sync_revalidate=True,
        )
        if from_cache:
            self._inc_cache_hits()
        else:
            for c_code, triple in parsed_map.items():
                _SHARED_MONHOC_ID_CACHE.put(
                    ("monhoc_id", *self._cache_scope, c_code.upper()),
                    triple,
                    ttl_seconds=1800.0,
                )
        return parsed_map

    def fetch_sections(
        self, code: str, mh_id: str, *, bypass: bool = False
    ) -> list[WorkspaceSection]:
        """Fetch section list for one ``(code, monHocId)`` via shared TTL cache."""

        def load() -> DkmhOffering | list[WorkspaceSection]:
            html = self._post_with_retry(
                "getThongTinNhomLopMonHoc.action", {"monHocId": mh_id}, timeout=self.section_timeout
            )
            offering = _parse_dkmh_offering(
                code,
                html,
                summer=self._summer,
                demand_round=self._demand_round,
                require_grid=self._summer or self._only_track_target_codes,
            )
            offering.sections = _scrub_sections_for_shared_cache(offering.sections)
            return offering if self._summer else offering.sections

        value, from_cache = _SHARED_DKMH_CACHE.get_or_fetch(
            ("course", *self._cache_scope, code.upper()),
            load,
            ttl_seconds=self.cache_ttl,
            stale_ttl_seconds=0.0 if self._summer else self.stale_ttl,
            negative_ttl_seconds=0.0,
            bypass_cache=bypass,
            sync_revalidate=True,
        )
        if isinstance(value, DkmhOffering):
            with self._cache_hits_lock:
                self._states[code] = value.state
                if value.demand_groups is not None:
                    self._demand[code] = value.demand_groups
            secs = value.sections
        else:
            secs = value
        if from_cache:
            with self._cache_hits_lock:
                self._shared_cache_hits += 1
                self._cached_codes.add(code.upper())
        elif (
            self._on_public_seats is not None
            and (not self._summer or self._states.get(code) in {"scheduled", "empty"})
            and (secs or self._only_track_target_codes)
        ):
            try:
                self._on_public_seats(
                    self.selected_dot_id,
                    self.public_seats_term,
                    code.upper(),
                    tuple(secs),
                )
            except Exception:
                logger.debug("Passive on_public_seats hook failed for %s", code, exc_info=True)
        return secs

    def reprime_session(self) -> bool:
        """Re-establish stateful Struts2 DKMH context after contention or transient failures."""
        try:
            self._ensure_dkmh_form()
            self._post_with_retry("ketQuaDangKyView.action", {"hocKyId": self.selected_hk_id})
            self._post_with_retry(
                "getDanhSachMonHocDangKy.action", {"dotDKId": self.selected_dot_id}
            )
            return True
        except ValueError as exc:
            if "SESSION_EXPIRED" in str(exc):
                raise
            return False
        except (HTTPError, URLError, TimeoutError, OSError):
            return False

    def _merge_found(
        self,
        found_ids: dict[str, CourseMetaTriple],
        parsed_map: dict[str, CourseMetaTriple],
        target_codes: set[str],
    ) -> None:
        if self._only_track_target_codes:
            for c_code, triple in parsed_map.items():
                if c_code in target_codes:
                    found_ids[c_code] = triple
        else:
            found_ids.update(parsed_map)

    def scrape(
        self,
        *,
        target_codes: set[str],
        search_prefixes: Sequence[str],
        prefix_expected: dict[str, list[str]],
        found_ids: dict[str, CourseMetaTriple],
        pre_resolved_codes: set[str],
        prog: ScanProgress,
        on_course_progress: CourseProgressCallback | None = None,
        extra_open_selector: ExtraOpenSelector | None = None,
        rescue_selector: RescueSelector | None = None,
    ) -> DkmhBatchResult:
        """Run the full prefix-discovery + section-fetch + recovery + rescue pipeline."""
        prefixes = search_prefixes
        sections_by_code: dict[str, list[WorkspaceSection]] = {}
        scheduled_courses: set[str] = set()
        failed_codes: set[str] = set()
        searched_prefixes: set[str] = set(prefixes)
        attempted_ops = 0
        failed_ops = 0
        completed_courses = 0

        if self.workers > 1 and (len(prefixes) + len(pre_resolved_codes)) > 1:
            prefix_hits_count = 0
            pass1_prefix_failed_ops = 0
            pass1_failed_prefixes: list[str] = []
            pass1_failed_courses: list[str] = []
            with ThreadPoolExecutor(max_workers=self.workers) as pool:
                pending: dict[Future[Any], tuple[str, str]] = {}
                prefixes_left = len(prefixes)
                sparse_submitted = False

                # Queue compact work descriptions, not one Future and its arguments per
                # course. Preserve the caller's protected/wanted prefix order and append
                # discovered work in the same order as the unbounded producer.
                ready = deque(("course", code) for code in sorted(pre_resolved_codes))
                ready.extend(("prefix", pref) for pref in prefixes)
                scheduled_courses.update(pre_resolved_codes)

                while ready or pending:
                    while ready and len(pending) < self.workers:
                        kind, key = ready.popleft()
                        if kind == "course":
                            fut = pool.submit(self.fetch_sections, key, found_ids[key][0])
                        else:
                            fut = pool.submit(self.fetch_prefix, key)
                        pending[fut] = (kind, key)
                        attempted_ops += 1
                    done_futs, _ = wait(pending, return_when=FIRST_COMPLETED)
                    for fut in done_futs:
                        kind, key_str = pending.pop(fut)
                        if kind in {"prefix", "fallback_prefix"}:
                            prefixes_left -= 1
                            try:
                                parsed_map = fut.result()
                            except ValueError as exc:
                                if "SESSION_EXPIRED" in str(exc):
                                    for rem_f in pending:
                                        rem_f.cancel()
                                    raise
                                failed_ops += 1
                                pass1_prefix_failed_ops += 1
                                pass1_failed_prefixes.append(key_str)
                                for exp_c in prefix_expected.get(key_str, ()):
                                    if exp_c not in scheduled_courses:
                                        failed_codes.add(exp_c)
                                continue
                            except (HTTPError, URLError, TimeoutError, OSError):
                                failed_ops += 1
                                pass1_prefix_failed_ops += 1
                                pass1_failed_prefixes.append(key_str)
                                for exp_c in prefix_expected.get(key_str, ()):
                                    if exp_c not in scheduled_courses:
                                        failed_codes.add(exp_c)
                                continue

                            prefix_hits_count += len(parsed_map)
                            self._merge_found(found_ids, parsed_map, target_codes)

                            for c_code in parsed_map:
                                if c_code in target_codes and c_code not in scheduled_courses:
                                    scheduled_courses.add(c_code)
                                    ready.append(("course", c_code))

                            for sub_p, sub_expected in _compute_truncation_subprefixes(
                                key_str,
                                parsed_map,
                                prefix_expected.get(key_str, ()),
                                found_ids,
                                searched_prefixes,
                            ):
                                searched_prefixes.add(sub_p)
                                prefix_expected[sub_p] = sub_expected
                                prefixes_left += 1
                                ready.append(("fallback_prefix", sub_p))
                        else:
                            try:
                                sections_by_code[key_str] = fut.result()
                            except ValueError as exc:
                                if "SESSION_EXPIRED" in str(exc):
                                    for rem_f in pending:
                                        rem_f.cancel()
                                    raise
                                failed_ops += 1
                                failed_codes.add(key_str)
                                pass1_failed_courses.append(key_str)
                                continue
                            except (HTTPError, URLError, TimeoutError, OSError):
                                failed_ops += 1
                                failed_codes.add(key_str)
                                pass1_failed_courses.append(key_str)
                                continue
                            completed_courses += 1
                            if on_course_progress is not None:
                                on_course_progress(
                                    key_str,
                                    completed_courses,
                                    len(scheduled_courses),
                                    "concurrent",
                                )

                    if (
                        extra_open_selector is not None
                        and prefixes_left == 0
                        and not sparse_submitted
                    ):
                        sparse_submitted = True
                        for c_extra in extra_open_selector(found_ids):
                            if c_extra not in scheduled_courses and c_extra in found_ids:
                                scheduled_courses.add(c_extra)
                                ready.append(("course", c_extra))

            if prefixes and prefix_hits_count == 0 and pass1_prefix_failed_ops < len(prefixes):
                # Contention fallback: re-establish Struts2 DKMH state and retry sequentially.
                pass1_prefix_failed = pass1_prefix_failed_ops
                if self.reprime_session():
                    retry_p_queue = deque(prefixes)
                    retry_searched = set(prefixes)
                    retry_hits_count = 0
                    while retry_p_queue:
                        pref = retry_p_queue.popleft()
                        attempted_ops += 1
                        try:
                            parsed_map = self.fetch_prefix(pref, bypass=True)
                        except ValueError as exc:
                            if "SESSION_EXPIRED" in str(exc):
                                raise
                            failed_ops += 1
                            for exp_c in prefix_expected.get(pref, ()):
                                if exp_c not in scheduled_courses:
                                    failed_codes.add(exp_c)
                            continue
                        except (HTTPError, URLError, TimeoutError, OSError):
                            failed_ops += 1
                            for exp_c in prefix_expected.get(pref, ()):
                                if exp_c not in scheduled_courses:
                                    failed_codes.add(exp_c)
                            continue
                        retry_hits_count += len(parsed_map)
                        for exp_c in prefix_expected.get(pref, ()):
                            failed_codes.discard(exp_c)
                        self._merge_found(found_ids, parsed_map, target_codes)
                        for sub_p, sub_expected in _compute_truncation_subprefixes(
                            pref,
                            parsed_map,
                            prefix_expected.get(pref, ()),
                            found_ids,
                            retry_searched,
                        ):
                            retry_searched.add(sub_p)
                            searched_prefixes.add(sub_p)
                            prefix_expected[sub_p] = sub_expected
                            retry_p_queue.append(sub_p)
                    if retry_hits_count > 0 and pass1_prefix_failed > 0:
                        failed_ops = max(0, failed_ops - pass1_prefix_failed)
                        attempted_ops = max(1, attempted_ops - len(prefixes))
                    retry_targets = {c for c in found_ids if c in target_codes}
                    if extra_open_selector is not None:
                        retry_targets.update(
                            c for c in extra_open_selector(found_ids) if c in found_ids
                        )
                    retry_codes = sorted(c for c in retry_targets if c not in sections_by_code)
                    for idx_r, code in enumerate(retry_codes, 1):
                        if on_course_progress is not None:
                            on_course_progress(code, idx_r, len(retry_codes), "retry")
                        scheduled_courses.add(code)
                        attempted_ops += 1
                        try:
                            sections_by_code[code] = self.fetch_sections(code, found_ids[code][0])
                            failed_codes.discard(code)
                        except ValueError as exc:
                            if "SESSION_EXPIRED" in str(exc):
                                raise
                            failed_ops += 1
                            failed_codes.add(code)
                        except (HTTPError, URLError, TimeoutError, OSError):
                            failed_ops += 1
                            failed_codes.add(code)
            elif (
                (pass1_failed_prefixes or pass1_failed_courses)
                and attempted_ops > 0
                and (failed_ops / attempted_ops) < 0.5
                and self.reprime_session()
            ):
                # Bounded sequential recovery pass for partial Pass-1 prefix/section failures.
                recovered_courses: list[str] = []
                partial_p_queue = list(dict.fromkeys(pass1_failed_prefixes))[:6]
                while partial_p_queue:
                    pref = partial_p_queue.pop(0)
                    try:
                        parsed_map = self.fetch_prefix(pref, bypass=True)
                    except ValueError as exc:
                        if "SESSION_EXPIRED" in str(exc):
                            raise
                        continue
                    except (HTTPError, URLError, TimeoutError, OSError):
                        continue
                    failed_ops = max(0, failed_ops - 1)
                    is_trunc_p = len(parsed_map) >= 35
                    for exp_c in prefix_expected.get(pref, ()):
                        if (not is_trunc_p) or (exp_c in parsed_map):
                            failed_codes.discard(exp_c)
                    self._merge_found(found_ids, parsed_map, target_codes)
                    for c_code in parsed_map:
                        if c_code in target_codes and c_code not in sections_by_code:
                            recovered_courses.append(c_code)
                    for sub_p, sub_expected in _compute_truncation_subprefixes(
                        pref,
                        parsed_map,
                        prefix_expected.get(pref, ()),
                        found_ids,
                        searched_prefixes,
                    ):
                        searched_prefixes.add(sub_p)
                        prefix_expected[sub_p] = sub_expected
                        if len(partial_p_queue) < 6:
                            partial_p_queue.append(sub_p)
                partial_c_queue = list(dict.fromkeys([*pass1_failed_courses, *recovered_courses]))[
                    :10
                ]
                for code in partial_c_queue:
                    if code in sections_by_code or code not in found_ids:
                        continue
                    was_failed_before = code in failed_codes
                    scheduled_courses.add(code)
                    try:
                        sections_by_code[code] = self.fetch_sections(
                            code, found_ids[code][0], bypass=True
                        )
                        failed_codes.discard(code)
                        if was_failed_before:
                            failed_ops = max(0, failed_ops - 1)
                    except ValueError as exc:
                        if "SESSION_EXPIRED" in str(exc):
                            raise
                        if not was_failed_before:
                            failed_codes.add(code)
                    except (HTTPError, URLError, TimeoutError, OSError):
                        if not was_failed_before:
                            failed_codes.add(code)
        else:
            p_queue = deque(prefixes)
            while p_queue:
                pref = p_queue.popleft()
                attempted_ops += 1
                try:
                    parsed_map = self.fetch_prefix(pref)
                except ValueError as exc:
                    if "SESSION_EXPIRED" in str(exc):
                        raise
                    failed_ops += 1
                    failed_codes.update(prefix_expected.get(pref, ()))
                    continue
                except (HTTPError, URLError, TimeoutError, OSError):
                    failed_ops += 1
                    failed_codes.update(prefix_expected.get(pref, ()))
                    continue
                self._merge_found(found_ids, parsed_map, target_codes)
                for sub_p, sub_expected in _compute_truncation_subprefixes(
                    pref,
                    parsed_map,
                    prefix_expected.get(pref, ()),
                    found_ids,
                    searched_prefixes,
                ):
                    searched_prefixes.add(sub_p)
                    prefix_expected[sub_p] = sub_expected
                    p_queue.append(sub_p)

            seq_targets = {c for c in found_ids if c in target_codes}
            if extra_open_selector is not None:
                seq_targets.update(c for c in extra_open_selector(found_ids) if c in found_ids)
            seq_to_fetch = sorted(seq_targets)

            for idx_f, code in enumerate(seq_to_fetch, 1):
                if on_course_progress is not None:
                    on_course_progress(code, idx_f, len(seq_to_fetch), "sequential")
                scheduled_courses.add(code)
                attempted_ops += 1
                mh_id, _, _ = found_ids[code]
                try:
                    sections_by_code[code] = self.fetch_sections(code, mh_id)
                except ValueError as exc:
                    if "SESSION_EXPIRED" in str(exc):
                        raise
                    failed_ops += 1
                    failed_codes.add(code)
                except (HTTPError, URLError, TimeoutError, OSError):
                    failed_ops += 1
                    failed_codes.add(code)

        # Guarded exact-code rescue for critical missed courses
        if rescue_selector is not None and (
            attempted_ops <= 0 or (failed_ops / attempted_ops) < 0.5
        ):
            rescue_codes, needs_reprime = rescue_selector(found_ids, searched_prefixes)
            if rescue_codes:
                if needs_reprime:
                    self.reprime_session()
                for code in rescue_codes:
                    searched_prefixes.add(code)
                    try:
                        parsed_map = self.fetch_prefix(code, bypass=True)
                    except ValueError as exc:
                        if "SESSION_EXPIRED" in str(exc):
                            raise
                        continue
                    except (HTTPError, URLError, TimeoutError, OSError):
                        continue
                    self._merge_found(found_ids, parsed_map, target_codes)
                    if code in found_ids and code not in sections_by_code:
                        failed_codes.discard(code)
                        scheduled_courses.add(code)
                        try:
                            sections_by_code[code] = self.fetch_sections(
                                code, found_ids[code][0], bypass=True
                            )
                        except ValueError as exc:
                            if "SESSION_EXPIRED" in str(exc):
                                raise
                            failed_codes.add(code)
                        except (HTTPError, URLError, TimeoutError, OSError):
                            failed_codes.add(code)

        if attempted_ops > 0 and (failed_ops / attempted_ops) >= 0.5:
            raise RuntimeError(
                f"MyBK DKMH phản hồi lỗi quá nhiều ({failed_ops}/{attempted_ops} truy vấn thất bại). Vui lòng thử lại."
            )

        if failed_codes:
            prog.partial_failed_codes = sorted(failed_codes)

        return DkmhBatchResult(
            found_ids=found_ids,
            sections_by_code=sections_by_code,
            offering_states=self._states,
            demand_groups=self._demand,
            scheduled_courses=scheduled_courses,
            failed_codes=failed_codes,
            cached_codes=self._cached_codes.copy(),
            searched_prefixes=searched_prefixes,
            attempted_ops=attempted_ops,
            failed_ops=failed_ops,
            shared_cache_hits=self.shared_cache_hits,
        )

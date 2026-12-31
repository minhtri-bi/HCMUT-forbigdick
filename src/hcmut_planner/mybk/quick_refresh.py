"""Fast read-only DKMH quick refresh over HTTP."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol
from urllib.error import HTTPError, URLError

from ..catalog.store import load_shared_courses
from ..domain.models import OfferingState, ScanAudit, WorkspaceData, WorkspaceSection
from ..rules.term_policy import term_policy
from .dkmh_scraper import DkmhBatchResult, DkmhBatchScraper, ProgressPhase, resolve_dkmh_hocky_ids
from .dot_selection import (
    _normalize_optional_term,
    order_hocky_ids_for_probe,
    parse_dkmh_dot_list_html,
    parse_dkmh_schedule_window,
    probe_dkmh_dots,
    select_latest_dkmh_dot,
)
from .enrichment import _build_adaptive_search_prefixes, _build_dkmh_workspace_course
from .http_client import (
    _DKMH_OVERLOAD_HTTP_TIMEOUT_SECONDS,
    ScanProgress,
    _AimdConcurrencyController,
    _dkmh_cache_ttl_seconds,
    _format_dkmh_http_error,
    _is_degraded_mybk_health,
    _make_dkmh_http_caller,
    _ReadOnlyHttpClient,
    _resolve_dkmh_scan_profile,
)
from .offering_evidence import demand_notice
from .parsers import _parse_registration_evidence
from .security import _SESSION_EXPIRED_MSG, has_valid_mybk_cookies

logger = logging.getLogger(__name__)


class HttpClientFactory(Protocol):
    def __call__(
        self,
        storage_state: dict[str, Any] | None,
        *,
        prog: ScanProgress,
        timeout: float,
    ) -> _ReadOnlyHttpClient: ...


@dataclass(frozen=True, slots=True)
class QuickRefreshDeps:
    http_client_factory: HttpClientFactory
    load_shared_courses: Callable[[], dict[str, dict[str, Any]]]
    summer_evidence: Callable[
        [
            DkmhBatchResult,
            dict[str, tuple[str, ...]],
            set[str],
            WorkspaceData | None,
        ],
        tuple[dict[str, OfferingState], dict[str, tuple[str, ...]]],
    ]


def quick_refresh_dkmh_via_http(
    *,
    quick_codes: tuple[str, ...],
    existing_workspace: WorkspaceData,
    storage_state: dict[str, Any] | None,
    target_dot_hint: str = "",
    session_out: dict[str, Any] | None = None,
    prog: ScanProgress | None = None,
    emit: Callable[[str, int, str], None] | None = None,
    client: _ReadOnlyHttpClient | None = None,
    audit_mode: str = "session",
    initial_form_html: str | None = None,
    mybk_health: str = "",
    on_public_seats: Callable[[str, str, str, tuple[WorkspaceSection, ...]], None] | None = None,
    deps: QuickRefreshDeps | None = None,
) -> WorkspaceData:
    """Fast 0-Playwright read-only DKMH quick seat refresh using guarded stdlib HTTP + CAS TGC."""
    deps = deps or QuickRefreshDeps(
        http_client_factory=_ReadOnlyHttpClient,
        load_shared_courses=load_shared_courses,
        summer_evidence=lambda batch, registered_demand, failed, previous: (
            dict(previous.offering_states) if previous is not None else {},
            dict(previous.demand_groups) if previous is not None else {},
        ),
    )
    if client is None and not has_valid_mybk_cookies(storage_state):
        raise ValueError(_SESSION_EXPIRED_MSG)

    quick_codes = tuple(
        dict.fromkeys(c.strip().upper() for c in quick_codes if isinstance(c, str) and c.strip())
    )
    eff_prog = prog if prog is not None else ScanProgress()
    emit_lock = threading.Lock()

    def _emit_local(stage: str, pct: int, msg: str) -> None:
        with emit_lock:
            if emit is not None:
                emit(stage, pct, msg)
            else:
                eff_prog.stage = stage
                eff_prog.percent = pct
                eff_prog.message = msg

    init_degraded = _is_degraded_mybk_health(mybk_health)
    _emit_local(
        "dkmh",
        15,
        (
            f"MyBK đang chậm/quá tải — đang kiểm tra tuần tự sĩ số {len(quick_codes)} môn..."
            if init_degraded
            else f"Đang kiểm tra nhanh sĩ số {len(quick_codes)} môn qua HTTP chỉ đọc..."
        ),
    )
    owns_client = client is None
    http = client or deps.http_client_factory(
        storage_state,
        prog=eff_prog,
        timeout=_DKMH_OVERLOAD_HTTP_TIMEOUT_SECONDS if init_degraded else 15.0,
    )
    profile = _resolve_dkmh_scan_profile(http, mybk_health=mybk_health)
    workers = profile.workers
    aimd = _AimdConcurrencyController(initial_limit=workers, min_limit=1, max_limit=workers)
    reauth_ctx: dict[str, str] = {"hk_id": "", "dot_id": ""}
    _ensure_dkmh_form, _post_with_retry = _make_dkmh_http_caller(
        http,
        reauth_ctx,
        aimd=aimd,
        max_transient_retries=profile.max_transient_retries,
        backoff_base=profile.backoff_base,
        backoff_cap=profile.backoff_cap,
        reprime_wait_timeout=profile.reprime_wait_timeout,
    )

    try:
        form_page_html = initial_form_html if initial_form_html is not None else _ensure_dkmh_form()
        explicit_dot_hint = (target_dot_hint or "").strip()
        fallback_dot_hint = (existing_workspace.dot_dk_name or "").strip()
        hocky_ids, semester_map = resolve_dkmh_hocky_ids(
            http, form_page_html, context_label="Quick Refresh"
        )
        hk_to_term = {hk_id: term for term, hk_id in semester_map.items()}
        hint_term = _normalize_optional_term(
            explicit_dot_hint or fallback_dot_hint
        ) or _normalize_optional_term(existing_workspace.term)
        probe_hk_ids = order_hocky_ids_for_probe(
            hocky_ids,
            semester_map,
            explicit_dot_hint=explicit_dot_hint,
            term_hint=hint_term,
        )

        def _fetch_q_dots(hk_id: str) -> list[dict[str, Any]]:
            # Always fetch per user session: dot list carries student-specific dotDKHocVienId & is_open.
            try:
                dot_html = _post_with_retry("getDanhSachDotDK.action", {"hocKyId": hk_id})
            except HTTPError as exc:
                raise RuntimeError(_format_dkmh_http_error("getDanhSachDotDK.action", exc)) from exc
            return parse_dkmh_dot_list_html(hk_id, dot_html, term_hint=hk_to_term.get(hk_id, ""))

        all_dots, probed_hk_ids = probe_dkmh_dots(
            probe_hk_ids, _fetch_q_dots, explicit_dot_hint=explicit_dot_hint
        )
        chosen_dot = select_latest_dkmh_dot(
            all_dots, explicit_dot_hint, prefer_open=not bool(explicit_dot_hint)
        )

        if chosen_dot is None:
            if explicit_dot_hint and all_dots:
                avail_str = ", ".join(
                    dict.fromkeys(
                        d["dot_code"]
                        for d in sorted(all_dots, key=lambda x: x["sort_key"], reverse=True)
                    )
                )
                raise ValueError(
                    f"Không tìm thấy đợt '{explicit_dot_hint}'. Các đợt hiện có trên MyBK: {avail_str}."
                )
            diag_parts = [f"Đã kiểm tra {len(probed_hk_ids)} học kỳ trên MyBK DKMH"]
            if eff_prog.blocked_urls:
                diag_parts.append(f"URL bị chặn: {', '.join(eff_prog.blocked_urls[:4])}")
            diag_suffix = f" ({'; '.join(diag_parts)})"
            raise ValueError(
                f"Không tìm thấy đợt đăng ký môn học đang mở trên MyBK DKMH (đã giữ nguyên 0 lệnh ghi){diag_suffix}."
            )

        discovered_dots = tuple(
            dict.fromkeys(
                d["dot_code"] for d in sorted(all_dots, key=lambda x: x["sort_key"], reverse=True)
            )
        )
        available_dots = tuple(
            dict.fromkeys((*discovered_dots, *existing_workspace.available_dots))
        )
        selected_hk_id = str(chosen_dot["hoc_ky_id"])
        selected_dot_id = str(chosen_dot["dot_id"])
        selected_hv_id = str(chosen_dot["hv_id"])
        dot_dk_name = str(chosen_dot["dot_code"])
        term_code = str(chosen_dot["term_code"])
        summer = term_policy(term_code).is_summer
        demand_round = summer and demand_notice(str(chosen_dot.get("label") or ""))
        registered_demand: dict[str, tuple[str, ...]] = {}

        _emit_local("dkmh", 35, f"Đang đọc dữ liệu đợt {dot_dk_name} (chỉ đọc)...")
        try:
            _post_with_retry("ketQuaDangKyView.action", {"hocKyId": selected_hk_id})
        except HTTPError as exc:
            raise RuntimeError(_format_dkmh_http_error("ketQuaDangKyView.action", exc)) from exc
        reauth_ctx["hk_id"] = selected_hk_id

        try:
            lich_dk_html = _post_with_retry(
                "getLichDangKy.action",
                {"dotDKId": selected_dot_id, "dotDKHocVienId": selected_hv_id},
            )
        except (HTTPError, URLError, TimeoutError, OSError) as exc:
            logger.warning("MyBK getLichDangKy.action degraded to dot label fallback: %s", exc)
            lich_dk_html = ""
        dot_start, dot_end = parse_dkmh_schedule_window(lich_dk_html)
        if not dot_start and not dot_end:
            dot_start, dot_end = parse_dkmh_schedule_window(str(chosen_dot.get("label", "")))
        dot_is_open = bool(chosen_dot.get("is_open", False))
        dot_status_note = str(chosen_dot.get("reason") or "").strip()

        try:
            _post_with_retry("getDanhSachMonHocDangKy.action", {"dotDKId": selected_dot_id})
        except HTTPError as exc:
            raise RuntimeError(
                _format_dkmh_http_error("getDanhSachMonHocDangKy.action", exc)
            ) from exc
        reauth_ctx["dot_id"] = selected_dot_id

        ketqua_ok = False
        try:
            ketqua_html = _post_with_retry("getKetQuaDangKy.action", {})
            registered_d1, registered_demand = _parse_registration_evidence(
                ketqua_html, summer=summer, demand_round=demand_round
            )
            ketqua_ok = True
        except HTTPError as exc:
            if not dot_is_open:
                logger.warning(
                    "MyBK getKetQuaDangKy.action HTTP %s on closed dot %s; degrading gracefully",
                    exc.code,
                    dot_dk_name,
                )
                registered_d1 = {}
            else:
                raise RuntimeError(_format_dkmh_http_error("getKetQuaDangKy.action", exc)) from exc

        quick_set = {c.upper() for c in quick_codes}
        q_cache_ttl = _dkmh_cache_ttl_seconds(quick=True)
        scraper = DkmhBatchScraper(
            selected_hk_id=selected_hk_id,
            selected_dot_id=selected_dot_id,
            public_seats_term=term_code or existing_workspace.term,
            workers=workers,
            section_timeout=profile.section_timeout,
            cache_ttl=q_cache_ttl,
            stale_ttl=0.0,
            ensure_dkmh_form=_ensure_dkmh_form,
            post_with_retry=_post_with_retry,
            on_public_seats=on_public_seats,
            quick_codes_fallback=quick_codes,
            only_track_target_codes=True,
            demand_round=demand_round,
        )
        q_found_meta, q_pre_resolved = scraper.pre_resolve_monhoc_ids(
            quick_codes, require_full_triple=False
        )
        unknown_quick = sorted(c for c in quick_set if c not in q_found_meta)
        q_prefixes, q_prefix_expected = _build_adaptive_search_prefixes(unknown_quick)
        q_prefixes = q_prefixes[:40]

        _emit_local(
            "dkmh_search",
            55,
            f"Đang quét nhanh sĩ số {len(quick_codes)} môn trong {dot_dk_name}...",
        )

        est_total_q = max(1, len(quick_codes))

        def _emit_q_progress(code: str, completed: int, total: int, phase: ProgressPhase) -> None:
            denom = est_total_q if phase == "concurrent" else max(1, total)
            pct = 65 + int(30 * min(completed, denom) / denom)
            shown_total = max(total, 1) if phase == "concurrent" else total
            _emit_local(
                "dkmh_sections",
                pct,
                f"Đang cập nhật sĩ số {code} ({completed}/{shown_total})...",
            )

        def _quick_rescue(
            found: dict[str, tuple[str, str, int]],
            searched: set[str],
        ) -> tuple[list[str], bool]:
            if not found or len(quick_set) > 15:
                return [], False
            missing = [c for c in sorted(quick_set) if c not in found and c not in searched][:10]
            return missing, False

        batch = scraper.scrape(
            target_codes=quick_set,
            search_prefixes=q_prefixes,
            prefix_expected=q_prefix_expected,
            found_ids=q_found_meta,
            pre_resolved_codes=q_pre_resolved,
            prog=eff_prog,
            on_course_progress=_emit_q_progress,
            rescue_selector=_quick_rescue,
        )
        sections_by_code = batch.sections_by_code
        failed_codes = quick_set.difference(sections_by_code)
        eff_prog.partial_failed_codes = sorted(failed_codes)
        shared_cache_hits = batch.shared_cache_hits

        refreshed_sections: list[WorkspaceSection] = []
        refreshed_codes: set[str] = set()
        for code in sorted(sections_by_code):
            refreshed_sections.extend(sections_by_code[code])
            refreshed_codes.add(code)

        same_term = (
            not term_code
            or not existing_workspace.term
            or (term_code.strip().upper() == existing_workspace.term.strip().upper())
        )
        same_dot = (
            same_term
            and bool(dot_dk_name)
            and (dot_dk_name.strip().upper() == existing_workspace.dot_dk_name.strip().upper())
        )
        keep_offerings = (
            same_dot if summer or term_policy(existing_workspace.term).is_summer else same_term
        )
        states, groups = (
            deps.summer_evidence(
                batch, registered_demand, failed_codes, existing_workspace if same_dot else None
            )
            if summer
            else ({}, {})
        )
        merged_sections = (
            [s for s in existing_workspace.sections if s.code.upper() not in refreshed_codes]
            if keep_offerings
            else []
        )
        merged_sections.extend(refreshed_sections)

        existing_course_codes = {c.code.upper() for c in existing_workspace.courses}
        observed_open = {c for c in refreshed_codes if sections_by_code[c]} | set(groups)
        missing_refreshed_codes = sorted(observed_open - existing_course_codes)
        merged_courses = list(existing_workspace.courses)
        if missing_refreshed_codes:
            shared_courses = deps.load_shared_courses()
            for code in missing_refreshed_codes:
                meta_triple = q_found_meta.get(code)
                name_c = meta_triple[1] if meta_triple else code
                tc_c = meta_triple[2] if meta_triple else -1
                merged_courses.append(
                    _build_dkmh_workspace_course(
                        code, name_c, tc_c, shared_courses, outside_ctdt=True
                    )
                )

        q_notes_list = [
            (
                f"Quét nhanh sĩ số chỉ đọc 100% — HTTP trực tiếp (0 Chromium): "
                f"{eff_prog.allowed_requests} yêu cầu .action, {eff_prog.blocked_requests} bị chặn."
            ),
            (
                f"Đã cập nhật mới sĩ số cho {len(refreshed_codes)}/{len(quick_codes)} môn "
                f"({len(refreshed_sections)} nhóm lớp) trong {dot_dk_name}."
            ),
        ]
        if profile.degraded:
            q_notes_list.append(
                f"Chế độ chống nghẽn MyBK: tự chuyển sang 1 luồng tuần tự (chờ tối đa {int(profile.section_timeout)}s/truy vấn)."
            )
        if shared_cache_hits > 0:
            q_notes_list.append(
                f"Tối ưu dùng chung dữ liệu lớp mở ĐKMH: {shared_cache_hits} lượt đọc từ cache RAM (giảm tải MyBK)."
            )
        if failed_codes:
            q_notes_list.append(
                f"Bỏ qua an toàn {len(failed_codes)} môn phản hồi chậm từ MyBK: {', '.join(sorted(failed_codes)[:8])}."
            )
        if not same_term:
            q_notes_list.append(
                f"Đã chuyển sang học kỳ mới ({term_code} ≠ {existing_workspace.term}): "
                "hãy chạy Quét đầy đủ (Full Scan) để đồng bộ lại TCTL, bảng điểm và danh sách môn đang học."
            )
        q_notes = tuple(q_notes_list)

        if session_out is not None:
            fresh_state = http.export_storage_state()
            session_out.clear()
            session_out.update(fresh_state)

        _emit_local(
            "done",
            100,
            f"Đã cập nhật nhanh sĩ số {len(refreshed_codes)} môn trong {dot_dk_name}.",
        )
        return existing_workspace.model_copy(
            update={
                "term": term_code,
                "dot_dk_name": dot_dk_name,
                "available_dots": available_dots or existing_workspace.available_dots,
                "dot_start": dot_start or (existing_workspace.dot_start if same_dot else ""),
                "dot_end": dot_end or (existing_workspace.dot_end if same_dot else ""),
                "dot_is_open": dot_is_open,
                "dot_status_note": dot_status_note,
                "courses": tuple(merged_courses),
                "registered_d1": (
                    registered_d1
                    if ketqua_ok
                    else (existing_workspace.registered_d1 if keep_offerings else {})
                ),
                "sections": tuple(merged_sections),
                "offering_states": states,
                "demand_groups": groups,
                "scan_audit": ScanAudit(
                    source_mode=f"mybk_quick_{audit_mode}",
                    read_only_verified=True,
                    allowed_requests=eff_prog.allowed_requests,
                    blocked_requests=eff_prog.blocked_requests,
                    scanned_at=datetime.now(UTC).isoformat(timespec="seconds"),
                    notes=q_notes,
                    cached_codes=tuple(sorted(batch.cached_codes)),
                    failed_codes=tuple(sorted(failed_codes)),
                ),
            }
        )
    finally:
        if owns_client:
            http.close()

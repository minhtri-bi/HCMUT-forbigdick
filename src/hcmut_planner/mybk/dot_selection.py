"""Pure DKMH registration-round parsing, ranking, and hocKyId probe ordering (Layer 4, zero I/O)."""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from typing import Any

from bs4 import BeautifulSoup

from ..domain.calendar_math import _SEM_LONG_RE
from ..domain.text import fold_vi

logger = logging.getLogger(__name__)

_TERM_PAT = r"(?:HK\s*)?(20\d{2}[123]|(?:1[89]|[23]\d)[123])"
_EXPLICIT_TERM_PAT = r"(?:HK\s*(20\d{2}[123]|(?:1[89]|[23]\d)[123])|(20\d{2}[123]))"
_ROUND_TOKEN_PAT = (
    r"(?:[DĐ]\d*(?:_[A-Za-zÀ-Ỹà-ỹ]{1,4}\d*)?|(?:HC|DC|BS|NC)\d*|DOT\d*|DK\d*|[A-Za-z]{1,4}\d*)"
)

_DOT_CODE_WITH_ROUND_RE = re.compile(
    rf"(?<![A-Za-z0-9_]){_TERM_PAT}\s*[_-]\s*({_ROUND_TOKEN_PAT})\b",
    re.IGNORECASE,
)
_DOT_EXPLICIT_TERM_RE = re.compile(
    rf"(?<![A-Za-z0-9_]){_EXPLICIT_TERM_PAT}(?=$|[^A-Za-z0-9]|_)",
    re.IGNORECASE,
)
_DOT_TERM_ONLY_RE = re.compile(
    rf"(?<![A-Za-z0-9_]){_TERM_PAT}(?=$|[^A-Za-z0-9]|_)",
    re.IGNORECASE,
)
_DOT_VI_COMPOUND_RE = re.compile(
    r"\b(?:dang\s*ky\s*)?(?:dot|dk)\s*(\d+)\s*[-–:]?\s*(hieu\s*chinh|dieu\s*chinh|bo\s*sung|nhu\s*cau)\b"
)
_DOT_VI_ROUND_RE = re.compile(
    r"\b(?:dang\s*ky\s*)?dot\s*(?:dang\s*ky\s*)?(\d+)\b"
    r"|\b(hieu\s*chinh|dieu\s*chinh|bo\s*sung|nhu\s*cau)(?:\s+(?:dang\s*ky|dot))?(?:\s*(\d+))?\b"
)
_DOT_ONCLICK_RE = re.compile(
    r"getLichDangKyByDotDKId\s*\(\s*this\s*,\s*['\"]?(\d+)['\"]?\s*,\s*['\"]?(\d+)['\"]?\s*,\s*([^,]+)\s*,\s*'([^']*)'"
)
_DKMH_DT_RE = re.compile(
    r"(?P<dmy1>\d{1,2}/\d{1,2}/\d{4})\s+(?P<hm1>\d{1,2}:\d{2})(?::\d{2})?"
    r"|(?P<hm2>\d{1,2}:\d{2})(?::\d{2})?\s+(?P<dmy2>\d{1,2}/\d{1,2}/\d{4})"
    r"|(?P<y3>\d{4})-(?P<m3>\d{2})-(?P<d3>\d{2})[ T](?P<hm3>\d{1,2}:\d{2})(?::\d{2})?"
)
_SEM_MAP_ONCLICK_RE = re.compile(
    r"(?:ketQuaDangKyView|getDanhSachDotDK)\s*\(\s*this\s*,\s*['\"]?(\d+)['\"]?\s*\)"
)


def _normalize_term_code(raw_term: str) -> str:
    """Normalize '262', 'HK262', '20262', 'HK20262' into canonical 'HK262'."""
    cleaned = re.sub(r"\s+", "", raw_term.strip().upper()).removeprefix("HK")
    if len(cleaned) == 5 and cleaned.startswith("20"):
        cleaned = cleaned[2:]
    return f"HK{cleaned}"


def _normalize_optional_term(raw: Any) -> str:
    """Normalize a term-like value ('20261', '261', 'HK261', long Vietnamese) into 'HK261', or ''."""
    if raw is None:
        return ""
    s = str(raw).strip()
    if not s:
        return ""
    m_long = _SEM_LONG_RE.search(s)
    if m_long:
        sem_digit = int(m_long.group(1))
        start_year = int(m_long.group(2))
        return f"HK{(start_year % 100) * 10 + sem_digit:03d}"
    m_exp = _DOT_EXPLICIT_TERM_RE.search(s)
    if m_exp:
        return _normalize_term_code(m_exp.group(1) or m_exp.group(2))
    m_short = _DOT_TERM_ONLY_RE.search(s)
    return _normalize_term_code(m_short.group(1)) if m_short else ""


def _fold_round_suffix(raw: str) -> str:
    """Normalize Vietnamese round suffixes (e.g. 'Đ2' -> 'D2', 'd2_bs' -> 'D2_BS')."""
    return fold_vi(raw).upper().replace(" ", "_")


def _extract_vi_round_suffix(folded_text: str) -> str:
    """Extract canonical round suffix (e.g. 'D3', 'D1_HC', 'HC', 'BS', 'NC') from folded Vietnamese."""
    m_comp = _DOT_VI_COMPOUND_RE.search(folded_text)
    if m_comp:
        round_num = m_comp.group(1)
        phase_raw = m_comp.group(2)
        if "bo" in phase_raw:
            return f"D{round_num}_BS"
        if "nhu" in phase_raw:
            return f"D{round_num}_NC"
        return f"D{round_num}_HC"
    m_vi = _DOT_VI_ROUND_RE.search(folded_text)
    if not m_vi:
        return ""
    if m_vi.group(1):
        return f"D{m_vi.group(1)}"
    phase_raw = m_vi.group(2) or ""
    num = m_vi.group(3) or ""
    if "hieu" in phase_raw or "dieu" in phase_raw:
        return f"HC{num}" if num else "HC"
    if "bo" in phase_raw:
        return f"BS{num}" if num else "BS"
    if "nhu" in phase_raw:
        return f"NC{num}" if num else "NC"
    return ""


def _parse_term_and_span(text: str) -> tuple[str, int]:
    """Return (canonical_term_code, end_index) preferring Vietnamese long form & explicit HK codes."""
    m_long = _SEM_LONG_RE.search(text)
    if m_long:
        sem_digit = int(m_long.group(1))
        start_year = int(m_long.group(2))
        return f"HK{(start_year % 100) * 10 + sem_digit:03d}", m_long.end()
    m_exp = _DOT_EXPLICIT_TERM_RE.search(text)
    if m_exp:
        return _normalize_term_code(m_exp.group(1) or m_exp.group(2)), m_exp.end()
    m_short = _DOT_TERM_ONLY_RE.search(text)
    if m_short:
        return _normalize_term_code(m_short.group(1)), m_short.end()
    return "", 0


def extract_dot_dk_code(
    text: str, fallback_hk_id: str = "", *, term_hint: str = ""
) -> tuple[str, str]:
    """Extract normalized (dot_code, term_code) such as ('HK262_D2', 'HK262') from row text."""
    raw = text or ""
    folded = fold_vi(raw)
    term_code, term_end = _parse_term_and_span(raw)
    m_full = _DOT_CODE_WITH_ROUND_RE.search(raw)
    if m_full:
        full_term = _normalize_term_code(m_full.group(1))
        suffix = _fold_round_suffix(m_full.group(2))
        # Only short-circuit when suffix carries a digit or exact round phase token (never bare D/DK/DOT).
        if suffix and (any(ch.isdigit() for ch in suffix) or suffix in {"HC", "DC", "BS", "NC"}):
            return f"{full_term}_{suffix}", full_term

    if not term_code and term_hint:
        term_code = _normalize_optional_term(term_hint)
        term_end = 0

    if term_code:
        tail = folded[term_end:] if term_end and term_end <= len(folded) else folded
        vi_suffix = _extract_vi_round_suffix(tail) or _extract_vi_round_suffix(folded)
        if vi_suffix:
            return f"{term_code}_{vi_suffix}", term_code
        return term_code, term_code

    vi_suffix = _extract_vi_round_suffix(folded)
    fb = f"HK_{fallback_hk_id}" if fallback_hk_id else "HK_UNKNOWN"
    if vi_suffix:
        return f"{fb}_{vi_suffix}", fb
    return fb, fb


def parse_dot_dk_key(label: str) -> tuple[int, int, int, int]:
    """Return chronological sort key (year, semester, round_phase, round_num) for <term>_<round>."""
    folded = fold_vi(label or "").upper()
    if re.search(r"\bHK_\d+\b|\bHK_UNKNOWN\b", folded):
        return (0, 0, 0, 0)
    m = _DOT_CODE_WITH_ROUND_RE.search(folded)
    suffix = ""
    if m:
        raw_term = re.sub(r"\s+", "", m.group(1)).removeprefix("HK")
        suffix = _fold_round_suffix(m.group(2))
    else:
        term_code, _ = _parse_term_and_span(label or "")
        if not term_code:
            return (0, 0, 0, 0)
        raw_term = term_code.removeprefix("HK")

    if len(raw_term) == 5 and raw_term.startswith("20"):
        raw_term = raw_term[2:]
    sem = int(raw_term[-1])
    year_raw = int(raw_term[:-1])
    year = year_raw if year_raw >= 2000 else 2000 + year_raw

    if not suffix:
        return (year, sem, 0, 0)
    m_num = re.search(r"(\d+)", suffix)
    r_num = int(m_num.group(1)) if m_num else 1
    m_comp_hc = re.fullmatch(r"(?:D|DOT|DK)(\d+)_(?:HC|DC)", suffix)
    if "BS" in suffix:
        phase = 4
    elif m_comp_hc:
        phase = 2
        r_num = int(m_comp_hc.group(1)) * 10 + 1
    elif "HC" in suffix or "DC" in suffix:
        phase = 3
    elif suffix.startswith(("D", "DOT", "DK")) or suffix.isdigit():
        phase = 2
        r_num = r_num * 10
    elif "NC" in suffix:
        phase = 1
    else:
        phase = 2
    return (year, sem, phase, r_num)


def _dot_is_open(khong_dk_raw: str) -> bool:
    return khong_dk_raw.strip().strip("'\"").lower() in {"false", "0", ""}


def _build_dot_record(
    hoc_ky_id: str,
    hv_id: str,
    dot_id: str,
    khong_dk_raw: str,
    ly_do: str,
    row_text: str,
    page_text: str,
    term_hint: str,
) -> dict[str, Any]:
    dot_code, term_code = extract_dot_dk_code(row_text, hoc_ky_id, term_hint=term_hint)
    if term_code.startswith("HK_"):
        if row_text.strip():
            page_term, _ = _parse_term_and_span(page_text)
            if page_term:
                dot_code, term_code = extract_dot_dk_code(row_text, hoc_ky_id, term_hint=page_term)
            else:
                dot_code, term_code = extract_dot_dk_code(page_text, hoc_ky_id, term_hint=term_hint)
        else:
            dot_code, term_code = extract_dot_dk_code(page_text, hoc_ky_id, term_hint=term_hint)
    is_open = _dot_is_open(khong_dk_raw)
    return {
        "hoc_ky_id": hoc_ky_id,
        "hv_id": hv_id,
        "dot_id": dot_id,
        "dot_code": dot_code,
        "term_code": term_code,
        "is_open": is_open,
        "reason": ly_do.strip(),
        "label": row_text or dot_code,
        "sort_key": (*parse_dot_dk_key(dot_code), int(is_open), int(dot_id)),
    }


def parse_dkmh_dot_list_html(
    hoc_ky_id: str, html: str, *, term_hint: str = ""
) -> list[dict[str, Any]]:
    """Parse every registration round row from MyBK getDanhSachDotDK.action HTML."""
    soup = BeautifulSoup(html, "html.parser")
    page_text = soup.get_text(" ", strip=True)
    dots: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()

    for elem in soup.find_all(onclick=True):
        onclick = str(elem.get("onclick") or "")
        m = _DOT_ONCLICK_RE.search(onclick)
        if not m:
            continue
        hv_id, dot_id, khong_dk_raw, ly_do = m.groups()
        key_pair = (dot_id, hv_id)
        if key_pair in seen:
            continue
        seen.add(key_pair)
        row_node = elem if elem.name == "tr" else (elem.find_parent("tr") or elem)
        row_text = row_node.get_text(" ", strip=True)
        dots.append(
            _build_dot_record(
                hoc_ky_id, hv_id, dot_id, khong_dk_raw, ly_do, row_text, page_text, term_hint
            )
        )

    # Regex fallback if onclick handlers appeared outside standard parsed HTML elements.
    if not dots:
        for m in _DOT_ONCLICK_RE.finditer(html):
            hv_id, dot_id, khong_dk_raw, ly_do = m.groups()
            key_pair = (dot_id, hv_id)
            if key_pair in seen:
                continue
            seen.add(key_pair)
            snippet = html[max(0, m.start() - 120) : min(len(html), m.end() + 220)]
            snippet_text = BeautifulSoup(snippet, "html.parser").get_text(" ", strip=True)
            dots.append(
                _build_dot_record(
                    hoc_ky_id,
                    hv_id,
                    dot_id,
                    khong_dk_raw,
                    ly_do,
                    snippet_text,
                    page_text,
                    term_hint,
                )
            )
    return dots


def parse_dkmh_schedule_window(html_or_text: str) -> tuple[str, str]:
    """Extract (start, end) Vietnamese MyBK registration timestamps from getLichDangKy or dot row."""
    if not html_or_text:
        return "", ""
    text = (
        BeautifulSoup(html_or_text, "html.parser").get_text(" ", strip=True)
        if "<" in html_or_text
        else html_or_text
    )
    ordered: list[str] = []
    for m in _DKMH_DT_RE.finditer(text):
        if m.group("dmy1"):
            val = f"{m.group('dmy1')} {m.group('hm1')}"
        elif m.group("dmy2"):
            val = f"{m.group('dmy2')} {m.group('hm2')}"
        else:
            val = f"{m.group('d3')}/{m.group('m3')}/{m.group('y3')} {m.group('hm3')}"
        if val not in ordered:
            ordered.append(val)

    if not ordered:
        for m in re.finditer(r"\b(\d{1,2}/\d{1,2}/\d{4})\b", text):
            val = m.group(1)
            if val not in ordered:
                ordered.append(val)

    if len(ordered) >= 2:
        return ordered[0], ordered[1]
    if len(ordered) == 1:
        return ordered[0], ""
    return "", ""


def select_latest_dkmh_dot(
    dots: list[dict[str, Any]],
    target_hint: str = "",
    *,
    prefer_open: bool = False,
) -> dict[str, Any] | None:
    """Select the newest <semester>_<round> registration dot (or match target_hint if given).

    When ``prefer_open=True``, prefers the newest currently-open registration round over
    future pre-listed closed rounds (falling back to newest closed round only if none are open).
    """
    if not dots:
        return None
    deduped: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for d in dots:
        pair = (str(d["dot_id"]), str(d["hv_id"]))
        if pair not in seen:
            seen.add(pair)
            deduped.append(d)

    hint = fold_vi(target_hint.strip()).upper()
    pool = deduped
    if hint:
        hint_norm = hint.replace("-", "_").replace(" ", "_")
        pool = [
            d
            for d in deduped
            if hint in fold_vi(str(d["dot_code"])).upper()
            or hint_norm in fold_vi(str(d["dot_code"])).upper()
            or hint in fold_vi(str(d["term_code"])).upper()
            or hint in fold_vi(str(d.get("label", ""))).upper()
            or hint == str(d["dot_id"])
        ]
        if not pool:
            return None
    if prefer_open:
        open_pool = [d for d in pool if d.get("is_open")]
        if open_pool:
            return max(open_pool, key=lambda d: d["sort_key"])
    return max(pool, key=lambda d: d["sort_key"])


def _extract_real_hocky_ids(form_page_html: str) -> list[str]:
    """Extract sorted descending numeric hocKyId values actually present in DKMH HTML."""
    if not form_page_html:
        return []
    hocky_matches = re.findall(
        r"ketQuaDangKyView\s*\(\s*this\s*,\s*['\"]?(\d+)['\"]?\s*\)"
        r"|getDanhSachDotDK\s*\(\s*this\s*,\s*['\"]?(\d+)['\"]?\s*\)"
        r"|hocKyId['\"]?\s*[:=]\s*['\"]?(\d+)"
        r"|data-hocky-id=['\"]?(\d+)",
        form_page_html,
    )
    hocky_ids = list(
        dict.fromkeys(next((g for g in groups if g), "") for groups in hocky_matches if any(groups))
    )
    soup = BeautifulSoup(form_page_html, "html.parser")
    for sel in soup.find_all("select"):
        sel_meta = f"{sel.get('id') or ''} {sel.get('name') or ''}".lower()
        sel_text = sel.get_text(" ", strip=True).lower()
        if any(tok in sel_meta for tok in ("hocky", "hoc_ky", "semester")) or any(
            tok in sel_text for tok in ("học kỳ", "hoc ky", "hk2", "202")
        ):
            for opt in sel.find_all("option"):
                val = str(opt.get("value") or "").strip()
                if re.fullmatch(r"\d{3,4}", val) and val not in hocky_ids:
                    hocky_ids.append(val)
    hocky_ids.sort(key=lambda x: int(x) if x.isdigit() else 0, reverse=True)
    return hocky_ids


def _extract_hocky_ids(form_page_html: str) -> list[str]:
    """Extract sorted descending numeric hocKyId candidates from DKMH form HTML."""
    real_ids = _extract_real_hocky_ids(form_page_html)
    if real_ids:
        return real_ids
    logger.warning("DKMH HTML contained no numeric hocKyId; falling back to default hocKyId=710.")
    return ["710"]


def parse_dkmh_semester_map(form_html: str) -> dict[str, str]:
    """Map canonical term codes (e.g. 'HK261' -> '700') from DKMH dangKyMonHocForm HTML."""
    soup = BeautifulSoup(form_html, "html.parser")
    sem_map: dict[str, str] = {}
    for elem in soup.find_all(onclick=True):
        onclick = str(elem.get("onclick") or "")
        m = _SEM_MAP_ONCLICK_RE.search(onclick)
        if not m:
            continue
        hk_id = m.group(1)
        row_node = elem if elem.name == "tr" else (elem.find_parent("tr") or elem)
        row_text = row_node.get_text(" ", strip=True)
        term_canon = _normalize_optional_term(row_text)
        if term_canon and term_canon not in sem_map:
            sem_map[term_canon] = hk_id
    for sel in soup.find_all("select"):
        sel_meta = f"{sel.get('id') or ''} {sel.get('name') or ''}".lower()
        sel_text = sel.get_text(" ", strip=True).lower()
        if any(tok in sel_meta for tok in ("hocky", "hoc_ky", "semester")) or any(
            tok in sel_text for tok in ("học kỳ", "hoc ky", "hk2", "202")
        ):
            for opt in sel.find_all("option"):
                val = str(opt.get("value") or "").strip()
                if not re.fullmatch(r"\d{3,4}", val):
                    continue
                term_canon = _normalize_optional_term(opt.get_text(" ", strip=True))
                if term_canon and term_canon not in sem_map:
                    sem_map[term_canon] = val
    return sem_map


def order_hocky_ids_for_probe(
    hocky_ids: list[str],
    semester_map: dict[str, str],
    *,
    explicit_dot_hint: str = "",
    term_hint: str = "",
    preferred_hk_id: str = "",
) -> list[str]:
    """Order candidate hocKyIds: explicit target first, otherwise newest term/ID descending."""
    hk_to_term: dict[str, tuple[int, int]] = {}
    for term_code, hk_id in semester_map.items():
        key = parse_dot_dk_key(term_code)[:2]
        if key != (0, 0) and key > hk_to_term.get(hk_id, (0, 0)):
            hk_to_term[hk_id] = key

    unique_ids = list(dict.fromkeys(str(hk).strip() for hk in hocky_ids if str(hk).strip()))
    sorted_ids = sorted(
        unique_ids,
        key=lambda hk: (hk_to_term.get(hk, (0, 0)), int(hk) if hk.isdigit() else 0),
        reverse=True,
    )
    hint_term = _normalize_optional_term(explicit_dot_hint)
    if hint_term and hint_term in semester_map:
        first_hk = semester_map[hint_term]
        return [first_hk, *[hk for hk in sorted_ids if hk != first_hk]]
    if preferred_hk_id and explicit_dot_hint:
        return [preferred_hk_id, *[hk for hk in sorted_ids if hk != preferred_hk_id]]
    if term_hint and term_hint in semester_map and semester_map[term_hint] not in sorted_ids:
        sorted_ids.append(semester_map[term_hint])
    return sorted_ids


def probe_dkmh_dots(
    hocky_ids: list[str],
    fetch_dots: Callable[[str], list[dict[str, Any]]],
    *,
    explicit_dot_hint: str = "",
    max_probes: int = 8,
    max_closed_with_dots: int = 0,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Probe hocKyIds sequentially, stopping early once the hint or newest open round is found."""
    all_dots: list[dict[str, Any]] = []
    probed_hk_ids: list[str] = []
    for hk_id in hocky_ids[:max_probes]:
        probed_hk_ids.append(hk_id)
        dots = fetch_dots(hk_id)
        all_dots.extend(dots)
        if explicit_dot_hint:
            if select_latest_dkmh_dot(all_dots, explicit_dot_hint, prefer_open=False) is not None:
                break
        elif any(d.get("is_open") for d in all_dots) or (
            max_closed_with_dots > 0 and len(probed_hk_ids) >= max_closed_with_dots and all_dots
        ):
            break
    return all_dots, probed_hk_ids

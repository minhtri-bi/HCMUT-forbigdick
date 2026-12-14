"""Pure-HTTP read-only MyBK/CAS client, single-flight caches, and AIMD retry controls."""

from __future__ import annotations

import gzip
import html as html_mod
import io
import json
import logging
import marshal
import os
import random
import re
import ssl
import sys
import threading
import time
import unicodedata
import zlib
from collections import OrderedDict, deque
from collections.abc import Callable, Generator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field
from http.client import (
    BadStatusLine,
    CannotSendRequest,
    HTTPException,
    HTTPMessage,
    HTTPSConnection,
    RemoteDisconnected,
)
from http.cookiejar import Cookie, CookieJar
from typing import IO, Any, Self
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urljoin, urlsplit, urlunsplit
from urllib.request import (
    HTTPCookieProcessor,
    HTTPRedirectHandler,
    HTTPSHandler,
    Request,
    build_opener,
)
from urllib.response import addinfourl

from bs4 import BeautifulSoup
from pydantic import TypeAdapter

from ..domain.models import WorkspaceSection
from .offering_evidence import DkmhOffering, demand_notice
from .security import (
    _SESSION_EXPIRED_MSG,
    _SPA_MUTATION_KEYWORDS,
    MYBK_HOST,
    SSO_HOST,
    URL_DKMH,
    _is_hcmut_cookie_domain,
    _is_http_client_request_allowed,
    _normalize_and_validate_path,
    _sanitize_path_for_log,
    _sanitize_url_for_log,
)

logger = logging.getLogger(__name__)


@dataclass
class ScanProgress:
    stage: str = "idle"
    percent: int = 0
    message: str = ""
    allowed_requests: int = 0
    blocked_requests: int = 0
    blocked_urls: list[str] = field(default_factory=list)
    student_name: str = field(default="", repr=False)
    queue_position: int = 0
    queue_total: int = 0
    queue_eta_seconds: int = 0
    partial_failed_codes: list[str] = field(default_factory=list)


_SECTION_LIST = TypeAdapter(list[WorkspaceSection])
_OFFERING = TypeAdapter(DkmhOffering)


@dataclass(frozen=True, slots=True)
class _CacheEntry:
    stored_at: float
    fresh_until: float
    stale_until: float
    data: bytes
    size: int
    codec: TypeAdapter[Any] | None
    negative: bool

    def unpack(self) -> Any:
        # Both codecs only consume bytes encoded here, never network or disk input.
        if self.codec is not None:
            return self.codec.validate_json(self.data)
        return marshal.loads(self.data)

    def fresh(self, now: float, ttl: float, negative_ttl: float) -> bool:
        caller_ttl = negative_ttl if self.negative else ttl
        return now < min(self.fresh_until, self.stored_at + caller_ttl)


@dataclass(slots=True)
class _InFlightSlot:
    event: threading.Event = field(default_factory=threading.Event)
    entry: _CacheEntry | None = None


class _SingleFlightTTLCache:
    """LRU of encoded public DKMH values, bounded by both entries and retained bytes.

    Readers decode independent values without holding the lock. In-flight slots contain
    only successful snapshots, never account-specific exceptions or raw HTTP responses.
    """

    def __init__(self, *, max_entries: int = 1200, max_bytes: int = 8 << 20) -> None:
        self._lock = threading.Lock()
        self._max_entries = max(1, int(max_entries))
        self._max_bytes = max(0, int(max_bytes))
        self._bytes = 0
        self._store: OrderedDict[tuple[Any, ...], _CacheEntry] = OrderedDict()
        self._inflight: dict[tuple[Any, ...], _InFlightSlot] = {}
        self._async_refreshes = 0
        self._swr_executor: ThreadPoolExecutor | None = None
        self._hits = 0
        self._misses = 0
        self._coalesced = 0
        self._stale_hits = 0

    @staticmethod
    def _snapshot(
        key: tuple[Any, ...], value: Any, ttl: float, stale_ttl: float, negative_ttl: float
    ) -> _CacheEntry | None:
        negative = not value
        if negative:
            ttl = stale_ttl = negative_ttl
        if ttl <= 0.0:
            return None
        now = time.monotonic()
        codec: TypeAdapter[Any] | None = None
        if isinstance(value, DkmhOffering):
            codec = _OFFERING
            data = codec.dump_json(value, exclude_unset=True)
        elif isinstance(value, list) and value and isinstance(value[0], WorkspaceSection):
            codec = _SECTION_LIST
            data = codec.dump_json(value, exclude_unset=True)
        else:
            data = marshal.dumps(value)
        size = sys.getsizeof(data) + sys.getsizeof(key) + sum(sys.getsizeof(part) for part in key)
        return _CacheEntry(now, now + ttl, now + max(ttl, stale_ttl), data, size, codec, negative)

    def _remove_locked(self, key: tuple[Any, ...]) -> None:
        old = self._store.pop(key, None)
        if old is not None:
            self._bytes -= old.size

    def _store_locked(self, key: tuple[Any, ...], entry: _CacheEntry) -> bool:
        self._remove_locked(key)
        if entry.size > self._max_bytes:
            return False
        while len(self._store) >= self._max_entries or self._bytes + entry.size > self._max_bytes:
            self._bytes -= self._store.popitem(last=False)[1].size
        self._store[key] = entry
        self._bytes += entry.size
        return True

    def get(self, key: tuple[Any, ...]) -> tuple[bool, Any]:
        """Return an independent value on a fresh hit."""
        with self._lock:
            now = time.monotonic()
            entry = self._store.get(key)
            if entry is None:
                return False, None
            if now >= entry.fresh_until:
                if now >= entry.stale_until:
                    self._remove_locked(key)
                return False, None
            self._store.move_to_end(key)
            self._hits += 1
        return True, entry.unpack()

    def put(
        self,
        key: tuple[Any, ...],
        val: Any,
        *,
        ttl_seconds: float,
        stale_ttl_seconds: float = 0.0,
        negative_ttl_seconds: float = 0.0,
    ) -> bool:
        entry = self._snapshot(key, val, ttl_seconds, stale_ttl_seconds, negative_ttl_seconds)
        if entry is None:
            return False
        with self._lock:
            return self._store_locked(key, entry)

    def _get_swr_executor(self) -> ThreadPoolExecutor:
        with self._lock:
            if self._swr_executor is None:
                self._swr_executor = ThreadPoolExecutor(
                    max_workers=2,
                    thread_name_prefix="hcmut-dkmh-swr",
                )
            return self._swr_executor

    def get_or_fetch(
        self,
        key: tuple[Any, ...],
        fetch_fn: Callable[[], Any],
        *,
        ttl_seconds: float,
        stale_ttl_seconds: float = 0.0,
        negative_ttl_seconds: float = 0.0,
        bypass_cache: bool = False,
        sync_revalidate: bool = False,
        revalidation_executor: ThreadPoolExecutor | None = None,
    ) -> tuple[Any, bool]:
        if ttl_seconds <= 0.0 and negative_ttl_seconds <= 0.0:
            return fetch_fn(), False

        if bypass_cache:
            with self._lock:
                self._misses += 1
            val = fetch_fn()
            self.put(
                key,
                val,
                ttl_seconds=ttl_seconds,
                stale_ttl_seconds=stale_ttl_seconds,
                negative_ttl_seconds=negative_ttl_seconds,
            )
            return val, False

        wait_deadline = None
        background = False
        leader_slot = None
        stale = False
        while True:
            with self._lock:
                entry = self._store.get(key)
                now = time.monotonic()
                if entry is not None and now >= entry.stale_until:
                    self._remove_locked(key)
                    entry = None
                # Fresh hits do not need to inspect flights or evaluate the stale window.
                if entry is not None and entry.fresh(now, ttl_seconds, negative_ttl_seconds):
                    self._store.move_to_end(key)
                    self._hits += 1
                    break
                slot = self._inflight.get(key)
                stale = (
                    entry is not None
                    and not entry.negative
                    and now < min(entry.stale_until, entry.stored_at + stale_ttl_seconds)
                )
                if stale and (
                    slot is not None or (not sync_revalidate and self._async_refreshes >= 2)
                ):
                    self._store.move_to_end(key)
                    self._hits += 1
                    self._stale_hits += 1
                    break
                if slot is None:
                    leader_slot = _InFlightSlot()
                    self._inflight[key] = leader_slot
                    background = stale and not sync_revalidate
                    if background:
                        self._async_refreshes += 1
                        self._hits += 1
                        self._stale_hits += 1
                    else:
                        self._misses += 1
                    break
            # On failure, elect ONE waiting reader to try with its own session. The leader
            # signals in finally even on cancellation; a slow leader must not fan out retries.
            if wait_deadline is None:
                wait_deadline = now + _PUBLIC_FLIGHT_WAIT_SECONDS
            if not slot.event.wait(max(0.0, wait_deadline - now)):
                raise TimeoutError("Timed out waiting for a public DKMH read")
            shared = slot.entry
            if shared is not None and shared.fresh(
                time.monotonic(), ttl_seconds, negative_ttl_seconds
            ):
                with self._lock:
                    self._hits += 1
                    self._coalesced += 1
                return shared.unpack(), True

        if leader_slot is None:
            assert entry is not None
            return entry.unpack(), True
        slot = leader_slot

        def finish() -> None:
            with self._lock:
                if self._inflight.get(key) is slot:
                    del self._inflight[key]
                if background:
                    self._async_refreshes -= 1
                slot.event.set()

        def refresh() -> Any:
            try:
                val = fetch_fn()
                snapshot = self._snapshot(
                    key,
                    val,
                    ttl_seconds,
                    stale_ttl_seconds,
                    0.0 if stale else negative_ttl_seconds,
                )
                if snapshot is not None:
                    with self._lock:
                        if self._inflight.get(key) is slot:
                            self._store_locked(key, snapshot)
                            slot.entry = snapshot
                return val
            finally:
                finish()

        if background:
            assert entry is not None
            try:
                executor = revalidation_executor or self._get_swr_executor()
                future = executor.submit(refresh)
            except RuntimeError:
                finish()
            else:
                future.add_done_callback(lambda fut: finish() if fut.cancelled() else None)
            return entry.unpack(), True

        try:
            val = refresh()
        except Exception as exc:
            if not stale or entry is None or "SESSION_EXPIRED" in str(exc):
                raise
            if time.monotonic() >= min(entry.stale_until, entry.stored_at + stale_ttl_seconds):
                raise
        else:
            if val or not stale or entry is None:
                return val, False
            if time.monotonic() >= min(entry.stale_until, entry.stored_at + stale_ttl_seconds):
                return val, False
        with self._lock:
            self._hits += 1
            self._stale_hits += 1
        return entry.unpack(), True

    def stats(self) -> dict[str, int]:
        with self._lock:
            now = time.monotonic()
            expired_keys = [k for k, entry in self._store.items() if now >= entry.stale_until]
            for k in expired_keys:
                self._remove_locked(k)
            neg_count = sum(entry.negative for entry in self._store.values())
            return {
                "entries": len(self._store),
                "bytes": self._bytes,
                "max_bytes": self._max_bytes,
                "hits": self._hits,
                "misses": self._misses,
                "coalesced": self._coalesced,
                "stale_hits": self._stale_hits,
                "negative_entries": neg_count,
                "inflight": len(self._inflight),
            }

    def clear(self) -> None:
        with self._lock:
            self._store.clear()
            self._bytes = 0
            self._inflight.clear()
            self._hits = 0
            self._misses = 0
            self._coalesced = 0
            self._stale_hits = 0


_SHARED_DKMH_CACHE = _SingleFlightTTLCache(max_entries=1200)
_SHARED_DKMH_META_CACHE = _SingleFlightTTLCache(max_entries=600, max_bytes=1 << 20)
_SHARED_MONHOC_ID_CACHE = _SingleFlightTTLCache(max_entries=3000, max_bytes=1 << 20)


class _AimdConcurrencyController:
    """Thread-safe AIMD concurrency limiter with jittered cooldown on transient MyBK congestion."""

    def __init__(
        self,
        *,
        initial_limit: int = 3,
        min_limit: int = 1,
        max_limit: int | None = None,
        recover_after: int = 6,
        base_cooldown: float = 0.25,
        max_cooldown: float = 2.0,
        sleep_fn: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._cond = threading.Condition()
        self._min_limit = max(1, int(min_limit))
        self._limit = max(self._min_limit, int(initial_limit))
        self._max_limit = max(self._limit, int(max_limit) if max_limit is not None else self._limit)
        self._recover_after = max(1, int(recover_after))
        self._base_cooldown = max(0.0, float(base_cooldown))
        self._max_cooldown = max(self._base_cooldown, float(max_cooldown))
        self._sleep_fn = sleep_fn
        self._clock = clock
        self._waiting: deque[object] = deque()
        self._backoff_level = 0
        self._in_flight = 0
        self._success_streak = 0
        self._congestion_count = 0
        self._cooldown_until = 0.0

    @property
    def current_limit(self) -> int:
        with self._cond:
            return self._limit

    @property
    def congestion_count(self) -> int:
        with self._cond:
            return self._congestion_count

    def on_congestion(self, *, cooldown_seconds: float | None = None) -> int:
        with self._cond:
            self._congestion_count += 1
            self._success_streak = 0
            self._limit = max(self._min_limit, self._limit // 2)
            if cooldown_seconds is not None:
                eff_cd = min(self._max_cooldown, max(0.0, float(cooldown_seconds)))
            elif self._base_cooldown > 0.0:
                cap = min(
                    self._max_cooldown,
                    self._base_cooldown * (2**self._backoff_level),
                )
                eff_cd = random.uniform(cap * 0.5, cap)
                self._backoff_level = min(3, self._backoff_level + 1)
            else:
                eff_cd = 0.0
            if eff_cd > 0.0:
                self._cooldown_until = max(self._cooldown_until, self._clock() + eff_cd)
            self._cond.notify_all()
            return self._limit

    def on_success(self) -> int:
        with self._cond:
            self._success_streak += 1
            if self._success_streak >= self._recover_after:
                self._success_streak = 0
                self._backoff_level = max(0, self._backoff_level - 1)
                if self._limit < self._max_limit:
                    self._limit += 1
                    self._cond.notify_all()
            return self._limit

    @contextmanager
    def slot(self) -> Generator[None]:
        # Only the head waits out the cooldown. A retry queues behind callers already
        # waiting, rather than reacquiring a permit ahead of another scan.
        ticket = object()
        with self._cond:
            self._waiting.append(ticket)
        try:
            while True:
                with self._cond:
                    if self._waiting[0] is not ticket or self._in_flight >= self._limit:
                        self._cond.wait()
                        continue
                    delay = self._cooldown_until - self._clock()
                    if delay <= 0:
                        self._waiting.popleft()
                        self._in_flight += 1
                        self._cond.notify_all()
                        break
                self._sleep_fn(delay)
        except BaseException:
            with self._cond:
                self._waiting.remove(ticket)
                self._cond.notify_all()
            raise
        try:
            yield
        finally:
            with self._cond:
                self._in_flight -= 1
                self._cond.notify_all()


# Only these two lookups yield shareable parsed data. The dot list, registration
# results, priming calls and login carry account-specific state and stay per session.
_PUBLIC_FLIGHT_WAIT_SECONDS = 60.0
_PUBLIC_READ_ACTIONS = frozenset({"searchMonHocDangKy.action", "getThongTinNhomLopMonHoc.action"})
_PUBLIC_READS = _AimdConcurrencyController(initial_limit=4, max_limit=4)
_SHARED_OVERLOAD_STATUS = frozenset({429, 502, 503, 504})


@contextmanager
def _dkmh_attempt(action: str) -> Generator[bool]:
    if action not in _PUBLIC_READ_ACTIONS:
        yield False
        return
    with _PUBLIC_READS.slot():
        try:
            yield True
        except HTTPError as exc:
            if exc.code in _SHARED_OVERLOAD_STATUS and not _is_sso_login_response(
                str(exc.url or ""), "", exc.code
            ):
                _PUBLIC_READS.on_congestion()
            raise


def clear_shared_dkmh_cache() -> None:
    """Clear all process-wide RAM caches of public DKMH payloads, dots, and monHocId mappings."""
    _SHARED_DKMH_CACHE.clear()
    _SHARED_DKMH_META_CACHE.clear()
    _SHARED_MONHOC_ID_CACHE.clear()


def get_shared_dkmh_cache_stats() -> dict[str, int]:
    """Return zero-PII statistics for the shared public DKMH caches."""
    base = _SHARED_DKMH_CACHE.stats()
    base["meta_entries"] = _SHARED_DKMH_META_CACHE.stats()["entries"]
    base["monhoc_id_entries"] = _SHARED_MONHOC_ID_CACHE.stats()["entries"]
    return base


def _dkmh_cache_ttl_seconds(*, quick: bool = False) -> float:
    env_name = "HCMUT_DKMH_QUICK_CACHE_TTL_SECONDS" if quick else "HCMUT_DKMH_CACHE_TTL_SECONDS"
    default_val = 15.0 if quick else 90.0
    raw = os.environ.get(env_name, "").strip()
    if not raw:
        return default_val
    try:
        return max(0.0, float(raw))
    except ValueError:
        return default_val


def _cookiejar_from_storage_state(
    storage_state: dict[str, Any] | None,
    now: float | None = None,
) -> CookieJar:
    """Hydrate a RAM-only ``CookieJar`` from a Playwright ``storage_state`` dict."""
    jar = CookieJar()
    if not isinstance(storage_state, dict):
        return jar
    cookies = storage_state.get("cookies")
    if not isinstance(cookies, list):
        return jar
    now_ts = time.time() if now is None else float(now)
    for item in cookies:
        if not isinstance(item, dict):
            continue
        name = item.get("name")
        value = item.get("value")
        if not isinstance(name, str) or not name.strip():
            continue
        if not isinstance(value, str) or not value.strip():
            continue
        raw_exp = item.get("expires")
        expires_int: int | None = None
        discard = True
        if isinstance(raw_exp, (int, float)) and not isinstance(raw_exp, bool) and raw_exp > 0:
            if raw_exp <= now_ts:
                continue
            expires_int = int(raw_exp)
            discard = False
        raw_domain = str(item.get("domain") or "").strip()
        if raw_domain and not _is_hcmut_cookie_domain(raw_domain):
            continue
        eff_domain = raw_domain or MYBK_HOST
        is_dot = eff_domain.startswith(".")
        path = str(item.get("path") or "/").strip() or "/"
        rest: dict[str, str] = {"HttpOnly": ""} if item.get("httpOnly") else {}
        ck = Cookie(
            version=0,
            name=name,
            value=value,
            port=None,
            port_specified=False,
            domain=eff_domain,
            domain_specified=is_dot,
            domain_initial_dot=is_dot,
            path=path,
            path_specified=True,
            secure=bool(item.get("secure", False)),
            expires=expires_int,
            discard=discard,
            comment=None,
            comment_url=None,
            rest=rest,
            rfc2109=False,
        )
        jar.set_cookie(ck)
    return jar


def _merge_cookiejar_into_storage_state(
    base_state: dict[str, Any] | None,
    jar: CookieJar,
    now: float | None = None,
) -> dict[str, Any]:
    """Merge refreshed cookies from a RAM ``CookieJar`` back into a Playwright storage_state dict."""
    now_ts = time.time() if now is None else float(now)
    origins: list[Any] = []
    merged: dict[tuple[str, str, str], dict[str, Any]] = {}

    if isinstance(base_state, dict):
        raw_origins = base_state.get("origins")
        if isinstance(raw_origins, list):
            origins = list(raw_origins)
        raw_cookies = base_state.get("cookies")
        if isinstance(raw_cookies, list):
            for item in raw_cookies:
                if not isinstance(item, dict):
                    continue
                name = item.get("name")
                value = item.get("value")
                if not isinstance(name, str) or not name.strip():
                    continue
                if not isinstance(value, str) or not value.strip():
                    continue
                exp = item.get("expires")
                if (
                    isinstance(exp, (int, float))
                    and not isinstance(exp, bool)
                    and exp > 0
                    and exp <= now_ts
                ):
                    continue
                raw_dom = str(item.get("domain") or "").strip()
                if raw_dom and not _is_hcmut_cookie_domain(raw_dom):
                    continue
                key = (raw_dom or MYBK_HOST, str(item.get("path") or "/") or "/", name)
                merged[key] = dict(item)

    for ck in jar:
        dom = ck.domain or MYBK_HOST
        if not _is_hcmut_cookie_domain(dom):
            continue
        path = ck.path or "/"
        key = (dom, path, ck.name)
        if ck.expires is not None and ck.expires > 0 and ck.expires <= now_ts:
            merged.pop(key, None)
            continue
        if ck.value is None or not str(ck.value).strip():
            merged.pop(key, None)
            continue
        prev = merged.get(key, {})
        http_only = bool(ck.has_nonstandard_attr("HttpOnly") or prev.get("httpOnly", False))
        merged[key] = {
            "name": ck.name,
            "value": str(ck.value),
            "domain": dom,
            "path": path,
            "expires": float(ck.expires) if (ck.expires is not None and ck.expires > 0) else -1,
            "httpOnly": http_only,
            "secure": bool(ck.secure),
            "sameSite": prev.get("sameSite", "Lax"),
        }

    return {"cookies": list(merged.values()), "origins": origins}


def _is_sso_login_response(final_url: str, html: str, status: int = 200) -> bool:
    """Return True if an HTTP or fetch response indicates CAS/MyBK session expiry."""
    if status in {401, 403}:
        return True
    try:
        host = urlsplit(final_url).netloc.lower()
    except ValueError:
        host = ""
    if host == SSO_HOST or SSO_HOST in host:
        return True
    low = html.lower()
    if "/cas/login" in low and (
        'name="password"' in low or "name='password'" in low or 'id="fm1"' in low
    ):
        return True
    return ('name="username"' in low or "name='username'" in low) and (
        'name="password"' in low or "name='password'" in low
    )


def _decompress_http_body(raw: bytes, content_encoding: str) -> bytes:
    """Decompress gzip/deflate HTTP response bodies transparently."""
    enc = content_encoding.strip().lower()
    if not raw or not enc:
        return raw
    if "gzip" in enc:
        try:
            return gzip.decompress(raw)
        except OSError:
            return raw
    if "deflate" in enc:
        try:
            return zlib.decompress(raw)
        except zlib.error:
            try:
                return zlib.decompress(raw, -zlib.MAX_WBITS)
            except zlib.error:
                return raw
    return raw


class _ThreadSafeCookieProcessor(HTTPCookieProcessor):
    """Serialize stdlib ``CookieJar`` access across concurrent HTTP worker threads."""

    def __init__(
        self,
        cookiejar: CookieJar | None = None,
        *,
        lock: threading.RLock | None = None,
    ) -> None:
        super().__init__(cookiejar)
        self._lock = lock or threading.RLock()

    def http_request(self, request: Request) -> Request:
        with self._lock:
            return super().http_request(request)

    def http_response(self, request: Request, response: Any) -> Any:
        with self._lock:
            return super().http_response(request, response)

    https_request = http_request
    https_response = http_response


class _KeepAliveHTTPSHandler(HTTPSHandler):
    """Per-thread persistent HTTP/1.1 keep-alive HTTPS handler with gzip & stale retry."""

    def __init__(
        self,
        *,
        timeout: float = 15.0,
        context: ssl.SSLContext | None = None,
    ) -> None:
        ctx = context if context is not None else ssl.create_default_context()
        super().__init__(context=ctx)
        self._ssl_context = ctx
        self._default_timeout = timeout
        self._local = threading.local()
        self._all_lock = threading.Lock()
        self._all_conns: set[HTTPSConnection] = set()

    def _pool(self) -> dict[tuple[str, int], HTTPSConnection]:
        pool: dict[tuple[str, int], HTTPSConnection] | None = getattr(self._local, "pool", None)
        if pool is None:
            pool = {}
            self._local.pool = pool
        return pool

    def _acquire_conn(self, host: str, port: int, timeout: float) -> tuple[HTTPSConnection, bool]:
        pool = self._pool()
        key = (host, port)
        conn = pool.get(key)
        if conn is not None:
            if conn.sock is not None:
                conn.sock.settimeout(timeout)
            return conn, True
        conn = HTTPSConnection(host, port, timeout=timeout, context=self._ssl_context)
        pool[key] = conn
        with self._all_lock:
            self._all_conns.add(conn)
        return conn, False

    def _discard_conn(self, key: tuple[str, int], conn: HTTPSConnection) -> None:
        pool = self._pool()
        if pool.get(key) is conn:
            pool.pop(key, None)
        with self._all_lock:
            self._all_conns.discard(conn)
        try:
            conn.close()
        except OSError:
            pass

    def close(self) -> None:
        """Close all persistent HTTPS connections opened across worker threads."""
        with self._all_lock:
            conns = list(self._all_conns)
            self._all_conns.clear()
        pool: dict[tuple[str, int], HTTPSConnection] | None = getattr(self._local, "pool", None)
        if pool is not None:
            pool.clear()
        for conn in conns:
            try:
                conn.close()
            except OSError:
                pass

    def https_open(self, req: Request) -> Any:
        parts = urlsplit(req.full_url)
        host = parts.hostname or ""
        port = parts.port or 443
        target = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        method = req.get_method().upper()
        body = req.data
        raw_timeout = getattr(req, "timeout", None)
        timeout = (
            float(raw_timeout)
            if isinstance(raw_timeout, (int, float)) and raw_timeout > 0
            else self._default_timeout
        )

        hdrs: dict[str, str] = {}
        lower_keys: set[str] = set()
        for k, v in req.header_items():
            kl = k.lower()
            if kl == "host":
                continue
            hdrs[k] = v
            lower_keys.add(kl)
        if "connection" not in lower_keys:
            hdrs["Connection"] = "keep-alive"
        if "accept-encoding" not in lower_keys:
            hdrs["Accept-Encoding"] = "gzip, deflate"

        key = (host, port)
        last_exc: Exception | None = None
        for attempt in range(2):
            conn, reused = self._acquire_conn(host, port, timeout)
            try:
                conn.request(method, target, body=body, headers=hdrs)
                r = conn.getresponse()
                raw_bytes = r.read()
                ce = str(r.getheader("Content-Encoding") or "")
                body_bytes = _decompress_http_body(raw_bytes, ce)
                resp_headers = HTTPMessage()
                for hk, hv in r.getheaders():
                    hkl = hk.lower()
                    if ce and hkl in {"content-encoding", "content-length"}:
                        continue
                    resp_headers.add_header(hk, hv)
                if ce:
                    resp_headers["Content-Length"] = str(len(body_bytes))
                conn_hdr = str(r.getheader("Connection") or "").lower()
                if r.will_close or "close" in conn_hdr:
                    self._discard_conn(key, conn)
                resp: Any = addinfourl(
                    io.BytesIO(body_bytes),
                    resp_headers,
                    req.full_url,
                    code=r.status,
                )
                resp.msg = r.reason
                return resp
            except (
                RemoteDisconnected,
                BadStatusLine,
                CannotSendRequest,
                ConnectionResetError,
                BrokenPipeError,
            ) as exc:
                self._discard_conn(key, conn)
                last_exc = exc
                if attempt == 0 and reused:
                    continue
                raise URLError(exc) from exc
            except (HTTPException, OSError) as exc:
                self._discard_conn(key, conn)
                raise URLError(exc) from exc
        raise URLError(last_exc or "HTTPS request failed")


def _upgrade_safe_mybk_app_http_url(method: str, url: str) -> str | None:
    """Return an ``https://`` URL if ``url`` is a safe read-only MyBK ``/app/`` or ``/my/homeSSO.action`` HTTP GET."""
    if method.upper() != "GET":
        return None
    if not isinstance(url, str) or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in url):
        return None
    try:
        res_parts = urlsplit(url)
    except ValueError:
        return None
    if res_parts.scheme != "http":
        return None
    res_hostname = (res_parts.hostname or "").lower()
    res_port = res_parts.port
    res_clean_path = _normalize_and_validate_path(res_parts.path)
    if res_clean_path is None:
        return None
    low_path = res_clean_path.lower()
    if "/dkmh/" in low_path or low_path.startswith("/dkmh"):
        return None
    is_safe_app_get = (res_clean_path == "/app" or res_clean_path.startswith("/app/")) and not any(
        kw in low_path for kw in _SPA_MUTATION_KEYWORDS
    )
    is_my_sso_get = res_clean_path == "/my/homeSSO.action"
    if res_hostname == MYBK_HOST and res_port in (None, 80) and (is_safe_app_get or is_my_sso_get):
        return urlunsplit(("https", MYBK_HOST, res_parts.path, res_parts.query, res_parts.fragment))
    return None


class _ReadOnlyRedirectHandler(HTTPRedirectHandler):
    """Redirect handler that enforces the strict read-only MyBK/CAS policy on every hop."""

    def __init__(
        self,
        prog: ScanProgress | None = None,
        *,
        lock: threading.RLock | None = None,
    ) -> None:
        super().__init__()
        self.prog = prog
        self._lock = lock or threading.RLock()

    def _record_blocked(self, method: str, url: str) -> None:
        if self.prog is None:
            return
        safe_path = _sanitize_path_for_log(url)
        with self._lock:
            self.prog.blocked_requests += 1
            if len(self.prog.blocked_urls) < 25:
                self.prog.blocked_urls.append(f"{method} {safe_path}")

    def _record_allowed(self, url: str) -> None:
        if self.prog is None:
            return
        try:
            clean_p = urlsplit(url).path.split(";", 1)[0]
        except ValueError:
            clean_p = ""
        if clean_p.endswith(".action"):
            with self._lock:
                self.prog.allowed_requests += 1

    def redirect_request(
        self,
        req: Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: HTTPMessage,
        newurl: str,
    ) -> Request | None:
        resolved = urljoin(req.full_url, newurl)
        orig_method = req.get_method().upper()
        next_method = "GET" if code in (301, 302, 303) else orig_method
        # MyBK Spring Boot behind TLS-terminating reverse proxy can emit
        # 302 Location: http://mybk.hcmut.edu.vn[:80]/app/... or /my/homeSSO.action —
        # upgrade strictly to HTTPS (stripping :80) so zero plaintext traffic is ever sent
        # while /dkmh/ downgrades, POST /app/*, mutations, and third-party hosts stay blocked.
        upgraded = _upgrade_safe_mybk_app_http_url(next_method, resolved)
        if upgraded is not None:
            resolved = upgraded
        if not _is_http_client_request_allowed(next_method, resolved):
            self._record_blocked(next_method, resolved)
            raise ValueError(
                f"Chặn chuyển hướng ngoài danh mục chỉ đọc: {next_method} {_sanitize_url_for_log(resolved)}"
            )

        new_req = super().redirect_request(req, fp, code, msg, headers, resolved)
        if new_req is None:
            return None
        actual_method = new_req.get_method().upper()
        actual_url = new_req.full_url
        if not _is_http_client_request_allowed(actual_method, actual_url):
            self._record_blocked(actual_method, actual_url)
            raise ValueError(
                f"Chặn chuyển hướng ngoài danh mục chỉ đọc: {actual_method} {_sanitize_url_for_log(actual_url)}"
            )
        self._record_allowed(actual_url)
        return new_req


class _ReadOnlyHttpClient:
    """Guarded stdlib urllib HTTP client enforcing the exact MyBK read-only allowlist."""

    def __init__(
        self,
        storage_state: dict[str, Any] | None,
        *,
        prog: ScanProgress | None = None,
        timeout: float = 15.0,
        opener: Any | None = None,
    ) -> None:
        self.base_state = storage_state
        self.prog = prog
        self.timeout = timeout
        self.jar = _cookiejar_from_storage_state(storage_state)
        self._cookie_lock = threading.RLock()
        self._prog_lock = threading.RLock()
        self._opener_lock = threading.RLock()
        self.redirect_handler = _ReadOnlyRedirectHandler(prog=prog, lock=self._prog_lock)
        self._tls = threading.local()
        self._keep_alive_handler: _KeepAliveHTTPSHandler | None = None
        if opener is not None:
            self._opener = opener
            self._default_opener: Any | None = None
        else:
            self._keep_alive_handler = _KeepAliveHTTPSHandler(timeout=timeout)
            self._opener = build_opener(
                _ThreadSafeCookieProcessor(self.jar, lock=self._cookie_lock),
                self.redirect_handler,
                self._keep_alive_handler,
            )
            self._default_opener = self._opener

    @property
    def last_api_code(self) -> str:
        return str(getattr(self._tls, "last_api_code", ""))

    @last_api_code.setter
    def last_api_code(self, value: str) -> None:
        self._tls.last_api_code = value

    @property
    def is_custom_opener(self) -> bool:
        """True when a test/custom opener was injected or monkeypatched onto the client."""
        return self._default_opener is None or self._opener is not self._default_opener

    def close(self) -> None:
        if self._keep_alive_handler is not None:
            self._keep_alive_handler.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def _check_allowed(self, method: str, url: str) -> None:
        if not _is_http_client_request_allowed(method, url):
            safe_loc = _sanitize_url_for_log(url)
            safe_path = _sanitize_path_for_log(url)
            if self.prog is not None:
                with self._prog_lock:
                    self.prog.blocked_requests += 1
                    if len(self.prog.blocked_urls) < 25:
                        self.prog.blocked_urls.append(f"{method.upper()} {safe_path}")
            raise ValueError(f"Chặn yêu cầu ngoài danh mục chỉ đọc: {method.upper()} {safe_loc}")

    def request(
        self,
        method: str,
        url: str,
        data: dict[str, str] | None = None,
        *,
        headers: dict[str, str] | None = None,
        body_bytes: bytes | None = None,
        as_ajax: bool = True,
        timeout: float | None = None,
    ) -> tuple[int, str, str]:
        m = method.upper()
        self._check_allowed(m, url)
        req_headers: dict[str, str] = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0.0.0 Safari/537.36"
            ),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        }
        payload: bytes | None = body_bytes
        if m == "POST":
            if payload is None:
                payload = urlencode(data or {}).encode("utf-8")
                req_headers["Content-Type"] = "application/x-www-form-urlencoded; charset=UTF-8"
            if as_ajax:
                req_headers["X-Requested-With"] = "XMLHttpRequest"
                req_headers["Origin"] = f"https://{MYBK_HOST}"
                req_headers["Referer"] = URL_DKMH
        if headers:
            req_headers.update(headers)
        if self.prog is not None and urlsplit(url).path.split(";", 1)[0].endswith(".action"):
            with self._prog_lock:
                self.prog.allowed_requests += 1
        eff_timeout = self.timeout if timeout is None else float(timeout)
        req = Request(url, data=payload, headers=req_headers, method=m)
        if self.is_custom_opener:
            with self._opener_lock, self._opener.open(req, timeout=eff_timeout) as resp:
                raw = resp.read()
                final_url = str(getattr(resp, "url", None) or url)
                status = int(getattr(resp, "status", 200) or 200)
                ce = str(resp.headers.get("Content-Encoding", "") if resp.headers else "")
        else:
            with self._opener.open(req, timeout=eff_timeout) as resp:
                raw = resp.read()
                final_url = str(getattr(resp, "url", None) or url)
                status = int(getattr(resp, "status", 200) or 200)
                ce = str(resp.headers.get("Content-Encoding", "") if resp.headers else "")
        raw = _decompress_http_body(raw, ce)
        return status, final_url, raw.decode("utf-8", errors="replace")

    def get(self, url: str, *, timeout: float | None = None) -> tuple[int, str, str]:
        return self.request("GET", url, timeout=timeout)

    def post_dkmh(
        self,
        action: str,
        data: dict[str, str],
        *,
        timeout: float | None = None,
    ) -> tuple[int, str, str]:
        return self.request(
            "POST", urljoin(URL_DKMH, action), data=data, as_ajax=True, timeout=timeout
        )

    def post_form(
        self,
        url: str,
        data: dict[str, str],
        *,
        referer: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, str, str]:
        """Submit a standard HTML form POST (e.g. CAS login) with browser-faithful headers."""
        parts = urlsplit(url)
        extra: dict[str, str] = {
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        }
        if parts.scheme and parts.netloc:
            extra["Origin"] = f"{parts.scheme}://{parts.netloc}"
        if referer:
            extra["Referer"] = referer
        if headers:
            extra.update(headers)
        return self.request("POST", url, data=data, headers=extra, as_ajax=False)

    def request_json(
        self,
        method: str,
        url: str,
        *,
        bearer_token: str = "",
        body: Any = None,
    ) -> Any:
        """Call a read-only allowlisted MyBK JSON API endpoint and unwrap ``{code, data}``."""
        self.last_api_code = ""
        m = method.upper()
        req_headers: dict[str, str] = {
            "Accept": "application/json, text/plain, */*",
            "Referer": f"https://{MYBK_HOST}/app/",
        }
        if bearer_token:
            req_headers["Authorization"] = f"Bearer {bearer_token}"
        payload_bytes: bytes | None = None
        if m == "POST":
            if body is not None:
                payload_bytes = json.dumps(body, ensure_ascii=False).encode("utf-8")
                req_headers["Content-Type"] = "application/json; charset=utf-8"
            else:
                payload_bytes = b""
            req_headers["Origin"] = f"https://{MYBK_HOST}"
        try:
            status, final_url, text = self.request(
                m,
                url,
                headers=req_headers,
                body_bytes=payload_bytes,
                as_ajax=False,
            )
        except HTTPError as exc:
            if exc.code in {401, 403}:
                raise ValueError(_SESSION_EXPIRED_MSG) from exc
            raise
        if _is_sso_login_response(final_url, text, status):
            raise ValueError(_SESSION_EXPIRED_MSG)
        stripped = text.strip()
        if not stripped:
            return None
        parsed = json.loads(stripped)
        if isinstance(parsed, dict) and "code" in parsed:
            code_str = str(parsed.get("code") or "").strip()
            self.last_api_code = code_str
            if code_str in {"401", "403"}:
                raise ValueError(_SESSION_EXPIRED_MSG)
            if code_str in {"200", "204"}:
                return parsed.get("data") if "data" in parsed else None
            return None
        return parsed

    def export_storage_state(self) -> dict[str, Any]:
        with self._cookie_lock:
            return _merge_cookiejar_into_storage_state(self.base_state, self.jar)


def _normalize_hcmut_username(raw: str) -> str:
    """Normalize a BKNetID username by stripping whitespace and trailing ``@hcmut.edu.vn``."""
    u = str(raw or "").strip()
    u = re.sub(r"@hcmut\.edu\.vn$", "", u, flags=re.IGNORECASE).strip()
    if "@" in u:
        raise RuntimeError(
            "Tài khoản MyBK dùng BKNetID (không nhập email ngoài @hcmut.edu.vn, vd: ten.nguyen123)."
        )
    return u


def _extract_cas_error_text(html_text: str) -> str:
    """Extract a concise, secret-free error message from a CAS HTML response."""
    if not html_text:
        return ""
    soup = BeautifulSoup(html_text, "html.parser")
    err_el = soup.select_one("#msg.errors, .errors, #msg, .alert-danger, .alert-error")
    if err_el is None:
        return ""
    cleaned = " ".join(err_el.get_text(" ", strip=True).split()).strip()
    return cleaned[:220]


def _cas_mssv_hint(norm_user: str) -> str:
    if re.fullmatch(r"\d{6,9}", norm_user):
        return " (Lưu ý: MyBK SSO dùng BKNetID như ten.nguyen123, không dùng MSSV)"
    return ""


def _clear_sso_session_cookies(http: _ReadOnlyHttpClient) -> None:
    """Remove stale ``sso.hcmut.edu.vn`` session cookies before a fresh CAS WebFlow retry."""
    with http._cookie_lock:
        to_remove: list[tuple[str, str, str]] = [
            (ck.domain, ck.path, ck.name)
            for ck in http.jar
            if ck.domain.lstrip(".").lower() == SSO_HOST
        ]
        for dom, path, name in to_remove:
            try:
                http.jar.clear(dom, path, name)
            except KeyError:
                pass


def _cas_login_via_http(
    http: _ReadOnlyHttpClient,
    *,
    username: str,
    password: str,
    service_url: str,
) -> tuple[int, str, str]:
    """Authenticate against HCMUT CAS SSO over pure HTTP (0 Playwright, RAM-only creds)."""
    form_data: dict[str, str] = {}
    norm_user = ""
    pw_buf = password
    try:
        norm_user = _normalize_hcmut_username(username)
        mssv_note = _cas_mssv_hint(norm_user)

        for attempt in range(2):
            try:
                status, final_url, html = http.get(service_url)
            except HTTPError as exc:
                if exc.code in {401, 403}:
                    raise ValueError(f"Cổng SSO HCMUT từ chối truy cập (HTTP {exc.code}).") from exc
                raise
            if not _is_sso_login_response(final_url, html, status):
                return status, final_url, html

            soup = BeautifulSoup(html, "html.parser")
            form = soup.find("form", id="fm1")
            if form is None:
                for cand in soup.find_all("form"):
                    if cand.find("input", attrs={"name": "password"}):
                        form = cand
                        break
            if form is None:
                form = soup.find("form")
            if form is None:
                raise ValueError(
                    "Đăng nhập SSO không thành công: không tìm thấy biểu mẫu đăng nhập CAS."
                )

            form_data.clear()
            for inp in form.find_all("input"):
                name = str(inp.get("name") or "").strip()
                if not name:
                    continue
                itype = str(inp.get("type") or "text").strip().lower()
                if itype in {"reset", "button", "image", "file"}:
                    continue
                if itype in {"checkbox", "radio"} and not inp.has_attr("checked"):
                    continue
                form_data[name] = str(inp.get("value") or "")

            form_data["username"] = norm_user
            form_data["password"] = pw_buf
            form_data.setdefault("_eventId", "submit")
            action_url = urljoin(final_url, str(form.get("action") or final_url))

            try:
                post_status, post_final_url, post_html = http.post_form(
                    action_url, form_data, referer=final_url
                )
            except HTTPError as exc:
                try:
                    raw_err = exc.read()
                    err_body = (
                        raw_err.decode("utf-8", errors="replace")
                        if isinstance(raw_err, (bytes, bytearray))
                        else str(raw_err or "")
                    )
                except (OSError, AttributeError, ValueError):
                    err_body = ""
                err_txt = _extract_cas_error_text(err_body)
                if exc.code == 403:
                    suffix = (
                        f": {err_txt}"
                        if err_txt
                        else " — thử lại sau hoặc dùng Đăng nhập bằng Edge trên máy cá nhân"
                    )
                    raise ValueError(f"Cổng SSO HCMUT từ chối yêu cầu (HTTP 403){suffix}.") from exc
                if exc.code == 401:
                    if err_txt:
                        raise ValueError(
                            f"Đăng nhập SSO không thành công (HTTP 401): {err_txt}{mssv_note}"
                        ) from exc
                    raise ValueError(
                        "Đăng nhập SSO không thành công (HTTP 401) — kiểm tra lại BKNetID/mật khẩu "
                        f"và tắt bộ gõ Tiếng Việt (Unikey){mssv_note}."
                    ) from exc
                if 400 <= exc.code < 600:
                    suffix = f": {err_txt}" if err_txt else ""
                    raise ValueError(f"Cổng SSO HCMUT trả về lỗi HTTP {exc.code}{suffix}.") from exc
                raise
            finally:
                form_data["username"] = ""
                form_data["password"] = ""
                form_data.clear()

            if not _is_sso_login_response(post_final_url, post_html, post_status):
                return post_status, post_final_url, post_html

            err_txt = _extract_cas_error_text(post_html)
            if err_txt:
                raise ValueError(f"Đăng nhập SSO không thành công: {err_txt}{mssv_note}")

            # Silent HTTP 200 Spring WebFlow reset without error message: refresh session & retry once.
            if attempt == 0:
                _clear_sso_session_cookies(http)
                continue

            raise ValueError(
                "Cổng SSO HCMUT đặt lại phiên đăng nhập (HTTP 200 không kèm thông báo lỗi) — "
                "hãy thử lại hoặc kiểm tra lại BKNetID/mật khẩu (tắt bộ gõ Tiếng Việt nếu cần)."
            )

        raise ValueError(
            "Cổng SSO HCMUT đặt lại phiên đăng nhập (HTTP 200 không kèm thông báo lỗi) — "
            "hãy thử lại hoặc kiểm tra lại BKNetID/mật khẩu (tắt bộ gõ Tiếng Việt nếu cần)."
        )
    finally:
        username = ""
        password = ""
        pw_buf = ""
        form_data["username"] = ""
        form_data["password"] = ""
        form_data.clear()


_JWT_PATTERN = r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"
_HID_TOKEN_JS_RE = re.compile(
    rf"""(?:hid_Token|access_token)["']?\s*[:=]\s*["']({_JWT_PATTERN})["']"""
    rf"""|\bBearer\s+({_JWT_PATTERN})""",
    re.IGNORECASE,
)


def _extract_hid_token(html: str) -> str:
    """Extract JWT bearer token from MyBK ``/app/`` HTML ``hid_Token`` input or inline JS."""
    if not html:
        return ""
    soup = BeautifulSoup(html, "html.parser")
    inp = soup.find("input", id="hid_Token") or soup.find("input", attrs={"name": "hid_Token"})
    if inp is not None:
        val = str(inp.get("value") or "").strip()
        if val:
            return val
    m = re.search(
        r"""<input[^>]+(?:id|name)=["']hid_Token["'][^>]+value=["']([^"']+)["']""",
        html,
        re.IGNORECASE,
    )
    if m:
        return m.group(1).strip()
    m_rev = re.search(
        r"""<input[^>]+value=["']([^"']+)["'][^>]+(?:id|name)=["']hid_Token["']""",
        html,
        re.IGNORECASE,
    )
    if m_rev:
        return m_rev.group(1).strip()
    m_js = _HID_TOKEN_JS_RE.search(html)
    if m_js:
        return (m_js.group(1) or m_js.group(2) or "").strip()
    return ""


def _post_mybk_api_json(
    http: _ReadOnlyHttpClient,
    url: str,
    *,
    bearer_token: str,
    student_code: str = "",
) -> Any:
    """POST a read-only MyBK API with JSON-encoded MSSV string body (falling back on 400/415) and 1 transient 5xx/timeout retry."""
    clean_mssv = student_code.strip()
    candidate_bodies: list[Any] = [clean_mssv, None, {}] if clean_mssv else [None, {}]

    def _call_with_transient_retry(body_val: Any) -> Any:
        for attempt in range(2):
            try:
                return http.request_json("POST", url, bearer_token=bearer_token, body=body_val)
            except HTTPError as exc:
                if exc.code >= 500 and attempt == 0:
                    if not http.is_custom_opener:
                        time.sleep(0.25)
                    continue
                raise
            except (URLError, TimeoutError):
                if attempt == 0:
                    if not http.is_custom_opener:
                        time.sleep(0.25)
                    continue
                raise
        return None

    last_4xx: HTTPError | None = None
    for idx, body_val in enumerate(candidate_bodies):
        try:
            return _call_with_transient_retry(body_val)
        except HTTPError as exc:
            if exc.code in {400, 415} and idx + 1 < len(candidate_bodies):
                last_4xx = exc
                continue
            raise
    if last_4xx is not None:
        raise last_4xx
    return None


def _dkmh_http_worker_count(http: _ReadOnlyHttpClient) -> int:
    """Return safe concurrent HTTP worker count (1 for injected/mocked openers, 2 in cloud, 3 local)."""
    if http.is_custom_opener:
        return 1
    default_workers = "2" if os.environ.get("HCMUT_CLOUD_MODE") == "1" else "3"
    try:
        return max(1, min(5, int(os.environ.get("HCMUT_DKMH_HTTP_WORKERS", default_workers))))
    except ValueError:
        return int(default_workers)


_TRANSIENT_HTTP_CODES = frozenset({429, 500, 502, 503, 504})
_DKMH_SECTION_TIMEOUT_SECONDS = 12.0
_DKMH_OVERLOAD_SECTION_TIMEOUT_SECONDS = 22.0
_DKMH_OVERLOAD_HTTP_TIMEOUT_SECONDS = 25.0
_DEGRADED_MYBK_HEALTH_STATES = frozenset({"SLOW", "DOWN", "CHALLENGE", "DKMH_OK_SSO_DOWN"})


@dataclass(frozen=True)
class _DkmhScanProfile:
    degraded: bool
    workers: int
    http_timeout: float
    section_timeout: float
    max_transient_retries: int
    backoff_base: float
    backoff_cap: float
    reprime_wait_timeout: float


def _is_degraded_mybk_health(mybk_health: str) -> bool:
    """Return True when MyBK health status signals slowness, overload, or challenge backoff."""
    return str(mybk_health or "").strip().upper() in _DEGRADED_MYBK_HEALTH_STATES


def _resolve_dkmh_scan_profile(
    http: _ReadOnlyHttpClient | None = None,
    *,
    mybk_health: str = "",
) -> _DkmhScanProfile:
    """Select DKMH concurrency, timeouts, and retry backoff tuned to current MyBK health."""
    degraded = _is_degraded_mybk_health(mybk_health)
    if degraded:
        return _DkmhScanProfile(
            degraded=True,
            workers=1,
            http_timeout=_DKMH_OVERLOAD_HTTP_TIMEOUT_SECONDS,
            section_timeout=_DKMH_OVERLOAD_SECTION_TIMEOUT_SECONDS,
            max_transient_retries=3,
            backoff_base=0.75,
            backoff_cap=5.0,
            reprime_wait_timeout=90.0,
        )
    base_workers = (
        _dkmh_http_worker_count(http)
        if http is not None
        else (2 if os.environ.get("HCMUT_CLOUD_MODE") == "1" else 3)
    )
    return _DkmhScanProfile(
        degraded=False,
        workers=base_workers,
        http_timeout=15.0,
        section_timeout=_DKMH_SECTION_TIMEOUT_SECONDS,
        max_transient_retries=2,
        backoff_base=0.35,
        backoff_cap=2.5,
        reprime_wait_timeout=60.0,
    )


_DKMH_OVERLOAD_PHRASES: tuple[str, ...] = (
    "he thong dkmh dang qua tai",
    "he thong dang qua tai",
    "he thong qua tai",
    "may chu dang qua tai",
    "server dang qua tai",
    "he thong dang ban",
    "may chu dang ban",
    "he thong dkmh dang dong",
    "dkmh dang dong",
    "he thong dang dong",
    "he thong dang bao tri",
    "dang bao tri he thong",
    "he thong tam dong",
    "tam ngung phuc vu",
    "qua nhieu nguoi truy cap",
    "system is overloaded",
    "temporarily unavailable",
    "service unavailable",
    "too many requests",
    "bad gateway",
    "502 bad gateway",
    "503 service",
    "504 gateway",
    "gateway timeout",
    "gateway time-out",
)
# Generic error templates can result from one stale Struts session. Retry locally,
# but do not narrow the shared budget on their evidence alone.
_DKMH_SESSION_ERROR_PHRASES: tuple[str, ...] = (
    "vui long thu lai sau",
    "khong the ket noi den may chu",
    "connection timed out",
    "http status 500",
    "internal server error",
    "struts problem report",
    "apache tomcat",
)
_DKMH_OVERLOAD_WAIT_RE = re.compile(
    r"vui\s+long\s+cho\s+\d+\s*giay(?:\s+roi\s+thu\s+lai)?",
    re.ASCII,
)
_DKMH_NO_CLASS_PHRASES: tuple[str, ...] = (
    "khong co nhom",
    "chua mo lop",
    "khong mo lop",
    "khong tim thay",
    "khong co du lieu",
    "chua co nhom",
    "khong co lop",
    "0 nhom",
)


def _fold_dkmh_html_ascii(text: str) -> str:
    """Unescape HTML entities, fold Vietnamese diacritics, and collapse whitespace."""
    unescaped = html_mod.unescape(text)
    folded = unescaped.replace("đ", "d").replace("Đ", "D")
    decomposed = unicodedata.normalize("NFKD", folded)
    plain = "".join(ch for ch in decomposed if not unicodedata.combining(ch)).lower()
    return re.sub(r"\s+", " ", plain).strip()


def _dkmh_http200_problem(action: str, body: str) -> str | None:
    """Distinguish explicit upstream overload from ambiguous/incomplete session markup."""
    act_name = action.rsplit("/", 1)[-1]
    stripped = body.strip() if isinstance(body, str) else ""
    if not stripped:
        if act_name in {
            "getThongTinNhomLopMonHoc.action",
            "searchMonHocDangKy.action",
            "getDanhSachDotDK.action",
            "dangKyMonHocForm.action",
            "getKetQuaDangKy.action",
            "ketQuaDangKyView.action",
            "getDanhSachMonHocDangKy.action",
        }:
            return "incomplete"
        return None
    low_raw = stripped.lower()
    # Never misclassify responses carrying legitimate DKMH markup for that action.
    if act_name == "getThongTinNhomLopMonHoc.action" and "gridtable" in low_raw:
        return None
    if act_name == "searchMonHocDangKy.action" and "getthongtinnhomlopmonhoc(" in low_raw:
        return None
    if act_name == "getDanhSachDotDK.action" and "getlichdangkybydotdkid(" in low_raw:
        return None
    if act_name == "dangKyMonHocForm.action" and "getdanhsachdotdk(" in low_raw:
        return None
    if act_name == "getKetQuaDangKy.action" and "panel-title" in low_raw:
        return None

    folded = _fold_dkmh_html_ascii(stripped)
    if any(phrase in folded for phrase in _DKMH_OVERLOAD_PHRASES) or _DKMH_OVERLOAD_WAIT_RE.search(
        folded
    ):
        return "overload"
    if any(phrase in folded for phrase in _DKMH_SESSION_ERROR_PHRASES):
        return "incomplete"
    if (
        act_name == "getThongTinNhomLopMonHoc.action"
        and "<table" not in low_raw
        and not any(phrase in folded for phrase in _DKMH_NO_CLASS_PHRASES)
        and not demand_notice(folded)
    ):
        return "incomplete"
    return None


def _is_dkmh_transient_http200(action: str, body: str) -> bool:
    return _dkmh_http200_problem(action, body) is not None


def _observe_dkmh_attempt(action: str, status: int, url: str, body: str) -> bool:
    """Classify this attempt before releasing its permit. No account data leaves the call."""
    public = action in _PUBLIC_READ_ACTIONS
    if _is_sso_login_response(url, body, status):
        return False
    if status != 200:
        if public and status in _SHARED_OVERLOAD_STATUS:
            _PUBLIC_READS.on_congestion()
        return False
    problem = _dkmh_http200_problem(action, body)
    if public:
        if problem == "overload":
            _PUBLIC_READS.on_congestion()
        elif problem is None:
            _PUBLIC_READS.on_success()
    return problem is not None


def _format_dkmh_http_error(action_or_url: str, exc: HTTPError) -> str:
    """Build a sanitized Vietnamese error message for a failed DKMH endpoint (zero secrets/HTML)."""
    raw_url = urljoin(URL_DKMH, action_or_url)
    clean_path = urlsplit(raw_url).path.split(";", 1)[0] or "/dkmh/"
    code = int(getattr(exc, "code", 500) or 500)
    return (
        f"MyBK ({clean_path}) đang trả lỗi HTTP {code} — "
        "máy chủ ĐKMH có thể đang quá tải hoặc phiên tạm lỗi. Hãy thử quét lại."
    )


def _make_dkmh_http_caller(
    http: _ReadOnlyHttpClient,
    reauth_ctx: dict[str, str],
    *,
    aimd: _AimdConcurrencyController | None = None,
    max_transient_retries: int = 2,
    backoff_base: float = 0.35,
    backoff_cap: float = 2.5,
    reprime_wait_timeout: float = 60.0,
    overload_timeout: float = _DKMH_OVERLOAD_SECTION_TIMEOUT_SECONDS,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> tuple[Callable[[], str], Callable[..., str]]:
    """Create thread-safe ``(_ensure_dkmh_form, _post_with_retry)`` with CAS re-auth & AIMD retries."""
    reauth_lock = threading.Lock()
    auth_gen = [0]
    reprime_ready = threading.Event()
    reprime_ready.set()
    eff_backoff_cap = max(float(backoff_base), float(backoff_cap))
    eff_reprime_wait = max(5.0, float(reprime_wait_timeout))
    eff_overload_timeout = max(1.0, float(overload_timeout))

    def _ensure_dkmh_form() -> str:
        retries = max(0, int(max_transient_retries))
        for attempt in range(retries + 1):
            form_timeout = (
                max(http.timeout, _DKMH_OVERLOAD_HTTP_TIMEOUT_SECONDS)
                if (aimd is not None and aimd.congestion_count >= 2)
                else None
            )
            try:
                status, final_url, html = http.get(URL_DKMH, timeout=form_timeout)
            except HTTPError as exc:
                if exc.code in {401, 403}:
                    raise ValueError(_SESSION_EXPIRED_MSG) from exc
                if exc.code in _TRANSIENT_HTTP_CODES:
                    if aimd is not None:
                        aimd.on_congestion()
                    if attempt < retries:
                        cap = min(eff_backoff_cap, backoff_base * (2**attempt))
                        sleep_fn(random.uniform(0.0, cap) if cap > 0.0 else 0.0)
                        continue
                raise
            except (URLError, TimeoutError, OSError):
                if aimd is not None:
                    aimd.on_congestion()
                if attempt < retries:
                    cap = min(eff_backoff_cap, backoff_base * (2**attempt))
                    sleep_fn(random.uniform(0.0, cap) if cap > 0.0 else 0.0)
                    continue
                raise
            if status in _TRANSIENT_HTTP_CODES:
                if aimd is not None:
                    aimd.on_congestion()
                if attempt < retries:
                    cap = min(eff_backoff_cap, backoff_base * (2**attempt))
                    sleep_fn(random.uniform(0.0, cap) if cap > 0.0 else 0.0)
                    continue
                raise HTTPError(
                    URL_DKMH,
                    status,
                    f"MyBK transient HTTP {status}",
                    HTTPMessage(),
                    None,
                )
            if _is_sso_login_response(final_url, html, status):
                raise ValueError(_SESSION_EXPIRED_MSG)
            if status == 200 and _is_dkmh_transient_http200("dangKyMonHocForm.action", html):
                if aimd is not None:
                    aimd.on_congestion()
                if attempt < retries:
                    cap = min(eff_backoff_cap, backoff_base * (2**attempt))
                    sleep_fn(random.uniform(0.0, cap) if cap > 0.0 else 0.0)
                    continue
                raise HTTPError(
                    URL_DKMH,
                    503,
                    "MyBK transient HTTP 200 overload/empty response",
                    HTTPMessage(),
                    None,
                )
            return html
        raise RuntimeError("Unreachable retry exhaustion")  # pragma: no cover

    def _reprime_struts_session(action: str, my_gen: int, *, tolerate_errors: bool = False) -> None:
        with reauth_lock:
            if auth_gen[0] != my_gen:
                return
            reprime_ready.clear()
            try:
                _ensure_dkmh_form()
                if reauth_ctx["hk_id"] and action not in {
                    "getDanhSachDotDK.action",
                    "ketQuaDangKyView.action",
                }:
                    st_kq, url_kq, html_kq = http.post_dkmh(
                        "ketQuaDangKyView.action", {"hocKyId": reauth_ctx["hk_id"]}
                    )
                    if _is_sso_login_response(url_kq, html_kq, st_kq):
                        raise ValueError(_SESSION_EXPIRED_MSG)
                    if st_kq in _TRANSIENT_HTTP_CODES or (
                        st_kq == 200
                        and _is_dkmh_transient_http200("ketQuaDangKyView.action", html_kq)
                    ):
                        raise HTTPError(
                            urljoin(URL_DKMH, "ketQuaDangKyView.action"),
                            st_kq if st_kq in _TRANSIENT_HTTP_CODES else 503,
                            "MyBK transient re-prime error",
                            HTTPMessage(),
                            None,
                        )
                if reauth_ctx["dot_id"] and action in {
                    "getKetQuaDangKy.action",
                    "searchMonHocDangKy.action",
                    "getThongTinNhomLopMonHoc.action",
                }:
                    st_dm, url_dm, html_dm = http.post_dkmh(
                        "getDanhSachMonHocDangKy.action", {"dotDKId": reauth_ctx["dot_id"]}
                    )
                    if _is_sso_login_response(url_dm, html_dm, st_dm):
                        raise ValueError(_SESSION_EXPIRED_MSG)
                    if st_dm in _TRANSIENT_HTTP_CODES or (
                        st_dm == 200
                        and _is_dkmh_transient_http200("getDanhSachMonHocDangKy.action", html_dm)
                    ):
                        raise HTTPError(
                            urljoin(URL_DKMH, "getDanhSachMonHocDangKy.action"),
                            st_dm if st_dm in _TRANSIENT_HTTP_CODES else 503,
                            "MyBK transient re-prime error",
                            HTTPMessage(),
                            None,
                        )
                auth_gen[0] += 1
            except HTTPError as exc:
                if exc.code in {401, 403}:
                    raise ValueError(_SESSION_EXPIRED_MSG) from exc
                if not tolerate_errors:
                    raise
            except (URLError, TimeoutError, OSError):
                if not tolerate_errors:
                    raise
            finally:
                reprime_ready.set()

    def _post_with_retry(
        action: str,
        data: dict[str, str],
        *,
        timeout: float | None = None,
    ) -> str:
        @contextmanager
        def _admitted_attempt() -> Generator[int]:
            while True:
                if not reprime_ready.wait(timeout=eff_reprime_wait):
                    raise TimeoutError("Timed out waiting for DKMH session renewal")
                local_slot = aimd.slot() if aimd is not None else nullcontext()
                with local_slot, _dkmh_attempt(action):
                    # Renewal may have started while either queue was blocking. Return
                    # both permits before waiting and use the generation actually sent.
                    generation = auth_gen[0]
                    if not reprime_ready.is_set():
                        continue
                    yield generation
                    return

        def _call_once() -> tuple[int, str, str, bool]:
            eff_timeout = timeout
            if (
                eff_timeout is not None
                and aimd is not None
                and aimd.congestion_count >= 2
                and eff_timeout < eff_overload_timeout
            ):
                eff_timeout = eff_overload_timeout
            try:
                st, url, body = http.post_dkmh(action, data, timeout=eff_timeout)
            except HTTPError as exc:
                # Use the same session-recovery path for raised and returned HTTP 500.
                if exc.code in {401, 403, 500}:
                    return exc.code, str(exc.url or ""), "", False
                raise
            return st, url, body, _observe_dkmh_attempt(action, st, url, body)

        def _call_with_transient_retry() -> tuple[int, str, str, int]:
            retries = max(0, int(max_transient_retries))
            reprimed_500 = False
            for attempt in range(retries + 1):
                try:
                    with _admitted_attempt() as attempt_gen:
                        st, final_url, body, incomplete = _call_once()
                except HTTPError as exc:
                    if exc.code in _TRANSIENT_HTTP_CODES:
                        if aimd is not None:
                            aimd.on_congestion()
                        if attempt < retries:
                            cap = min(eff_backoff_cap, backoff_base * (2**attempt))
                            sleep_fn(random.uniform(0.0, cap) if cap > 0.0 else 0.0)
                            continue
                    raise
                except (URLError, TimeoutError, OSError):
                    if aimd is not None:
                        aimd.on_congestion()
                    if attempt < retries:
                        cap = min(eff_backoff_cap, backoff_base * (2**attempt))
                        sleep_fn(random.uniform(0.0, cap) if cap > 0.0 else 0.0)
                        continue
                    raise
                if st in _TRANSIENT_HTTP_CODES:
                    if aimd is not None:
                        aimd.on_congestion()
                    if attempt < retries:
                        cap = min(eff_backoff_cap, backoff_base * (2**attempt))
                        sleep_fn(random.uniform(0.0, cap) if cap > 0.0 else 0.0)
                        if st == 500 and not reprimed_500:
                            reprimed_500 = True
                            _reprime_struts_session(action, attempt_gen, tolerate_errors=True)
                        continue
                    raise HTTPError(
                        urljoin(URL_DKMH, action),
                        st,
                        f"MyBK transient HTTP {st}",
                        HTTPMessage(),
                        None,
                    )
                if incomplete:
                    if aimd is not None:
                        aimd.on_congestion()
                    if attempt < retries:
                        cap = min(eff_backoff_cap, backoff_base * (2**attempt))
                        sleep_fn(random.uniform(0.0, cap) if cap > 0.0 else 0.0)
                        continue
                    raise HTTPError(
                        urljoin(URL_DKMH, action),
                        503,
                        "MyBK transient HTTP 200 overload/empty response",
                        HTTPMessage(),
                        None,
                    )
                return st, final_url, body, attempt_gen
            raise RuntimeError("Unreachable retry exhaustion")  # pragma: no cover

        status, final_url, html, last_gen = _call_with_transient_retry()
        if _is_sso_login_response(final_url, html, status):
            _reprime_struts_session(action, last_gen, tolerate_errors=False)
            status, final_url, html, _ = _call_with_transient_retry()
            if _is_sso_login_response(final_url, html, status):
                raise ValueError(_SESSION_EXPIRED_MSG)
        if action in _PUBLIC_READ_ACTIONS and status >= 400:
            raise HTTPError(
                urljoin(URL_DKMH, action), status, "Public DKMH read failed", HTTPMessage(), None
            )
        if aimd is not None:
            aimd.on_success()
        return html

    return _ensure_dkmh_form, _post_with_retry

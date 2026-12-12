"""Offline public DKMH admission, freshness, and cache isolation regressions."""

from __future__ import annotations

import threading
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from queue import Queue
from types import SimpleNamespace
from urllib.error import HTTPError

import pytest

from hcmut_planner.domain.models import WorkspaceSection, WorkspaceSlot
from hcmut_planner.mybk import dkmh_scraper, http_client

_SEARCH = "searchMonHocDangKy.action"
_SECTIONS = "getThongTinNhomLopMonHoc.action"
_PRIVATE = "getKetQuaDangKy.action"


def _caller(post, *, retries=0, get=None):
    http = http_client._ReadOnlyHttpClient(None, timeout=5, opener=object())
    http.post_dkmh = post
    if get is not None:
        http.get = get
    _, call = http_client._make_dkmh_http_caller(
        http, {"hk_id": "", "dot_id": ""}, max_transient_retries=retries, backoff_base=0
    )
    return call


def _observe_flight_waits(monkeypatch):
    blocked = Queue()
    real_slot = http_client._InFlightSlot

    class ObservableEvent(threading.Event):
        def wait(self, timeout=None):
            blocked.put(None)
            return super().wait(timeout)

    monkeypatch.setattr(http_client, "_InFlightSlot", lambda: real_slot(event=ObservableEvent()))
    return blocked


def test_independent_sessions_share_fifo_permits_but_private_reads_do_not(monkeypatch):
    budget = http_client._AimdConcurrencyController(initial_limit=2)
    monkeypatch.setattr(http_client, "_PUBLIC_READS", budget)
    queued = Queue()

    # Synchronize the test at the actual admission wait without scheduler sleeps.
    # Only the caller's first wait matters; later condition notifications can be spurious.
    seen = set()
    original_wait = budget._cond.wait

    def observed_wait(timeout=None):
        ident = threading.get_ident()
        if ident not in seen:
            seen.add(ident)
            queued.put(ident)
        return original_wait(timeout)

    monkeypatch.setattr(budget._cond, "wait", observed_wait)
    entered = Queue()
    releases = {i: threading.Event() for i in range(5)}

    def reader(i):
        def post(action, data, **_kwargs):
            if action == _PRIVATE:
                return 200, "", "<div>own registration</div>"
            entered.put(i)
            assert releases[i].wait(3)
            return 200, "", "<table class='gridTable'></table>"

        return _caller(post)

    with ThreadPoolExecutor(max_workers=5) as executor:
        try:
            active = []
            for i in range(2):
                active.append(executor.submit(reader(i), _SECTIONS, {}))
                assert entered.get(timeout=2) == i
            for i in range(2, 5):
                active.append(executor.submit(reader(i), _SECTIONS, {}))
                queued.get(timeout=2)
            assert reader(0)(_PRIVATE, {}) == "<div>own registration</div>"
            for i in range(2, 5):
                releases[i - 2].set()
                assert entered.get(timeout=2) == i
        finally:
            for release in releases.values():
                release.set()
        assert all(f.result(timeout=2) == "<table class='gridTable'></table>" for f in active)


def test_reader_queued_before_renewal_returns_permit_until_session_is_ready(monkeypatch):
    first_sent, queued, renewing = threading.Event(), threading.Event(), threading.Event()
    released, resume = threading.Event(), threading.Event()
    sent = []

    class ObservedBudget(http_client._AimdConcurrencyController):
        @contextmanager
        def slot(self):
            waiting = first_sent.is_set() and not renewing.is_set()
            if waiting:
                queued.set()
            with super().slot():
                if waiting:
                    assert renewing.wait(3)
                yield
            if waiting:
                released.set()

    monkeypatch.setattr(http_client, "_PUBLIC_READS", ObservedBudget(initial_limit=1))

    def get(*_args, **_kwargs):
        renewing.set()
        assert resume.wait(4)
        return 200, "", "<html><table>registered</table></html>"

    def post(action, data, **_kwargs):
        if not first_sent.is_set():
            first_sent.set()
            assert queued.wait(3)
            return 500, "", ""
        sent.append((data["msmh"], resume.is_set()))
        return 200, "", "<table>ok</table>"

    call = _caller(post, retries=1, get=get)
    with ThreadPoolExecutor(max_workers=2) as pool:
        try:
            first = pool.submit(call, _SEARCH, {"msmh": "EE"})
            assert first_sent.wait(2)
            second = pool.submit(call, _SEARCH, {"msmh": "ME"})
            assert released.wait(3)
            assert not sent
        finally:
            resume.set()
        assert first.result(timeout=3) == second.result(timeout=3) == "<table>ok</table>"
    assert sorted(sent) == [("EE", True), ("ME", True)]


def test_overload_paces_retries_across_sessions_and_recovers(monkeypatch):
    now = [100.0]
    delays = []

    def advance(delay):
        delays.append(delay)
        now[0] += delay

    budget = http_client._AimdConcurrencyController(
        initial_limit=4,
        recover_after=2,
        base_cooldown=0.25,
        max_cooldown=0.5,
        clock=lambda: now[0],
        sleep_fn=advance,
    )
    monkeypatch.setattr(http_client, "_PUBLIC_READS", budget)
    busy = (200, "", "<p>System is overloaded</p>")
    ok = (200, "", "<table class='gridTable'></table>")
    replies = deque([(503, "", "unavailable"), busy, ok])
    attempts = []

    def post(*_args, **_kwargs):
        if not attempts:
            attempts.append(now[0])
            raise HTTPError("https://mybk.hcmut.edu.vn/dkmh/", 429, "Too many requests", {}, None)
        attempts.append(now[0])
        return replies.popleft()

    with pytest.raises(HTTPError) as error:
        _caller(post, retries=2)(_SECTIONS, {})
    assert error.value.code == 503 and budget.current_limit == 1
    assert _caller(post)(_SECTIONS, {}) == ok[2]
    assert attempts[0] < attempts[1] < attempts[2] < attempts[3]
    assert len(delays) == 3 and all(0 < delay <= 0.5 for delay in delays)
    success = _caller(lambda *_a, **_kw: ok)
    for expected in (2, 2, 3, 3, 4):
        success(_SECTIONS, {})
        assert budget.current_limit == expected


def test_auth_incomplete_and_private_failures_do_not_throttle_other_accounts(monkeypatch):
    budget = http_client._AimdConcurrencyController(initial_limit=3, base_cooldown=0)
    monkeypatch.setattr(http_client, "_PUBLIC_READS", budget)
    login = (403, "", "")
    expired = _caller(lambda *_a, **_kw: login, get=lambda *_a, **_kw: login)
    with pytest.raises(ValueError, match="SESSION_EXPIRED"):
        expired(_SECTIONS, {})
    for status, url, body, action in (
        (200, "", "", _SECTIONS),
        (200, "", "<html>Struts Problem Report</html>", _SEARCH),
        (404, "", "<table>not an offering</table>", _SEARCH),
        (500, "", "", _SEARCH),
        (503, "https://sso.hcmut.edu.vn/cas/login", "", _SEARCH),
        (503, "", "", _PRIVATE),
    ):
        with pytest.raises(HTTPError):
            _caller(lambda *_a, reply=(status, url, body), **_kw: reply)(action, {})
    assert _caller(lambda *_a, **_kw: (200, "", "<table>ok</table>"))(_SEARCH, {})
    assert budget.current_limit == 3 and budget.congestion_count == 0


def test_window_preserves_protected_prefixes_and_finishes_discovered_work(monkeypatch):
    widths = []
    first_window = []
    original_wait = dkmh_scraper.wait

    def observe(pending, **kwargs):
        if not widths:
            first_window.extend(key for _, key in pending.values())
        widths.append(len(pending))
        return original_wait(pending, **kwargs)

    monkeypatch.setattr(dkmh_scraper, "wait", observe)
    monkeypatch.setattr(
        dkmh_scraper, "_SHARED_MONHOC_ID_CACHE", http_client._SingleFlightTTLCache()
    )
    prefixes = ["ME", "CO", "CH", "EE", "LA", "MI"]
    codes = {prefix + "1001" for prefix in prefixes}

    def post(action, data, **_kwargs):
        if action == _SEARCH:
            prefix = data["msmh"]
            return (
                f"<table><tr onclick='getThongTinNhomLopMonHoc(this, {prefixes.index(prefix) + 1})'>"
                f"<td>1</td><td>{prefix}1001</td><td>Name</td><td>3</td></tr></table>"
            )
        assert action == _SECTIONS
        return "<table class='gridTable'></table>"

    scraper = dkmh_scraper.DkmhBatchScraper(
        selected_hk_id="1",
        selected_dot_id="9",
        public_seats_term="HK262",
        workers=2,
        section_timeout=5,
        cache_ttl=0,
        ensure_dkmh_form=lambda: "",
        post_with_retry=post,
    )
    chosen = []

    def extras(found):
        chosen.append(set(found))
        return []

    result = scraper.scrape(
        target_codes=codes,
        search_prefixes=prefixes,
        prefix_expected={},
        found_ids={},
        pre_resolved_codes=set(),
        prog=http_client.ScanProgress(),
        extra_open_selector=extras,
    )
    assert max(widths) == 2 and first_window == prefixes[:2]
    assert chosen == [codes] and set(result.sections_by_code) == codes
    assert result.attempted_ops == 2 * len(prefixes) and not result.failed_ops


def test_byte_lru_returns_oversize_values_without_retaining_them(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(http_client, "time", SimpleNamespace(monotonic=lambda: now[0]))
    sample = {"open": ["x" * 400]}
    probe = http_client._SingleFlightTTLCache()
    probe.put(("A",), sample, ttl_seconds=5)
    size = probe.stats()["bytes"]
    cache = http_client._SingleFlightTTLCache(max_bytes=2 * size, max_entries=10)
    for code in "AB":
        assert cache.put((code,), sample, ttl_seconds=5)
    hit, public_copy = cache.get(("A",))
    assert hit
    public_copy["open"].clear()
    assert cache.put(("C",), sample, ttl_seconds=5)
    assert cache.get(("B",)) == (False, None)
    assert cache.get(("A",))[1] == sample and cache.get(("C",))[1] == sample
    huge = ["z" * (3 * size)]
    assert cache.get_or_fetch(("C",), lambda: huge, ttl_seconds=5, bypass_cache=True) == (
        huge,
        False,
    )
    assert cache.get(("C",)) == (False, None) and cache.stats()["bytes"] == size
    now[0] += 6
    assert cache.stats()["bytes"] == 0

    by_count = http_client._SingleFlightTTLCache(max_entries=2)
    for code in "ABC":
        by_count.put((code,), code, ttl_seconds=5)
    assert by_count.get(("A",)) == (False, None) and by_count.get(("B",)) == (True, "B")


def test_strict_reader_joins_refresh_and_receives_an_independent_section_list(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(http_client, "time", SimpleNamespace(monotonic=lambda: now[0]))
    cache = http_client._SingleFlightTTLCache()
    key = ("course", "7", "ME1001")
    old = WorkspaceSection(code="ME1001", group="L01", registered=10)
    cache.put(key, [old], ttl_seconds=5, stale_ttl_seconds=60)
    fresh = WorkspaceSection(
        code="ME1001", group="L02", registered=22, slots=(WorkspaceSlot(day=2, start=1, end=2),)
    )
    now[0] += 6
    entered, release = threading.Event(), threading.Event()
    blocked = _observe_flight_waits(monkeypatch)

    def load():
        entered.set()
        assert release.wait(3)
        return [fresh]

    with ThreadPoolExecutor(max_workers=2) as executor:
        stale, hit = cache.get_or_fetch(
            key, load, ttl_seconds=5, stale_ttl_seconds=60, revalidation_executor=executor
        )
        assert hit and stale == [old] and entered.wait(2)
        strict = executor.submit(
            cache.get_or_fetch, key, lambda: pytest.fail("duplicate fetch"), ttl_seconds=1
        )
        try:
            blocked.get(timeout=2)
        finally:
            release.set()
        value, hit = strict.result(timeout=2)
    assert hit and value == [fresh]
    changed_slot = value[0].slots[0].model_copy(update={"room": "changed"})
    value[0] = value[0].model_copy(update={"slots": (changed_slot,)})
    assert cache.get(key)[1][0].slots[0].room == ""
    now[0] += 2
    assert cache.get_or_fetch(key, lambda: [old], ttl_seconds=1) == ([old], False)


def test_failed_leader_does_not_share_error_or_fan_out_retries(monkeypatch):
    cache = http_client._SingleFlightTTLCache()
    key = ("prefix", "8", "CH")
    entered, fail_first = threading.Event(), threading.Event()
    recovery_started, finish_recovery = threading.Event(), threading.Event()
    blocked = _observe_flight_waits(monkeypatch)

    def expired_session():
        entered.set()
        assert fail_first.wait(3)
        raise ValueError("SESSION_EXPIRED for this client")

    calls = []

    def another_session():
        calls.append(1)
        recovery_started.set()
        assert finish_recovery.wait(3)
        return {"CH1001": ("11", "Chemistry", 3)}

    with ThreadPoolExecutor(max_workers=4) as executor:
        first = executor.submit(cache.get_or_fetch, key, expired_session, ttl_seconds=5)
        assert entered.wait(2)
        others = [
            executor.submit(cache.get_or_fetch, key, another_session, ttl_seconds=5)
            for _ in range(3)
        ]
        try:
            for _ in others:
                blocked.get(timeout=2)
            fail_first.set()
            with pytest.raises(ValueError, match="SESSION_EXPIRED"):
                first.result(timeout=2)
            assert recovery_started.wait(2)
            for _ in range(2):
                blocked.get(timeout=2)
        finally:
            fail_first.set()
            finish_recovery.set()
        results = [f.result(timeout=2) for f in others]
    assert len(calls) == 1 and sum(hit for _, hit in results) == 2
    assert all(rows["CH1001"] == ("11", "Chemistry", 3) for rows, _ in results)


def test_observer_does_not_send_expired_cookie_after_admission_delay(monkeypatch):
    from hcmut_planner.mybk.seat_radar import EphemeralObserverPoller, SeatFeedHub

    now = [0.0]

    def clock():
        return now[0]

    def advance(delay):
        now[0] += delay

    budget = http_client._AimdConcurrencyController(initial_limit=1, clock=clock, sleep_fn=advance)
    monkeypatch.setattr(http_client, "_PUBLIC_READS", budget)
    hub = SeatFeedHub(clock=clock)
    hub.register_session("local", ["CH1001"])
    actions = []

    def fetch(url, _data, _cookie):
        actions.append(url.rsplit("/", 1)[-1])
        return 200, "", "<html><table></table></html>", 0.1

    poller = EphemeralObserverPoller(hub, clock=clock, fetch_fn=fetch, sleep_fn=lambda _: None)
    poller.inject_session(
        [{"name": "JSESSIONID", "value": "synthetic", "domain": "mybk.hcmut.edu.vn"}],
        ttl_seconds=60,
        dot_id="9",
        start_thread=False,
    )
    now[0] = 59
    budget.on_congestion(cooldown_seconds=2)
    assert poller.poll_once() == 0
    assert actions == ["home.action"]
    assert poller.status_snapshot()["state"] == "PAUSED" and not poller.has_active_cookies()


def test_follower_timeout_does_not_start_another_fetch(monkeypatch):
    cache = http_client._SingleFlightTTLCache()
    monkeypatch.setattr(http_client, "_PUBLIC_FLIGHT_WAIT_SECONDS", 0)
    started, release = threading.Event(), threading.Event()

    def read():
        started.set()
        assert release.wait(3)
        return ["open"]

    key = ("course", "6", "EE1001")
    with ThreadPoolExecutor(max_workers=1) as executor:
        leader = executor.submit(cache.get_or_fetch, key, read, ttl_seconds=5)
        try:
            assert started.wait(2)
            with pytest.raises(TimeoutError):
                cache.get_or_fetch(key, lambda: pytest.fail("duplicate fetch"), ttl_seconds=5)
        finally:
            release.set()
        assert leader.result(timeout=2) == (["open"], False)
    assert cache.get(key) == (True, ["open"])

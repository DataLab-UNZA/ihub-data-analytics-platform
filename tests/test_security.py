"""Abuse protection inside the app (ADR-030): client addresses, the limiter, events."""

from __future__ import annotations

import ipaddress
import logging
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi import Depends, FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from pydantic import SecretStr
from starlette.requests import Request

from ihub import storage
from ihub.auth.errors import AuthError
from ihub.auth.models import AuthEvent
from ihub.db.postgres import pool_for
from ihub.security.client_ip import DEFAULT_TRUSTED, UNKNOWN, TrustedProxies
from ihub.security.events import AuditSubscriber, SecurityEvent, SecurityEventBus, log_event
from ihub.security.factory import LazyRateGuard, build_rate_guard, event_bus
from ihub.security.policies import Policy, RateGuard, rate_limit
from ihub.security.postgres_store import PostgresCounterStore
from ihub.security.ratelimit import CounterStore, MemoryCounterStore, Rate, RateLimiter
from ihub.security.sqlite_store import SqliteCounterStore
from ihub.settings import Settings
from tests import store_backends
from tests.auth_helpers import FakeClock

PROXIES = TrustedProxies.parse(DEFAULT_TRUSTED)


# The client's address ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("peer", "forwarded_for", "client"),
    [
        ("203.0.113.9", "198.51.100.1", "203.0.113.9"),  # an untrusted peer is the client
        ("172.18.0.4", "198.51.100.1", "198.51.100.1"),  # through Nginx and the web server
        ("172.18.0.4", "6.6.6.6, 198.51.100.1", "198.51.100.1"),  # a forged entry is skipped
        ("172.18.0.4", "198.51.100.1, 172.18.0.3", "198.51.100.1"),  # trusted hops skipped
        ("172.18.0.4", "198.51.100.1:51000", "198.51.100.1"),  # with a port
        ("172.18.0.4", "[2001:db8::7]:443", "2001:db8::7"),  # IPv6 with a port
        ("172.18.0.4", None, "172.18.0.4"),  # no header: the request came from inside
        ("172.18.0.4", "10.0.0.2", "172.18.0.4"),  # every hop trusted
        ("172.18.0.4", "nonsense, 10.0.0.2", UNKNOWN),  # garbled: never guess
        ("testclient", "198.51.100.1", UNKNOWN),  # a peer that is not an address
        (None, "198.51.100.1", UNKNOWN),
    ],
)
def test_the_client_address_is_read_from_the_right(
    peer: str | None, forwarded_for: str | None, client: str
) -> None:
    assert PROXIES.client_address(peer, forwarded_for) == client


def test_trusted_proxies_must_be_networks() -> None:
    proxies = TrustedProxies.parse(" 10.0.0.0/8 , ,::1 ")
    assert proxies.trusts(ipaddress.ip_address("10.1.2.3"))
    assert proxies.trusts(ipaddress.ip_address("::1"))
    assert not proxies.trusts(ipaddress.ip_address("172.18.0.4"))
    with pytest.raises(ValueError, match="does not appear to be"):
        TrustedProxies.parse("10.0.0.0/8,example.org")


# The limiter, over every counter store -------------------------------------------------


@pytest.fixture(params=["memory", "sqlite", "postgres"])
def store(request: pytest.FixtureRequest, tmp_path: Path) -> CounterStore:
    if request.param == "memory":
        return MemoryCounterStore()
    if request.param == "sqlite":
        return SqliteCounterStore(tmp_path / "security.sqlite")
    url = store_backends.database_url_for_tests()
    if url is None:
        pytest.skip("IHUB_TEST_DATABASE_URL is not set")
    return PostgresCounterStore(pool_for(url), store_backends.fresh_schema("security"))


@pytest.fixture
def clock() -> FakeClock:
    clock = FakeClock()
    clock.now = clock.now.replace(minute=0, second=0)  # the start of a one-minute window
    return clock


PER_MINUTE = Rate(3, timedelta(minutes=1))


def test_calls_within_the_rate_pass_and_the_next_is_refused(
    store: CounterStore, clock: FakeClock
) -> None:
    limiter = RateLimiter(store, clock)
    assert [limiter.hit("k", PER_MINUTE).allowed for _ in range(3)] == [True] * 3
    refused = limiter.hit("k", PER_MINUTE)
    assert not refused.allowed
    # Refused calls count too: the four calls in this window must fade to two (half of the
    # next window) before a fifth fits.
    assert refused.retry_after == 90
    assert limiter.hit("other", PER_MINUTE).allowed  # keys are counted apart


def test_waiting_the_retry_after_is_enough(store: CounterStore, clock: FakeClock) -> None:
    limiter = RateLimiter(store, clock)
    for _ in range(3):
        limiter.hit("k", PER_MINUTE)
    clock.advance(seconds=50)
    refused = limiter.hit("k", PER_MINUTE)
    assert not refused.allowed
    clock.advance(seconds=refused.retry_after - 1)
    assert not limiter.hit("k", PER_MINUTE).allowed  # one second short
    clock.advance(seconds=60)
    assert limiter.hit("k", PER_MINUTE).allowed


def test_the_previous_window_fades_out(store: CounterStore, clock: FakeClock) -> None:
    limiter = RateLimiter(store, clock)
    for _ in range(3):
        limiter.hit("k", PER_MINUTE)
    clock.advance(seconds=60)  # a new window: the last one still counts in full
    refused = limiter.hit("k", PER_MINUTE)
    assert not refused.allowed
    clock.advance(seconds=refused.retry_after)
    assert limiter.hit("k", PER_MINUTE).allowed


def test_a_client_that_keeps_hammering_stays_refused(store: CounterStore, clock: FakeClock) -> None:
    limiter = RateLimiter(store, clock)
    for _ in range(30):
        limiter.hit("k", PER_MINUTE)
        clock.advance(seconds=4)  # 15 a minute, five times the rate
    assert not limiter.hit("k", PER_MINUTE).allowed


def test_expired_counters_are_purged(store: CounterStore, clock: FakeClock) -> None:
    limiter = RateLimiter(store, clock)
    limiter.hit("k", PER_MINUTE)
    window = int(clock.now.timestamp() // 60)
    assert store.count("k", window) == 1
    clock.advance(minutes=limiter.purge_every.total_seconds() // 60)
    limiter.hit("other", PER_MINUTE)
    assert store.count("k", window) == 0


def test_a_rate_must_admit_a_call() -> None:
    with pytest.raises(ValueError, match="limit of at least 1"):
        Rate(0, timedelta(minutes=1))
    with pytest.raises(ValueError, match="limit of at least 1"):
        Rate(1, timedelta(0))


# Security events -----------------------------------------------------------------------


class _Audit:
    def __init__(self) -> None:
        self.events: list[AuthEvent] = []

    def record(self, event: AuthEvent) -> None:
        self.events.append(event)


def test_events_reach_every_subscriber_even_after_one_fails(
    caplog: pytest.LogCaptureFixture,
) -> None:
    bus = SecurityEventBus(FakeClock())
    seen: list[SecurityEvent] = []

    def broken(_: SecurityEvent) -> None:
        raise RuntimeError("down")

    bus.subscribe(broken)
    bus.subscribe(seen.append)
    with caplog.at_level(logging.ERROR, logger="ihub.security"):
        event = bus.publish("rate_limited", client="198.51.100.1", detail="export")
    assert seen == [event]
    assert "subscriber failed on rate_limited" in caplog.text


def test_only_events_for_admins_reach_the_audit_log(caplog: pytest.LogCaptureFixture) -> None:
    audit = _Audit()
    bus = event_bus(audit, FakeClock())
    with caplog.at_level(logging.WARNING, logger="ihub.security"):
        bus.publish("rate_limited", client="198.51.100.1", detail="export")
        bus.publish("sign_in_locked", subject="a@unza.ac.zm", detail="40 minutes", audit=True)
    assert [(e.kind, e.detail) for e in audit.events] == [
        ("sign_in_locked", "address a@unza.ac.zm; 40 minutes")
    ]
    assert "security event rate_limited client=198.51.100.1 subject=- detail=export" in (
        caplog.text
    )


def test_an_audit_event_without_details_has_none() -> None:
    audit = _Audit()
    AuditSubscriber(audit)(SecurityEvent("x", FakeClock()(), audit=True))
    assert audit.events[0].detail is None
    log_event(SecurityEvent("x", FakeClock()()))  # nothing to show: dashes, no error


# The guard and the FastAPI dependency --------------------------------------------------


def _app(guard: RateGuard, *policies: Policy) -> TestClient:
    app = FastAPI()
    app.state.rate_guard = lambda: guard

    @app.exception_handler(AuthError)
    async def auth_error(_: object, exc: AuthError) -> JSONResponse:
        return JSONResponse({"detail": exc.message}, exc.status_code, headers=exc.headers)

    @app.get("/limited", dependencies=[Depends(rate_limit(*policies))])
    def limited() -> dict[str, bool]:
        return {"ok": True}

    return TestClient(app, client=("172.18.0.4", 50000))


def _guard(clock: FakeClock, bus: SecurityEventBus | None = None) -> RateGuard:
    return RateGuard(RateLimiter(MemoryCounterStore(), clock), PROXIES, bus or event_bus(), clock)


def test_each_client_behind_the_proxies_has_its_own_allowance(clock: FakeClock) -> None:
    client = _app(_guard(clock), Policy("p", Rate(2, timedelta(minutes=1))))
    first = {"x-forwarded-for": "198.51.100.1"}
    assert [client.get("/limited", headers=first).status_code for _ in range(3)] == [
        200,
        200,
        429,
    ]
    refused = client.get("/limited", headers=first)  # the fourth call: 60 + 45 seconds
    assert refused.headers["retry-after"] == "105"
    assert refused.json()["detail"] == "Too many requests. Try again in 105 seconds."
    assert client.get("/limited", headers={"x-forwarded-for": "198.51.100.2"}).status_code == 200


def test_session_limits_count_per_session_and_everyone_limits_count_all(
    clock: FakeClock,
) -> None:
    client = _app(_guard(clock), Policy("s", Rate(1, timedelta(minutes=1)), per="session"))
    one, two = {"authorization": "Bearer one"}, {"authorization": "Bearer two"}
    assert client.get("/limited", headers=one).status_code == 200
    assert client.get("/limited", headers=two).status_code == 200
    assert client.get("/limited", headers=one).status_code == 429

    everyone = _app(_guard(clock), Policy("e", Rate(1, timedelta(minutes=1)), per="everyone"))
    assert everyone.get("/limited", headers={"x-forwarded-for": "198.51.100.1"}).is_success
    assert everyone.get("/limited", headers={"x-forwarded-for": "198.51.100.2"}).status_code == (
        429
    )


def test_refusals_are_reported_once_a_minute_per_key(clock: FakeClock) -> None:
    bus = SecurityEventBus(clock)
    seen: list[SecurityEvent] = []
    bus.subscribe(seen.append)
    client = _app(_guard(clock, bus), Policy("p", Rate(1, timedelta(minutes=1))))
    for _ in range(5):
        client.get("/limited", headers={"x-forwarded-for": "198.51.100.1"})
    assert [(e.kind, e.client, e.detail) for e in seen] == [("rate_limited", "198.51.100.1", "p")]
    clock.advance(seconds=61)
    client.get("/limited", headers={"x-forwarded-for": "198.51.100.1"})
    assert len(seen) == 2


def test_the_memory_of_reported_keys_is_bounded(clock: FakeClock) -> None:
    bus = SecurityEventBus(clock)
    seen: list[SecurityEvent] = []
    bus.subscribe(seen.append)
    guard = _guard(clock, bus)
    guard.max_reported = 2
    client = _app(guard, Policy("p", Rate(1, timedelta(minutes=1))))
    for n in (1, 1, 2, 2, 3, 3, 1, 1):  # each address: one call allowed, then one refused
        client.get("/limited", headers={"x-forwarded-for": f"198.51.100.{n}"})
    # Address 1 was forgotten when address 3 filled the memory, so it is reported again.
    assert [e.client for e in seen] == [f"198.51.100.{n}" for n in (1, 2, 3, 1)]


def test_counters_live_with_the_rest_of_the_apps_data(tmp_path: Path) -> None:
    settings = Settings(_env_file=None, ihub_security_db_path=tmp_path / "s.db")
    assert isinstance(storage.rate_counter_store(settings), SqliteCounterStore)
    url = store_backends.database_url_for_tests()
    if url is None:
        pytest.skip("IHUB_TEST_DATABASE_URL is not set")
    shared = storage.rate_counter_store(Settings(_env_file=None, ihub_database_url=SecretStr(url)))
    assert isinstance(shared, PostgresCounterStore)


def test_limits_can_be_switched_off(tmp_path: Path) -> None:
    settings = Settings(
        _env_file=None, ihub_rate_limits_enabled=False, ihub_security_db_path=tmp_path / "s.db"
    )
    client = _app(build_rate_guard(settings), Policy("p", Rate(1, timedelta(minutes=1))))
    assert all(client.get("/limited").is_success for _ in range(5))
    assert not (tmp_path / "s.db").exists()


def test_the_guard_is_built_from_settings_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("IHUB_TRUSTED_PROXIES", "")  # empty means the default
    lazy = LazyRateGuard()
    guard = lazy()
    assert lazy() is guard
    request = _request_from("172.18.0.4", "198.51.100.7")
    assert guard.client(request) == "198.51.100.7"
    with pytest.raises(ValueError, match="does not appear to be"):
        build_rate_guard(Settings(_env_file=None, ihub_trusted_proxies="intranet"))


def _request_from(peer: str, forwarded_for: str) -> Request:
    scope = {
        "type": "http",
        "client": (peer, 1),
        "headers": [(b"x-forwarded-for", forwarded_for.encode())],
    }
    return Request(scope)

"""Builds the rate guard and the security event bus from settings (ADR-030).

- ``IHUB_RATE_LIMITS_ENABLED`` (default true) switches the app's own limits on or off.
- ``IHUB_TRUSTED_PROXIES`` lists the networks whose ``X-Forwarded-For`` is believed
  (default, also when empty: loopback and private ranges, where Nginx and the web
  server run).
- Counters live where the app's other data lives (:func:`ihub.storage.rate_counter_store`):
  PostgreSQL on the VM, so both API workers share them; a SQLite file otherwise.

Design: Factory. The one place that turns settings into objects, so the rest of the
package depends only on protocols and constructor arguments.
"""

from __future__ import annotations

import threading

from ihub.security.client_ip import DEFAULT_TRUSTED, TrustedProxies
from ihub.security.events import AuditRecorder, AuditSubscriber, SecurityEventBus, log_event
from ihub.security.policies import RateGuard
from ihub.security.ratelimit import Clock, RateLimiter, utc_now
from ihub.settings import Settings, get_settings
from ihub.storage import rate_counter_store


def event_bus(audit_log: AuditRecorder | None = None, clock: Clock = utc_now) -> SecurityEventBus:
    """A bus that logs every event and, given an audit log, records the ones for admins."""
    bus = SecurityEventBus(clock)
    bus.subscribe(log_event)
    if audit_log is not None:
        bus.subscribe(AuditSubscriber(audit_log))
    return bus


def build_rate_guard(settings: Settings, clock: Clock = utc_now) -> RateGuard:
    """The guard the API uses, configured from ``settings``.

    Raises:
        ValueError: ``IHUB_TRUSTED_PROXIES`` holds something that is not a network.
    """
    proxies = TrustedProxies.parse(settings.ihub_trusted_proxies.strip() or DEFAULT_TRUSTED)
    limiter = (
        RateLimiter(rate_counter_store(settings), clock)
        if settings.ihub_rate_limits_enabled
        else None
    )
    return RateGuard(limiter, proxies, event_bus(clock=clock), clock)


class LazyRateGuard:
    """Builds the guard on first use (it may open the database) and keeps it."""

    def __init__(self) -> None:
        """Nothing is built until the first request needs it."""
        self._guard: RateGuard | None = None
        self._lock = threading.Lock()

    def __call__(self) -> RateGuard:
        """The guard, built from the current settings the first time."""
        if self._guard is None:
            with self._lock:
                if self._guard is None:
                    self._guard = build_rate_guard(get_settings())
        return self._guard

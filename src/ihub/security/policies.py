"""The limits each kind of route gets, and the FastAPI dependency that applies them (ADR-030).

A :class:`Policy` names a rate and what it counts per:

- ``client``: the client's address (sign-in routes, where nobody is signed in yet);
- ``session``: the signed-in session (data routes; many people at UNZA share one public
  address, so counting per address would make them block each other), or the address
  when the request has no session;
- ``everyone``: all callers together, a ceiling that protects shared resources such as
  the mail account that sends sign-in codes.

Design:
- Controller stays thin: routes declare ``Depends(rate_limit(...))``; the counting is in
  :class:`RateGuard` (Pure Fabrication) and the algorithm in :mod:`ihub.security.ratelimit`.
- Dependency injection: the guard comes from ``app.state.rate_guard``, so tests and hosts
  can give the app another one; nothing here is a module-level singleton.
"""

from __future__ import annotations

import hashlib
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from fastapi import Request

from ihub.auth.errors import RateLimitedError
from ihub.security.client_ip import TrustedProxies
from ihub.security.events import SecurityEventBus
from ihub.security.ratelimit import Clock, Rate, RateLimiter, utc_now

Scope = Literal["client", "session", "everyone"]


@dataclass(frozen=True)
class Policy:
    """At most ``rate`` calls, counted per ``per``, under the name ``name``."""

    name: str
    rate: Rate
    per: Scope = "client"


def _minutes(limit: int, minutes: int) -> Rate:
    return Rate(limit, timedelta(minutes=minutes))


SIGN_IN_START = (
    Policy("sign-in-start", _minutes(30, 10)),
    Policy("sign-in-start-all", _minutes(600, 60), per="everyone"),
)
"""Asking for a code or starting Google sign-in. Each code is also limited per address."""
SIGN_IN_FINISH = (Policy("sign-in-finish", _minutes(60, 10)),)
"""Entering a code or returning from Google: guessing is also stopped per address."""
TOKEN_REFRESH = (Policy("token-refresh", _minutes(600, 10)),)
"""Every open tab refreshes its session now and then; this only stops floods."""
EXPORT = (Policy("export", _minutes(30, 10), per="session"),)
"""CSV downloads, which read whole tables."""
QUERY = (Policy("query", _minutes(600, 5), per="session"),)
"""Explore queries; a dashboard sends one per chart."""


class RateGuard:
    """Counts calls against policies and refuses the ones over the limit with a 429."""

    report_every = timedelta(minutes=1)
    max_reported = 10_000
    """Keys remembered for :attr:`report_every`; past this the memory starts afresh."""

    def __init__(
        self,
        limiter: RateLimiter | None,
        proxies: TrustedProxies,
        events: SecurityEventBus,
        clock: Clock = utc_now,
    ) -> None:
        """Count with ``limiter`` (None switches limits off), trusting ``proxies``."""
        self._limiter = limiter
        self._proxies = proxies
        self._events = events
        self._clock = clock
        self._reported: dict[str, datetime] = {}
        self._lock = threading.Lock()

    def client(self, request: Request) -> str:
        """The client's address, read through the trusted proxies."""
        peer = request.client.host if request.client else None
        return self._proxies.client_address(peer, request.headers.get("x-forwarded-for"))

    def check(self, request: Request, policies: tuple[Policy, ...]) -> None:
        """Count the request under each policy.

        Raises:
            RateLimitedError: a policy's limit is reached (a 429 with ``Retry-After``).
        """
        if self._limiter is None:
            return
        client = self.client(request)
        for policy in policies:
            key = f"{policy.name}:{self._subject(request, policy.per, client)}"
            decision = self._limiter.hit(key, policy.rate)
            if not decision.allowed:
                self._report(key, client, policy)
                raise RateLimitedError(
                    f"Too many requests. Try again in {decision.retry_after} seconds.",
                    decision.retry_after,
                )

    @staticmethod
    def _subject(request: Request, per: Scope, client: str) -> str:
        if per == "everyone":
            return "all"
        authorization = request.headers.get("authorization")
        if per == "session" and authorization:
            return "session:" + hashlib.sha256(authorization.encode()).hexdigest()[:32]
        return "client:" + client

    def _report(self, key: str, client: str, policy: Policy) -> None:
        """Publish a refusal at most once a minute per key, so a flood cannot flood the log."""
        now = self._clock()
        with self._lock:
            last = self._reported.get(key)
            if last is not None and now - last < self.report_every:
                return
            if len(self._reported) >= self.max_reported:
                self._reported.clear()
            self._reported[key] = now
        self._events.publish("rate_limited", client=client, detail=policy.name)


RateGuardProvider = Callable[[], RateGuard]


def rate_limit(*policies: Policy) -> Callable[[Request], None]:
    """A FastAPI dependency that applies ``policies`` with the app's :class:`RateGuard`."""

    def dependency(request: Request) -> None:
        provider: RateGuardProvider = request.app.state.rate_guard
        provider().check(request, policies)

    return dependency

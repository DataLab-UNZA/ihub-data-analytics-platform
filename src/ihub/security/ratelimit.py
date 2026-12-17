"""A sliding-window rate limiter over a pluggable counter store (ADR-030).

Time is cut into fixed windows, and each key keeps one counter per window. A call is
judged on an estimate of the last full window: the current window's count plus the
previous window's count, weighted by how much of the previous window still falls inside
it. That is the "sliding window counter" algorithm: two counters per key, no list of
timestamps, and close to an exact sliding window.

Refused calls are counted too, so a client that keeps hammering stays refused until it
slows down.

Design:
- Strategy: :class:`CounterStore` is the protocol; :class:`MemoryCounterStore` (one process,
  tests), and the SQLite and PostgreSQL stores (shared by every worker, kept across
  restarts) are interchangeable.
- Protected Variations: callers see only :class:`RateLimiter`, never a store.
"""

from __future__ import annotations

import math
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol

Clock = Callable[[], datetime]


def utc_now() -> datetime:
    """The current time in UTC."""
    return datetime.now(UTC)


@dataclass(frozen=True)
class Rate:
    """At most ``limit`` calls per ``window``."""

    limit: int
    window: timedelta

    def __post_init__(self) -> None:
        """Reject limits that could never admit a call.

        Raises:
            ValueError: the limit or the window is not positive.
        """
        if self.limit < 1 or self.window.total_seconds() < 1:
            raise ValueError("A rate needs a limit of at least 1 and a window of 1 second or more.")


@dataclass(frozen=True)
class Decision:
    """Whether a call may go ahead, and if not, how many seconds until it may."""

    allowed: bool
    retry_after: int = 0


class CounterStore(Protocol):
    """Counters per key and window number, which may be dropped once they expire."""

    def increment(self, key: str, window: int, expires_at: datetime) -> int:
        """Add one to the counter and return its new value."""
        ...

    def count(self, key: str, window: int) -> int:
        """The counter's value (0 when it does not exist)."""
        ...

    def purge(self, now: datetime) -> None:
        """Drop counters that expired before ``now``."""
        ...


class MemoryCounterStore:
    """Counters in this process's memory: for tests, and for a single worker."""

    def __init__(self) -> None:
        """Start with no counters."""
        self._counts: dict[tuple[str, int], tuple[int, datetime]] = {}
        self._lock = threading.Lock()

    def increment(self, key: str, window: int, expires_at: datetime) -> int:
        """Add one to the counter and return its new value."""
        with self._lock:
            value = self._counts.get((key, window), (0, expires_at))[0] + 1
            self._counts[key, window] = (value, expires_at)
            return value

    def count(self, key: str, window: int) -> int:
        """The counter's value (0 when it does not exist)."""
        with self._lock:
            return self._counts.get((key, window), (0, utc_now()))[0]

    def purge(self, now: datetime) -> None:
        """Drop counters that expired before ``now``."""
        with self._lock:
            for slot in [slot for slot, (_, ends) in self._counts.items() if ends < now]:
                del self._counts[slot]


class RateLimiter:
    """Judges calls against a :class:`Rate` per key, using a :class:`CounterStore`."""

    purge_every = timedelta(minutes=10)

    def __init__(self, store: CounterStore, clock: Clock = utc_now) -> None:
        """Count in ``store``, reading the time from ``clock``."""
        self._store = store
        self._clock = clock
        self._next_purge = clock()

    def hit(self, key: str, rate: Rate) -> Decision:
        """Count a call for ``key`` and decide whether it is within ``rate``."""
        now = self._clock()
        self._purge_now_and_then(now)
        seconds = rate.window.total_seconds()
        position = now.timestamp() / seconds
        window = math.floor(position)
        into_window = position - window  # 0 at the start of the window, nearly 1 at its end
        ends = datetime.fromtimestamp((window + 2) * seconds, UTC)  # the next window reads it
        current = self._store.increment(key, window, ends)
        previous = self._store.count(key, window - 1)
        estimate = previous * (1 - into_window) + current
        if estimate <= rate.limit:
            return Decision(allowed=True)
        return Decision(allowed=False, retry_after=_wait(current, previous, into_window, rate))

    def _purge_now_and_then(self, now: datetime) -> None:
        if now >= self._next_purge:
            self._next_purge = now + self.purge_every
            self._store.purge(now)


def _wait(current: int, previous: int, into_window: float, rate: Rate) -> int:
    """Seconds until a new call would be within the rate again (at least 1).

    In this window the estimate falls as the previous window's weight fades. If that is
    not enough, the wait runs into the next window, where this window's count fades.
    """
    seconds = rate.window.total_seconds()
    left_in_window = (1 - into_window) * seconds
    excess = previous * (1 - into_window) + current + 1 - rate.limit
    if previous and excess <= previous * (1 - into_window):
        return _whole_seconds(excess / previous * seconds)
    fade = 1 - (rate.limit - 1) / current if current else 0.0
    return _whole_seconds(left_in_window + max(0.0, fade) * seconds)


def _whole_seconds(seconds: float) -> int:
    """Round up to whole seconds (at least 1), ignoring floating-point dust."""
    return max(1, math.ceil(round(seconds, 6)))

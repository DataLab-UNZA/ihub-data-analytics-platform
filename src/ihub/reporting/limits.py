"""A small in-memory limit on how fast one person can change reporting data.

The service runs as a single instance (ADR-018), so memory is enough; a deployment with several
instances would need a shared counter.
"""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable

from ihub.auth.errors import RateLimitedError


class RateLimiter:
    """At most ``limit`` calls per ``window`` seconds for each key."""

    def __init__(
        self, limit: int = 60, window: float = 60, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._limit = limit
        self._window = window
        self._clock = clock
        self._calls: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def check(self, key: str) -> None:
        """Record a call, or raise ``RateLimitedError`` when the person is going too fast."""
        now = self._clock()
        with self._lock:
            calls = self._calls[key]
            while calls and now - calls[0] >= self._window:
                calls.popleft()
            if len(calls) >= self._limit:
                wait = int(self._window - (now - calls[0])) + 1
                raise RateLimitedError(
                    f"Too many changes at once. Try again in {wait} seconds.", wait
                )
            calls.append(now)

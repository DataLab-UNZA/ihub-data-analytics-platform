"""Security events and the subscribers that act on them (ADR-030).

Code that notices something worth knowing (a client refused by a rate limit, an address
locked after too many wrong codes) publishes a :class:`SecurityEvent` and moves on. What
happens next is up to the subscribers: every event is logged, and the ones that matter
to an administrator are written to the sign-in audit log shown under Administration.

Design:
- Observer: :class:`SecurityEventBus` decouples the code that notices an event from the
  code that records it, so new subscribers (an admin email, an alert) need no change to
  the publishers (Open/Closed).
- A failing subscriber is logged and skipped: recording an event must never break the
  request that caused it.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from ihub.auth.models import AuthEvent
from ihub.security.ratelimit import Clock, utc_now

logger = logging.getLogger("ihub.security")


@dataclass(frozen=True)
class SecurityEvent:
    """Something security-relevant that happened. Never holds codes, tokens or passwords."""

    kind: str
    occurred_at: datetime
    client: str | None = None
    subject: str | None = None
    detail: str | None = None
    audit: bool = False
    """True for events an administrator should see in the audit log."""


Subscriber = Callable[[SecurityEvent], None]


class SecurityEventBus:
    """Delivers each published event to every subscriber, in the order they subscribed."""

    def __init__(self, clock: Clock = utc_now) -> None:
        """Start with no subscribers; ``clock`` stamps the events."""
        self._clock = clock
        self._subscribers: list[Subscriber] = []
        self._lock = threading.Lock()

    def subscribe(self, subscriber: Subscriber) -> None:
        """Add ``subscriber``; it receives every event published from now on."""
        with self._lock:
            self._subscribers.append(subscriber)

    def publish(
        self,
        kind: str,
        *,
        client: str | None = None,
        subject: str | None = None,
        detail: str | None = None,
        audit: bool = False,
    ) -> SecurityEvent:
        """Stamp and deliver an event; returns it."""
        event = SecurityEvent(kind, self._clock(), client, subject, detail, audit)
        with self._lock:
            subscribers = list(self._subscribers)
        for subscriber in subscribers:
            try:
                subscriber(event)
            except Exception:
                logger.exception("A security event subscriber failed on %s", event.kind)
        return event


def log_event(event: SecurityEvent) -> None:
    """Subscriber: write the event to the ``ihub.security`` log as one warning line."""
    logger.warning(
        "security event %s client=%s subject=%s detail=%s",
        event.kind,
        event.client or "-",
        event.subject or "-",
        event.detail or "-",
    )


class AuditRecorder(Protocol):
    """Where audit events are kept (the auth store's audit log)."""

    def record(self, event: AuthEvent) -> None:
        """Append ``event``."""
        ...


@dataclass
class AuditSubscriber:
    """Subscriber: copy events marked ``audit`` into the sign-in audit log."""

    audit_log: AuditRecorder

    def __call__(self, event: SecurityEvent) -> None:
        """Record ``event`` if it is meant for administrators."""
        if not event.audit:
            return
        detail = "; ".join(
            part
            for part in (
                f"address {event.subject}" if event.subject else None,
                f"from {event.client}" if event.client else None,
                event.detail,
            )
            if part
        )
        self.audit_log.record(
            AuthEvent(kind=event.kind, occurred_at=event.occurred_at, detail=detail or None)
        )

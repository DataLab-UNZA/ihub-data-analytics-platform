"""Email one-time sign-in codes (ADR-010).

A six-digit code from :mod:`secrets` is sent to the address and stored only as an HMAC
under a server-side key, bound to its challenge. A code is valid for 10 minutes, used once,
and allows 5 wrong attempts; asking again replaces it. Requests are limited per address:
one every 30 seconds and five an hour.

Ten wrong codes for one address within 24 hours lock it (ADR-030): no code can be asked
for or used until 30 minutes after the last code with a wrong attempt expired, the
address is told by email, and the lockout is written to the audit log. Each further wrong
code locks it again. Codes that were later used correctly do not count.

Design: :class:`CodeLockout` holds the lockout rule on its own (Single Responsibility);
it reads the counts from the challenge repository (Information Expert) and announces a
lockout on the security event bus (Observer).
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import math
import secrets
import uuid
from dataclasses import replace
from datetime import timedelta
from email.message import EmailMessage
from typing import Protocol

from ihub.auth.config import AuthConfig, Clock
from ihub.auth.errors import (
    InvalidCodeError,
    MethodUnavailableError,
    RateLimitedError,
    UpstreamError,
)
from ihub.auth.models import EmailChallenge
from ihub.auth.store import EmailChallengeRepository
from ihub.mail.branding import add_branded_html, add_sign_in_html, notice_html
from ihub.mail.transport import MailDeliveryError, MailTransport
from ihub.security.events import SecurityEventBus

logger = logging.getLogger(__name__)

CODE_DIGITS = 6
_HOUR = timedelta(hours=1)


class EmailSender(Protocol):
    """Delivers sign-in emails. Implementations must never log the code in production."""

    def send_sign_in_code(self, to: str, code: str, valid_minutes: int) -> None: ...

    def send_lockout_notice(self, to: str, locked_minutes: int) -> None:
        """Tell the address that sign-in by code is paused after too many wrong codes."""
        ...


def sign_in_message(to: str, sender: str, code: str, valid_minutes: int) -> EmailMessage:
    """The email that carries a sign-in code: plain text, with a branded HTML alternative."""
    message = EmailMessage()
    message["Subject"] = "Your iHub sign-in code"
    message["From"] = sender
    message["To"] = to
    message.set_content(
        "Your iHub Analytics sign-in code is:\n\n"
        f"    {code}\n\n"
        f"It expires in {valid_minutes} minutes and can be used once.\n"
        "If you did not try to sign in, you can ignore this email.\n"
        "iHub never asks for your code by phone, email or message.\n\n"
        "iHub Analytics, University of Zambia\n"
    )
    add_sign_in_html(message, code, valid_minutes)
    return message


def lockout_message(to: str, sender: str, locked_minutes: int) -> EmailMessage:
    """The email that tells an address its sign-in codes are paused: plain text and HTML."""
    message = EmailMessage()
    message["Subject"] = "iHub sign-in paused after wrong codes"
    message["From"] = sender
    message["To"] = to
    message.set_content(
        "Too many wrong sign-in codes were entered for this address, so signing in with\n"
        f"a code is paused for about {locked_minutes} minutes.\n\n"
        "If this was you, wait and ask for a new code. If it was not, someone may be\n"
        "trying to sign in as you: no action is needed, but you may tell the iHub team.\n"
        "iHub never asks for your code by phone, email or message.\n\n"
        "iHub Analytics, University of Zambia\n"
    )
    add_branded_html(
        message,
        notice_html(
            heading=("Too many wrong codes,", "so sign-in is paused."),
            paragraphs=[
                "Too many wrong sign-in codes were entered for this address, so signing in "
                f"with a code is paused for about {locked_minutes} minutes.",
                "If this was you, wait and ask for a new code. If it was not, someone may be "
                "trying to sign in as you: no action is needed, but you may tell the iHub team.",
            ],
            site=None,
        ),
    )
    return message


class MailCodeSender:
    """Sends sign-in codes through any mail transport (:mod:`ihub.mail`).

    This class only writes the message; the transport (SMTP, console, or any provider
    registered later) delivers it, so changing provider never touches sign-in code.
    """

    def __init__(self, transport: MailTransport, sender: str) -> None:
        self._transport = transport
        self._sender = sender

    def send_sign_in_code(self, to: str, code: str, valid_minutes: int) -> None:
        try:
            self._transport.send(sign_in_message(to, self._sender, code, valid_minutes))
        except MailDeliveryError as exc:
            raise UpstreamError(
                "We could not send the email. Try again shortly.", reason="mail_failed"
            ) from exc

    def send_lockout_notice(self, to: str, locked_minutes: int) -> None:
        """Send the lockout notice; a delivery failure is the caller's to handle."""
        self._transport.send(lockout_message(to, self._sender, locked_minutes))

    @property
    def sender_address(self) -> str:
        return self._sender

    def send_message(self, message: EmailMessage) -> None:
        """Send any finished message (account notices, ADR-031)."""
        self._transport.send(message)


class CodeLockout:
    """Locks an address after too many wrong codes, and announces each lockout."""

    def __init__(
        self,
        config: AuthConfig,
        challenges: EmailChallengeRepository,
        clock: Clock,
        sender: EmailSender | None = None,
        events: SecurityEventBus | None = None,
    ) -> None:
        """Read counts from ``challenges``; tell the address through ``sender``."""
        self._config = config
        self._challenges = challenges
        self._clock = clock
        self._sender = sender
        self._events = events

    def check(self, email: str) -> None:
        """Raise RateLimitedError while ``email`` is locked."""
        wait = self._seconds_locked(email)
        if wait > 0:
            minutes = math.ceil(wait / 60)
            raise RateLimitedError(
                "Too many wrong codes were entered for this address. "
                f"Try again in about {minutes} minutes.",
                wait,
            )

    def record_failure(self, email: str) -> None:
        """After a wrong code: if the address has now had too many, announce the lockout.

        Raises:
            RateLimitedError: the address is now locked (instead of "wrong code").
        """
        wait = self._seconds_locked(email)
        if wait <= 0:
            return
        minutes = math.ceil(wait / 60)
        if self._events is not None:
            self._events.publish(
                "sign_in_locked", subject=email, detail=f"{minutes} minutes", audit=True
            )
        if self._sender is not None:
            try:
                self._sender.send_lockout_notice(email, minutes)
            except MailDeliveryError:
                logger.warning("Lockout notice not sent to an address (mail failed)")
        self.check(email)

    def _seconds_locked(self, email: str) -> int:
        now = self._clock()
        failed = self._challenges.failed_codes_since(email, now - self._config.email_lockout_window)
        if failed.count < self._config.email_lockout_failures or failed.last_expiry is None:
            return 0
        until = failed.last_expiry + self._config.email_lockout_duration
        return max(0, math.ceil((until - now).total_seconds()))


class EmailCodeService:
    """Creates, sends and checks one-time codes for addresses already known to be allowed."""

    def __init__(
        self,
        config: AuthConfig,
        challenges: EmailChallengeRepository,
        sender: EmailSender | None,
        clock: Clock,
        events: SecurityEventBus | None = None,
    ) -> None:
        self._config = config
        self._challenges = challenges
        self._sender = sender
        self._clock = clock
        self._key = config.key("email-code")
        self._lockout = CodeLockout(config, challenges, clock, sender, events)

    @property
    def available(self) -> bool:
        return self._sender is not None

    @property
    def code_ttl_seconds(self) -> int:
        return int(self._config.email_code_ttl.total_seconds())

    @property
    def resend_after_seconds(self) -> int:
        return int(self._config.email_resend_interval.total_seconds())

    def send_code(self, email: str) -> EmailChallenge:
        """Create a challenge for ``email`` and send its code; the code is not returned."""
        if self._sender is None:
            raise MethodUnavailableError("Sign-in by email code is not available yet.")
        self._check_rate(email)
        now = self._clock()
        challenge_id = uuid.uuid4().hex
        code = f"{secrets.randbelow(10**CODE_DIGITS):0{CODE_DIGITS}d}"
        challenge = EmailChallenge(
            challenge_id=challenge_id,
            email=email,
            code_hash=self._hash(challenge_id, email, code),
            created_at=now,
            expires_at=now + self._config.email_code_ttl,
        )
        self._challenges.add(challenge)
        self._sender.send_sign_in_code(email, code, self.code_ttl_seconds // 60)
        return challenge

    def check_code(self, email: str, code: str) -> None:
        """Accept the live code for ``email`` once; InvalidCodeError otherwise."""
        self._lockout.check(email)
        now = self._clock()
        challenge = self._challenges.latest(email)
        if challenge is None or challenge.consumed_at is not None or now >= challenge.expires_at:
            raise InvalidCodeError(
                "This code has expired or was already used. Ask for a new code.",
                reason="expired_code",
            )
        limit = self._config.email_code_max_attempts
        if challenge.attempts >= limit:
            raise InvalidCodeError(
                "Too many wrong attempts. Ask for a new code.", reason="too_many_attempts"
            )
        cleaned = "".join(code.split())
        matches = (
            len(cleaned) == CODE_DIGITS
            and cleaned.isdigit()
            and hmac.compare_digest(
                self._hash(challenge.challenge_id, email, cleaned), challenge.code_hash
            )
        )
        if not matches:
            attempts = challenge.attempts + 1
            self._challenges.update(replace(challenge, attempts=attempts))
            self._lockout.record_failure(email)
            left = limit - attempts
            plural = "s" if left != 1 else ""
            hint = f"{left} attempt{plural} left." if left else "Ask for a new code."
            raise InvalidCodeError(f"That code is not right. {hint}", reason="wrong_code")
        self._challenges.update(replace(challenge, consumed_at=now))

    def _check_rate(self, email: str) -> None:
        self._lockout.check(email)
        now = self._clock()
        latest = self._challenges.latest(email)
        interval = self._config.email_resend_interval
        if latest is not None and now - latest.created_at < interval:
            wait = math.ceil((interval - (now - latest.created_at)).total_seconds())
            raise RateLimitedError(f"Wait {wait} seconds before asking for another code.", wait)
        recent = self._challenges.created_since(email, now - _HOUR)
        if len(recent) >= self._config.email_max_per_hour:
            wait = math.ceil((recent[0] + _HOUR - now).total_seconds())
            raise RateLimitedError(
                "Too many codes were requested for this address. Try again later.", wait
            )

    def _hash(self, challenge_id: str, email: str, code: str) -> str:
        message = f"{challenge_id}:{email}:{code}".encode()
        return hmac.new(self._key, message, hashlib.sha256).hexdigest()

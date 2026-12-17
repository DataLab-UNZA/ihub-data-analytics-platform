"""The second sign-in step: an authenticator app (TOTP) and recovery codes (ADR-031).

- Setting up: :meth:`SecondFactorService.begin` stores a new secret (encrypted with a key
  derived from ``IHUB_AUTH_SECRET``) and returns it as a QR code and as text. It counts
  only once :meth:`confirm` receives a correct code from the app, which also hands out ten
  recovery codes, shown once and stored only as HMACs.
- Signing in: :meth:`check` accepts the app's current code (one 30-second step either
  side, never the same step twice) or an unused recovery code, which is then spent.
- Guessing: five wrong codes in a row lock the step for 15 minutes; a right code resets
  the count. The route's rate limit (ADR-030) still applies on top.

Design: a Strategy pair (app code, recovery code) behind one ``check``; the service is the
Information Expert for a user's factor and keeps the crypto in one place.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import math
import secrets
from dataclasses import dataclass, replace

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from ihub.auth import totp
from ihub.auth.config import AuthConfig, Clock
from ihub.auth.errors import ConflictError, InvalidCodeError, NotFoundError, RateLimitedError
from ihub.auth.models import SecondFactor
from ihub.auth.store import SecondFactorRepository

_NONCE_BYTES = 12
RECOVERY_GROUPS = 2
RECOVERY_GROUP_LENGTH = 5
_RECOVERY_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"  # no 0/o, 1/l/i
_CONFIRM_WITHIN_SECONDS = 15 * 60


@dataclass(frozen=True)
class Enrolment:
    """What the set-up screen shows: the secret as text and as a QR code (SVG)."""

    secret: str
    uri: str
    qr_svg: str


class SecondFactorService:
    """Sets up, checks and removes each user's second factor."""

    def __init__(self, config: AuthConfig, factors: SecondFactorRepository, clock: Clock) -> None:
        self._config = config
        self._factors = factors
        self._clock = clock
        self._cipher = AESGCM(config.key("second-factor-secret"))
        self._recovery_key = config.key("recovery-code")

    def is_enrolled(self, user_id: str) -> bool:
        """True once the user's app has been confirmed with a code."""
        factor = self._factors.get(user_id)
        return factor is not None and factor.confirmed

    def recovery_codes_left(self, user_id: str) -> int:
        """How many unused recovery codes the user has (0 without a confirmed app)."""
        factor = self._factors.get(user_id)
        return len(factor.recovery_hashes) if factor is not None and factor.confirmed else 0

    # Setting up -------------------------------------------------------------------------

    def begin(self, user_id: str, account: str) -> Enrolment:
        """A secret waiting for its first code; repeated calls show the same one for 15 min."""
        factor = self._factors.get(user_id)
        if factor is not None and factor.confirmed:
            raise ConflictError("Two-step sign-in is already set up. Remove it first.")
        now = self._clock()
        fresh = factor is not None and (now - factor.created_at).total_seconds() < (
            _CONFIRM_WITHIN_SECONDS
        )
        if factor is None or not fresh:
            factor = SecondFactor(
                user_id=user_id, secret=self._seal(totp.new_secret()), created_at=now
            )
            self._factors.put(factor)
        secret = self._open(factor.secret)
        uri = totp.provisioning_uri(secret, account)
        return Enrolment(secret=totp.to_base32(secret), uri=uri, qr_svg=totp.qr_svg(uri))

    def confirm(self, user_id: str, code: str) -> list[str]:
        """Turn the app on with its first code; returns the recovery codes (shown once)."""
        factor = self._factors.get(user_id)
        if factor is None or factor.confirmed:
            raise NotFoundError("Start setting up two-step sign-in again.")
        self._check_lock(factor)
        counter = totp.matching_counter(
            self._open(factor.secret), _digits(code), self._clock(), after=factor.last_counter
        )
        if counter is None:
            raise self._failure(factor)
        codes = [self._new_recovery_code() for _ in range(self._config.recovery_code_count)]
        self._factors.put(
            replace(
                factor,
                confirmed_at=self._clock(),
                last_counter=counter,
                failures=0,
                locked_until=None,
                recovery_hashes=tuple(self._recovery_hash(item) for item in codes),
            )
        )
        return codes

    def remove(self, user_id: str) -> bool:
        """Remove the user's factor (by the user after a code, or by an administrator)."""
        existed = self._factors.get(user_id) is not None
        self._factors.delete(user_id)
        return existed

    # Signing in ------------------------------------------------------------------------

    def check(self, user_id: str, code: str) -> str:
        """Accept an app code or a recovery code; returns ``"app"`` or ``"recovery"``.

        Raises InvalidCodeError for a wrong code and RateLimitedError while locked.
        """
        factor = self._factors.get(user_id)
        if factor is None or not factor.confirmed:
            raise NotFoundError("Two-step sign-in is not set up for this account.")
        self._check_lock(factor)
        counter = totp.matching_counter(
            self._open(factor.secret), _digits(code), self._clock(), after=factor.last_counter
        )
        if counter is not None:
            self._factors.put(replace(factor, last_counter=counter, failures=0, locked_until=None))
            return "app"
        digest = self._recovery_hash(code)
        if any(hmac.compare_digest(digest, stored) for stored in factor.recovery_hashes):
            left = tuple(item for item in factor.recovery_hashes if item != digest)
            self._factors.put(replace(factor, recovery_hashes=left, failures=0, locked_until=None))
            return "recovery"
        raise self._failure(factor)

    # Internals -------------------------------------------------------------------------

    def _check_lock(self, factor: SecondFactor) -> None:
        now = self._clock()
        if factor.locked_until is not None and now < factor.locked_until:
            minutes = max(1, math.ceil((factor.locked_until - now).total_seconds() / 60))
            raise RateLimitedError(
                f"Too many wrong codes. Try again in about {minutes} minutes.",
                retry_after=int((factor.locked_until - now).total_seconds()) + 1,
            )

    def _failure(self, factor: SecondFactor) -> InvalidCodeError:
        """Count a wrong code (locking after too many) and return the error to raise."""
        failures = factor.failures + 1
        locked_until = None
        if failures >= self._config.second_factor_max_failures:
            locked_until = self._clock() + self._config.second_factor_lockout
            failures = 0
        self._factors.put(replace(factor, failures=failures, locked_until=locked_until))
        return InvalidCodeError("That code did not work. Check the app and try again.")

    def _seal(self, secret: bytes) -> bytes:
        nonce = secrets.token_bytes(_NONCE_BYTES)
        return nonce + self._cipher.encrypt(nonce, secret, b"ihub-totp")

    def _open(self, sealed: bytes) -> bytes:
        try:
            return self._cipher.decrypt(sealed[:_NONCE_BYTES], sealed[_NONCE_BYTES:], b"ihub-totp")
        except InvalidTag as exc:  # IHUB_AUTH_SECRET changed since the app was set up
            raise ConflictError(
                "Two-step sign-in must be set up again. Ask an administrator to reset it."
            ) from exc

    def _new_recovery_code(self) -> str:
        groups = (
            "".join(secrets.choice(_RECOVERY_ALPHABET) for _ in range(RECOVERY_GROUP_LENGTH))
            for _ in range(RECOVERY_GROUPS)
        )
        return "-".join(groups)

    def _recovery_hash(self, code: str) -> str:
        normalised = "".join(char for char in code.lower() if char.isalnum())
        digest = hmac.new(self._recovery_key, normalised.encode(), hashlib.sha256).digest()
        return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def _digits(code: str) -> str:
    """An app code as typed, without spaces (apps show "123 456")."""
    return "".join(code.split())

"""The records authentication keeps: users, tokens, challenges, second factors, events.

All times are timezone-aware UTC. No record holds a token or code in clear text: refresh
tokens and email codes are stored only as hashes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from ihub.auth.rbac import Permission, Role, permissions_for


class UserStatus(StrEnum):
    """Whether a user may sign in."""

    ACTIVE = "active"
    DEACTIVATED = "deactivated"


class SignInMethod(StrEnum):
    """How a user proved they own their email address."""

    GOOGLE = "google"
    EMAIL_CODE = "email_code"


@dataclass(frozen=True)
class User:
    """A registered member of staff. ``email`` is lower-case and unique."""

    user_id: str
    email: str
    name: str | None
    role: Role
    status: UserStatus
    created_at: datetime
    last_sign_in_at: datetime | None = None
    phone: str | None = None
    avatar_updated_at: datetime | None = None

    @property
    def is_active(self) -> bool:
        """True unless the account is disabled."""
        return self.status is UserStatus.ACTIVE

    @property
    def permissions(self) -> frozenset[Permission]:
        """What the user's role grants."""
        return permissions_for(self.role)


@dataclass(frozen=True)
class Principal:
    """The caller of an API request, as proven by a valid access token.

    ``session_id`` is the sign-in (refresh-token family) the token belongs to, and
    ``second_factor`` says whether that sign-in passed the second step (ADR-031).
    ``withheld`` lists permissions the role grants but this sign-in may not use: the
    sensitive ones, until the second step is passed. Every ``has`` check therefore respects
    two-step sign-in, in the services as well as on the routes (ADR-032).
    """

    user_id: str
    email: str
    role: Role
    session_id: str | None = None
    second_factor: bool = False
    withheld: frozenset[Permission] = frozenset()

    @property
    def permissions(self) -> frozenset[Permission]:
        """What this sign-in may do: the role's permissions less the withheld ones."""
        return permissions_for(self.role) - self.withheld

    def has(self, permission: Permission) -> bool:
        """True when this sign-in may use ``permission``."""
        return permission in self.permissions

    def role_grants(self, permission: Permission) -> bool:
        """True when the role grants ``permission``, whether or not this sign-in may use it."""
        return permission in permissions_for(self.role)


@dataclass(frozen=True)
class RefreshTokenRecord:
    """One refresh token (by hash). Tokens of one sign-in share a ``family_id``."""

    token_hash: str
    user_id: str
    family_id: str
    family_started_at: datetime
    issued_at: datetime
    expires_at: datetime
    revoked_at: datetime | None = None
    revoked_reason: str | None = None
    second_factor: bool = False
    """Whether this sign-in passed the second step (kept when the token is rotated)."""


@dataclass(frozen=True)
class SessionInfo:
    """One active sign-in of a user, for the session list (ADR-031)."""

    session_id: str
    started_at: datetime
    last_active_at: datetime
    expires_at: datetime
    second_factor: bool


@dataclass(frozen=True)
class SecondFactor:
    """A user's authenticator app (TOTP, ADR-031) and recovery codes.

    ``secret`` is encrypted; recovery codes are stored only as HMACs, and a used one is
    removed. ``confirmed_at`` is None until the user proves the app works with a code.
    """

    user_id: str
    secret: bytes = field(repr=False)
    created_at: datetime
    confirmed_at: datetime | None = None
    last_counter: int = -1
    """The last time step whose code was accepted; older or equal steps are refused."""
    failures: int = 0
    locked_until: datetime | None = None
    recovery_hashes: tuple[str, ...] = field(default=(), repr=False)

    @property
    def confirmed(self) -> bool:
        """True once the second factor has been confirmed with a code."""
        return self.confirmed_at is not None


@dataclass(frozen=True)
class EmailChallenge:
    """A one-time sign-in code sent to ``email`` (stored as an HMAC, never in clear)."""

    challenge_id: str
    email: str
    code_hash: str
    created_at: datetime
    expires_at: datetime
    attempts: int = 0
    consumed_at: datetime | None = None


@dataclass(frozen=True)
class FailedCodes:
    """Wrong codes entered for one address's unused challenges (ADR-030)."""

    count: int = 0
    last_expiry: datetime | None = None
    """When the newest challenge with a wrong code expired (or expires)."""


@dataclass(frozen=True)
class Avatar:
    """A profile photo: checked image bytes and their media type."""

    content_type: str
    data: bytes = field(repr=False)
    updated_at: datetime | None = None


@dataclass(frozen=True)
class AuthEvent:
    """An audit record. ``detail`` never contains tokens or codes."""

    kind: str
    occurred_at: datetime
    user_id: str | None = None
    actor_id: str | None = None
    detail: str | None = None

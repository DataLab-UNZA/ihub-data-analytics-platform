"""PostgreSQL implementation of the authentication store (ADR-024).

The production store on the VM. It mirrors :mod:`ihub.auth.sqlite_store` table for table,
with PostgreSQL types (``timestamptz``, ``bytea``, identity columns), in the ``auth`` schema.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from psycopg_pool import ConnectionPool

from ihub.auth.models import (
    AuthEvent,
    Avatar,
    EmailChallenge,
    FailedCodes,
    RefreshTokenRecord,
    SecondFactor,
    SessionInfo,
    User,
    UserStatus,
)
from ihub.auth.rbac import Role
from ihub.db.postgres import checked_schema, ensure_schema, transaction

_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    user_id text PRIMARY KEY,
    email text NOT NULL UNIQUE,
    name text,
    role text NOT NULL,
    status text NOT NULL,
    created_at timestamptz NOT NULL,
    last_sign_in_at timestamptz,
    phone text,
    avatar_updated_at timestamptz
);
CREATE TABLE IF NOT EXISTS refresh_tokens (
    token_hash text PRIMARY KEY,
    user_id text NOT NULL,
    family_id text NOT NULL,
    family_started_at timestamptz NOT NULL,
    issued_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL,
    revoked_at timestamptz,
    revoked_reason text
);
-- Added with the second sign-in step (ADR-031); older stores gain it here.
ALTER TABLE refresh_tokens ADD COLUMN IF NOT EXISTS second_factor boolean NOT NULL DEFAULT false;
CREATE INDEX IF NOT EXISTS refresh_tokens_family ON refresh_tokens (family_id);
CREATE INDEX IF NOT EXISTS refresh_tokens_user ON refresh_tokens (user_id);
CREATE TABLE IF NOT EXISTS email_challenges (
    seq bigint GENERATED ALWAYS AS IDENTITY,
    challenge_id text PRIMARY KEY,
    email text NOT NULL,
    code_hash text NOT NULL,
    created_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL,
    attempts integer NOT NULL,
    consumed_at timestamptz
);
CREATE INDEX IF NOT EXISTS email_challenges_email ON email_challenges (email, created_at);
CREATE TABLE IF NOT EXISTS avatars (
    user_id text PRIMARY KEY,
    content_type text NOT NULL,
    data bytea NOT NULL,
    updated_at timestamptz
);
CREATE TABLE IF NOT EXISTS second_factors (
    user_id text PRIMARY KEY,
    secret bytea NOT NULL,
    created_at timestamptz NOT NULL,
    confirmed_at timestamptz,
    last_counter bigint NOT NULL,
    failures integer NOT NULL,
    locked_until timestamptz,
    recovery_hashes text NOT NULL
);
CREATE TABLE IF NOT EXISTS auth_events (
    event_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    kind text NOT NULL,
    occurred_at timestamptz NOT NULL,
    user_id text,
    actor_id text,
    detail text
);
"""


class _Repository:
    def __init__(self, pool: ConnectionPool, schema: str) -> None:
        self._pool = pool
        self._schema = schema

    def _one(self, query: str, params: tuple[Any, ...]) -> dict[str, Any] | None:
        with transaction(self._pool, self._schema) as con:
            return con.execute(query, params).fetchone()  # type: ignore[return-value]

    def _all(self, query: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        with transaction(self._pool, self._schema) as con:
            return con.execute(query, params).fetchall()  # type: ignore[return-value]

    def _run(self, query: str, params: tuple[Any, ...]) -> None:
        with transaction(self._pool, self._schema) as con:
            con.execute(query, params)


class PostgresUserRepository(_Repository):
    """Users in the ``users`` table."""

    @staticmethod
    def _user(row: dict[str, Any] | None) -> User | None:
        if row is None:
            return None
        return User(
            user_id=row["user_id"],
            email=row["email"],
            name=row["name"],
            role=Role(row["role"]),
            status=UserStatus(row["status"]),
            created_at=row["created_at"],
            last_sign_in_at=row["last_sign_in_at"],
            phone=row["phone"],
            avatar_updated_at=row["avatar_updated_at"],
        )

    def get(self, user_id: str) -> User | None:
        return self._user(self._one("SELECT * FROM users WHERE user_id = %s", (user_id,)))

    def get_by_email(self, email: str) -> User | None:
        return self._user(self._one("SELECT * FROM users WHERE email = %s", (email.lower(),)))

    def add(self, user: User) -> None:
        self._run(
            "INSERT INTO users (user_id, email, name, role, status, created_at, "
            "last_sign_in_at, phone, avatar_updated_at) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (
                user.user_id,
                user.email.lower(),
                user.name,
                user.role.value,
                user.status.value,
                user.created_at,
                user.last_sign_in_at,
                user.phone,
                user.avatar_updated_at,
            ),
        )

    def update(self, user: User) -> None:
        self._run(
            "UPDATE users SET email = %s, name = %s, role = %s, status = %s, "
            "last_sign_in_at = %s, phone = %s, avatar_updated_at = %s WHERE user_id = %s",
            (
                user.email.lower(),
                user.name,
                user.role.value,
                user.status.value,
                user.last_sign_in_at,
                user.phone,
                user.avatar_updated_at,
                user.user_id,
            ),
        )

    def list_all(self) -> list[User]:
        rows = self._all("SELECT * FROM users ORDER BY email")
        return [user for row in rows if (user := self._user(row)) is not None]


class PostgresRefreshTokenRepository(_Repository):
    """Refresh-token records in the ``refresh_tokens`` table."""

    def add(self, record: RefreshTokenRecord) -> None:
        self._run(
            "INSERT INTO refresh_tokens (token_hash, user_id, family_id, family_started_at, "
            "issued_at, expires_at, revoked_at, revoked_reason, second_factor) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (
                record.token_hash,
                record.user_id,
                record.family_id,
                record.family_started_at,
                record.issued_at,
                record.expires_at,
                record.revoked_at,
                record.revoked_reason,
                record.second_factor,
            ),
        )

    def get(self, token_hash: str) -> RefreshTokenRecord | None:
        row = self._one("SELECT * FROM refresh_tokens WHERE token_hash = %s", (token_hash,))
        if row is None:
            return None
        return RefreshTokenRecord(
            token_hash=row["token_hash"],
            user_id=row["user_id"],
            family_id=row["family_id"],
            family_started_at=row["family_started_at"],
            issued_at=row["issued_at"],
            expires_at=row["expires_at"],
            revoked_at=row["revoked_at"],
            revoked_reason=row["revoked_reason"],
            second_factor=row["second_factor"],
        )

    def active_sessions(self, user_id: str, now: datetime) -> list[SessionInfo]:
        rows = self._all(
            "SELECT family_id, MIN(family_started_at) AS started_at, "
            "MAX(issued_at) AS last_active_at, MAX(expires_at) AS expires_at, "
            "bool_or(second_factor) AS second_factor FROM refresh_tokens "
            "WHERE user_id = %s AND revoked_at IS NULL AND expires_at > %s "
            "GROUP BY family_id ORDER BY last_active_at DESC",
            (user_id, now),
        )
        return [
            SessionInfo(
                session_id=row["family_id"],
                started_at=row["started_at"],
                last_active_at=row["last_active_at"],
                expires_at=row["expires_at"],
                second_factor=row["second_factor"],
            )
            for row in rows
        ]

    def _revoke_where(self, column: str, value: str, at: datetime, reason: str) -> None:
        # ``column`` is one of three fixed names below, never user input.
        self._run(
            "UPDATE refresh_tokens SET revoked_at = %s, revoked_reason = %s "  # noqa: S608
            f"WHERE {column} = %s AND revoked_at IS NULL",
            (at, reason, value),
        )

    def revoke(self, token_hash: str, at: datetime, reason: str) -> None:
        self._revoke_where("token_hash", token_hash, at, reason)

    def revoke_family(self, family_id: str, at: datetime, reason: str) -> None:
        self._revoke_where("family_id", family_id, at, reason)

    def revoke_user(self, user_id: str, at: datetime, reason: str) -> None:
        self._revoke_where("user_id", user_id, at, reason)


class PostgresEmailChallengeRepository(_Repository):
    """Email sign-in challenges in the ``email_challenges`` table."""

    @staticmethod
    def _challenge(row: dict[str, Any]) -> EmailChallenge:
        return EmailChallenge(
            challenge_id=row["challenge_id"],
            email=row["email"],
            code_hash=row["code_hash"],
            created_at=row["created_at"],
            expires_at=row["expires_at"],
            attempts=row["attempts"],
            consumed_at=row["consumed_at"],
        )

    def add(self, challenge: EmailChallenge) -> None:
        self._run(
            "INSERT INTO email_challenges (challenge_id, email, code_hash, created_at, "
            "expires_at, attempts, consumed_at) VALUES (%s, %s, %s, %s, %s, %s, %s)",
            (
                challenge.challenge_id,
                challenge.email.lower(),
                challenge.code_hash,
                challenge.created_at,
                challenge.expires_at,
                challenge.attempts,
                challenge.consumed_at,
            ),
        )

    def update(self, challenge: EmailChallenge) -> None:
        self._run(
            "UPDATE email_challenges SET attempts = %s, consumed_at = %s WHERE challenge_id = %s",
            (challenge.attempts, challenge.consumed_at, challenge.challenge_id),
        )

    def latest(self, email: str) -> EmailChallenge | None:
        row = self._one(
            "SELECT * FROM email_challenges WHERE email = %s "
            "ORDER BY created_at DESC, seq DESC LIMIT 1",
            (email.lower(),),
        )
        return None if row is None else self._challenge(row)

    def created_since(self, email: str, since: datetime) -> list[datetime]:
        rows = self._all(
            "SELECT created_at FROM email_challenges WHERE email = %s AND created_at >= %s "
            "ORDER BY created_at",
            (email.lower(), since),
        )
        return [row["created_at"] for row in rows]

    def failed_codes_since(self, email: str, since: datetime) -> FailedCodes:
        [row] = self._all(  # an aggregate always returns exactly one row
            "SELECT COALESCE(SUM(attempts), 0) AS failures, MAX(expires_at) AS last_expiry "
            "FROM email_challenges WHERE email = %s AND created_at >= %s "
            "AND consumed_at IS NULL AND attempts > 0",
            (email.lower(), since),
        )
        return FailedCodes(int(row["failures"]), row["last_expiry"])


class PostgresAuditLog(_Repository):
    """Audit events in the ``auth_events`` table."""

    def record(self, event: AuthEvent) -> None:
        self._run(
            "INSERT INTO auth_events (kind, occurred_at, user_id, actor_id, detail) "
            "VALUES (%s, %s, %s, %s, %s)",
            (event.kind, event.occurred_at, event.user_id, event.actor_id, event.detail),
        )

    def recent(self, limit: int = 100) -> list[AuthEvent]:
        rows = self._all("SELECT * FROM auth_events ORDER BY event_id DESC LIMIT %s", (limit,))
        return [
            AuthEvent(
                kind=row["kind"],
                occurred_at=row["occurred_at"],
                user_id=row["user_id"],
                actor_id=row["actor_id"],
                detail=row["detail"],
            )
            for row in rows
        ]


class PostgresAvatarRepository(_Repository):
    """Profile photos in the ``avatars`` table."""

    def get(self, user_id: str) -> Avatar | None:
        row = self._one("SELECT * FROM avatars WHERE user_id = %s", (user_id,))
        if row is None:
            return None
        return Avatar(
            content_type=row["content_type"],
            data=bytes(row["data"]),
            updated_at=row["updated_at"],
        )

    def put(self, user_id: str, avatar: Avatar) -> None:
        self._run(
            "INSERT INTO avatars (user_id, content_type, data, updated_at) "
            "VALUES (%s, %s, %s, %s) ON CONFLICT (user_id) DO UPDATE SET "
            "content_type = excluded.content_type, data = excluded.data, "
            "updated_at = excluded.updated_at",
            (user_id, avatar.content_type, avatar.data, avatar.updated_at),
        )

    def delete(self, user_id: str) -> None:
        self._run("DELETE FROM avatars WHERE user_id = %s", (user_id,))


class PostgresSecondFactorRepository(_Repository):
    """Authenticator apps and recovery codes in the ``second_factors`` table."""

    def get(self, user_id: str) -> SecondFactor | None:
        row = self._one("SELECT * FROM second_factors WHERE user_id = %s", (user_id,))
        if row is None:
            return None
        return SecondFactor(
            user_id=row["user_id"],
            secret=bytes(row["secret"]),
            created_at=row["created_at"],
            confirmed_at=row["confirmed_at"],
            last_counter=row["last_counter"],
            failures=row["failures"],
            locked_until=row["locked_until"],
            recovery_hashes=tuple(filter(None, row["recovery_hashes"].split(","))),
        )

    def put(self, factor: SecondFactor) -> None:
        self._run(
            "INSERT INTO second_factors (user_id, secret, created_at, confirmed_at, "
            "last_counter, failures, locked_until, recovery_hashes) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT (user_id) DO UPDATE SET "
            "secret = excluded.secret, created_at = excluded.created_at, "
            "confirmed_at = excluded.confirmed_at, last_counter = excluded.last_counter, "
            "failures = excluded.failures, locked_until = excluded.locked_until, "
            "recovery_hashes = excluded.recovery_hashes",
            (
                factor.user_id,
                factor.secret,
                factor.created_at,
                factor.confirmed_at,
                factor.last_counter,
                factor.failures,
                factor.locked_until,
                ",".join(factor.recovery_hashes),
            ),
        )

    def delete(self, user_id: str) -> None:
        self._run("DELETE FROM second_factors WHERE user_id = %s", (user_id,))


class PostgresAuthStore:
    """All authentication repositories in one PostgreSQL schema (``auth`` by default)."""

    def __init__(self, pool: ConnectionPool, schema: str = "auth") -> None:
        schema = checked_schema(schema)
        ensure_schema(pool, schema, _SCHEMA)
        self._users = PostgresUserRepository(pool, schema)
        self._refresh_tokens = PostgresRefreshTokenRepository(pool, schema)
        self._email_challenges = PostgresEmailChallengeRepository(pool, schema)
        self._audit = PostgresAuditLog(pool, schema)
        self._avatars = PostgresAvatarRepository(pool, schema)
        self._second_factors = PostgresSecondFactorRepository(pool, schema)

    @property
    def users(self) -> PostgresUserRepository:
        return self._users

    @property
    def refresh_tokens(self) -> PostgresRefreshTokenRepository:
        return self._refresh_tokens

    @property
    def email_challenges(self) -> PostgresEmailChallengeRepository:
        return self._email_challenges

    @property
    def audit(self) -> PostgresAuditLog:
        return self._audit

    @property
    def avatars(self) -> PostgresAvatarRepository:
        return self._avatars

    @property
    def second_factors(self) -> PostgresSecondFactorRepository:
        return self._second_factors

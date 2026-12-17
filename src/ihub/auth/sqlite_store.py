"""SQLite implementation of the authentication store, for tests and local development.

Not for production, where accounts belong in PostgreSQL (ADR-024): the factory refuses it
there unless ``IHUB_ALLOW_EPHEMERAL_AUTH`` is set. Each call opens its own connection, so
the store is safe to use from FastAPI's thread pool.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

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

_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    user_id TEXT PRIMARY KEY,
    email TEXT NOT NULL UNIQUE,
    name TEXT,
    role TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    last_sign_in_at TEXT,
    phone TEXT,
    avatar_updated_at TEXT
);
CREATE TABLE IF NOT EXISTS refresh_tokens (
    token_hash TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    family_id TEXT NOT NULL,
    family_started_at TEXT NOT NULL,
    issued_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    revoked_at TEXT,
    revoked_reason TEXT
);
CREATE INDEX IF NOT EXISTS refresh_tokens_family ON refresh_tokens (family_id);
CREATE INDEX IF NOT EXISTS refresh_tokens_user ON refresh_tokens (user_id);
CREATE TABLE IF NOT EXISTS email_challenges (
    challenge_id TEXT PRIMARY KEY,
    email TEXT NOT NULL,
    code_hash TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    attempts INTEGER NOT NULL,
    consumed_at TEXT
);
CREATE INDEX IF NOT EXISTS email_challenges_email ON email_challenges (email, created_at);
CREATE TABLE IF NOT EXISTS avatars (
    user_id TEXT PRIMARY KEY,
    content_type TEXT NOT NULL,
    data BLOB NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS second_factors (
    user_id TEXT PRIMARY KEY,
    secret BLOB NOT NULL,
    created_at TEXT NOT NULL,
    confirmed_at TEXT,
    last_counter INTEGER NOT NULL,
    failures INTEGER NOT NULL,
    locked_until TEXT,
    recovery_hashes TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS auth_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    occurred_at TEXT NOT NULL,
    user_id TEXT,
    actor_id TEXT,
    detail TEXT
);
"""


def _ts(value: datetime | None) -> str | None:
    """UTC with a fixed format, so stored times also sort correctly as text."""
    if value is None:
        return None
    return value.astimezone(UTC).isoformat(timespec="microseconds")


def _dt(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value is not None else None


def _required_dt(value: str) -> datetime:
    return datetime.fromisoformat(value)


class _Database:
    """Opens a short-lived connection per operation; commits or rolls back on exit."""

    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as con:
            con.executescript(_SCHEMA)
            # Stores created before profiles existed get the new columns.
            columns = {row["name"] for row in con.execute("PRAGMA table_info(users)")}
            for column in ("phone", "avatar_updated_at"):
                if column not in columns:
                    con.execute(f"ALTER TABLE users ADD COLUMN {column} TEXT")
            # ... and refresh tokens created before the second sign-in step (ADR-031).
            token_columns = {
                row["name"] for row in con.execute("PRAGMA table_info(refresh_tokens)")
            }
            if "second_factor" not in token_columns:
                con.execute(
                    "ALTER TABLE refresh_tokens ADD COLUMN second_factor INTEGER NOT NULL DEFAULT 0"
                )

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        con = sqlite3.connect(self.path, timeout=10)
        con.row_factory = sqlite3.Row
        try:
            with con:
                yield con
        finally:
            con.close()


class SqliteUserRepository:
    """Users in the ``users`` table."""

    def __init__(self, db: _Database) -> None:
        self._db = db

    @staticmethod
    def _row(row: sqlite3.Row | None) -> User | None:
        if row is None:
            return None
        return User(
            user_id=row["user_id"],
            email=row["email"],
            name=row["name"],
            role=Role(row["role"]),
            status=UserStatus(row["status"]),
            created_at=_required_dt(row["created_at"]),
            last_sign_in_at=_dt(row["last_sign_in_at"]),
            phone=row["phone"],
            avatar_updated_at=_dt(row["avatar_updated_at"]),
        )

    def get(self, user_id: str) -> User | None:
        with self._db.connect() as con:
            row = con.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)).fetchone()
        return self._row(row)

    def get_by_email(self, email: str) -> User | None:
        with self._db.connect() as con:
            row = con.execute("SELECT * FROM users WHERE email = ?", (email.lower(),)).fetchone()
        return self._row(row)

    def add(self, user: User) -> None:
        with self._db.connect() as con:
            con.execute(
                "INSERT INTO users (user_id, email, name, role, status, created_at, "
                "last_sign_in_at, phone, avatar_updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    user.user_id,
                    user.email.lower(),
                    user.name,
                    user.role.value,
                    user.status.value,
                    _ts(user.created_at),
                    _ts(user.last_sign_in_at),
                    user.phone,
                    _ts(user.avatar_updated_at),
                ),
            )

    def update(self, user: User) -> None:
        with self._db.connect() as con:
            con.execute(
                "UPDATE users SET email = ?, name = ?, role = ?, status = ?, last_sign_in_at = ?, "
                "phone = ?, avatar_updated_at = ? WHERE user_id = ?",
                (
                    user.email.lower(),
                    user.name,
                    user.role.value,
                    user.status.value,
                    _ts(user.last_sign_in_at),
                    user.phone,
                    _ts(user.avatar_updated_at),
                    user.user_id,
                ),
            )

    def list_all(self) -> list[User]:
        with self._db.connect() as con:
            rows = con.execute("SELECT * FROM users ORDER BY email").fetchall()
        return [user for row in rows if (user := self._row(row)) is not None]


class SqliteRefreshTokenRepository:
    """Refresh-token records in the ``refresh_tokens`` table."""

    def __init__(self, db: _Database) -> None:
        self._db = db

    def add(self, record: RefreshTokenRecord) -> None:
        with self._db.connect() as con:
            con.execute(
                "INSERT INTO refresh_tokens (token_hash, user_id, family_id, family_started_at, "
                "issued_at, expires_at, revoked_at, revoked_reason, second_factor) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    record.token_hash,
                    record.user_id,
                    record.family_id,
                    _ts(record.family_started_at),
                    _ts(record.issued_at),
                    _ts(record.expires_at),
                    _ts(record.revoked_at),
                    record.revoked_reason,
                    int(record.second_factor),
                ),
            )

    def get(self, token_hash: str) -> RefreshTokenRecord | None:
        with self._db.connect() as con:
            row = con.execute(
                "SELECT * FROM refresh_tokens WHERE token_hash = ?", (token_hash,)
            ).fetchone()
        if row is None:
            return None
        return RefreshTokenRecord(
            token_hash=row["token_hash"],
            user_id=row["user_id"],
            family_id=row["family_id"],
            family_started_at=_required_dt(row["family_started_at"]),
            issued_at=_required_dt(row["issued_at"]),
            expires_at=_required_dt(row["expires_at"]),
            revoked_at=_dt(row["revoked_at"]),
            revoked_reason=row["revoked_reason"],
            second_factor=bool(row["second_factor"]),
        )

    def active_sessions(self, user_id: str, now: datetime) -> list[SessionInfo]:
        with self._db.connect() as con:
            rows = con.execute(
                "SELECT family_id, MIN(family_started_at) AS started_at, "
                "MAX(issued_at) AS last_active_at, MAX(expires_at) AS expires_at, "
                "MAX(second_factor) AS second_factor FROM refresh_tokens "
                "WHERE user_id = ? AND revoked_at IS NULL AND expires_at > ? "
                "GROUP BY family_id ORDER BY last_active_at DESC",
                (user_id, _ts(now)),
            ).fetchall()
        return [
            SessionInfo(
                session_id=row["family_id"],
                started_at=_required_dt(row["started_at"]),
                last_active_at=_required_dt(row["last_active_at"]),
                expires_at=_required_dt(row["expires_at"]),
                second_factor=bool(row["second_factor"]),
            )
            for row in rows
        ]

    def _revoke_where(self, clause: str, value: str, at: datetime, reason: str) -> None:
        with self._db.connect() as con:
            con.execute(
                "UPDATE refresh_tokens SET revoked_at = ?, revoked_reason = ? "
                f"WHERE {clause} = ? AND revoked_at IS NULL",
                (_ts(at), reason, value),
            )

    def revoke(self, token_hash: str, at: datetime, reason: str) -> None:
        self._revoke_where("token_hash", token_hash, at, reason)

    def revoke_family(self, family_id: str, at: datetime, reason: str) -> None:
        self._revoke_where("family_id", family_id, at, reason)

    def revoke_user(self, user_id: str, at: datetime, reason: str) -> None:
        self._revoke_where("user_id", user_id, at, reason)


class SqliteEmailChallengeRepository:
    """Email sign-in challenges in the ``email_challenges`` table."""

    def __init__(self, db: _Database) -> None:
        self._db = db

    def add(self, challenge: EmailChallenge) -> None:
        with self._db.connect() as con:
            con.execute(
                "INSERT INTO email_challenges VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    challenge.challenge_id,
                    challenge.email.lower(),
                    challenge.code_hash,
                    _ts(challenge.created_at),
                    _ts(challenge.expires_at),
                    challenge.attempts,
                    _ts(challenge.consumed_at),
                ),
            )

    def update(self, challenge: EmailChallenge) -> None:
        with self._db.connect() as con:
            con.execute(
                "UPDATE email_challenges SET attempts = ?, consumed_at = ? WHERE challenge_id = ?",
                (challenge.attempts, _ts(challenge.consumed_at), challenge.challenge_id),
            )

    def latest(self, email: str) -> EmailChallenge | None:
        with self._db.connect() as con:
            row = con.execute(
                "SELECT * FROM email_challenges WHERE email = ? "
                "ORDER BY created_at DESC, rowid DESC LIMIT 1",
                (email.lower(),),
            ).fetchone()
        if row is None:
            return None
        return EmailChallenge(
            challenge_id=row["challenge_id"],
            email=row["email"],
            code_hash=row["code_hash"],
            created_at=_required_dt(row["created_at"]),
            expires_at=_required_dt(row["expires_at"]),
            attempts=row["attempts"],
            consumed_at=_dt(row["consumed_at"]),
        )

    def created_since(self, email: str, since: datetime) -> list[datetime]:
        with self._db.connect() as con:
            rows = con.execute(
                "SELECT created_at FROM email_challenges WHERE email = ? AND created_at >= ? "
                "ORDER BY created_at",
                (email.lower(), _ts(since)),
            ).fetchall()
        return [_required_dt(row["created_at"]) for row in rows]

    def failed_codes_since(self, email: str, since: datetime) -> FailedCodes:
        with self._db.connect() as con:
            row = con.execute(
                "SELECT COALESCE(SUM(attempts), 0), MAX(expires_at) FROM email_challenges "
                "WHERE email = ? AND created_at >= ? AND consumed_at IS NULL AND attempts > 0",
                (email.lower(), _ts(since)),
            ).fetchone()
        return FailedCodes(int(row[0]), _dt(row[1]))


class SqliteAuditLog:
    """Audit events in the ``auth_events`` table."""

    def __init__(self, db: _Database) -> None:
        self._db = db

    def record(self, event: AuthEvent) -> None:
        with self._db.connect() as con:
            con.execute(
                "INSERT INTO auth_events (kind, occurred_at, user_id, actor_id, detail) "
                "VALUES (?, ?, ?, ?, ?)",
                (event.kind, _ts(event.occurred_at), event.user_id, event.actor_id, event.detail),
            )

    def recent(self, limit: int = 100) -> list[AuthEvent]:
        with self._db.connect() as con:
            rows = con.execute(
                "SELECT * FROM auth_events ORDER BY event_id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [
            AuthEvent(
                kind=row["kind"],
                occurred_at=_required_dt(row["occurred_at"]),
                user_id=row["user_id"],
                actor_id=row["actor_id"],
                detail=row["detail"],
            )
            for row in rows
        ]


class SqliteAvatarRepository:
    """Profile photos in the ``avatars`` table."""

    def __init__(self, db: _Database) -> None:
        self._db = db

    def get(self, user_id: str) -> Avatar | None:
        with self._db.connect() as con:
            row = con.execute("SELECT * FROM avatars WHERE user_id = ?", (user_id,)).fetchone()
        if row is None:
            return None
        return Avatar(
            content_type=row["content_type"],
            data=bytes(row["data"]),
            updated_at=_dt(row["updated_at"]),
        )

    def put(self, user_id: str, avatar: Avatar) -> None:
        with self._db.connect() as con:
            con.execute(
                "INSERT INTO avatars VALUES (?, ?, ?, ?) ON CONFLICT (user_id) DO UPDATE SET "
                "content_type = excluded.content_type, data = excluded.data, "
                "updated_at = excluded.updated_at",
                (user_id, avatar.content_type, avatar.data, _ts(avatar.updated_at)),
            )

    def delete(self, user_id: str) -> None:
        with self._db.connect() as con:
            con.execute("DELETE FROM avatars WHERE user_id = ?", (user_id,))


class SqliteSecondFactorRepository:
    """Authenticator apps and recovery codes in the ``second_factors`` table."""

    def __init__(self, db: _Database) -> None:
        self._db = db

    def get(self, user_id: str) -> SecondFactor | None:
        with self._db.connect() as con:
            row = con.execute(
                "SELECT * FROM second_factors WHERE user_id = ?", (user_id,)
            ).fetchone()
        if row is None:
            return None
        return SecondFactor(
            user_id=row["user_id"],
            secret=bytes(row["secret"]),
            created_at=_required_dt(row["created_at"]),
            confirmed_at=_dt(row["confirmed_at"]),
            last_counter=row["last_counter"],
            failures=row["failures"],
            locked_until=_dt(row["locked_until"]),
            recovery_hashes=tuple(filter(None, row["recovery_hashes"].split(","))),
        )

    def put(self, factor: SecondFactor) -> None:
        with self._db.connect() as con:
            con.execute(
                "INSERT OR REPLACE INTO second_factors VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    factor.user_id,
                    factor.secret,
                    _ts(factor.created_at),
                    _ts(factor.confirmed_at),
                    factor.last_counter,
                    factor.failures,
                    _ts(factor.locked_until),
                    ",".join(factor.recovery_hashes),
                ),
            )

    def delete(self, user_id: str) -> None:
        with self._db.connect() as con:
            con.execute("DELETE FROM second_factors WHERE user_id = ?", (user_id,))


class SqliteAuthStore:
    """All authentication repositories over one SQLite file."""

    def __init__(self, path: Path) -> None:
        db = _Database(path)
        self._users = SqliteUserRepository(db)
        self._refresh_tokens = SqliteRefreshTokenRepository(db)
        self._email_challenges = SqliteEmailChallengeRepository(db)
        self._audit = SqliteAuditLog(db)
        self._avatars = SqliteAvatarRepository(db)
        self._second_factors = SqliteSecondFactorRepository(db)

    @property
    def users(self) -> SqliteUserRepository:
        return self._users

    @property
    def refresh_tokens(self) -> SqliteRefreshTokenRepository:
        return self._refresh_tokens

    @property
    def email_challenges(self) -> SqliteEmailChallengeRepository:
        return self._email_challenges

    @property
    def audit(self) -> SqliteAuditLog:
        return self._audit

    @property
    def avatars(self) -> SqliteAvatarRepository:
        return self._avatars

    @property
    def second_factors(self) -> SqliteSecondFactorRepository:
        return self._second_factors

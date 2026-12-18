"""Authentication use cases (ADR-010): sign in, refresh, sign out, and manage users.

Both sign-in methods prove that the caller owns an address at the allowed domain and then
share one path, :meth:`AuthService._sign_in`: register on first sign-in, refuse deactivated
accounts, apply bootstrap administrators, record an audit event and issue tokens.

A user with an authenticator app gets a :class:`SecondStepRequired` ticket instead of
tokens; :meth:`AuthService.finish_second_step` turns it and the app code into tokens
(ADR-031). Permissions in ``rbac.SECOND_FACTOR_PERMISSIONS`` need such a sign-in.
"""

from __future__ import annotations

import hmac
import secrets
import uuid
from dataclasses import dataclass, replace

from ihub.auth.config import AuthConfig, Clock
from ihub.auth.email_codes import EmailCodeService
from ihub.auth.errors import (
    AccountDeactivatedError,
    AuthError,
    ConflictError,
    IdentityRejectedError,
    InvalidRequestError,
    InvalidTokenError,
    MethodUnavailableError,
    NotFoundError,
    PermissionDeniedError,
)
from ihub.auth.google import GoogleOAuthClient
from ihub.auth.models import (
    AuthEvent,
    Avatar,
    Principal,
    SessionInfo,
    SignInMethod,
    User,
    UserStatus,
)
from ihub.auth.notices import AccountNotices
from ihub.auth.profile import AVATAR_TYPE, clean_name, clean_phone, reencode_avatar
from ihub.auth.rbac import (
    DEFAULT_ROLE,
    SECOND_FACTOR_PERMISSIONS,
    Permission,
    Role,
    needs_second_factor,
)
from ihub.auth.second_factor import Enrolment, SecondFactorService
from ihub.auth.store import AuthStore
from ihub.auth.tokens import (
    REVOKED_BY_USER,
    ROLE_CHANGED,
    SECOND_FACTOR_CHANGED,
    USER_DEACTIVATED,
    IssuedRefreshToken,
    RefreshTokenReuseError,
    TokenService,
    pkce_pair,
)

DEFAULT_NEXT_PATH = "/overview"
# Characters below space, and DEL, are control characters: never part of a return path.
FIRST_PRINTABLE = 0x20
DELETE = 0x7F


def safe_next_path(value: str | None) -> str:
    """A same-site path to return to after sign-in; anything else becomes the overview.

    Rejects absolute and protocol-relative URLs, backslashes and control characters, so the
    sign-in flow cannot be used as an open redirect.
    """
    if (
        not value
        or not value.startswith("/")
        or value.startswith("//")
        or "\\" in value
        or any(ord(char) < FIRST_PRINTABLE or ord(char) == DELETE for char in value)
    ):
        return DEFAULT_NEXT_PATH
    return value


@dataclass(frozen=True)
class SignInResult:
    """Tokens for a signed-in user. The refresh token exists in clear only here."""

    user: User
    access_token: str
    access_expires_in: int
    refresh_token: str
    refresh_expires_in: int
    next_path: str = DEFAULT_NEXT_PATH


@dataclass(frozen=True)
class SecondStepRequired:
    """The first step passed; the app code is needed next (ADR-031)."""

    ticket: str
    expires_in: int
    next_path: str = DEFAULT_NEXT_PATH


@dataclass(frozen=True)
class SecondFactorStatus:
    """Whether the user has an authenticator app, and how many recovery codes are left."""

    enrolled: bool
    recovery_codes_left: int
    required_for_role: bool


SignInOutcome = SignInResult | SecondStepRequired


@dataclass(frozen=True)
class GoogleSignInStart:
    """Where to send the browser, and the signed flow state to keep until the callback."""

    authorization_url: str
    flow: str
    flow_expires_in: int


@dataclass(frozen=True)
class EmailCodeSent:
    """How long the code lasts and when another may be requested (seconds)."""

    expires_in: int
    resend_after: int


class AuthService:
    """The only entry point the API routes use."""

    def __init__(
        self,
        config: AuthConfig,
        store: AuthStore,
        *,
        tokens: TokenService,
        email_codes: EmailCodeService,
        google: GoogleOAuthClient | None,
        clock: Clock,
        second_factors: SecondFactorService | None = None,
        notices: AccountNotices | None = None,
    ) -> None:
        self._config = config
        self._store = store
        self._tokens = tokens
        self._email_codes = email_codes
        self._google = google
        self._clock = clock
        self._factors = second_factors or SecondFactorService(config, store.second_factors, clock)
        self._notices = notices or AccountNotices(None, "", config.public_url)

    @property
    def allowed_domain(self) -> str:
        """The email domain allowed to sign in (``*`` for any)."""
        return self._config.allowed_domain

    @property
    def methods(self) -> dict[str, bool]:
        """Which sign-in methods are set up here (for the sign-in screen)."""
        return {"google": self._google is not None, "email_code": self._email_codes.available}

    # Google ----------------------------------------------------------------------------

    def start_google(self, next_path: str | None = None) -> GoogleSignInStart:
        """Begin Google sign-in: the address to send the browser to and the signed flow."""
        google = self._require_google()
        state = secrets.token_urlsafe(24)
        nonce = secrets.token_urlsafe(24)
        verifier, challenge = pkce_pair()
        flow = self._tokens.sign_flow(
            {
                "state": state,
                "nonce": nonce,
                "verifier": verifier,
                "next": safe_next_path(next_path),
            }
        )
        return GoogleSignInStart(
            authorization_url=google.authorization_url(
                state=state, nonce=nonce, code_challenge=challenge
            ),
            flow=flow,
            flow_expires_in=self._tokens.flow_ttl_seconds,
        )

    def finish_google(self, *, code: str, state: str, flow: str) -> SignInOutcome:
        """Finish Google sign-in: tokens, or the ticket for the second step."""
        google = self._require_google()
        data = self._tokens.read_flow(flow)
        expected_state = str(data.get("state", ""))
        if not expected_state or not hmac.compare_digest(expected_state, state):
            raise InvalidRequestError(
                "This sign-in attempt does not match. Start again.", reason="state_mismatch"
            )
        try:
            identity = google.exchange_code(
                code=code, code_verifier=str(data["verifier"]), nonce=str(data["nonce"])
            )
        except IdentityRejectedError as exc:
            self._audit("sign_in_refused", detail=f"google:{exc.reason}")
            raise
        return self._sign_in(
            identity.email,
            identity.name,
            SignInMethod.GOOGLE,
            next_path=safe_next_path(str(data.get("next", ""))),
        )

    # Email code ------------------------------------------------------------------------

    def request_email_code(self, email: str) -> EmailCodeSent:
        """Email a one-time sign-in code to ``email``."""
        address = self._config.normalise_email(email)
        self._email_codes.send_code(address)
        return EmailCodeSent(
            expires_in=self._email_codes.code_ttl_seconds,
            resend_after=self._email_codes.resend_after_seconds,
        )

    def finish_email_code(self, *, email: str, code: str) -> SignInOutcome:
        """Check an emailed code: tokens, or the ticket for the second step."""
        address = self._config.normalise_email(email)
        self._email_codes.check_code(address, code)
        return self._sign_in(address, None, SignInMethod.EMAIL_CODE)

    # Second step (ADR-031) -------------------------------------------------------------

    def finish_second_step(self, *, ticket: str, code: str) -> SignInResult:
        """Finish a sign-in with the authenticator app's code or a recovery code."""
        step = self._tokens.read_step(ticket)
        user = self._store.users.get(step.user_id)
        if user is None or not user.is_active:
            raise InvalidTokenError()
        try:
            kind = self._factors.check(user.user_id, code)
        except AuthError as exc:
            self._audit("second_step_refused", user_id=user.user_id, detail=exc.reason)
            raise
        self._audit("sign_in", user_id=user.user_id, detail=f"{step.method}+{kind}")
        if kind == "recovery":
            left = self._factors.recovery_codes_left(user.user_id)
            self._audit("recovery_code_used", user_id=user.user_id, detail=f"{left} left")
        result = self._start(user, step.method, second_factor=True)
        return replace(result, next_path=safe_next_path(step.next_path))

    def needs_second_factor(self, principal: Principal, permission: Permission) -> bool:
        """True when ``permission`` needs a sign-in with the second step this one lacks."""
        return (
            self._config.require_second_factor
            and permission in SECOND_FACTOR_PERMISSIONS
            and not principal.second_factor
        )

    def second_factor_status(self, principal: Principal) -> SecondFactorStatus:
        """Whether the caller has set up two-step sign-in, and whether their role needs it."""
        user = self.current_user(principal)
        return SecondFactorStatus(
            enrolled=self._factors.is_enrolled(user.user_id),
            recovery_codes_left=self._factors.recovery_codes_left(user.user_id),
            required_for_role=self._config.require_second_factor and needs_second_factor(user.role),
        )

    def begin_second_factor(self, principal: Principal) -> Enrolment:
        """Start setting up an authenticator app: a new secret and its QR code."""
        user = self.current_user(principal)
        return self._factors.begin(user.user_id, user.email)

    def confirm_second_factor(
        self, principal: Principal, code: str
    ) -> tuple[SignInResult, list[str]]:
        """Turn the app on with its first code.

        Every earlier sign-in ends (none passed the second step), and this browser gets a
        new one that did.
        """
        user = self.current_user(principal)
        codes = self._factors.confirm(user.user_id, code)
        self._tokens.revoke_user(user.user_id, SECOND_FACTOR_CHANGED)
        self._audit("second_factor_enabled", user_id=user.user_id, actor_id=user.user_id)
        self._notices.second_factor_changed(user.email, enabled=True, by_admin=False)
        return self._start(user, "second_factor_setup", second_factor=True, notify=False), codes

    def remove_second_factor(self, principal: Principal, code: str) -> None:
        """Remove your own app after one last code; every sign-in ends."""
        user = self.current_user(principal)
        self._factors.check(user.user_id, code)
        self._drop_second_factor(user, actor=user)

    def reset_second_factor(self, actor: Principal, user_id: str) -> User:
        """An administrator removes someone's app (lost phone and no recovery codes)."""
        current_actor = self._admin(actor)
        user = self._store.users.get(user_id)
        if user is None:
            raise NotFoundError("No such user.")
        self._drop_second_factor(user, actor=current_actor)
        return user

    # Sessions (ADR-031) ----------------------------------------------------------------

    def list_sessions(self, principal: Principal) -> list[SessionInfo]:
        """The caller's signed-in sessions that have not ended."""
        user = self.current_user(principal)
        return self._store.refresh_tokens.active_sessions(user.user_id, self._clock())

    def revoke_session(self, principal: Principal, session_id: str) -> None:
        """Sign out one of your own sessions."""
        sessions = {item.session_id for item in self.list_sessions(principal)}
        if session_id not in sessions:
            raise NotFoundError("No such session.")
        self._tokens.revoke_family(session_id, REVOKED_BY_USER)
        self._audit("session_revoked", user_id=principal.user_id, actor_id=principal.user_id)

    def revoke_other_sessions(self, principal: Principal) -> int:
        """Sign out every session except this one; returns how many ended."""
        others = [
            item.session_id
            for item in self.list_sessions(principal)
            if item.session_id != principal.session_id
        ]
        for session_id in others:
            self._tokens.revoke_family(session_id, REVOKED_BY_USER)
        if others:
            self._audit(
                "session_revoked",
                user_id=principal.user_id,
                actor_id=principal.user_id,
                detail=f"{len(others)} other sessions",
            )
        return len(others)

    # Session ---------------------------------------------------------------------------

    def refresh(self, refresh_token: str) -> SignInResult:
        """Swap a refresh token for new tokens (the old one is spent)."""
        try:
            record = self._tokens.check_refresh(refresh_token)
        except RefreshTokenReuseError as exc:
            self._audit("refresh_token_reuse", user_id=exc.user_id, detail="family revoked")
            raise
        user = self._store.users.get(record.user_id)
        if user is None or not user.is_active:
            self._tokens.revoke_family(record.family_id, USER_DEACTIVATED)
            raise InvalidTokenError()
        issued = self._tokens.rotate(record)
        return self._result(user, issued)

    def sign_out(self, refresh_token: str) -> None:
        """End the session the refresh token belongs to."""
        record = self._tokens.end_session(refresh_token)
        if record is not None:
            self._audit("sign_out", user_id=record.user_id)

    def principal(self, access_token: str) -> Principal:
        """The caller behind ``access_token``.

        A sign-in without the second step does not get the permissions that need it
        (ADR-031), so no service can grant them by checking the role alone (ADR-032).
        """
        principal = self._tokens.verify_access_token(access_token)
        if not self._config.require_second_factor or principal.second_factor:
            return principal
        return replace(principal, withheld=SECOND_FACTOR_PERMISSIONS)

    def current_user(self, principal: Principal) -> User:
        """The caller's account as stored now; an invalid token if it is gone or disabled."""
        user = self._store.users.get(principal.user_id)
        if user is None or not user.is_active:
            raise InvalidTokenError()
        return user

    # Own account ---------------------------------------------------------------------

    def update_profile(
        self, principal: Principal, *, name: str | None = None, phone: str | None = None
    ) -> User:
        """Change your own display name and phone (None leaves a field unchanged)."""
        user = self.current_user(principal)
        updated = replace(
            user,
            name=clean_name(name) if name is not None else user.name,
            phone=clean_phone(phone) if phone is not None else user.phone,
        )
        if updated != user:
            self._store.users.update(updated)
            self._audit("profile_updated", user_id=user.user_id, actor_id=user.user_id)
        return updated

    def set_avatar(self, principal: Principal, data: bytes) -> User:
        """Store your profile photo (PNG, JPEG or WebP, at most 2 MB), drawn again as WebP."""
        user = self.current_user(principal)
        clean = reencode_avatar(data)
        now = self._clock()
        self._store.avatars.put(
            user.user_id, Avatar(content_type=AVATAR_TYPE, data=clean, updated_at=now)
        )
        updated = replace(user, avatar_updated_at=now)
        self._store.users.update(updated)
        return updated

    def remove_avatar(self, principal: Principal) -> User:
        """Delete your profile photo."""
        user = self.current_user(principal)
        self._store.avatars.delete(user.user_id)
        updated = replace(user, avatar_updated_at=None)
        self._store.users.update(updated)
        return updated

    def avatar(self, principal: Principal) -> Avatar:
        """Your profile photo.

        A photo stored before photos were drawn again (ADR-033) is drawn again the first time it
        is asked for; one that cannot be is deleted rather than served.
        """
        user = self.current_user(principal)
        avatar = self._store.avatars.get(user.user_id)
        if avatar is None:
            raise NotFoundError("No profile photo.")
        if avatar.content_type == AVATAR_TYPE:
            return avatar
        try:
            clean = replace(avatar, content_type=AVATAR_TYPE, data=reencode_avatar(avatar.data))
        except InvalidRequestError:
            self._store.avatars.delete(user.user_id)
            self._store.users.update(replace(user, avatar_updated_at=None))
            raise NotFoundError("No profile photo.") from None
        self._store.avatars.put(user.user_id, clean)
        return clean

    def request_email_change(self, principal: Principal, new_email: str) -> EmailCodeSent:
        """Send a code to the new address; the change happens only when it is confirmed."""
        user = self.current_user(principal)
        address = self._config.normalise_email(new_email)
        self._check_email_free(user, address)
        self._email_codes.send_code(address)
        return EmailCodeSent(
            expires_in=self._email_codes.code_ttl_seconds,
            resend_after=self._email_codes.resend_after_seconds,
        )

    def confirm_email_change(self, principal: Principal, *, new_email: str, code: str) -> User:
        """Switch to the new address once its code is right (proves the user owns it)."""
        user = self.current_user(principal)
        address = self._config.normalise_email(new_email)
        self._check_email_free(user, address)
        self._email_codes.check_code(address, code)
        updated = replace(user, email=address)
        self._store.users.update(updated)
        self._audit("email_changed", user_id=user.user_id, actor_id=user.user_id)
        return updated

    def _check_email_free(self, user: User, address: str) -> None:
        if address == user.email:
            raise ConflictError("That is already your email address.")
        owner = self._store.users.get_by_email(address)
        if owner is not None and owner.user_id != user.user_id:
            raise ConflictError("Another account already uses that email address.")

    # Administration --------------------------------------------------------------------

    def list_users(self) -> list[User]:
        """Every account (administration)."""
        return self._store.users.list_all()

    def find_user(self, user_id: str) -> User | None:
        """The account with ``user_id``, if there is one."""
        return self._store.users.get(user_id)

    def recent_events(self, limit: int = 100) -> list[AuthEvent]:
        """The newest sign-in and administration events, newest first."""
        return self._store.audit.recent(limit)

    def update_user(
        self,
        actor: Principal,
        user_id: str,
        *,
        role: Role | None = None,
        status: UserStatus | None = None,
    ) -> User:
        """Change a user's role or status.

        The actor's role is re-read from the store, so a demoted administrator's unexpired
        access token cannot change anyone. Administrators cannot demote or deactivate
        themselves, so the acting administrator always remains: at least one active
        administrator exists after every change.
        """
        current_actor = self._admin(actor)
        user = self._store.users.get(user_id)
        if user is None:
            raise NotFoundError("No such user.")
        updated = replace(user, role=role or user.role, status=status or user.status)
        if updated == user:
            return user
        stays_admin = updated.role is Role.ADMIN and updated.is_active
        if user.user_id == current_actor.user_id and not stays_admin:
            raise ConflictError(
                "You cannot remove your own administrator access. Ask another administrator."
            )
        self._store.users.update(updated)
        if updated.role is not user.role:
            self._role_changed(user, updated, current_actor)
        if updated.status is not user.status:
            self._audit(
                "status_changed",
                user_id=user.user_id,
                actor_id=current_actor.user_id,
                detail=f"{user.status.value}->{updated.status.value}",
            )
            if not updated.is_active:
                self._tokens.revoke_user(user.user_id, USER_DEACTIVATED)
        return updated

    # Internals -------------------------------------------------------------------------

    def _admin(self, actor: Principal) -> User:
        """The acting administrator as stored now (a demoted admin's token is not enough)."""
        current_actor = self._store.users.get(actor.user_id)
        if current_actor is None or not current_actor.is_active:
            raise InvalidTokenError()
        if Permission.USERS_MANAGE not in current_actor.permissions:
            raise PermissionDeniedError("Your role does not allow this.", reason="users:manage")
        return current_actor

    def _role_changed(self, user: User, updated: User, actor: User) -> None:
        """Audit it, sign the user out everywhere, and tell them and every administrator."""
        change = f"{user.role.value}->{updated.role.value}"
        self._audit("role_changed", user_id=user.user_id, actor_id=actor.user_id, detail=change)
        self._tokens.revoke_user(user.user_id, ROLE_CHANGED)
        admins = [
            item.email
            for item in self._store.users.list_all()
            if item.is_active and Permission.USERS_MANAGE in item.permissions
        ]
        self._notices.role_changed(
            [*admins, user.email],
            account=user.email,
            old=user.role.value,
            new=updated.role.value,
            actor=actor.email,
        )

    def _drop_second_factor(self, user: User, *, actor: User) -> None:
        if not self._factors.remove(user.user_id):
            raise NotFoundError("Two-step sign-in is not set up for this account.")
        self._tokens.revoke_user(user.user_id, SECOND_FACTOR_CHANGED)
        by_admin = actor.user_id != user.user_id
        self._audit("second_factor_removed", user_id=user.user_id, actor_id=actor.user_id)
        self._notices.second_factor_changed(user.email, enabled=False, by_admin=by_admin)

    def _require_google(self) -> GoogleOAuthClient:
        if self._google is None:
            raise MethodUnavailableError("Sign-in with Google is not available yet.")
        return self._google

    def _sign_in(
        self,
        email: str,
        name: str | None,
        method: SignInMethod,
        *,
        next_path: str = DEFAULT_NEXT_PATH,
    ) -> SignInOutcome:
        address = self._config.normalise_email(email)
        now = self._clock()
        bootstrap_admin = address in self._config.bootstrap_admins
        user = self._store.users.get_by_email(address)
        if user is None:
            user = User(
                user_id=uuid.uuid4().hex,
                email=address,
                name=name,
                role=Role.ADMIN if bootstrap_admin else DEFAULT_ROLE,
                status=UserStatus.ACTIVE,
                created_at=now,
                last_sign_in_at=now,
            )
            self._store.users.add(user)
            self._audit("user_registered", user_id=user.user_id, detail=method.value)
        else:
            if not user.is_active:
                self._audit("sign_in_refused", user_id=user.user_id, detail="deactivated")
                raise AccountDeactivatedError(
                    "Your account has been deactivated. Contact an administrator."
                )
            user = replace(
                user,
                name=user.name or name,
                role=Role.ADMIN if bootstrap_admin else user.role,
                last_sign_in_at=now,
            )
            self._store.users.update(user)
        if self._factors.is_enrolled(user.user_id):
            self._audit("sign_in_first_step", user_id=user.user_id, detail=method.value)
            return SecondStepRequired(
                ticket=self._tokens.sign_step(user.user_id, next_path, method.value),
                expires_in=self._tokens.step_ttl_seconds,
                next_path=next_path,
            )
        self._audit("sign_in", user_id=user.user_id, detail=method.value)
        return replace(self._start(user, method.value, second_factor=False), next_path=next_path)

    def _start(
        self, user: User, method: str, *, second_factor: bool, notify: bool = True
    ) -> SignInResult:
        """A new sign-in (refresh-token family); holders of sensitive roles are told of it."""
        issued = self._tokens.start_session(user.user_id, second_factor=second_factor)
        if notify and needs_second_factor(user.role):
            self._notices.new_sign_in(user.email, self._clock(), method, second_factor)
        return self._result(user, issued)

    def _result(self, user: User, issued: IssuedRefreshToken) -> SignInResult:
        now = self._clock()
        return SignInResult(
            user=user,
            access_token=self._tokens.access_token(user, issued.record),
            access_expires_in=self._tokens.access_ttl_seconds,
            refresh_token=issued.token,
            refresh_expires_in=max(0, int((issued.expires_at - now).total_seconds())),
        )

    def _audit(
        self,
        kind: str,
        *,
        user_id: str | None = None,
        actor_id: str | None = None,
        detail: str | None = None,
    ) -> None:
        self._store.audit.record(
            AuthEvent(
                kind=kind,
                occurred_at=self._clock(),
                user_id=user_id,
                actor_id=actor_id,
                detail=detail,
            )
        )

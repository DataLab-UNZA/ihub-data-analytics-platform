"""FastAPI layer for authentication (ADR-010): dependencies and routes.

- ``current_principal`` reads ``Authorization: Bearer <access token>`` (401 without one).
- ``require(permission)`` adds the RBAC check (403 when the role lacks the permission, or
  when the permission needs two-step sign-in and this sign-in did not pass it, ADR-031).
- ``/api/auth/*``: sign in with Google or an email code (then the app code, when set up),
  refresh, sign out, who am I, two-step set-up and the list of signed-in sessions.
  Sign-in and refresh routes carry the app's rate limits (:mod:`ihub.security.policies`).
- ``/api/admin/*``: users, roles and audit events, for holders of ``users:manage``.

Token responses are marked ``Cache-Control: no-store``. The routes are only reachable
through the Next.js server (the API is a private sidecar), never from a browser directly.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response, Security, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

from ihub.auth.errors import InvalidRequestError, NotAuthenticatedError, PermissionDeniedError
from ihub.auth.models import AuthEvent, Principal, SessionInfo, User, UserStatus
from ihub.auth.profile import MAX_AVATAR_BYTES
from ihub.auth.rbac import ROLE_PERMISSIONS, Permission, Role
from ihub.auth.service import (
    AuthService,
    SecondFactorStatus,
    SecondStepRequired,
    SignInOutcome,
    SignInResult,
)
from ihub.security.policies import SIGN_IN_FINISH, SIGN_IN_START, TOKEN_REFRESH, rate_limit

AuthServiceProvider = Callable[[], AuthService]

_bearer = HTTPBearer(auto_error=False, description="Access token from /api/auth/*")


# Dependencies --------------------------------------------------------------------------


def get_auth_service(request: Request) -> AuthService:
    """The service, built on first use (raises AuthNotConfiguredError, a 503, if it cannot)."""
    provider: AuthServiceProvider = request.app.state.auth_service
    return provider()


AuthServiceDep = Annotated[AuthService, Depends(get_auth_service)]


def current_principal(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    service: AuthServiceDep,
) -> Principal:
    """The caller behind a valid bearer access token."""
    if credentials is None:
        raise NotAuthenticatedError()
    return service.principal(credentials.credentials)


PrincipalDep = Annotated[Principal, Depends(current_principal)]


def require(permission: Permission) -> Callable[..., Principal]:
    """A dependency that admits only callers whose role grants ``permission``.

    The permission is declared as the route's security scope, so the OpenAPI document lists
    what each route needs, and the route audit test reads it from there (ADR-032).
    """

    # A default rather than Annotated: the scope is only known here, and annotations are
    # strings (PEP 563) that FastAPI resolves in the module, where ``permission`` is unknown.
    def dependency(
        service: AuthServiceDep,
        principal: Principal = Security(current_principal, scopes=[permission.value]),
    ) -> Principal:
        if not principal.role_grants(permission):
            raise PermissionDeniedError("Your role does not allow this.", reason=permission.value)
        _check_second_factor(service, principal, permission)
        return principal

    dependency.__name__ = f"require_{permission.name.lower()}"
    return dependency


class DataAccess:
    """What the caller may read, checked per dataset rather than per route (ADR-037).

    Explore serves datasets from several modules under one set of routes; each dataset names
    the permission it needs, and the route asks this object. ``None`` for the principal means
    sign-in is off (development), where everything is allowed.
    """

    def __init__(
        self, service: AuthService | None = None, principal: Principal | None = None
    ) -> None:
        self._service = service
        self._principal = principal

    def allows(self, permission: str) -> bool:
        """Whether the caller may read data guarded by ``permission`` (second step included)."""
        if self._service is None or self._principal is None:
            return True
        granted = Permission(permission)
        if not self._principal.role_grants(granted):
            return False
        return not self._service.needs_second_factor(self._principal, granted)

    def check(self, permission: str) -> None:
        """Raise the same 403 as :func:`require` when the caller may not read the data."""
        if self._service is None or self._principal is None:
            return
        granted = Permission(permission)
        if not self._principal.role_grants(granted):
            raise PermissionDeniedError("Your role does not allow this.", reason=granted.value)
        _check_second_factor(self._service, self._principal, granted)


OPEN_ACCESS = DataAccess()
"""Everything allowed: used when sign-in is off."""


def data_access(service: AuthServiceDep, principal: PrincipalDep) -> DataAccess:
    """A dependency giving the caller's :class:`DataAccess`."""
    return DataAccess(service, principal)


# The OAuth 2 token type of every access token the API issues (RFC 6750).
BEARER = "bearer"
SECOND_FACTOR_REASON = "second_factor_required"
"""Sent as the ``X-iHub-Reason`` header, so the web app can offer the set-up page."""
SECOND_FACTOR_MESSAGE = (
    "This needs two-step sign-in. Set it up under My account, then sign in again."
)


def _check_second_factor(
    service: AuthService, principal: Principal, permission: Permission
) -> None:
    if service.needs_second_factor(principal, permission):
        raise PermissionDeniedError(
            SECOND_FACTOR_MESSAGE,
            reason=SECOND_FACTOR_REASON,
            headers={"X-iHub-Reason": SECOND_FACTOR_REASON},
        )


def current_admin(
    principal: Annotated[
        Principal, Security(current_principal, scopes=[Permission.USERS_MANAGE.value])
    ],
    service: AuthServiceDep,
) -> Principal:
    """The caller, who must hold ``users:manage`` according to the store, not just the token.

    Administration re-reads the role, so demoting an administrator takes effect at once
    rather than when their access token expires.
    """
    user = service.current_user(principal)
    if Permission.USERS_MANAGE not in user.permissions:
        raise PermissionDeniedError("Your role does not allow this.", reason="users:manage")
    _check_second_factor(service, principal, Permission.USERS_MANAGE)
    # The role as stored now; the second step has been checked, so nothing is withheld.
    return replace(principal, user_id=user.user_id, email=user.email, role=user.role)


AdminDep = Annotated[Principal, Depends(current_admin)]


# Request and response bodies ------------------------------------------------------------


class GoogleStartIn(BaseModel):
    """Where to go after signing in with Google."""

    next: str | None = Field(default=None, max_length=512)


class GoogleStartOut(BaseModel):
    """Google's sign-in address and the signed flow to send back."""

    authorization_url: str
    flow: str
    flow_expires_in: int


class GoogleCallbackIn(BaseModel):
    """What Google sent back to the callback page."""

    code: str = Field(min_length=1, max_length=2048)
    state: str = Field(min_length=1, max_length=256)
    flow: str = Field(min_length=1, max_length=4096)


class EmailCodeRequestIn(BaseModel):
    """The address to email a sign-in code to."""

    email: str = Field(min_length=3, max_length=254)


class EmailCodeSentOut(BaseModel):
    """That a code was sent, and how long it is valid."""

    expires_in: int
    resend_after: int


class EmailCodeVerifyIn(BaseModel):
    """An address and the code emailed to it."""

    email: str = Field(min_length=3, max_length=254)
    code: str = Field(min_length=1, max_length=16)


class RefreshIn(BaseModel):
    """A refresh token to swap or end."""

    refresh_token: str = Field(min_length=1, max_length=256)


class UserOut(BaseModel):
    """A user account as the web app shows it."""

    id: str
    email: str
    name: str | None
    role: Role
    status: UserStatus
    permissions: list[Permission]
    created_at: datetime
    last_sign_in_at: datetime | None
    phone: str | None = None
    avatar_updated_at: datetime | None = None

    @classmethod
    def of(cls, user: User) -> UserOut:
        """The account as sent to the web app."""
        return cls(
            id=user.user_id,
            email=user.email,
            name=user.name,
            role=user.role,
            status=user.status,
            permissions=sorted(user.permissions),
            created_at=user.created_at,
            last_sign_in_at=user.last_sign_in_at,
            phone=user.phone,
            avatar_updated_at=user.avatar_updated_at,
        )


class ProfileIn(BaseModel):
    """Changes to your own name and phone."""

    name: str | None = Field(default=None, max_length=200)
    phone: str | None = Field(default=None, max_length=40)


class EmailChangeIn(BaseModel):
    """A new address for your account."""

    email: str = Field(min_length=3, max_length=254)


class EmailChangeVerifyIn(BaseModel):
    """The new address and the code emailed to it."""

    email: str = Field(min_length=3, max_length=254)
    code: str = Field(min_length=1, max_length=16)


class TokenOut(BaseModel):
    """The tokens of a sign-in, and who signed in."""

    token_type: str = BEARER
    access_token: str
    expires_in: int
    refresh_token: str
    refresh_expires_in: int
    next: str
    user: UserOut

    @classmethod
    def of(cls, result: SignInResult) -> TokenOut:
        """The tokens of a finished sign-in."""
        return cls(
            access_token=result.access_token,
            expires_in=result.access_expires_in,
            refresh_token=result.refresh_token,
            refresh_expires_in=result.refresh_expires_in,
            next=result.next_path,
            user=UserOut.of(result.user),
        )


class SecondStepOut(BaseModel):
    """The first step passed; send ``ticket`` with the app code to /second-step."""

    second_step_required: bool = True
    ticket: str
    expires_in: int
    next: str


def sign_in_out(outcome: SignInOutcome) -> TokenOut | SecondStepOut:
    """The response for a sign-in: tokens, or the ticket for the second step."""
    if isinstance(outcome, SecondStepRequired):
        return SecondStepOut(
            ticket=outcome.ticket, expires_in=outcome.expires_in, next=outcome.next_path
        )
    return TokenOut.of(outcome)


class SecondStepIn(BaseModel):
    """The ticket from the first step and an authenticator or recovery code."""

    ticket: str = Field(min_length=1, max_length=2048)
    code: str = Field(min_length=1, max_length=32)


class SecondFactorStatusOut(BaseModel):
    """Whether two-step sign-in is set up and needed."""

    enrolled: bool
    recovery_codes_left: int
    required_for_role: bool
    this_session: bool

    @classmethod
    def of(cls, status_: SecondFactorStatus, principal: Principal) -> SecondFactorStatusOut:
        """The status as sent to the web app."""
        return cls(
            enrolled=status_.enrolled,
            recovery_codes_left=status_.recovery_codes_left,
            required_for_role=status_.required_for_role,
            this_session=principal.second_factor,
        )


class EnrolmentOut(BaseModel):
    """A new authenticator secret, as text and as a QR code."""

    secret: str
    uri: str
    qr_svg: str


class SecondFactorConfirmOut(BaseModel):
    """New tokens and the one-time recovery codes, shown once."""

    tokens: TokenOut
    recovery_codes: list[str]


class CodeIn(BaseModel):
    """An authenticator or recovery code."""

    code: str = Field(min_length=1, max_length=32)


class SessionOut(BaseModel):
    """One signed-in session of the caller."""

    id: str
    started_at: datetime
    last_active_at: datetime
    expires_at: datetime
    second_factor: bool
    current: bool

    @classmethod
    def of(cls, session: SessionInfo, principal: Principal) -> SessionOut:
        """The session as sent to the web app; ``current`` marks this one."""
        return cls(
            id=session.session_id,
            started_at=session.started_at,
            last_active_at=session.last_active_at,
            expires_at=session.expires_at,
            second_factor=session.second_factor,
            current=session.session_id == principal.session_id,
        )


class MethodsOut(BaseModel):
    """The sign-in methods this deployment offers."""

    google: bool
    email_code: bool
    allowed_domain: str


class UserUpdateIn(BaseModel):
    """An administrator's change to an account: role or status."""

    role: Role | None = None
    status: UserStatus | None = None


class RoleOut(BaseModel):
    """A role and the permissions it grants."""

    role: Role
    permissions: list[Permission]


class AuditEventOut(BaseModel):
    """One sign-in or administration event."""

    kind: str
    occurred_at: datetime
    user_id: str | None
    actor_id: str | None
    detail: str | None

    @classmethod
    def of(cls, event: AuthEvent) -> AuditEventOut:
        """The event as sent to the web app."""
        return cls(
            kind=event.kind,
            occurred_at=event.occurred_at,
            user_id=event.user_id,
            actor_id=event.actor_id,
            detail=event.detail,
        )


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"


# Routes ---------------------------------------------------------------------------------


def build_auth_router() -> APIRouter:
    """Sign-in, token and identity routes under ``/api/auth``."""
    router = APIRouter(prefix="/api/auth", tags=["auth"])

    @router.get("/methods")
    def methods(service: AuthServiceDep) -> MethodsOut:
        """Which sign-in methods are available, for the sign-in screen."""
        return MethodsOut(**service.methods, allowed_domain=service.allowed_domain)

    @router.post("/google/start", dependencies=[Depends(rate_limit(*SIGN_IN_START))])
    def google_start(
        body: GoogleStartIn, service: AuthServiceDep, response: Response
    ) -> GoogleStartOut:
        """Begin Google sign-in: where to send the browser, and the flow state to keep."""
        _no_store(response)
        start = service.start_google(body.next)
        return GoogleStartOut(
            authorization_url=start.authorization_url,
            flow=start.flow,
            flow_expires_in=start.flow_expires_in,
        )

    @router.post("/google/callback", dependencies=[Depends(rate_limit(*SIGN_IN_FINISH))])
    def google_callback(
        body: GoogleCallbackIn, service: AuthServiceDep, response: Response
    ) -> TokenOut | SecondStepOut:
        """Finish Google sign-in with the code and state Google returned."""
        _no_store(response)
        return sign_in_out(service.finish_google(code=body.code, state=body.state, flow=body.flow))

    @router.post(
        "/email/request",
        status_code=status.HTTP_202_ACCEPTED,
        dependencies=[Depends(rate_limit(*SIGN_IN_START))],
    )
    def email_request(body: EmailCodeRequestIn, service: AuthServiceDep) -> EmailCodeSentOut:
        """Send a one-time sign-in code to a UNZA email address."""
        sent = service.request_email_code(body.email)
        return EmailCodeSentOut(expires_in=sent.expires_in, resend_after=sent.resend_after)

    @router.post("/email/verify", dependencies=[Depends(rate_limit(*SIGN_IN_FINISH))])
    def email_verify(
        body: EmailCodeVerifyIn, service: AuthServiceDep, response: Response
    ) -> TokenOut | SecondStepOut:
        """Sign in with the emailed code (then the app code, when two-step is set up)."""
        _no_store(response)
        return sign_in_out(service.finish_email_code(email=body.email, code=body.code))

    @router.post("/refresh", dependencies=[Depends(rate_limit(*TOKEN_REFRESH))])
    def refresh(body: RefreshIn, service: AuthServiceDep, response: Response) -> TokenOut:
        """Swap a refresh token for a new token pair (the old refresh token is rotated)."""
        _no_store(response)
        return TokenOut.of(service.refresh(body.refresh_token))

    @router.post("/sign-out", status_code=status.HTTP_204_NO_CONTENT)
    def sign_out(body: RefreshIn, service: AuthServiceDep) -> None:
        """End the session the refresh token belongs to. Always succeeds."""
        service.sign_out(body.refresh_token)

    _add_profile_routes(router)
    _add_second_factor_routes(router)
    _add_session_routes(router)
    return router


async def _read_avatar(request: Request) -> bytes:
    """The uploaded photo, refused as soon as it is known to be over the size limit."""
    too_large = InvalidRequestError("The photo must be 2 MB or smaller.", reason="too_large")
    if int(request.headers.get("content-length") or 0) > MAX_AVATAR_BYTES:
        raise too_large
    data = b""
    async for chunk in request.stream():
        data += chunk
        if len(data) > MAX_AVATAR_BYTES:
            raise too_large
    return data


def _add_profile_routes(router: APIRouter) -> None:
    """Your own account under ``/api/auth/me``: profile, photo and email address."""

    @router.get("/me")
    def me(principal: PrincipalDep, service: AuthServiceDep, response: Response) -> UserOut:
        """The signed-in user, with the permissions their role grants."""
        _no_store(response)
        return UserOut.of(service.current_user(principal))

    @router.patch("/me")
    def update_me(body: ProfileIn, principal: PrincipalDep, service: AuthServiceDep) -> UserOut:
        """Change your own name or phone."""
        return UserOut.of(service.update_profile(principal, name=body.name, phone=body.phone))

    @router.put("/me/avatar")
    async def put_avatar(
        request: Request, principal: PrincipalDep, service: AuthServiceDep
    ) -> UserOut:
        """Upload your profile photo as the raw request body (PNG, JPEG or WebP, 2 MB)."""
        return UserOut.of(service.set_avatar(principal, await _read_avatar(request)))

    @router.get("/me/avatar")
    def get_avatar(principal: PrincipalDep, service: AuthServiceDep) -> Response:
        """Your profile photo (404 when there is none)."""
        avatar = service.avatar(principal)
        return Response(
            content=avatar.data,
            media_type=avatar.content_type,
            headers={"Cache-Control": "private, max-age=300", "X-Content-Type-Options": "nosniff"},
        )

    @router.delete("/me/avatar")
    def delete_avatar(principal: PrincipalDep, service: AuthServiceDep) -> UserOut:
        return UserOut.of(service.remove_avatar(principal))

    @router.post(
        "/me/email/request",
        status_code=status.HTTP_202_ACCEPTED,
        dependencies=[Depends(rate_limit(*SIGN_IN_START))],
    )
    def email_change_request(
        body: EmailChangeIn, principal: PrincipalDep, service: AuthServiceDep
    ) -> EmailCodeSentOut:
        """Send a code to the new address; nothing changes until it is confirmed."""
        sent = service.request_email_change(principal, body.email)
        return EmailCodeSentOut(expires_in=sent.expires_in, resend_after=sent.resend_after)

    @router.post("/me/email/verify", dependencies=[Depends(rate_limit(*SIGN_IN_FINISH))])
    def email_change_verify(
        body: EmailChangeVerifyIn, principal: PrincipalDep, service: AuthServiceDep
    ) -> UserOut:
        """Switch to the new address with the code sent to it."""
        return UserOut.of(
            service.confirm_email_change(principal, new_email=body.email, code=body.code)
        )


def _add_second_factor_routes(router: APIRouter) -> None:
    """The second sign-in step and your own two-step set-up (ADR-031)."""

    @router.post("/second-step", dependencies=[Depends(rate_limit(*SIGN_IN_FINISH))])
    def second_step(body: SecondStepIn, service: AuthServiceDep, response: Response) -> TokenOut:
        """Finish signing in with the authenticator app's code or a recovery code."""
        _no_store(response)
        return TokenOut.of(service.finish_second_step(ticket=body.ticket, code=body.code))

    @router.get("/me/second-factor")
    def second_factor_status(
        principal: PrincipalDep, service: AuthServiceDep
    ) -> SecondFactorStatusOut:
        return SecondFactorStatusOut.of(service.second_factor_status(principal), principal)

    @router.post("/me/second-factor/setup")
    def second_factor_setup(
        principal: PrincipalDep, service: AuthServiceDep, response: Response
    ) -> EnrolmentOut:
        """A secret for the app (the same one for 15 minutes), as text and a QR code."""
        _no_store(response)
        enrolment = service.begin_second_factor(principal)
        return EnrolmentOut(secret=enrolment.secret, uri=enrolment.uri, qr_svg=enrolment.qr_svg)

    @router.post("/me/second-factor/confirm", dependencies=[Depends(rate_limit(*SIGN_IN_FINISH))])
    def second_factor_confirm(
        body: CodeIn,
        principal: PrincipalDep,
        service: AuthServiceDep,
        response: Response,
    ) -> SecondFactorConfirmOut:
        """Turn two-step on with the app's first code; returns new tokens and recovery codes."""
        _no_store(response)
        result, codes = service.confirm_second_factor(principal, body.code)
        return SecondFactorConfirmOut(tokens=TokenOut.of(result), recovery_codes=codes)

    @router.post(
        "/me/second-factor/remove",
        status_code=status.HTTP_204_NO_CONTENT,
        dependencies=[Depends(rate_limit(*SIGN_IN_FINISH))],
    )
    def second_factor_remove(
        body: CodeIn, principal: PrincipalDep, service: AuthServiceDep
    ) -> None:
        """Turn two-step off with a current code; every session is signed out."""
        service.remove_second_factor(principal, body.code)


def _add_session_routes(router: APIRouter) -> None:
    """Your signed-in sessions under ``/api/auth/me/sessions`` (ADR-031)."""

    @router.get("/me/sessions")
    def sessions(principal: PrincipalDep, service: AuthServiceDep) -> list[SessionOut]:
        return [SessionOut.of(item, principal) for item in service.list_sessions(principal)]

    @router.post("/me/sessions/{session_id}/revoke", status_code=status.HTTP_204_NO_CONTENT)
    def revoke_session(session_id: str, principal: PrincipalDep, service: AuthServiceDep) -> None:
        service.revoke_session(principal, session_id)

    @router.post("/me/sessions/revoke-others")
    def revoke_others(principal: PrincipalDep, service: AuthServiceDep) -> dict[str, int]:
        return {"revoked": service.revoke_other_sessions(principal)}


def build_admin_router() -> APIRouter:
    """User and role administration under ``/api/admin``; needs ``users:manage``."""
    router = APIRouter(prefix="/api/admin", tags=["admin"])

    @router.get("/users")
    def list_users(_: AdminDep, service: AuthServiceDep) -> list[UserOut]:
        return [UserOut.of(user) for user in service.list_users()]

    @router.patch("/users/{user_id}")
    def update_user(
        user_id: str,
        body: UserUpdateIn,
        service: AuthServiceDep,
        actor: AdminDep,
    ) -> UserOut:
        """Change a user's role or status. At least one active administrator must remain."""
        updated = service.update_user(actor, user_id, role=body.role, status=body.status)
        return UserOut.of(updated)

    @router.post("/users/{user_id}/second-factor/reset")
    def reset_second_factor(user_id: str, service: AuthServiceDep, actor: AdminDep) -> UserOut:
        """Remove a user's authenticator app (lost phone); they are signed out everywhere."""
        return UserOut.of(service.reset_second_factor(actor, user_id))

    @router.get("/roles")
    def roles(_: AdminDep) -> list[RoleOut]:
        """The RBAC table: each role and its permissions."""
        return [
            RoleOut(role=role, permissions=sorted(permissions))
            for role, permissions in ROLE_PERMISSIONS.items()
        ]

    @router.get("/audit")
    def audit(
        _: AdminDep,
        service: AuthServiceDep,
        limit: Annotated[int, Query(ge=1, le=500)] = 100,
    ) -> list[AuditEventOut]:
        """Recent sign-ins and access changes, newest first."""
        return [AuditEventOut.of(event) for event in service.recent_events(limit)]

    return router

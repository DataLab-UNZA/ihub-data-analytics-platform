"""Two-step sign-in, sessions and account notices (ADR-031)."""

from __future__ import annotations

import base64
from email.message import EmailMessage
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ihub.api.app import create_app
from ihub.auth import totp
from ihub.auth.config import AuthConfig
from ihub.auth.errors import (
    ConflictError,
    InvalidCodeError,
    InvalidRequestError,
    InvalidTokenError,
    NotFoundError,
    PermissionDeniedError,
    RateLimitedError,
)
from ihub.auth.models import Principal
from ihub.auth.notices import WARNING, AccountNotices
from ihub.auth.rbac import SECOND_FACTOR_PERMISSIONS, Permission, Role, needs_second_factor
from ihub.auth.second_factor import SecondFactorService
from ihub.auth.service import SecondStepRequired, SignInResult
from ihub.mail.transport import MailDeliveryError
from tests.auth_helpers import ADMIN, STAFF, Harness, make_harness

RFC_SECRET = b"12345678901234567890"


class RecordingNotices:
    """A NoticeSender that keeps the messages (or fails, when told to)."""

    def __init__(self) -> None:
        self.sent: list[EmailMessage] = []
        self.fail = False

    def send_message(self, message: EmailMessage) -> None:
        if self.fail:
            raise MailDeliveryError("down")
        self.sent.append(message)

    def to(self, address: str) -> list[EmailMessage]:
        return [item for item in self.sent if item["To"] == address]


@pytest.fixture
def h(tmp_path: Path) -> Harness:
    return make_harness(tmp_path, require_second_factor=True)


@pytest.fixture
def mail(h: Harness) -> RecordingNotices:
    recording = RecordingNotices()
    h.service._notices = AccountNotices(recording, "ihub@unza.ac.zm", h.config.public_url)  # noqa: SLF001
    return recording


def secret_of(base32: str) -> bytes:
    return base64.b32decode(base32 + "=" * (-len(base32) % 8))


def code_now(h: Harness, secret: bytes, offset_steps: int = 0) -> str:
    return totp.code_for(secret, totp.counter_at(h.clock()) + offset_steps)


def principal(h: Harness, result: SignInResult) -> Principal:
    return h.service.principal(result.access_token)


def signed_in(h: Harness, address: str = STAFF) -> SignInResult:
    result = h.sign_in_by_email(address)
    assert isinstance(result, SignInResult)
    return result


def enrol(h: Harness, address: str = STAFF) -> tuple[bytes, list[str], SignInResult]:
    """Set up the app for ``address``; returns its secret, recovery codes and new tokens."""
    first = signed_in(h, address)
    enrolment = h.service.begin_second_factor(principal(h, first))
    secret = secret_of(enrolment.secret)
    result, codes = h.service.confirm_second_factor(principal(h, first), code_now(h, secret))
    h.clock.advance(seconds=totp.STEP_SECONDS * 2)  # past the code just used
    return secret, codes, result


def first_step(h: Harness, address: str = STAFF) -> SecondStepRequired:
    outcome = h.sign_in_by_email(address)
    assert isinstance(outcome, SecondStepRequired)
    return outcome


# --- TOTP (RFC 6238 test vectors, SHA-1) -------------------------------------------------


@pytest.mark.parametrize(
    ("unix_time", "code"),
    [(59, "287082"), (1111111109, "081804"), (1234567890, "005924"), (2000000000, "279037")],
)
def test_codes_match_the_rfc_6238_test_vectors(unix_time: int, code: str) -> None:
    assert totp.code_for(RFC_SECRET, unix_time // totp.STEP_SECONDS) == code


def test_a_code_matches_one_step_either_side_and_never_twice(h: Harness) -> None:
    now = h.clock()
    current = totp.counter_at(now)
    for step in (-1, 0, 1):
        code = totp.code_for(RFC_SECRET, current + step)
        assert totp.matching_counter(RFC_SECRET, code, now, after=-1) == current + step
        assert totp.matching_counter(RFC_SECRET, code, now, after=current + step) is None
    far = totp.code_for(RFC_SECRET, current + 2)
    assert totp.matching_counter(RFC_SECRET, far, now, after=-1) is None
    for bad in ("", "12345", "1234567", "12a456"):
        assert totp.matching_counter(RFC_SECRET, bad, now, after=-1) is None


def test_the_app_reads_a_standard_otpauth_address_as_a_qr_code() -> None:
    uri = totp.provisioning_uri(RFC_SECRET, "a.b@unza.ac.zm")
    assert uri.startswith("otpauth://totp/iHub%20Analytics%3Aa.b%40unza.ac.zm?")
    assert f"secret={totp.to_base32(RFC_SECRET)}" in uri
    assert "issuer=iHub+Analytics" in uri
    svg = totp.qr_svg(uri)
    assert svg.startswith("<svg")
    assert svg.endswith("</svg>")
    assert "<script" not in svg


# --- Setting up ------------------------------------------------------------------------


def test_setting_up_needs_a_code_from_the_app_and_gives_ten_recovery_codes(h: Harness) -> None:
    first = signed_in(h)
    me = principal(h, first)
    enrolment = h.service.begin_second_factor(me)
    assert h.service.begin_second_factor(me).secret == enrolment.secret  # same while pending
    assert not h.service.second_factor_status(me).enrolled
    with pytest.raises(InvalidCodeError):
        h.service.confirm_second_factor(me, "000000")

    secret = secret_of(enrolment.secret)
    result, codes = h.service.confirm_second_factor(me, code_now(h, secret))
    assert len(codes) == len(set(codes)) == 10
    assert all(len(code) == 11 and code[5] == "-" for code in codes)
    assert principal(h, result).second_factor
    status = h.service.second_factor_status(principal(h, result))
    assert (status.enrolled, status.recovery_codes_left) == (True, 10)
    with pytest.raises(InvalidTokenError):
        h.service.refresh(first.refresh_token)  # the old sign-in was replaced
    with pytest.raises(ConflictError):
        h.service.begin_second_factor(principal(h, result))


def test_a_pending_secret_is_replaced_after_15_minutes(h: Harness) -> None:
    me = principal(h, signed_in(h))
    first = h.service.begin_second_factor(me).secret
    h.clock.advance(minutes=16)
    assert h.service.begin_second_factor(me).secret != first


def test_secrets_and_recovery_codes_are_never_stored_in_clear(h: Harness) -> None:
    secret, codes, result = enrol(h)
    stored = h.store.second_factors.get(principal(h, result).user_id)
    assert stored is not None
    assert secret not in stored.secret
    assert not any(code in "".join(stored.recovery_hashes) for code in codes)
    other = SecondFactorService(
        AuthConfig(secret=b"another-secret-of-at-least-32-bytes!!"), h.store.second_factors, h.clock
    )
    with pytest.raises(ConflictError, match="set up again"):
        other.check(stored.user_id, code_now(h, secret))


def test_confirming_without_a_pending_secret_is_refused(h: Harness) -> None:
    with pytest.raises(NotFoundError):
        h.service.confirm_second_factor(principal(h, signed_in(h)), "123456")


# --- Signing in --------------------------------------------------------------------------


def test_with_an_app_the_first_step_gives_a_ticket_and_the_code_gives_tokens(h: Harness) -> None:
    secret, _, _ = enrol(h)
    step = first_step(h)
    assert step.expires_in == 300
    result = h.service.finish_second_step(ticket=step.ticket, code=code_now(h, secret))
    me = principal(h, result)
    assert me.second_factor
    assert me.session_id
    refreshed = h.service.refresh(result.refresh_token)
    assert principal(h, refreshed).second_factor  # kept across rotation
    assert principal(h, refreshed).session_id == me.session_id
    kinds = [event.kind for event in h.store.audit.recent(3)]
    assert kinds[:2] == ["sign_in", "sign_in_first_step"]


def test_a_code_cannot_be_used_twice(h: Harness) -> None:
    secret, _, _ = enrol(h)
    # Both first steps come before the code, as each moves the clock 31 s: the code is then used
    # and reused at one instant, so only the replay check can refuse it the second time.
    first, second = first_step(h).ticket, first_step(h).ticket
    code = code_now(h, secret)
    h.service.finish_second_step(ticket=first, code=code)
    with pytest.raises(InvalidCodeError):
        h.service.finish_second_step(ticket=second, code=code)


def test_each_recovery_code_works_once(h: Harness) -> None:
    _, codes, _ = enrol(h)
    result = h.service.finish_second_step(ticket=first_step(h).ticket, code=codes[0].upper())
    assert principal(h, result).second_factor
    assert h.service.second_factor_status(principal(h, result)).recovery_codes_left == 9
    assert h.store.audit.recent(1)[0].detail == "9 left"
    with pytest.raises(InvalidCodeError):
        h.service.finish_second_step(ticket=first_step(h).ticket, code=codes[0])


def test_five_wrong_codes_lock_the_step_for_15_minutes(h: Harness) -> None:
    secret, _, _ = enrol(h)
    ticket = first_step(h).ticket
    for _ in range(5):
        with pytest.raises(InvalidCodeError):
            h.service.finish_second_step(ticket=ticket, code="000000")
    with pytest.raises(RateLimitedError) as locked:
        h.service.finish_second_step(ticket=ticket, code=code_now(h, secret))
    assert 800 < locked.value.retry_after <= 901
    assert h.store.audit.recent(1)[0].kind == "second_step_refused"
    h.clock.advance(minutes=15, seconds=1)
    result = h.service.finish_second_step(ticket=first_step(h).ticket, code=code_now(h, secret))
    assert principal(h, result).second_factor


def test_an_expired_or_forged_ticket_is_refused(h: Harness) -> None:
    secret, _, _ = enrol(h)
    ticket = first_step(h).ticket
    with pytest.raises(InvalidRequestError):
        h.service.finish_second_step(ticket=ticket[:-2] + "xx", code=code_now(h, secret))
    h.clock.advance(minutes=6)
    with pytest.raises(InvalidRequestError, match="expired"):
        h.service.finish_second_step(ticket=ticket, code=code_now(h, secret))


# --- Which permissions need it -----------------------------------------------------------


def test_personal_data_and_access_control_need_the_second_step() -> None:
    assert Permission.USERS_MANAGE in SECOND_FACTOR_PERMISSIONS
    assert Permission.STUDENTS_READ in SECOND_FACTOR_PERMISSIONS
    assert Permission.RESEARCH_READ not in SECOND_FACTOR_PERMISSIONS
    assert needs_second_factor(Role.ADMIN)
    assert needs_second_factor(Role.EXECUTIVE)
    assert not needs_second_factor(Role.MEMBER)
    assert not needs_second_factor(Role.ANALYST)


def test_without_the_second_step_sensitive_permissions_are_refused(h: Harness) -> None:
    me = principal(h, signed_in(h, ADMIN))
    assert h.service.needs_second_factor(me, Permission.USERS_MANAGE)
    assert not h.service.needs_second_factor(me, Permission.RESEARCH_EXPORT)
    off = make_harness(h.db_path.parent / "off", require_second_factor=False)
    assert not off.service.needs_second_factor(me, Permission.USERS_MANAGE)


@pytest.fixture
def client(h: Harness, insights_db: Path) -> TestClient:
    return TestClient(create_app(lambda: insights_db, auth_service=lambda: h.service))


def api_sign_in(client: TestClient, h: Harness, address: str) -> dict:
    client.post("/api/auth/email/request", json={"email": address})
    response = client.post(
        "/api/auth/email/verify", json={"email": address, "code": h.email.last_code}
    )
    assert response.status_code == 200, response.text
    h.clock.advance(seconds=31)
    return response.json()


def bearer(tokens: dict) -> dict[str, str]:
    return {"Authorization": f"Bearer {tokens['access_token']}"}


def test_an_administrator_sets_up_the_app_over_the_api_and_then_manages_users(
    client: TestClient, h: Harness
) -> None:
    admin = api_sign_in(client, h, ADMIN)
    refused = client.get("/api/admin/users", headers=bearer(admin))
    assert refused.status_code == 403
    assert "two-step" in refused.json()["detail"]
    assert refused.headers["x-ihub-reason"] == "second_factor_required"
    assert client.get("/api/publications", headers=bearer(admin)).status_code == 200
    status = client.get("/api/auth/me/second-factor", headers=bearer(admin)).json()
    assert status == {
        "enrolled": False,
        "recovery_codes_left": 0,
        "required_for_role": True,
        "this_session": False,
    }

    setup = client.post("/api/auth/me/second-factor/setup", headers=bearer(admin))
    assert setup.headers["cache-control"] == "no-store"
    assert setup.json()["qr_svg"].startswith("<svg")
    secret = secret_of(setup.json()["secret"])
    confirmed = client.post(
        "/api/auth/me/second-factor/confirm",
        headers=bearer(admin),
        json={"code": code_now(h, secret)},
    )
    assert confirmed.status_code == 200, confirmed.text
    tokens = confirmed.json()["tokens"]
    assert len(confirmed.json()["recovery_codes"]) == 10
    assert client.get("/api/admin/users", headers=bearer(tokens)).status_code == 200

    h.clock.advance(seconds=61)
    first = api_sign_in(client, h, ADMIN)  # now only the first step
    assert first["second_step_required"] is True
    assert "access_token" not in first
    finished = client.post(
        "/api/auth/second-step", json={"ticket": first["ticket"], "code": code_now(h, secret)}
    )
    assert finished.status_code == 200
    assert client.get("/api/admin/users", headers=bearer(finished.json())).status_code == 200


def test_sessions_are_listed_and_can_be_signed_out(client: TestClient, h: Harness) -> None:
    phone = api_sign_in(client, h, STAFF)
    laptop = api_sign_in(client, h, STAFF)
    sessions = client.get("/api/auth/me/sessions", headers=bearer(laptop)).json()
    assert len(sessions) == 2
    assert [item["current"] for item in sessions] == [True, False]
    phone_id = sessions[1]["id"]

    assert (
        client.post("/api/auth/me/sessions/nope/revoke", headers=bearer(laptop)).status_code == 404
    )
    other = api_sign_in(client, h, ADMIN)
    assert (
        client.post(f"/api/auth/me/sessions/{phone_id}/revoke", headers=bearer(other)).status_code
        == 404
    )
    assert (
        client.post(f"/api/auth/me/sessions/{phone_id}/revoke", headers=bearer(laptop)).status_code
        == 204
    )
    assert (
        client.post("/api/auth/refresh", json={"refresh_token": phone["refresh_token"]}).status_code
        == 401
    )

    api_sign_in(client, h, STAFF)
    revoked = client.post("/api/auth/me/sessions/revoke-others", headers=bearer(laptop)).json()
    assert revoked == {"revoked": 1}
    assert [
        item["current"]
        for item in client.get("/api/auth/me/sessions", headers=bearer(laptop)).json()
    ] == [True]
    assert client.post("/api/auth/me/sessions/revoke-others", headers=bearer(laptop)).json() == {
        "revoked": 0
    }


# --- Removing ------------------------------------------------------------------------------


def test_removing_your_own_app_needs_a_code_and_signs_you_out(
    h: Harness, mail: RecordingNotices
) -> None:
    secret, _, result = enrol(h)
    me = principal(h, result)
    with pytest.raises(InvalidCodeError):
        h.service.remove_second_factor(me, "000000")
    h.service.remove_second_factor(me, code_now(h, secret))
    assert not h.service.second_factor_status(me).enrolled
    with pytest.raises(InvalidTokenError):
        h.service.refresh(result.refresh_token)
    assert isinstance(h.sign_in_by_email(STAFF), SignInResult)  # one step again
    subjects = [item["Subject"] for item in mail.to(STAFF)]
    assert subjects == ["Two-step sign-in was set up", "Two-step sign-in was removed"]


def test_an_administrator_resets_a_lost_app(
    client: TestClient, h: Harness, mail: RecordingNotices
) -> None:
    _, _, staff = enrol(h)
    admin_secret, _, admin = enrol(h, ADMIN)
    staff_id = staff.user.user_id
    reset = client.post(
        f"/api/admin/users/{staff_id}/second-factor/reset",
        headers={"Authorization": f"Bearer {admin.access_token}"},
    )
    assert reset.status_code == 200, reset.text
    assert not h.service.second_factor_status(principal(h, signed_in(h))).enrolled
    assert _plain(mail.to(STAFF)[-1]).startswith(
        "Two-step sign-in for your iHub account was removed by an administrator"
    )
    assert "second_factor_removed" in [event.kind for event in h.store.audit.recent(10)]
    with pytest.raises(NotFoundError):
        h.service.reset_second_factor(principal(h, admin), staff_id)
    with pytest.raises(NotFoundError):
        h.service.reset_second_factor(principal(h, admin), "nobody")
    with pytest.raises(PermissionDeniedError):
        h.service.reset_second_factor(principal(h, signed_in(h)), staff_id)
    assert admin_secret  # the administrator's own app is untouched
    assert h.service.second_factor_status(principal(h, admin)).enrolled


# --- Notices --------------------------------------------------------------------------------


def test_holders_of_sensitive_roles_are_told_of_each_sign_in(
    h: Harness, mail: RecordingNotices
) -> None:
    signed_in(h, STAFF)
    assert mail.to(STAFF) == []  # a member is not emailed
    signed_in(h, ADMIN)
    [notice] = mail.to(ADMIN)
    body = _plain(notice)
    assert notice["Subject"] == "New sign-in to your iHub account"
    assert "an emailed code, without two-step sign-in" in body
    assert WARNING in body
    assert "https://ihub.example.test/account" in body
    links = [word for word in body.split() if "://" in word]
    assert all(link.startswith("https://ihub.example.test/") for link in links)


def test_a_role_change_signs_the_user_out_and_tells_every_administrator(
    h: Harness, mail: RecordingNotices
) -> None:
    _, _, admin = enrol(h, ADMIN)
    staff = signed_in(h)
    h.service.update_user(principal(h, admin), staff.user.user_id, role=Role.EXECUTIVE)
    for address in (ADMIN, STAFF):
        [notice] = [
            item for item in mail.to(address) if item["Subject"] == "An iHub role was changed"
        ]
        assert f"The role of {STAFF} changed from member to executive, by {ADMIN}." in _plain(
            notice
        )
    with pytest.raises(InvalidTokenError):
        h.service.refresh(staff.refresh_token)


def test_a_notice_that_cannot_be_sent_never_stops_a_sign_in(
    h: Harness, mail: RecordingNotices, caplog: pytest.LogCaptureFixture
) -> None:
    mail.fail = True
    assert signed_in(h, ADMIN).access_token
    assert "Account notice not sent" in caplog.text


def _plain(message: EmailMessage) -> str:
    part = message.get_body(preferencelist=("plain",))
    assert part is not None
    return part.get_content()


def test_without_mail_no_notice_is_attempted(h: Harness) -> None:
    AccountNotices(None, "", None).new_sign_in(ADMIN, h.clock(), "google", True)


def test_the_sign_in_code_email_warns_against_sharing_the_code() -> None:
    from ihub.auth.email_codes import sign_in_message

    plain = sign_in_message("a@unza.ac.zm", "ihub@unza.ac.zm", "123456", 10).get_body(
        preferencelist=("plain",)
    )
    assert plain is not None
    body = plain.get_content()
    assert "iHub never asks for your code by phone, email or message." in body

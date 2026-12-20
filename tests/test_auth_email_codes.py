"""Signing in with a one-time code sent to a UNZA email address (ADR-010)."""

from pathlib import Path

import pytest

from ihub.auth.email_codes import sign_in_message
from ihub.auth.errors import (
    InvalidCodeError,
    InvalidEmailError,
    MethodUnavailableError,
    RateLimitedError,
)
from ihub.auth.rbac import Role
from tests.auth_helpers import ADMIN, STAFF, Harness, make_harness


@pytest.fixture
def h(tmp_path: Path) -> Harness:
    return make_harness(tmp_path)


def test_a_code_signs_in_and_registers_a_member(h: Harness) -> None:
    sent = h.service.request_email_code("Test.Staff@UNZA.ac.zm")
    assert (sent.expires_in, sent.resend_after) == (600, 30)
    address, code = h.email.sent[-1]
    assert address == STAFF and len(code) == 6 and code.isdigit()

    result = h.service.finish_email_code(email=STAFF, code=code)
    assert result.user.email == STAFF
    assert result.user.role is Role.MEMBER
    assert [event.kind for event in h.store.audit.recent()] == ["sign_in", "user_registered"]


def test_other_domains_get_no_code(h: Harness) -> None:
    with pytest.raises(InvalidEmailError, match="@unza.ac.zm"):
        h.service.request_email_code("someone@gmail.com")
    assert h.email.sent == []


def test_the_code_is_stored_as_a_keyed_hash(h: Harness) -> None:
    h.service.request_email_code(STAFF)
    challenge = h.store.email_challenges.latest(STAFF)
    assert challenge is not None
    assert h.email.last_code not in challenge.code_hash
    assert len(challenge.code_hash) == 64


def test_wrong_codes_count_down_then_lock(h: Harness) -> None:
    h.service.request_email_code(STAFF)
    right = h.email.last_code
    wrong = "000000" if right != "000000" else "111111"
    for left in (4, 3, 2, 1):
        with pytest.raises(InvalidCodeError, match=f"{left} attempt"):
            h.service.finish_email_code(email=STAFF, code=wrong)
    with pytest.raises(InvalidCodeError, match="Ask for a new code"):
        h.service.finish_email_code(email=STAFF, code=wrong)
    with pytest.raises(InvalidCodeError, match="Too many wrong attempts"):
        h.service.finish_email_code(email=STAFF, code=right)


def test_codes_expire_after_10_minutes(h: Harness) -> None:
    h.service.request_email_code(STAFF)
    h.clock.advance(minutes=10)
    with pytest.raises(InvalidCodeError, match="expired"):
        h.service.finish_email_code(email=STAFF, code=h.email.last_code)


def test_a_code_works_once(h: Harness) -> None:
    h.service.request_email_code(STAFF)
    code = h.email.last_code
    h.service.finish_email_code(email=STAFF, code=code)
    with pytest.raises(InvalidCodeError, match="already used"):
        h.service.finish_email_code(email=STAFF, code=code)


def test_spaces_in_a_typed_code_are_ignored(h: Harness) -> None:
    h.service.request_email_code(STAFF)
    code = h.email.last_code
    h.service.finish_email_code(email=STAFF, code=f" {code[:3]} {code[3:]} ")


def test_a_new_code_replaces_the_old_one(h: Harness) -> None:
    h.service.request_email_code(STAFF)
    old = h.email.last_code
    h.clock.advance(seconds=30)
    h.service.request_email_code(STAFF)
    if old != h.email.last_code:
        with pytest.raises(InvalidCodeError):
            h.service.finish_email_code(email=STAFF, code=old)
    h.service.finish_email_code(email=STAFF, code=h.email.last_code)


def test_one_code_every_30_seconds(h: Harness) -> None:
    h.service.request_email_code(STAFF)
    h.clock.advance(seconds=10)
    with pytest.raises(RateLimitedError) as caught:
        h.service.request_email_code(STAFF)
    assert caught.value.retry_after == 20
    assert caught.value.headers["Retry-After"] == "20"
    h.service.request_email_code(ADMIN)  # the limit is per address


def test_at_most_five_codes_an_hour(h: Harness) -> None:
    for _ in range(5):
        h.service.request_email_code(STAFF)
        h.clock.advance(seconds=31)
    with pytest.raises(RateLimitedError, match="Too many codes"):
        h.service.request_email_code(STAFF)
    h.clock.advance(minutes=60)
    h.service.request_email_code(STAFF)


def test_without_a_sender_the_method_is_unavailable(tmp_path: Path) -> None:
    h = make_harness(tmp_path, with_email=False)
    assert h.service.methods == {"google": True, "email_code": False}
    with pytest.raises(MethodUnavailableError):
        h.service.request_email_code(STAFF)


def test_the_email_says_how_long_the_code_lasts() -> None:
    message = sign_in_message(STAFF, "ihub-noreply@unza.ac.zm", "123456", 10)
    plain = message.get_body(preferencelist=("plain",))
    assert plain is not None
    body = plain.get_content()
    assert message["To"] == STAFF and message["Subject"] == "Your iHub sign-in code"
    assert "123456" in body and "10 minutes" in body and "used once" in body


# Lockout after too many wrong codes (ADR-030) ------------------------------------------


def _wrong(code: str) -> str:
    return "000000" if code != "000000" else "111111"


def _fail(h: Harness, times: int) -> None:
    """Enter ``times`` wrong codes, asking for a fresh code whenever one is used up."""
    for _ in range(times):
        challenge = h.store.email_challenges.latest(STAFF)
        if challenge is None or challenge.attempts >= h.config.email_code_max_attempts:
            h.clock.advance(seconds=31)
            h.service.request_email_code(STAFF)
        with pytest.raises((InvalidCodeError, RateLimitedError)):
            h.service.finish_email_code(email=STAFF, code=_wrong(h.email.last_code))


def test_ten_wrong_codes_lock_the_address_and_tell_it(h: Harness) -> None:
    _fail(h, 9)
    assert h.email.lockouts == []
    challenge = h.store.email_challenges.latest(STAFF)
    assert challenge is not None
    with pytest.raises(RateLimitedError, match="Too many wrong codes") as locked:
        h.service.finish_email_code(email=STAFF, code=_wrong(h.email.last_code))
    expected = challenge.expires_at + h.config.email_lockout_duration - h.clock.now
    assert locked.value.headers["Retry-After"] == str(int(expected.total_seconds()))
    assert h.email.lockouts == [(STAFF, 40)]
    event = h.store.audit.recent()[0]
    assert event.kind == "sign_in_locked"
    assert event.detail == f"address {STAFF}; 40 minutes"


def test_a_locked_address_can_neither_ask_for_nor_use_a_code(h: Harness) -> None:
    _fail(h, 10)
    right = h.email.last_code
    with pytest.raises(RateLimitedError, match="Too many wrong codes"):
        h.service.finish_email_code(email=STAFF, code=right)
    h.clock.advance(minutes=5)
    with pytest.raises(RateLimitedError, match="Too many wrong codes"):
        h.service.request_email_code(STAFF)


def test_the_lock_ends_and_a_further_wrong_code_locks_again(h: Harness) -> None:
    _fail(h, 10)
    challenge = h.store.email_challenges.latest(STAFF)
    assert challenge is not None
    h.clock.now = challenge.expires_at + h.config.email_lockout_duration
    h.service.request_email_code(STAFF)
    with pytest.raises(RateLimitedError):
        h.service.finish_email_code(email=STAFF, code=_wrong(h.email.last_code))
    assert len(h.email.lockouts) == 2

    h.clock.advance(hours=1)
    h.service.request_email_code(STAFF)
    assert h.service.finish_email_code(email=STAFF, code=h.email.last_code).user.email == STAFF


def test_wrong_codes_on_a_code_later_used_do_not_count(h: Harness) -> None:
    for _ in range(3):  # 4 wrong codes, then the right one, three times over
        h.service.request_email_code(STAFF)
        for _ in range(4):
            with pytest.raises(InvalidCodeError):
                h.service.finish_email_code(email=STAFF, code=_wrong(h.email.last_code))
        h.service.finish_email_code(email=STAFF, code=h.email.last_code)
        h.clock.advance(minutes=21)
    assert h.email.lockouts == []


def test_wrong_codes_older_than_a_day_are_forgotten(h: Harness) -> None:
    _fail(h, 9)
    h.clock.advance(hours=25)
    h.service.request_email_code(STAFF)
    with pytest.raises(InvalidCodeError, match="not right"):
        h.service.finish_email_code(email=STAFF, code=_wrong(h.email.last_code))
    assert h.email.lockouts == []

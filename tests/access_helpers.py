"""Signed-in users with a chosen role, with or without the second step (ADR-031).

Shared by the route audit and the object-access tests (ADR-032).
"""

from __future__ import annotations

from dataclasses import replace

from ihub.auth.rbac import Role
from ihub.auth.service import SignInResult
from tests.auth_helpers import Harness
from tests.test_auth_second_factor import enrol


def token_for(h: Harness, address: str, role: Role, *, second_factor: bool) -> str:
    """An access token for ``address`` holding ``role``; enrolled in two-step if asked."""
    h.sign_in_by_email(address)
    user = h.store.users.get_by_email(address)
    assert user is not None
    h.store.users.update(replace(user, role=role))
    if second_factor:
        return enrol(h, address)[2].access_token
    result = h.sign_in_by_email(address)
    assert isinstance(result, SignInResult)
    return result.access_token


def user_id(h: Harness, address: str) -> str:
    """The id of the account registered for ``address``."""
    user = h.store.users.get_by_email(address)
    assert user is not None
    return user.user_id

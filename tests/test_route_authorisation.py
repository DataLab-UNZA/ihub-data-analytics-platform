"""Route audit: every API route is either deliberately public or guarded (ADR-032, M6).

The permission each route needs is read from the app's own OpenAPI document, where
``require(permission)`` declares it as the route's security scope. The tests then check the
routes behave as declared:

- only the routes listed in :data:`PUBLIC` answer without a bearer token, so a new route
  is guarded unless someone adds it here on purpose;
- every other route answers 401 to a caller without a token;
- a route that needs a permission the caller's role lacks answers 403, and one that needs
  a sensitive permission (ADR-031) answers 403 until the sign-in passed the second step;
- routes with no scope act only on the caller's own account (:data:`OWN_ACCOUNT`).
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ihub.api.app import create_app
from ihub.auth.rbac import ROLE_PERMISSIONS, SECOND_FACTOR_PERMISSIONS, Permission, Role
from tests.access_helpers import token_for
from tests.auth_helpers import DOMAIN, Harness, make_harness

PUBLIC = frozenset(
    {
        ("GET", "/api/health"),
        ("GET", "/api/auth/methods"),
        ("POST", "/api/auth/google/start"),
        ("POST", "/api/auth/google/callback"),
        ("POST", "/api/auth/email/request"),
        ("POST", "/api/auth/email/verify"),
        ("POST", "/api/auth/refresh"),
        ("POST", "/api/auth/sign-out"),
        ("POST", "/api/auth/second-step"),
    }
)
"""Routes anyone may call: health, and the steps of signing in and out."""

OWN_ACCOUNT = re.compile(r"^/api/auth/me(/|$)")
"""Routes with no permission scope: a signed-in person's own account and sessions."""

Operation = tuple[str, str, frozenset[str]]


def _operations() -> list[Operation]:
    """(method, path, scopes) for every route the API documents."""
    schema = create_app(require_sign_in=True).openapi()
    found: list[Operation] = []
    for path, methods in schema["paths"].items():
        for method, operation in methods.items():
            scopes = frozenset(
                scope
                for requirement in operation.get("security", [])
                for listed in requirement.values()
                for scope in listed
            )
            if "security" not in operation:
                scopes = frozenset({"<public>"})
            found.append((method.upper(), path, scopes))
    return found


OPERATIONS = _operations()
GUARDED = [op for op in OPERATIONS if "<public>" not in op[2]]


_SAMPLE = {"year": "2026", "quarter": "1"}


def _url(path: str) -> str:
    """The path with every parameter filled in (the guard answers before they are read)."""
    return re.sub(r"\{(\w+)\}", lambda m: _SAMPLE.get(m.group(1), f"sample-{m.group(1)}"), path)


def _call(client: TestClient, method: str, path: str, token: str | None = None) -> Any:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    body = {"json": {}} if method in {"POST", "PUT", "PATCH", "DELETE"} else {}
    return client.request(method, _url(path), headers=headers, **body)


@pytest.fixture
def h(tmp_path: Path) -> Harness:
    return make_harness(tmp_path, require_second_factor=True)


@pytest.fixture
def client(h: Harness, insights_db: Path) -> TestClient:
    return TestClient(create_app(lambda: insights_db, auth_service=lambda: h.service))


def _token(h: Harness, role: Role, *, second_factor: bool) -> str:
    return token_for(h, f"{role.value}@{DOMAIN}", role, second_factor=second_factor)


def test_only_the_listed_routes_are_public() -> None:
    public = {(method, path) for method, path, scopes in OPERATIONS if "<public>" in scopes}
    assert public == PUBLIC


def test_routes_without_a_permission_scope_act_only_on_your_own_account() -> None:
    unscoped = [(m, p) for m, p, scopes in GUARDED if not scopes]
    assert unscoped
    assert all(OWN_ACCOUNT.match(path) for _, path in unscoped), unscoped


@pytest.mark.parametrize(("method", "path", "scopes"), GUARDED, ids=str)
def test_every_guarded_route_refuses_a_caller_without_a_token(
    client: TestClient, method: str, path: str, scopes: frozenset[str]
) -> None:
    for token in (None, "not-a-token"):
        response = _call(client, method, path, token)
        assert response.status_code == 401, (method, path, response.text)


@pytest.mark.parametrize("role", list(Role))
def test_a_role_gets_403_wherever_it_lacks_a_declared_permission(
    client: TestClient, h: Harness, role: Role
) -> None:
    token = _token(h, role, second_factor=True)
    granted = {p.value for p in ROLE_PERMISSIONS[role]}
    for method, path, scopes in GUARDED:
        if scopes <= granted:
            continue
        response = _call(client, method, path, token)
        assert response.status_code == 403, (role, method, path, response.text)


def test_sensitive_routes_need_the_second_step_even_for_an_administrator(
    client: TestClient, h: Harness
) -> None:
    token = _token(h, Role.ADMIN, second_factor=False)
    sensitive = {p.value for p in SECOND_FACTOR_PERMISSIONS}
    checked = 0
    for method, path, scopes in GUARDED:
        if scopes & sensitive:
            response = _call(client, method, path, token)
            assert response.status_code == 403, (method, path, response.text)
            assert response.headers.get("x-ihub-reason") == "second_factor_required", path
            checked += 1
    assert checked >= 8


def test_every_permission_that_guards_something_is_declared_somewhere() -> None:
    declared = {scope for _, _, scopes in GUARDED for scope in scopes}
    gates = {
        Permission.RESEARCH_READ,
        Permission.RESEARCH_EXPORT,
        Permission.MEMBERS_READ,
        Permission.STUDENTS_READ,
        Permission.REPORTING_MANAGE,
        Permission.USERS_MANAGE,
    }
    assert {p.value for p in gates} <= declared

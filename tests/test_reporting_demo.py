"""Tests for scripts/reporting_demo.py (the local quarterly reporting demo)."""

import importlib.util
import io
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path

import duckdb
import pytest
from fastapi.testclient import TestClient

from ihub.api.app import create_app
from ihub.auth.email_codes import sign_in_message
from ihub.auth.factory import build_auth_service
from ihub.mail.transport import ConsoleTransport
from ihub.reporting.factory import build_reporting_service
from ihub.settings import Settings

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location(
    "reporting_demo", ROOT / "scripts" / "reporting_demo.py"
)
demo = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(demo)


def _codes_in(text: str) -> list[tuple[str, str]]:
    watcher = demo.CodeWatcher()
    return [found for line in text.splitlines(True) if (found := watcher.feed(line))]


def test_codes_are_read_from_the_console_mail() -> None:
    out = io.StringIO()
    print("INFO:     127.0.0.1 - 123456", file=out)  # a number that is not a code
    ConsoleTransport(out).send(sign_in_message("a@example.org", "ihub@localhost", "012345", 10))
    ConsoleTransport(out).send(sign_in_message("b@example.org", "ihub@localhost", "999999", 10))
    assert _codes_in(out.getvalue()) == [
        ("a@example.org", "012345"),
        ("b@example.org", "999999"),
    ]


def test_the_demo_stays_on_this_computer(tmp_path: Path) -> None:
    env = demo.environment(tmp_path / "x.duckdb")
    assert env["IHUB_ENV"] == "development"
    assert env["IHUB_PUBLIC_URL"].startswith("http://localhost")
    for name in ("IHUB_AUTH_DB_PATH", "IHUB_REPORTING_DB_PATH", "IHUB_WORKSPACE_DB_PATH"):
        assert Path(env[name]).name.startswith("demo-")  # never the developer's own files
    assert demo.environment(tmp_path)["IHUB_AUTH_SECRET"] != env["IHUB_AUTH_SECRET"]


def test_seeding_creates_the_accounts_and_roles_and_can_run_again(
    insights_db: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    database = tmp_path / "demo.duckdb"
    shutil.copy(insights_db, database)
    with duckdb.connect(str(database)) as con:
        con.execute(
            "INSERT INTO marts.dim_org VALUES "
            "('s9','unza/nas',?,'unza_unit','school',NULL,?,'ZM',NULL),"
            "('d9','unza/nas/chemistry',?,'unza_unit','department',NULL,?,'ZM',NULL)",
            [demo.SCHOOL, demo.SCHOOL, demo.DEPARTMENT, demo.SCHOOL],
        )
    settings = Settings(
        _env_file=None,
        ihub_env="development",
        ihub_mail_transport="console",
        ihub_allowed_email_domain="*",
        ihub_bootstrap_admins=demo.ADMIN,
        ihub_auth_db_path=tmp_path / "auth.sqlite",
        ihub_reporting_enabled=True,
        ihub_reporting_db_path=tmp_path / "reporting.sqlite",
    )
    now = [datetime.now(UTC) - timedelta(minutes=1)]
    auth = build_auth_service(settings, clock=lambda: now[0])
    reporting = build_reporting_service(settings, lambda: database, lambda: auth)
    client = TestClient(
        create_app(
            lambda: database,
            auth_service=lambda: auth,
            require_sign_in=True,
            reporting_service=lambda: reporting,
        )
    )

    def call(method, path, body, token):
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        response = client.request(method, path, json=body, headers=headers)
        assert response.is_success, response.text
        return response.json() if response.status_code != 204 else None

    def code_for(email: str) -> str:
        return dict(_codes_in(capsys.readouterr().err))[email]

    demo.seed(call, code_for)
    roles = {(a.unit_id, a.role) for a in reporting._store.all_assignments()}
    assert roles == {("unza/nas/chemistry", "contributor"), ("unza/nas/chemistry", "head")}
    assert {user.email for user in auth.list_users()} == set(demo.ACCOUNTS)

    now[0] += timedelta(minutes=1)  # past the wait between sign-in codes
    demo.seed(call, code_for)
    assert {(a.unit_id, a.role) for a in reporting._store.all_assignments()} == roles
    assert len(auth.list_users()) == len(demo.ACCOUNTS)


def test_a_missing_database_is_explained(tmp_path: Path) -> None:
    with pytest.raises(demo.DemoError, match="gh release download"):
        demo._find_database(tmp_path / "none.duckdb")

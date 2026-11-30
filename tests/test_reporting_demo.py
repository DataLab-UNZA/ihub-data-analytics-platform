"""Tests for scripts/reporting_demo.py (the local quarterly reporting demo).

The demo signs people in without a code, so most of these tests are about keeping that on the
developer's own computer.
"""

import http.client
import importlib.util
import re
import shutil
import sys
import threading
import urllib.parse
from pathlib import Path

import duckdb
import pytest
from fastapi.testclient import TestClient

from ihub.api.app import create_app
from ihub.reporting.factory import build_reporting_service

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location(
    "reporting_demo", ROOT / "scripts" / "reporting_demo.py"
)
demo = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = demo  # dataclasses look their module up here
_spec.loader.exec_module(demo)

WEB_URL = "http://localhost:3999"


@pytest.fixture
def world(insights_db: Path, tmp_path: Path):
    database = tmp_path / "demo.duckdb"
    shutil.copy(insights_db, database)
    with duckdb.connect(str(database)) as con:
        con.execute(
            "INSERT INTO marts.dim_org VALUES "
            "('s9','unza/nas',?,'unza_unit','school',NULL,?,'ZM',NULL),"
            "('d9','unza/nas/chemistry',?,'unza_unit','department',NULL,?,'ZM',NULL)",
            [demo.SCHOOL, demo.SCHOOL, demo.DEPARTMENT, demo.SCHOOL],
        )
    env = demo.environment(database, 8999, 3999)
    env["IHUB_AUTH_DB_PATH"] = str(tmp_path / "demo-auth.sqlite")
    env["IHUB_REPORTING_DB_PATH"] = str(tmp_path / "demo-reporting.sqlite")
    settings = demo.demo_settings(env)
    return settings, demo.DemoAccounts(settings), database


@pytest.fixture
def door(world):
    _, accounts, _ = world
    server = demo.door_server(accounts, 0, WEB_URL)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]

    def request(method="GET", path="/", form=None, **headers):
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        headers = {"Host": f"localhost:{port}", **headers}
        body = urllib.parse.urlencode(form) if form is not None else None
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        return response, response.read().decode()

    yield request, port
    server.shutdown()
    server.server_close()


def _secret(page: str) -> str:
    return re.search(r'name="secret" value="([^"]+)"', page).group(1)


def test_seeding_gives_the_roles_and_can_run_again(world) -> None:
    settings, accounts, database = world
    demo.seed(accounts, settings)
    demo.seed(accounts, settings)  # a second run, at once, is fine
    reporting = build_reporting_service(settings, lambda: database, lambda: accounts.service)
    roles = sorted((a.unit_id, a.role) for a in reporting._store.all_assignments())
    assert roles == [("unza/nas/chemistry", "contributor"), ("unza/nas/chemistry", "head")]
    assert {u.email for u in accounts.service.list_users()} == {a.email for a in demo.ACCOUNTS}


def test_one_click_signs_in_with_tokens_the_api_accepts(world, door) -> None:
    settings, accounts, database = world
    demo.seed(accounts, settings)
    request, _ = door
    page, body = request()
    assert page.status == 200 and "Continue as head of department" in body
    assert "frame-ancestors 'none'" in page.getheader("Content-Security-Policy")
    for _ in range(8):  # switching is never rate limited
        form = {"secret": _secret(body), "account": "head"}
        response, _ = request("POST", "/sign-in", form)
        assert response.status == 303
    assert response.getheader("Location") == f"{WEB_URL}/reporting"
    cookies = response.msg.get_all("Set-Cookie")
    assert all("HttpOnly" in c and "SameSite=Lax" in c for c in cookies)
    token = cookies[0].split(";")[0].removeprefix("ihub_at=")

    reporting = build_reporting_service(settings, lambda: database, lambda: accounts.service)
    app = create_app(
        lambda: database,
        auth_service=lambda: accounts.service,
        require_sign_in=True,
        reporting_service=lambda: reporting,
    )
    me = TestClient(app).get("/api/reporting/me", headers={"Authorization": f"Bearer {token}"})
    assert me.json()["assignments"] == [{"unit_id": "unza/nas/chemistry", "role": "head"}]


def test_the_sign_in_page_refuses_everyone_but_itself(door) -> None:
    request, port = door
    _, body = request()
    good = {"secret": _secret(body), "account": "admin"}
    refused = [
        request("POST", "/sign-in", {**good, "secret": "guess"}),
        request("POST", "/sign-in", good, Origin="https://evil.example"),
        request("POST", "/sign-in", good, Origin="null"),
        request("POST", "/sign-in", good, Host=f"evil.example:{port}"),
        request(Host="127.0.0.1.evil.example"),
    ]
    for response, _ in refused:
        assert response.status == 403
        assert response.getheader("Set-Cookie") is None
    stranger, _ = request("POST", "/sign-in", {**good, "account": "someone@unza.ac.zm"})
    assert stranger.status == 400 and stranger.getheader("Set-Cookie") is None
    assert request("GET", "/sign-in?account=admin")[0].status == 404  # no sign-in by link


def test_the_demo_can_never_be_deployed(monkeypatch: pytest.MonkeyPatch) -> None:
    assert "scripts" in (ROOT / ".dockerignore").read_text().split()
    for dockerfile in ("Dockerfile.api", "web/Dockerfile"):
        assert "reporting_demo" not in (ROOT / dockerfile).read_text()
    for source in (ROOT / "src").rglob("*.py"):
        assert "reporting_demo" not in source.read_text(encoding="utf-8"), source
    monkeypatch.setenv("K_SERVICE", "ihub-app")
    with pytest.raises(demo.DemoError):
        demo.refuse_deployments()


def test_the_demo_uses_its_own_files_and_the_chosen_ports(tmp_path: Path) -> None:
    env = demo.environment(tmp_path / "x.duckdb", 8001, 3001)
    assert env["IHUB_ENV"] == "development"
    assert env["IHUB_PUBLIC_URL"] == "http://localhost:3001"
    assert env["IHUB_API_URL"] == "http://127.0.0.1:8001"
    for name in ("IHUB_AUTH_DB_PATH", "IHUB_REPORTING_DB_PATH", "IHUB_WORKSPACE_DB_PATH"):
        assert Path(env[name]).name.startswith("demo-")  # never the developer's own files
    other = demo.environment(tmp_path / "x.duckdb", 8001, 3001)
    assert other["IHUB_AUTH_SECRET"] != env["IHUB_AUTH_SECRET"]


def test_a_busy_port_is_skipped() -> None:
    busy = {3000, 3001}
    assert demo.free_port(3000, free=lambda port: port not in busy) == 3002
    assert demo.free_port(3000, {3002}, free=lambda port: port not in busy) == 3003
    with pytest.raises(demo.DemoError):
        demo.free_port(3000, free=lambda port: False)


def test_the_database_is_downloaded_only_when_the_default_is_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("IHUB_DUCKDB_PATH", raising=False)
    fetched = []

    def fetch(url: str, target: Path) -> None:
        fetched.append(url)
        target.parent.mkdir(parents=True)
        target.write_bytes(b"db")

    found = demo.find_database(None, tmp_path, fetch)
    assert found == tmp_path / "data" / "ihub.duckdb" and fetched == [demo.DATABASE_URL]
    assert demo.find_database(None, tmp_path, fetch) == found and len(fetched) == 1
    with pytest.raises(demo.DemoError):  # a named file is never replaced by a download
        demo.find_database(Path("other.duckdb"), tmp_path, fetch)
    assert len(fetched) == 1

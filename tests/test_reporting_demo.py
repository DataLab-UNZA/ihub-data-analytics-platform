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
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import duckdb
import pytest
from fastapi.testclient import TestClient

from ihub.api.app import create_app
from ihub.auth.factory import build_auth_service
from ihub.mail.registry import register_transport
from ihub.reporting.factory import build_reporting_service
from ihub.reporting.models import Period
from ihub.settings import Settings

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location(
    "reporting_demo", ROOT / "scripts" / "reporting_demo.py"
)
demo = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = demo  # dataclasses look their module up here
_spec.loader.exec_module(demo)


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


def _serve(server: ThreadingHTTPServer) -> int:
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server.server_address[1]


@pytest.fixture
def site(world):
    """The demo's front server with a stand-in for the web app that records what reaches it."""
    _, accounts, _ = world
    seen = []

    class WebApp(BaseHTTPRequestHandler):
        def log_message(self, *args) -> None:
            pass

        def do_GET(self) -> None:  # noqa: N802 (name set by http.server)
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            seen.append((self.command, self.path, dict(self.headers), body))
            self.send_response(307)
            self.send_header("Location", "/login")
            self.send_header("Set-Cookie", "a=1")
            self.send_header("Set-Cookie", "b=2")
            self.end_headers()
            self.wfile.write(b"from the web app")

        do_POST = do_GET  # noqa: N815

    web = ThreadingHTTPServer(("127.0.0.1", 0), WebApp)
    front = demo.front_server(accounts, 0, _serve(web))
    port = _serve(front)

    def request(method="GET", path="/", form=None, origin=True, **headers):
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        headers = {"Host": f"localhost:{port}", **headers}
        body = None
        if form is not None:
            body = urllib.parse.urlencode(form)
            headers["Content-Type"] = "application/x-www-form-urlencoded"
            if origin:
                headers["Origin"] = f"http://localhost:{port}" if origin is True else origin
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        return response, response.read()

    yield request, seen, port
    for server in (front, web):
        server.shutdown()
        server.server_close()


def test_seeding_gives_the_roles_and_can_run_again(world) -> None:
    settings, accounts, database = world
    demo.seed(accounts, settings)
    demo.seed(accounts, settings)  # a second run, at once, is fine
    reporting = build_reporting_service(settings, lambda: database, lambda: accounts.service)
    roles = sorted((a.unit_id, a.role) for a in reporting._store.all_assignments())
    assert roles == [
        ("unza/nas", "dean"),
        ("unza/nas/chemistry", "contributor"),
        ("unza/nas/chemistry", "head"),
    ]
    assert {u.email for u in accounts.service.list_users()} == {a.email for a in demo.ACCOUNTS}


def test_sample_records_fill_both_quarters_once_and_leave_no_roles(world) -> None:
    settings, accounts, database = world
    demo.seed(accounts, settings)
    demo.sample(settings, Period(2026, 4))
    demo.sample(settings, Period(2026, 4))  # a second run adds nothing
    reporting = build_reporting_service(settings, lambda: database, lambda: accounts.service)
    dean = accounts.service.principal(accounts.sign_in("dean").access_token)
    quarter = reporting.quarter(dean, Period(2026, 4))
    assert quarter.current and quarter.previous and quarter.waiting == 0
    assert all("Sample" in str(entry.data) or entry.kind == "staffing" for entry in quarter.current)
    assert len(reporting._store.all_assignments()) == 3  # only the demo accounts'


def test_a_demo_email_signs_in_without_a_code(world, site) -> None:
    settings, accounts, database = world
    demo.seed(accounts, settings)
    request, seen, _ = site
    form = {"email": " Head@Demo.Example.org ", "next": "/overview"}
    for _ in range(8):  # switching is never rate limited
        response, _ = request("POST", "/auth/email", form)
        assert response.status == 303
    assert seen == []  # no code was asked for
    assert response.getheader("Location") == "/reporting"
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


@pytest.mark.parametrize(
    ("wanted", "expected"),
    [
        ("/topics", "/topics"),
        ("", "/reporting"),
        ("//evil.example", "/reporting"),
        ("https://evil.example", "/reporting"),
        ("/\\evil.example", "/reporting"),
        ("/a\r\nSet-Cookie: x=1", "/reporting"),
    ],
)
def test_sign_in_never_leads_off_the_site(wanted: str, expected: str) -> None:
    assert demo._next_page(wanted) == expected


def test_only_the_demo_emails_skip_the_code(site) -> None:
    request, seen, _ = site
    for email in ("someone@unza.ac.zm", "staff@demo.example.org.evil.example"):
        response, body = request("POST", "/auth/email", {"email": email})
        assert body == b"from the web app" and "ihub_at" not in str(response.msg)
    assert [entry[1] for entry in seen] == ["/auth/email", "/auth/email"]
    request("GET", "/auth/email?email=admin@demo.example.org")  # no sign-in by link
    assert seen[-1][0] == "GET"


def test_the_front_server_refuses_other_sites(site) -> None:
    request, seen, port = site
    form = {"email": "admin@demo.example.org"}
    refused = [
        request("POST", "/auth/email", form, origin="https://evil.example"),
        request("POST", "/auth/email", form, origin="null"),
        request("POST", "/auth/email", form, origin=False),
        request("POST", "/auth/email", form, Host=f"evil.example:{port}"),
        request(Host="127.0.0.1.evil.example"),
    ]
    for response, _ in refused:
        assert response.status == 403 and response.getheader("Set-Cookie") is None
    assert seen == []


def test_everything_else_reaches_the_web_app_unchanged(world, site) -> None:
    _, accounts, _ = world
    request, seen, port = site
    valid = accounts.sign_in("staff").access_token
    response, body = request("POST", "/bff/reporting/entries?x=1", {"a": "b"})
    assert response.status == 307 and body == b"from the web app"
    assert response.getheader("Location") == "/login"
    assert response.msg.get_all("Set-Cookie") == ["a=1", "b=2"]
    method, path, headers, sent = seen[-1]
    assert (method, path, sent) == ("POST", "/bff/reporting/entries?x=1", b"a=b")
    assert headers["Host"] == f"localhost:{port}"

    request(Cookie=f"ihub_at={valid}; ihub_rt=r")
    assert seen[-1][2]["Cookie"] == f"ihub_at={valid}; ihub_rt=r"
    request(Cookie="ihub_at=left-by-an-earlier-run; ihub_rt=r; theme=dark")
    assert seen[-1][2]["Cookie"] == "ihub_rt=r; theme=dark"


def test_the_demo_can_never_be_deployed(monkeypatch: pytest.MonkeyPatch) -> None:
    assert "scripts" in (ROOT / ".dockerignore").read_text().split()
    for dockerfile in ("Dockerfile.api", "web/Dockerfile"):
        assert "reporting_demo" not in (ROOT / dockerfile).read_text()
    for source in (ROOT / "src").rglob("*.py"):
        assert "reporting_demo" not in source.read_text(encoding="utf-8"), source
    monkeypatch.setattr(demo, "SERVER_SETTINGS", ROOT)  # a folder that exists
    with pytest.raises(demo.DemoError):
        demo.refuse_deployments()


def test_nothing_copied_into_an_image_can_hold_the_demo() -> None:
    """Dockerfile.api names what it copies; the web image is built from web/ only."""
    copied = [
        line.split()[1:-1]
        for line in (ROOT / "Dockerfile.api").read_text().splitlines()
        if line.startswith("COPY ") and "--from=" not in line
    ]
    sources = {source for line in copied for source in line}
    assert sources == {"pyproject.toml", "uv.lock", "README.md", "src", "data"}
    deploy = (ROOT / "deploy" / "vm" / "deploy.sh").read_text()
    # The web image is built from web/ only.
    assert re.search(r'^\s*build ihub-web "\$SRC/web"$', deploy, re.MULTILINE)
    assert not list((ROOT / "web" / "src").rglob("*reporting_demo*"))
    for folder in ("src", "web/src", "deploy", ".github"):
        for path in (ROOT / folder).rglob("*"):
            if path.is_file() and "__pycache__" not in path.parts:
                text = path.read_text(encoding="utf-8", errors="replace")
                assert "demo.example.org" not in text, path


def test_a_real_deployment_gives_the_demo_emails_nothing_without_a_code(
    insights_db: Path, tmp_path: Path
) -> None:
    """As deployed (production, any domain), a demo address is an ordinary address: it is sent
    a code, which nobody can receive at the reserved domain example.org, no wrong code works,
    and no account is made."""
    mail = []

    class Recording:
        def send(self, message) -> None:
            mail.append(message.get_body(preferencelist=("plain",)).get_content())

    register_transport("demo-test", lambda settings: Recording())
    auth = build_auth_service(
        Settings(
            _env_file=None,
            ihub_env="production",
            ihub_allow_ephemeral_auth=True,
            ihub_auth_secret="x" * 40,
            ihub_allowed_email_domain="*",
            ihub_mail_transport="demo-test",
            ihub_auth_db_path=tmp_path / "live.sqlite",
        )
    )
    client = TestClient(
        create_app(lambda: insights_db, auth_service=lambda: auth, require_sign_in=True)
    )
    for account in demo.ACCOUNTS:
        asked = client.post("/api/auth/email/request", json={"email": account.email})
        assert asked.status_code == 202 and "token" not in asked.text
        sent = re.search(r"\d{6}", mail[-1]).group()
        guess = {"email": account.email, "code": "000000" if sent != "000000" else "111111"}
        refused = client.post("/api/auth/email/verify", json=guess)
        assert refused.status_code == 400 and "token" not in refused.text
    assert auth.list_users() == []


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


@pytest.fixture
def flaky():
    """A download server that drops the connection part-way until told otherwise."""
    content = bytes(range(256)) * 2000
    asked = []
    state = {"drops": 2}

    class Releases(BaseHTTPRequestHandler):
        def log_message(self, *args) -> None:
            pass

        def do_GET(self) -> None:  # noqa: N802 (name set by http.server)
            wanted = self.headers.get("Range")
            asked.append(wanted)
            start = int(wanted.removeprefix("bytes=").removesuffix("-")) if wanted else 0
            rest = content[start:]
            self.send_response(206 if wanted else 200)
            self.send_header("Content-Length", str(len(rest)))
            self.end_headers()
            if state["drops"]:
                state["drops"] -= 1
                rest = rest[: len(rest) // 2]
            self.wfile.write(rest)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Releases)
    port = _serve(server)
    yield f"http://127.0.0.1:{port}/ihub.duckdb", content, asked, state
    server.shutdown()
    server.server_close()


def test_an_interrupted_download_carries_on(
    flaky, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    url, content, asked, _ = flaky
    monkeypatch.setattr(demo.time, "sleep", lambda seconds: None)
    target = tmp_path / "data" / "ihub.duckdb"
    demo.download(url, target)
    assert target.read_bytes() == content
    assert asked[0] is None and all(r.startswith("bytes=") for r in asked[1:]) and len(asked) == 3


def test_a_download_that_never_finishes_leaves_nothing(
    flaky, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    url, _, _, state = flaky
    state["drops"] = 99
    monkeypatch.setattr(demo.time, "sleep", lambda seconds: None)
    with pytest.raises(demo.DemoError, match="--database"):
        demo.download(url, tmp_path / "ihub.duckdb", attempts=3)
    assert list(tmp_path.iterdir()) == []

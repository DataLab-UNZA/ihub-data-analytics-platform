"""Run quarterly reporting on your own computer and sign in with one click (ADR-019).

    uv run python scripts/reporting_demo.py [--database PATH] [--fresh] [--no-build] [--no-open]

It installs the web packages and downloads the latest research database if they are missing,
picks free ports, creates a staff, head of department and administrator account, and opens a
page with one button for each. Press Ctrl+C to stop. Needs uv and Node 20.9 or later.

SECURITY. The one-click page signs people in without a code, so it exists only here, never in
the application:

* this folder is left out of the API and web container images, and the script refuses to run
  on Cloud Run;
* the page, the API and the web app listen on 127.0.0.1 only;
* the page offers the three demo accounts and no others, accepts only its own form (a secret
  made for each run, with the Host and Origin checked), and cannot be framed;
* accounts and records live in git-ignored ``data/demo-*.sqlite`` files, separate from any
  other iHub data on the computer.
"""

from __future__ import annotations

import argparse
import html
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
from collections.abc import Callable, Collection
from dataclasses import dataclass
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from ihub.auth.config import AuthConfig, parse_email_list, utc_now
from ihub.auth.email_codes import EmailCodeService
from ihub.auth.service import AuthService, SignInResult
from ihub.auth.sqlite_store import SqliteAuthStore
from ihub.auth.tokens import TokenService
from ihub.reporting.factory import build_reporting_service
from ihub.reporting.models import Assignment, UnitRole
from ihub.settings import Settings

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
DATABASE_URL = (
    "https://github.com/DataLab-UNZA/ihub-data-analytics-platform"
    "/releases/latest/download/ihub.duckdb"
)
SCHOOL = "School of Natural and Applied Sciences"
DEPARTMENT = "Pure and Applied Chemistry"
#: The first port tried for each server; the next free one is used when it is taken.
API_PORT, WEB_PORT, DOOR_PORT = 8000, 3000, 4000
PORTS_TRIED = 40


@dataclass(frozen=True)
class Account:
    key: str
    email: str
    name: str
    role: UnitRole | None  # the reporting role in the demo department
    button: str
    purpose: str


ACCOUNTS = (
    Account(
        "staff",
        "staff@demo.example.org",
        "Demo Chemistry Lecturer",
        UnitRole.CONTRIBUTOR,
        "staff member",
        "Add activities and suggested publications, then submit them.",
    ),
    Account(
        "head",
        "head@demo.example.org",
        "Demo Head of Chemistry",
        UnitRole.HEAD,
        "head of department",
        "Approve submitted records or return them with a note.",
    ),
    Account(
        "admin",
        "admin@demo.example.org",
        "Demo Administrator",
        None,
        "administrator",
        "Say who reports where, and lock a quarter.",
    ),
)
ADMIN = ACCOUNTS[-1]


class DemoError(Exception):
    """Something the person running the demo can put right."""


# --- setting up --------------------------------------------------------------------------------


def is_free(port: int) -> bool:
    """True when nothing on this computer listens on ``port`` and it can be opened."""
    for family, host in ((socket.AF_INET, "127.0.0.1"), (socket.AF_INET6, "::1")):
        try:
            with socket.socket(family) as probe:
                probe.settimeout(0.3)
                if probe.connect_ex((host, port)) == 0:
                    return False
        except OSError:
            continue  # this computer has no such address family
    try:
        with socket.socket() as server:
            server.bind(("127.0.0.1", port))
    except OSError:
        return False
    return True


def free_port(
    first: int, taken: Collection[int] = (), free: Callable[[int], bool] = is_free
) -> int:
    for port in range(first, first + PORTS_TRIED):
        if port not in taken and free(port):
            return port
    raise DemoError(f"No free port between {first} and {first + PORTS_TRIED - 1}.")


def download(url: str, target: Path) -> None:
    """Save ``url`` as ``target``, leaving no half-written file behind."""
    part = target.with_name(target.name + ".part")
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        with urllib.request.urlopen(url, timeout=60) as response, part.open("wb") as out:
            shutil.copyfileobj(response, out)
        part.replace(target)
    except OSError as error:
        part.unlink(missing_ok=True)
        raise DemoError(
            f"The research database could not be downloaded ({error}).\n"
            f"Save {url} yourself, then run again with --database PATH."
        ) from None


def find_database(
    given: Path | None, root: Path = ROOT, fetch: Callable[[str, Path], None] = download
) -> Path:
    """The database named by the person, else ``data/ihub.duckdb``, downloaded if missing."""
    configured = os.environ.get("IHUB_DUCKDB_PATH")
    named = given or (Path(configured) if configured else None)
    database = named or Path("data/ihub.duckdb")
    database = database if database.is_absolute() else root / database
    if database.is_file():
        return database
    if named:
        raise DemoError(f"No research database at {database}.")
    print("Downloading the latest research database...", flush=True)
    fetch(DATABASE_URL, database)
    return database


def environment(database: Path, api_port: int, web_port: int) -> dict[str, str]:
    """The settings of the demo. They override anything in ``.env``."""
    data = ROOT / "data"
    return {
        "IHUB_ENV": "development",
        "IHUB_MAIL_TRANSPORT": "console",
        "IHUB_AUTH_SECRET": secrets.token_urlsafe(48),
        "IHUB_ALLOWED_EMAIL_DOMAIN": "*",
        "IHUB_REQUIRE_SIGN_IN": "true",
        "IHUB_BOOTSTRAP_ADMINS": ADMIN.email,
        "IHUB_PUBLIC_URL": f"http://localhost:{web_port}",
        "IHUB_API_URL": f"http://127.0.0.1:{api_port}",
        "IHUB_DUCKDB_PATH": str(database),
        "IHUB_AUTH_DB_PATH": str(data / "demo-auth.sqlite"),
        "IHUB_WORKSPACE_DB_PATH": str(data / "demo-workspace.sqlite"),
        "IHUB_REPORTING_DB_PATH": str(data / "demo-reporting.sqlite"),
        "IHUB_REPORTING_ENABLED": "true",
        "IHUB_REPORTING_SCHOOL": SCHOOL,
        "PYTHONUNBUFFERED": "1",
    }


def demo_settings(env: dict[str, str]) -> Settings:
    values = {k.lower(): v for k, v in env.items() if k.lower() in Settings.model_fields}
    return Settings(_env_file=None, **values)


# --- the demo accounts -------------------------------------------------------------------------


class _Inbox:
    """Receives a demo sign-in code in memory instead of sending it."""

    code = ""

    def send_sign_in_code(self, to: str, code: str, valid_minutes: int) -> None:
        self.code = code


class DemoAccounts:
    """Signs the demo accounts in, through the application's own sign-in service.

    It uses the same accounts file and secret as the API, so the API accepts the tokens. The
    one difference from the application is that asking for codes is not rate limited here,
    so switching between accounts is never refused.
    """

    def __init__(self, settings: Settings) -> None:
        config = AuthConfig(
            secret=settings.ihub_auth_secret.get_secret_value().encode(),
            allowed_domain=settings.ihub_allowed_email_domain,
            environment="development",
            public_url=settings.ihub_public_url,
            bootstrap_admins=parse_email_list(settings.ihub_bootstrap_admins),
            email_resend_interval=timedelta(0),
            email_max_per_hour=1_000_000,
        )
        store = SqliteAuthStore(settings.ihub_auth_db_path)
        self._inbox = _Inbox()
        self._lock = threading.Lock()
        self.service = AuthService(
            config,
            store,
            tokens=TokenService(config, store.refresh_tokens, utc_now),
            email_codes=EmailCodeService(config, store.email_challenges, self._inbox, utc_now),
            google=None,
            clock=utc_now,
        )

    def sign_in(self, key: str) -> SignInResult:
        account = next((a for a in ACCOUNTS if a.key == key), None)
        if account is None:
            raise DemoError("There is no such demo account.")
        with self._lock:  # one code in the inbox at a time
            self.service.request_email_code(account.email)
            return self.service.finish_email_code(email=account.email, code=self._inbox.code)


def seed(accounts: DemoAccounts, settings: Settings) -> None:
    """Create the demo accounts and give the staff member and head their roles."""
    reporting = build_reporting_service(
        settings, lambda: settings.ihub_duckdb_path, lambda: accounts.service
    )
    principals = {}
    for account in ACCOUNTS:
        token = accounts.sign_in(account.key).access_token
        principals[account.key] = accounts.service.principal(token)
        accounts.service.update_profile(principals[account.key], name=account.name)
    department = next((u.unit_id for u in reporting.units() if u.name == DEPARTMENT), None)
    if department is None:
        raise DemoError(f"The research database has no department called {DEPARTMENT}.")
    for account in ACCOUNTS:
        if account.role:
            user_id = principals[account.key].user_id
            reporting.assign(principals[ADMIN.key], Assignment(user_id, department, account.role))


# --- the one-click sign-in page ----------------------------------------------------------------

_PAGE = """<!doctype html>
<html lang="en-GB"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>iHub demo sign-in</title>
<style>
 body {{ font: 16px/1.5 system-ui, sans-serif; max-width: 34rem; margin: 3rem auto;
        padding: 0 1rem; color: #222; background: #fff }}
 form {{ margin: 0 0 1.25rem }}
 button {{ width: 100%; padding: .8rem; font: inherit; font-weight: 600; color: #fff;
          background: #1f7a96; border: 0; cursor: pointer }}
 p {{ margin: .35rem 0 1rem }} small {{ color: #666 }}
</style></head><body>
<h1>Quarterly reporting demo</h1>
<p>Choose who to be. To switch, come back to this page and choose again.</p>
{forms}
<small>Local demonstration only. Demo accounts, not real sign-in.</small>
</body></html>"""

_FORM = """<form method="post" action="/sign-in">
<input type="hidden" name="secret" value="{secret}">
<input type="hidden" name="account" value="{key}">
<button type="submit">Continue as {button}</button><p>{purpose}</p></form>"""


class _QuietServer(ThreadingHTTPServer):
    def handle_error(self, request: object, client_address: object) -> None:
        if not isinstance(sys.exception(), ConnectionError):  # browsers drop spare connections
            super().handle_error(request, client_address)


def door_server(accounts: DemoAccounts, port: int, web_url: str) -> ThreadingHTTPServer:
    """The sign-in page on 127.0.0.1. See the module docstring for its protections."""
    secret = secrets.token_urlsafe(32)

    class Door(BaseHTTPRequestHandler):
        def log_message(self, *args: object) -> None:
            pass

        def _own_address(self) -> str:
            return f"localhost:{self.server.server_address[1]}"

        def _headers(self, status: int) -> None:
            self.send_response(status)
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; "
                f"form-action http://{self._own_address()} {web_url}",
            )

        def _reply(self, status: int, body: str, kind: str = "text/plain") -> None:
            data = body.encode()
            self._headers(status)
            self.send_header("Content-Type", f"{kind}; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _own_host(self) -> bool:
            # Refuses other names that point at this computer (DNS rebinding).
            return self.headers.get("Host") == self._own_address()

        def do_GET(self) -> None:  # noqa: N802 (name set by http.server)
            if not self._own_host():
                return self._reply(403, "Open this page as http://localhost.")
            if self.path != "/":
                return self._reply(404, "Not found.")
            forms = "".join(
                _FORM.format(
                    secret=secret,
                    key=a.key,
                    button=html.escape(a.button),
                    purpose=html.escape(a.purpose),
                )
                for a in ACCOUNTS
            )
            return self._reply(200, _PAGE.format(forms=forms), "text/html")

        def do_POST(self) -> None:  # noqa: N802 (name set by http.server)
            length = self.headers.get("Content-Length", "")
            if not length.isdigit() or int(length) > 1000:
                return self._reply(400, "Bad request.")
            body = self.rfile.read(int(length)).decode(errors="replace")
            origin = self.headers.get("Origin")
            if not self._own_host() or origin not in (None, f"http://{self._own_address()}"):
                return self._reply(403, "Refused.")
            if self.path != "/sign-in":
                return self._reply(404, "Not found.")
            form = urllib.parse.parse_qs(body)
            given = form.get("secret", [""])[0]
            if not secrets.compare_digest(given.encode(), secret.encode()):
                return self._reply(403, "This page is out of date. Reload it and try again.")
            try:
                tokens = accounts.sign_in(form.get("account", [""])[0])
            except DemoError as error:
                return self._reply(400, str(error))
            self._headers(303)
            self.send_header("Location", f"{web_url}/reporting")
            for name, value, seconds in (
                ("ihub_at", tokens.access_token, tokens.access_expires_in),
                ("ihub_rt", tokens.refresh_token, tokens.refresh_expires_in),
            ):
                cookie = f"{name}={value}; Path=/; Max-Age={seconds}; HttpOnly; SameSite=Lax"
                self.send_header("Set-Cookie", cookie)
            self.send_header("Content-Length", "0")
            self.end_headers()

    return _QuietServer(("127.0.0.1", port), Door)


# --- running -----------------------------------------------------------------------------------


def _quietly(command: list[str], env: dict[str, str], log: Path, failed: str) -> None:
    with log.open("w", encoding="utf-8") as out:
        done = subprocess.run(command, cwd=WEB, env=env, stdout=out, stderr=subprocess.STDOUT)
    if done.returncode != 0:
        raise DemoError(f"{failed} See {log}")


def _start(command: list[str], cwd: Path, env: dict[str, str], log: Path) -> subprocess.Popen:
    with log.open("w", encoding="utf-8") as out:
        return subprocess.Popen(command, cwd=cwd, env=env, stdout=out, stderr=subprocess.STDOUT)


def _wait_for(url: str, process: subprocess.Popen, log: Path, seconds: int = 90) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline and process.poll() is None:
        try:
            with urllib.request.urlopen(url, timeout=5):
                return
        except OSError:
            time.sleep(0.5)
    raise DemoError(f"A server did not start. See {log}")


def run(database: Path, *, fresh: bool, build: bool, open_browser: bool) -> None:
    node, npm = shutil.which("node"), shutil.which("npm")
    if not (node and npm):
        raise DemoError("Install Node 20.9 or later (https://nodejs.org), then run this again.")
    api_port = free_port(API_PORT)
    web_port = free_port(WEB_PORT, {api_port})
    door_port = free_port(DOOR_PORT, {api_port, web_port})
    env = {**os.environ, **environment(database, api_port, web_port)}
    web_url, door_url = f"http://localhost:{web_port}", f"http://localhost:{door_port}/"
    logs = Path(tempfile.mkdtemp(prefix="ihub-reporting-demo-"))

    next_cli = WEB / "node_modules" / "next" / "dist" / "bin" / "next"
    if not next_cli.is_file():
        print("Installing the web packages (first run only)...", flush=True)
        _quietly([npm, "ci"], env, logs / "install.log", "The web packages did not install.")
    if build:
        print("Building the web app (about a minute)...", flush=True)
        # While building, pages log that the API is not running yet, as expected.
        _quietly([npm, "run", "build"], env, logs / "build.log", "The web app did not build.")

    if fresh:
        for old in (ROOT / "data").glob("demo-*.sqlite*"):
            old.unlink()
    settings = demo_settings(env)
    accounts = DemoAccounts(settings)
    seed(accounts, settings)

    processes: list[subprocess.Popen] = []
    door: ThreadingHTTPServer | None = None
    try:
        api_command = [sys.executable, "-m", "uvicorn", "ihub.api.app:app"]
        api = _start([*api_command, "--port", str(api_port)], ROOT, env, logs / "api.log")
        processes.append(api)
        _wait_for(f"http://127.0.0.1:{api_port}/api/health", api, logs / "api.log")
        web_command = [node, str(next_cli), "start", "-H", "127.0.0.1", "-p", str(web_port)]
        web = _start(web_command, WEB, env, logs / "web.log")
        processes.append(web)
        _wait_for(f"http://127.0.0.1:{web_port}/healthz", web, logs / "web.log")
        door = door_server(accounts, door_port, web_url)
        threading.Thread(target=door.serve_forever, daemon=True).start()
        print(f"\nQuarterly reporting is ready. Open:  {door_url}\n")
        print("Choose staff member, head of department or administrator. No code is needed.")
        print("To switch, open that address again. Press Ctrl+C to stop.\n", flush=True)
        if open_browser:
            webbrowser.open(door_url)
        while all(process.poll() is None for process in processes):
            time.sleep(0.5)
        raise DemoError(f"A server stopped unexpectedly. See the logs in {logs}")
    finally:
        if door:
            door.shutdown()
        for process in processes:
            process.terminate()
        for process in processes:
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()


def refuse_deployments() -> None:
    if os.environ.get("K_SERVICE"):  # set by Cloud Run
        raise DemoError("The demo signs people in without a code and never runs in a deployment.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--database", type=Path, help="the research database to use")
    parser.add_argument("--fresh", action="store_true", help="delete the demo records first")
    parser.add_argument("--no-build", action="store_true", help="reuse the last web build")
    parser.add_argument("--no-open", action="store_true", help="do not open the browser")
    args = parser.parse_args()
    try:
        refuse_deployments()
        run(
            find_database(args.database),
            fresh=args.fresh,
            build=not args.no_build,
            open_browser=not args.no_open,
        )
    except DemoError as error:
        print(f"\n{error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nStopped.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

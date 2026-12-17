"""Run quarterly reporting on your own computer, without sign-in codes (ADR-019).

    uv run python scripts/reporting_demo.py [--sample] [--database PATH] [--fresh] [--no-build]
        [--no-open]

It installs the web packages and downloads the latest research database if they are missing,
picks free ports and opens the normal sign-in page. Entering one of the four demo addresses
(staff, head of department, dean, administrator) signs straight in; no code is sent or asked
for. --sample adds made-up records, so the dashboard and reports have something to show.
Press Ctrl+C to stop. Needs uv and Node 20.9 or later.

SECURITY. Signing in without a code exists only here, never in the application, whose sign-in
is unchanged. A small local server stands in front of the web app and answers the sign-in
form itself for the demo addresses; everything else it passes on untouched.

* This folder is left out of the API and web container images, and the script refuses to run
  on the iHub server.
* The local server, the API and the web app listen on 127.0.0.1 only.
* Only the four demo addresses skip the code. The sign-in form must come from this site
  (Origin checked), and requests under any other host name are refused.
* Accounts and records live in git-ignored ``data/demo-*.sqlite`` files, separate from any
  other iHub data on the computer.

TEMPORARY. Once sign-in by email code works for the team, remove the shortcut: ``front_server``
and ``DemoAccounts.sign_in`` for the web page, their tests, and the notes in README.md and
ADR-019.
"""

from __future__ import annotations

import argparse
import http.client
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
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from ihub.auth.config import AuthConfig, parse_email_list, utc_now
from ihub.auth.email_codes import EmailCodeService
from ihub.auth.errors import AuthError
from ihub.auth.models import Principal
from ihub.auth.rbac import Role
from ihub.auth.service import AuthService, SignInResult
from ihub.auth.sqlite_store import SqliteAuthStore
from ihub.auth.tokens import TokenService
from ihub.reporting.factory import build_reporting_service, mart_units
from ihub.reporting.models import Assignment, EntryKind, Period, UnitRole
from ihub.reporting.service import ReportingService
from ihub.reporting.sqlite_store import SqliteReportingStore
from ihub.settings import Settings

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
DATABASE_URL = (
    "https://github.com/DataLab-UNZA/ihub-data-analytics-platform"
    "/releases/latest/download/ihub.duckdb"
)
SCHOOL = "School of Natural and Applied Sciences"
#: The server's settings folder (docs/DEPLOYMENT.md): the demo refuses to run where it exists.
SERVER_SETTINGS = Path("/etc/ihub")
DEPARTMENT = "Pure and Applied Chemistry"
#: The first port tried for each server; the next free one is used when it is taken.
#: People open SITE_PORT; the web app itself runs behind it on WEB_PORT.
API_PORT, SITE_PORT, WEB_PORT = 8000, 3000, 3100
PORTS_TRIED = 40
MAX_BODY = 5_000_000  # bytes; the largest thing the app accepts is a 2 MB photo
#: Headers that describe one connection, so are not passed on.
_HOP_BY_HOP = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
    }
)


@dataclass(frozen=True)
class Account:
    key: str
    email: str
    name: str
    role: UnitRole | None  # the reporting role in the demo department
    purpose: str


ACCOUNTS = (
    Account(
        "staff",
        "staff@demo.example.org",
        "Demo Chemistry Lecturer",
        UnitRole.CONTRIBUTOR,
        "add and submit activities",
    ),
    Account(
        "head",
        "head@demo.example.org",
        "Demo Head of Chemistry",
        UnitRole.HEAD,
        "approve or return them",
    ),
    Account(
        "dean",
        "dean@demo.example.org",
        "Demo Dean of the School",
        UnitRole.DEAN,
        "see the school's dashboard and approve staffing",
    ),
    Account(
        "admin",
        "admin@demo.example.org",
        "Demo Administrator",
        None,
        "assign people and lock a quarter",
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


def _receive(url: str, part: Path) -> None:
    """Add to ``part`` what is still missing of ``url``; raise OSError if it stops short."""
    have = part.stat().st_size if part.exists() else 0
    request = urllib.request.Request(url, headers={"Range": f"bytes={have}-"} if have else {})
    with urllib.request.urlopen(request, timeout=60) as response:
        if response.status != 206:  # the whole file is coming: start again
            have = 0
        length = response.headers.get("Content-Length")
        total = have + int(length) if length else None
        shown = 0
        with part.open("ab" if have else "wb") as out:
            while chunk := response.read(1 << 16):
                out.write(chunk)
                have += len(chunk)
                if total and have * 10 // total > shown:
                    shown = have * 10 // total
                    print(f"  {shown * 10}% of {total // 1_000_000} MB", flush=True)
    if total is not None and have < total:
        raise OSError("the download was cut short")


def download(url: str, target: Path, attempts: int = 8) -> None:
    """Save ``url`` as ``target``, carrying on after interruptions and leaving no
    half-written file behind.
    """
    part = target.with_name(target.name + ".part")
    target.parent.mkdir(parents=True, exist_ok=True)
    part.unlink(missing_ok=True)  # an old part may belong to an older release
    for attempt in range(1, attempts + 1):
        try:
            _receive(url, part)
            part.replace(target)
            return
        except (OSError, http.client.HTTPException) as error:
            problem = error
            if attempt < attempts:
                print(f"  Interrupted ({error}). Trying again...", flush=True)
                time.sleep(2)
    part.unlink(missing_ok=True)
    raise DemoError(
        f"The research database could not be downloaded ({problem}).\n"
        f"Save {url} yourself, then run again with --database PATH."
    )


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

    def send_lockout_notice(self, to: str, locked_minutes: int) -> None:
        """Demo accounts always enter the right code, so they are never locked."""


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
            # Demo accounts sign in with one click and never set up an app (ADR-031).
            require_second_factor=False,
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
            result = self.service.finish_email_code(email=account.email, code=self._inbox.code)
        if not isinstance(result, SignInResult):
            raise DemoError("This demo account has two-step sign-in set up.")
        return result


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
    department = next((u for u in reporting.units() if u.name == DEPARTMENT), None)
    if department is None:
        raise DemoError(f"The research database has no department called {DEPARTMENT}.")
    for account in ACCOUNTS:
        if account.role:
            user_id = principals[account.key].user_id
            unit = department.school_id if account.role is UnitRole.DEAN else department.unit_id
            reporting.assign(principals[ADMIN.key], Assignment(user_id, unit, account.role))


# --- made-up records (--sample) ----------------------------------------------------------------

_RANKS = ("professors", "senior_lecturers", "lecturers_phd", "lecturers_without_phd")


def _sample_activity(department: str, number: int, later: bool) -> list[tuple[str, dict]]:
    """Made-up records of one department's quarter; ``later`` quarters hold a little more."""
    tag = f"Sample: {department}, {'later' if later else 'earlier'} quarter"
    staffing = {
        f"{rank}_{sex}": (number + index + (sex == "male")) % 5 + 1
        for index, rank in enumerate(_RANKS)
        for sex in ("female", "male")
    }
    staffing |= {
        "technical_support": 3 + number,
        "postdocs": number,
        "phd_students": 4 + number,
        "masters_students": 12 + 3 * number,
    }
    records: list[tuple[str, dict]] = [("staffing", staffing)]
    for index in range(number + (3 if later else 1)):
        title = f"{tag}: publication {index + 1}"
        records.append(
            ("publication", {"title": title, "publication_type": "journal_article", "year": 2026})
        )
    for index, status in enumerate(("ongoing", "ongoing", "completed")[: 2 + later]):
        project = {
            "title": f"{tag}: project {index + 1}",
            "funding": ("self_generated", "external_collaborative")[index % 2],
            "status": status,
            "principal_investigator": "Sample investigator",
            "end_date": "2026-03-31" if index == 0 else "2027-12-31",
        }
        if project["funding"] == "external_collaborative":
            value = {"currency": "USD", "amount_minor": 12_000_000}
            share = {"currency": "USD", "amount_minor": 3_000_000}
            project |= {"funder": "Sample partner", "total_value": value}
            project["school_allocation"] = share
        records.append(("project", project))
    amount = {"currency": ("ZMW", "USD", "EUR")[number % 3], "amount_minor": 2_500_000}
    for index, outcome in enumerate(("submitted", "awarded")[: 1 + later]):
        grant = {
            "title": f"{tag}: grant {index + 1}",
            "funder": "Sample research fund",
            "outcome": outcome,
            "amount": amount,
        }
        records.append(("grant", grant))
    if later and number == 0:
        patent = {"title": f"{tag}: patent", "innovation_type": "patent"}
        records.append(("innovation", patent))
    conference = {"title": f"{tag}: conference", "scope": "local", "role": "presented"}
    records.append(("conference", conference))
    records.append(("plan", {"description": f"{tag}: hold a departmental research seminar."}))
    return records


def sample(settings: Settings, period: Period) -> None:
    """Approved, made-up records for three departments in ``period`` and the quarter before.

    They are entered through the reporting service with stand-in people whose roles are removed
    again afterwards. Does nothing if the demo already holds approved records.
    """
    names: dict[str, str] = {}
    reporting = ReportingService(
        SqliteReportingStore(settings.ihub_reporting_db_path),
        mart_units(lambda: settings.ihub_duckdb_path, settings.ihub_reporting_school),
        lambda _: True,
        name_of=names.get,
    )
    admin = Principal("sample-admin", "sample@demo.invalid", Role.ADMIN)
    if reporting.entries(admin):
        return
    staff, head, dean = (
        Principal(f"sample-{key}", "sample@demo.invalid", Role.MEMBER)
        for key in ("staff", "head", "dean")
    )
    departments = [u for u in reporting.units() if u.kind == "department"]
    chosen = [u for u in departments if u.name == DEPARTMENT]
    chosen += [u for u in departments if u.name != DEPARTMENT][:2]
    for number, unit in enumerate(chosen):
        roles = [
            Assignment(staff.user_id, unit.unit_id, UnitRole.CONTRIBUTOR),
            Assignment(head.user_id, unit.unit_id, UnitRole.HEAD),
            Assignment(dean.user_id, unit.school_id, UnitRole.DEAN),
        ]
        for role in roles:
            reporting.assign(admin, role)
        for when, later in ((period.previous(), False), (period, True)):
            if when is None:
                continue
            for kind, data in _sample_activity(unit.name, number, later):
                author, reviewer = (head, dean) if kind == "staffing" else (staff, head)
                entry = reporting.create(
                    author,
                    period=when,
                    department_id=unit.unit_id,
                    kind=EntryKind(kind),
                    data=data,
                )
                sent = reporting.submit(author, entry.entry_id, version=entry.version)
                reporting.review(reviewer, sent.entry_id, version=sent.version, approve=True)
        for role in roles:
            reporting.unassign(admin, role)


def this_quarter() -> Period:
    today = utc_now()
    return Period(today.year, (today.month - 1) // 3 + 1)


# --- the local server in front of the web app --------------------------------------------------


def _next_page(wanted: str) -> str:
    """Where to go after signing in: a path on this site, by default the reporting page."""
    safe = wanted.startswith("/") and not wanted.startswith("//")
    safe = safe and "\\" not in wanted and wanted.isprintable() and wanted.isascii()
    return wanted if safe and wanted != "/overview" else "/reporting"


class _QuietServer(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request: object, client_address: object) -> None:
        if not isinstance(sys.exception(), ConnectionError):  # browsers drop spare connections
            super().handle_error(request, client_address)


def front_server(accounts: DemoAccounts, port: int, web_port: int) -> ThreadingHTTPServer:
    """The address people open. See the module docstring for its protections."""

    class Front(BaseHTTPRequestHandler):
        def log_message(self, *args: object) -> None:
            pass

        def _own_address(self) -> str:
            return f"localhost:{self.server.server_address[1]}"

        def _refuse(self, status: int, message: str) -> None:
            data = message.encode()
            self.send_response(status)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _handle(self) -> None:
            length = self.headers.get("Content-Length", "0")
            if self.headers.get("Transfer-Encoding") or not length.isdigit():
                return self._refuse(411, "The request must say how long it is.")
            if int(length) > MAX_BODY:
                return self._refuse(413, "That is too large.")
            body = self.rfile.read(int(length))
            # Refuses other names that point at this computer (DNS rebinding).
            if self.headers.get("Host") != self._own_address():
                return self._refuse(403, f"Open http://{self._own_address()} instead.")
            if self.command == "POST" and urllib.parse.urlsplit(self.path).path == "/auth/email":
                form = urllib.parse.parse_qs(body.decode(errors="replace"))
                email = form.get("email", [""])[0].strip().lower()
                account = next((a for a in ACCOUNTS if a.email == email), None)
                if account:
                    return self._sign_in(account, form.get("next", [""])[0])
            return self._forward(body)

        # The names are set by http.server; every method is handled the same way.
        do_GET = do_HEAD = do_POST = do_PUT = do_PATCH = do_DELETE = _handle  # noqa: N815

        def _sign_in(self, account: Account, wanted: str) -> None:
            if self.headers.get("Origin") != f"http://{self._own_address()}":
                return self._refuse(403, "The sign-in form must be sent from this site.")
            tokens = accounts.sign_in(account.key)
            self.send_response(303)
            self.send_header("Location", _next_page(wanted))
            self.send_header("Cache-Control", "no-store")
            for name, value, seconds in (
                ("ihub_at", tokens.access_token, tokens.access_expires_in),
                ("ihub_rt", tokens.refresh_token, tokens.refresh_expires_in),
            ):
                cookie = f"{name}={value}; Path=/; Max-Age={seconds}; HttpOnly; SameSite=Lax"
                self.send_header("Set-Cookie", cookie)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def _cookies(self, header: str) -> str:
            """Drop an access token left by an earlier run, which would trap the browser
            between the sign-in page and the app until it expired.
            """
            try:
                token = SimpleCookie(header).get("ihub_at")
            except CookieError:
                token = None
            if token is None:
                return header
            try:
                accounts.service.principal(token.value)
            except AuthError:
                parts = [part.strip() for part in header.split(";")]
                return "; ".join(part for part in parts if not part.startswith("ihub_at="))
            return header

        def _forward(self, body: bytes) -> None:
            upstream = http.client.HTTPConnection("127.0.0.1", web_port, timeout=60)
            try:
                upstream.putrequest(
                    self.command, self.path, skip_host=True, skip_accept_encoding=True
                )
                for name, value in self.headers.items():
                    if name.lower() == "cookie":
                        value = self._cookies(value)
                    if name.lower() not in _HOP_BY_HOP:
                        upstream.putheader(name, value)
                upstream.putheader("Connection", "close")
                upstream.endheaders(body or None)
                answer = upstream.getresponse()
            except (OSError, http.client.HTTPException):
                upstream.close()
                return self._refuse(502, "The web app did not answer.")
            try:
                self.send_response_only(answer.status, answer.reason)
                for name, value in answer.getheaders():
                    if name.lower() not in _HOP_BY_HOP:
                        self.send_header(name, value)
                self.end_headers()
                while chunk := answer.read1(65536):  # pages arrive in parts
                    self.wfile.write(chunk)
                    self.wfile.flush()
            finally:
                upstream.close()

    return _QuietServer(("127.0.0.1", port), Front)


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


def run(
    database: Path, *, fresh: bool, build: bool, open_browser: bool, samples: bool = False
) -> None:
    node, npm = shutil.which("node"), shutil.which("npm")
    if not (node and npm):
        raise DemoError("Install Node 20.9 or later (https://nodejs.org), then run this again.")
    api_port = free_port(API_PORT)
    site_port = free_port(SITE_PORT, {api_port})
    web_port = free_port(WEB_PORT, {api_port, site_port})
    env = {**os.environ, **environment(database, api_port, site_port)}
    login_url = f"http://localhost:{site_port}/login"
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
    if samples:
        sample(settings, this_quarter())

    processes: list[subprocess.Popen] = []
    front: ThreadingHTTPServer | None = None
    try:
        api_command = [sys.executable, "-m", "uvicorn", "ihub.api.app:app"]
        api = _start([*api_command, "--port", str(api_port)], ROOT, env, logs / "api.log")
        processes.append(api)
        _wait_for(f"http://127.0.0.1:{api_port}/api/health", api, logs / "api.log")
        web_command = [node, str(next_cli), "start", "-H", "127.0.0.1", "-p", str(web_port)]
        web = _start(web_command, WEB, env, logs / "web.log")
        processes.append(web)
        _wait_for(f"http://127.0.0.1:{web_port}/healthz", web, logs / "web.log")
        front = front_server(accounts, site_port, web_port)
        threading.Thread(target=front.serve_forever, daemon=True).start()
        print(f"\nQuarterly reporting is ready. Open:  {login_url}\n")
        print("Enter one of these emails. No code is needed.")
        for account in ACCOUNTS:
            print(f"  {account.email:<26} {account.purpose}")
        print("\nTo switch, sign out and enter another. Press Ctrl+C to stop.\n", flush=True)
        if open_browser:
            webbrowser.open(login_url)
        while all(process.poll() is None for process in processes):
            time.sleep(0.5)
        raise DemoError(f"A server stopped unexpectedly. See the logs in {logs}")
    finally:
        if front:
            front.shutdown()
        for process in processes:
            process.terminate()
        for process in processes:
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()


def refuse_deployments() -> None:
    if SERVER_SETTINGS.exists():  # the iHub server
        raise DemoError("The demo signs people in without a code and never runs in a deployment.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--database", type=Path, help="the research database to use")
    parser.add_argument("--fresh", action="store_true", help="delete the demo records first")
    parser.add_argument("--sample", action="store_true", help="add made-up records")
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
            samples=args.sample,
        )
    except DemoError as error:
        print(f"\n{error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nStopped.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

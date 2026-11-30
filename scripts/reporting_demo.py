"""Run quarterly reporting on your own computer, with demo accounts (ADR-019).

    uv run python scripts/reporting_demo.py [--database PATH] [--fresh] [--no-build]

It builds the web app, starts the API and the web app on this computer only, creates a staff,
head of department and administrator account, and prints each sign-in code in this terminal
(no email is sent). Press Ctrl+C to stop.

Everything here is for local demonstrations. It runs with IHUB_ENV=development, listens on
127.0.0.1 only, and keeps its accounts and records in git-ignored ``data/demo-*.sqlite``
files, so it never touches your other accounts or anything deployed.

Needs: ``uv sync``, ``npm install`` in web/, and a research database
(``gh release download -p ihub.duckdb -D data``).
"""

from __future__ import annotations

import argparse
import json
import os
import queue
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
API_PORT, WEB_PORT = 8000, 3000
API_URL = f"http://127.0.0.1:{API_PORT}"
WEB_URL = f"http://localhost:{WEB_PORT}"
SCHOOL = "School of Natural and Applied Sciences"
DEPARTMENT = "Pure and Applied Chemistry"

ADMIN = "admin@demo.example.org"
HEAD = "head@demo.example.org"
STAFF = "staff@demo.example.org"
#: email -> (display name, reporting role in the demo department or None, what to try)
ACCOUNTS: dict[str, tuple[str, str | None, str]] = {
    STAFF: ("Demo Chemistry Lecturer", "contributor", "add and submit activities"),
    HEAD: ("Demo Head of Chemistry", "head", "approve or return them"),
    ADMIN: ("Demo Administrator", None, "assign people and lock a quarter"),
}

_TO = re.compile(r"To: (\S+) \|")
_CODE = re.compile(r"^\s+(\d{6})\s*$")

#: (method, path, JSON body or None, access token or None) -> the decoded JSON answer.
Call = Callable[[str, str, dict[str, Any] | None, str | None], Any]


class DemoError(Exception):
    """Something the person running the demo can put right."""


class CodeWatcher:
    """Picks sign-in codes out of the API's console mail, one line at a time."""

    def __init__(self) -> None:
        self._to: str | None = None

    def feed(self, line: str) -> tuple[str, str] | None:
        """``(email, code)`` when ``line`` completes a sign-in message, else None."""
        if to := _TO.search(line):
            self._to = to.group(1)
        elif self._to and (code := _CODE.match(line)):
            found = (self._to, code.group(1))
            self._to = None
            return found
        return None


def environment(database: Path) -> dict[str, str]:
    """The settings of the demo. They override anything in ``.env``."""
    data = ROOT / "data"
    return {
        "IHUB_ENV": "development",
        "IHUB_MAIL_TRANSPORT": "console",
        "IHUB_AUTH_SECRET": secrets.token_urlsafe(48),
        "IHUB_ALLOWED_EMAIL_DOMAIN": "*",
        "IHUB_REQUIRE_SIGN_IN": "true",
        "IHUB_BOOTSTRAP_ADMINS": ADMIN,
        "IHUB_PUBLIC_URL": WEB_URL,
        "IHUB_API_URL": API_URL,
        "IHUB_DUCKDB_PATH": str(database),
        "IHUB_AUTH_DB_PATH": str(data / "demo-auth.sqlite"),
        "IHUB_WORKSPACE_DB_PATH": str(data / "demo-workspace.sqlite"),
        "IHUB_REPORTING_DB_PATH": str(data / "demo-reporting.sqlite"),
        "IHUB_REPORTING_ENABLED": "true",
        "IHUB_REPORTING_SCHOOL": SCHOOL,
        "PYTHONUNBUFFERED": "1",
    }


def seed(call: Call, code_for: Callable[[str], str]) -> None:
    """Create the demo accounts and give the staff member and head their roles.

    Uses the public API, as a person would. Safe to run again.

    :param code_for: Returns the sign-in code just sent to an address.
    """
    tokens: dict[str, str] = {}
    ids: dict[str, str] = {}
    for email, (name, _, _) in ACCOUNTS.items():
        call("POST", "/api/auth/email/request", {"email": email}, None)
        body = {"email": email, "code": code_for(email)}
        tokens[email] = call("POST", "/api/auth/email/verify", body, None)["access_token"]
        ids[email] = call("PATCH", "/api/auth/me", {"name": name}, tokens[email])["id"]
    admin = tokens[ADMIN]
    units = call("GET", "/api/reporting/me", None, admin)["units"]
    department = next((u["unit_id"] for u in units if u["name"] == DEPARTMENT), None)
    if department is None:
        raise DemoError(f"The research database has no department called {DEPARTMENT}.")
    for email, (_, role, _) in ACCOUNTS.items():
        if role:
            assignment = {"user_id": ids[email], "unit_id": department, "role": role}
            call("POST", "/api/reporting/assignments", assignment, admin)


def http_call(method: str, path: str, body: dict[str, Any] | None, token: str | None) -> Any:
    request = urllib.request.Request(API_URL + path, method=method)
    request.add_header("Content-Type", "application/json")
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(request, data=data, timeout=30) as response:
            return json.load(response) if response.status != 204 else None
    except urllib.error.HTTPError as error:
        detail = error.read().decode(errors="replace")
        raise DemoError(f"{method} {path} failed ({error.code}): {detail}") from None


def _find_database(given: Path | None) -> Path:
    configured = os.environ.get("IHUB_DUCKDB_PATH")
    database = given or Path(configured or "data/ihub.duckdb")
    database = database if database.is_absolute() else ROOT / database
    if not database.is_file():
        raise DemoError(
            f"No research database at {database}.\n"
            "Download the latest one:  gh release download -p ihub.duckdb -D data\n"
            "or name yours with:       --database PATH"
        )
    return database


def _check_port(port: int) -> None:
    with socket.socket() as probe:
        probe.settimeout(1)
        if probe.connect_ex(("127.0.0.1", port)) == 0:
            raise DemoError(f"Port {port} is in use. Stop the server running there, then retry.")


def _wait_for(url: str, process: subprocess.Popen, log: Path, seconds: int = 90) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline and process.poll() is None:
        try:
            with urllib.request.urlopen(url, timeout=5):
                return
        except OSError:
            time.sleep(0.5)
    raise DemoError(f"A server did not start. See {log}")


def _start_api(env: dict[str, str], log: Path, codes: queue.Queue) -> subprocess.Popen:
    """Start the API, copy its output to ``log`` and queue every sign-in code it prints."""
    process = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "ihub.api.app:app", "--port", str(API_PORT)],
        cwd=ROOT,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )

    def relay() -> None:
        watcher = CodeWatcher()
        with log.open("w", encoding="utf-8") as out:
            for line in process.stdout:
                out.write(line)
                out.flush()
                if found := watcher.feed(line):
                    codes.put(found)

    threading.Thread(target=relay, daemon=True).start()
    return process


def _banner() -> None:
    print(f"\nQuarterly reporting is ready:  {WEB_URL}/reporting\n")
    print("Sign in with one of these. The code appears here, not in your email.")
    for email, (_, _, purpose) in ACCOUNTS.items():
        print(f"  {email:<26} {purpose}")
    print("\nTo switch account, sign out first. If asked to wait for a code, wait 30 seconds.")
    print("Press Ctrl+C to stop.\n", flush=True)


def _build(npm: str, env: dict[str, str], log: Path) -> None:
    """Build quietly: while building, pages log that the API is not running yet, as expected."""
    with log.open("w", encoding="utf-8") as out:
        done = subprocess.run(
            [npm, "run", "build"], cwd=WEB, env=env, stdout=out, stderr=subprocess.STDOUT
        )
    if done.returncode != 0:
        raise DemoError(f"The web app did not build. See {log}")


def run(database: Path, *, fresh: bool, build: bool) -> None:
    node, npm = shutil.which("node"), shutil.which("npm")
    next_cli = WEB / "node_modules" / "next" / "dist" / "bin" / "next"
    if not (node and npm and next_cli.is_file()):
        raise DemoError("Install Node 20.9 or later, then run:  cd web && npm install")
    for port in (API_PORT, WEB_PORT):
        _check_port(port)
    env = {**os.environ, **environment(database)}
    if fresh:
        for old in (ROOT / "data").glob("demo-*.sqlite*"):
            old.unlink()
    logs = Path(tempfile.mkdtemp(prefix="ihub-reporting-demo-"))
    if build:
        print("Building the web app (about a minute)...", flush=True)
        _build(npm, env, logs / "build.log")
    codes: queue.Queue[tuple[str, str]] = queue.Queue()
    processes: list[subprocess.Popen] = []

    def code_for(email: str) -> str:
        try:
            while True:
                to, code = codes.get(timeout=15)
                if to == email:
                    return code
        except queue.Empty:
            raise DemoError(f"No sign-in code arrived. See {logs / 'api.log'}") from None

    try:
        api = _start_api(env, logs / "api.log", codes)
        processes.append(api)
        _wait_for(f"{API_URL}/api/health", api, logs / "api.log")
        marker = ROOT / "data" / "demo-reporting.sqlite.seeded"  # removed by --fresh
        if fresh or not marker.exists():
            print("Creating the demo accounts...", flush=True)
            seed(http_call, code_for)
            marker.touch()
        with (logs / "web.log").open("w", encoding="utf-8") as web_log:
            web = subprocess.Popen(
                [node, str(next_cli), "start", "-H", "127.0.0.1", "-p", str(WEB_PORT)],
                cwd=WEB,
                env=env,
                stdout=web_log,
                stderr=subprocess.STDOUT,
            )
        processes.append(web)
        _wait_for(f"http://127.0.0.1:{WEB_PORT}/healthz", web, logs / "web.log")
        _banner()
        while all(process.poll() is None for process in processes):
            try:
                email, code = codes.get(timeout=0.5)
            except queue.Empty:
                continue
            print(f"  Sign-in code for {email}:  {code}", flush=True)
        raise DemoError(f"A server stopped unexpectedly. See the logs in {logs}")
    finally:
        for process in processes:
            process.terminate()
        for process in processes:
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--database", type=Path, help="the research database to use")
    parser.add_argument("--fresh", action="store_true", help="delete the demo records first")
    parser.add_argument("--no-build", action="store_true", help="reuse the last web build")
    args = parser.parse_args()
    try:
        run(_find_database(args.database), fresh=args.fresh, build=not args.no_build)
    except DemoError as error:
        print(f"\n{error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nStopped.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

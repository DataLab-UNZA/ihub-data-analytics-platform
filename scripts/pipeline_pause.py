"""Pause the weekly data refresh for a while, and turn it back on.

The Pipeline workflow runs every Monday and, once it has built the data, installs it on the
server. Before an important day (a demonstration, an examination board) nobody wants a refresh
that might go wrong. This script keeps one GitHub repository variable, ``PIPELINE_PAUSED_UNTIL``,
holding a date. The workflow's first job runs ``check`` and skips the scheduled run while that
date has not passed. The pause therefore ends by itself the day after the date, so it cannot be
forgotten. A run started by hand is never held back.

Run these on a computer where the GitHub CLI (``gh``) is signed in to an account that may
change the repository's variables::

    python scripts/pipeline_pause.py pause                    # until the coming Monday, inclusive
    python scripts/pipeline_pause.py pause --until 2026-12-28
    python scripts/pipeline_pause.py status
    python scripts/pipeline_pause.py resume                   # turn the refresh back on now
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

VARIABLE = "PIPELINE_PAUSED_UNTIL"
MONDAY = 0


@dataclass(frozen=True)
class Decision:
    """Whether a Pipeline run should go ahead, and why, in words for the run's summary."""

    run: bool
    reason: str


def parse_date(text: str) -> date:
    """Read a ``YYYY-MM-DD`` date, or say plainly what is wrong with it."""
    try:
        return date.fromisoformat(text.strip())
    except ValueError as error:
        raise ValueError(
            f"'{text}' is not a date; write it as YYYY-MM-DD, for example 2026-12-21"
        ) from error


def next_monday(today: date) -> date:
    """Today if it is a Monday, otherwise the coming Monday."""
    return today + timedelta(days=(MONDAY - today.weekday()) % 7)


def decide(event: str, paused_until: str, today: date) -> Decision:
    """Decide whether this run goes ahead.

    A run started by hand always does. A scheduled run is skipped on and before the paused-until
    date. A blank value means no pause. A value that is not a date is ignored, with a warning,
    rather than stopping the refresh for good by mistake.
    """
    if event != "schedule":
        return Decision(True, "Started by hand: runs whatever the pause says.")
    if not paused_until.strip():
        return Decision(True, "No pause is set.")
    try:
        until = parse_date(paused_until)
    except ValueError as error:
        return Decision(True, f"The pause is ignored: {error}.")
    if today <= until:
        return Decision(
            False,
            f"Paused until {until.isoformat()} (today is {today.isoformat()}). No refresh now.",
        )
    return Decision(True, f"The pause ended on {until.isoformat()}. Back to normal.")


def check(environ: dict[str, str], today: date) -> Decision:
    """The workflow's gate: decide, then write the answer for the next job and the summary."""
    decision = decide(environ.get("EVENT", ""), environ.get(VARIABLE, ""), today)
    print(decision.reason)
    if output := environ.get("GITHUB_OUTPUT"):
        with open(output, "a", encoding="utf-8") as handle:
            handle.write(f"run={'true' if decision.run else 'false'}\n")
    if summary := environ.get("GITHUB_STEP_SUMMARY"):
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write(f"{decision.reason}\n")
    return decision


def gh(*arguments: str) -> int:
    """Run the GitHub CLI with fixed arguments and return its exit code."""
    program = shutil.which("gh")
    if program is None:
        print("The GitHub CLI (gh) is not installed or not on the path.", file=sys.stderr)
        return 1
    return subprocess.run([program, *arguments], check=False).returncode  # noqa: S603


def main(argv: list[str] | None = None) -> int:
    """The command line: check, pause, resume or status."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check", help="used by the workflow: decide whether this run goes ahead")
    pause = commands.add_parser("pause", help="skip scheduled refreshes up to and including a date")
    pause.add_argument("--until", help="YYYY-MM-DD; default: the coming Monday")
    commands.add_parser("resume", help="turn the weekly refresh back on now")
    commands.add_parser("status", help="show whether a pause is set")
    args = parser.parse_args(argv)
    today = datetime.now(UTC).date()

    if args.command == "check":
        check(dict(os.environ), today)
        return 0
    if args.command == "pause":
        until = parse_date(args.until) if args.until else next_monday(today)
        if until < today:
            print(
                f"{until.isoformat()} is in the past, so it would pause nothing.", file=sys.stderr
            )
            return 1
        code = gh("variable", "set", VARIABLE, "--body", until.isoformat())
        if code == 0:
            print(f"Scheduled refreshes are paused up to and including {until.isoformat()}.")
            print("Turn them back on sooner with: python scripts/pipeline_pause.py resume")
        return code
    if args.command == "resume":
        code = gh("variable", "delete", VARIABLE)
        if code == 0:
            print("The weekly refresh is on again.")
        return code
    return gh("variable", "get", VARIABLE)


if __name__ == "__main__":
    sys.exit(main())

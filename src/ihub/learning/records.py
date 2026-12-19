"""Cleaning Moodle log rows into learning events (ADR-036): staging and intermediate.

This is where people stop being people. The log names the person and gives their address; an
:class:`Event` holds neither. The Moodle user id inside each description becomes a keyed hash
(HMAC-SHA-256), so the same person is recognised across courses and days without being
identifiable, and the key never leaves the server.

Moodle logs carry no event id and time only to the minute, so two identical rows in one minute
are two real events. A re-download of the same course repeats rows, and is told apart from
real repeats by counting: for each distinct row, the most any one file holds is kept.
"""

from __future__ import annotations

import hashlib
import hmac
import html
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from ihub.learning.extract import RawRow

TIME_FORMATS = ("%d/%m/%y, %H:%M", "%d/%m/%Y, %H:%M")
"""Moodle writes day first, in the server's time zone, with a two-digit year."""

_ACTOR = re.compile(r"user with id '(-?\d+)'")
_COURSE_TITLE = re.compile(r"^Course:\s*(.+)$")
_CONTEXT_TITLE = re.compile(r"^[A-Za-z ]+:\s*(?:\[[^\]]*\]\s*)?(.+)$")

#: Moodle component to the plain name of the activity type.
KINDS: dict[str, str] = {
    "File": "Files",
    "URL": "Links and videos",
    "Quiz": "Quizzes",
    "Assignment": "Assignments",
    "Page": "Pages",
    "Forum": "Forums",
    "Questionnaire": "Questionnaires",
}
KIND_ORDER: tuple[str, ...] = tuple(KINDS.values())

MODULE_VIEWED = "Course module viewed"
COURSE_VIEWED = "Course viewed"
QUIZ_STARTED = "Quiz attempt started"
QUIZ_SUBMITTED = "Quiz attempt submitted"

#: Events where a learner does something rather than looks.
INTERACTIONS = frozenset(
    {
        QUIZ_STARTED,
        QUIZ_SUBMITTED,
        "A submission has been submitted.",
        "Submission form viewed.",
        "Some content has been posted.",
        "Discussion created",
        "Response submitted",
    }
)

#: Events only a person who runs the course does. Anyone seen doing one is set aside as staff,
#: because the logs have no role column (a participants export would settle it).
STAFF_MARKERS = frozenset(
    {
        "Question created",
        "Question deleted",
        "Course module created",
        "Course module updated",
        "Grade item updated",
        "Quiz edit page viewed",
        "Log report viewed",
        "Grading table viewed",
        "Calendar event updated",
    }
)
AUTOMATIC_ORIGINS = frozenset({"cli", "restore"})
"""Rows made by Moodle's own scheduled jobs or a restore, never by a person at a screen."""


@dataclass(frozen=True)
class Event:
    """One thing that happened in a course. No name, no address, no description."""

    course: str
    when: datetime
    learner: str | None
    event: str
    kind: str | None
    resource: str | None
    interaction: bool
    staff_marker: bool
    fingerprint: str


class Pseudonymiser:
    """Turns a Moodle user id into a short keyed hash that cannot be reversed without the key."""

    def __init__(self, key: bytes) -> None:
        if not key:
            raise ValueError("A pseudonymisation key is required.")
        self._key = key

    def __call__(self, user_id: int) -> str:
        """The hash for one Moodle user id."""
        digest = hmac.new(self._key, f"moodle-user:{user_id}".encode(), hashlib.sha256)
        return digest.hexdigest()[:16]


def parse_time(text: str) -> datetime | None:
    """A Moodle log time, or None when it is not one."""
    for pattern in TIME_FORMATS:
        try:
            return datetime.strptime(text.strip(), pattern)  # noqa: DTZ007  # server time, no zone given
        except ValueError:
            continue
    return None


def acting_user_id(description: str) -> int | None:
    """The Moodle id of whoever acted: the first user id in the description.

    A negative id is Moodle itself (a scheduled job, an automatic mark), so it gives None.
    """
    found = _ACTOR.search(description)
    if found is None:
        return None
    user_id = int(found.group(1))
    return user_id if user_id > 0 else None


def resource_title(context: str, kind: str | None) -> str | None:
    """The material's own title from the context ("File: [PDF] notes" gives "notes")."""
    if kind is None or kind in {"Quizzes", "Forums", "Questionnaires"}:
        return None
    found = _CONTEXT_TITLE.match(context)
    return html.unescape(found.group(1)).strip() if found else None


def clean(row: RawRow, pseudonym: Pseudonymiser) -> Event | None:
    """One log row as an event, or None when its time is not readable."""
    values = row.values
    when = parse_time(values["Time"])
    if when is None:
        return None
    description = values["Description"]
    user_id = acting_user_id(description)
    name = values["Event name"]
    kind = KINDS.get(values["Component"])
    origin = values.get("Origin", "").lower()
    learner = pseudonym(user_id) if user_id and origin not in AUTOMATIC_ORIGINS else None
    return Event(
        course=row.course,
        when=when,
        learner=learner,
        event=name,
        kind=kind,
        resource=resource_title(values["Event context"], kind),
        interaction=name in INTERACTIONS,
        staff_marker=name in STAFF_MARKERS and origin not in AUTOMATIC_ORIGINS,
        fingerprint=hashlib.sha256(f"{values['Event context']}|{description}".encode()).hexdigest()[
            :16
        ],
    )


def _base(event: Event) -> tuple[object, ...]:
    return (event.course, event.when, event.learner, event.event, event.fingerprint)


def deduplicate(per_file: dict[str, list[Event]]) -> tuple[list[Event], int]:
    """Merge the files of a course: for each distinct row, keep the most any one file holds."""
    kept: dict[tuple[object, ...], tuple[int, Event]] = {}
    for events in per_file.values():
        for base, group in _grouped(events).items():
            if base not in kept or len(group) > kept[base][0]:
                kept[base] = (len(group), group[0])
    merged = [event for count, event in kept.values() for _ in range(count)]
    return merged, sum(len(events) for events in per_file.values()) - len(merged)


def _grouped(events: Iterable[Event]) -> dict[tuple[object, ...], list[Event]]:
    groups: dict[tuple[object, ...], list[Event]] = {}
    for event in events:
        groups.setdefault(_base(event), []).append(event)
    return groups


def course_titles(rows: Iterable[RawRow]) -> dict[str, str]:
    """Each course's title, from its own "Course: ..." context rows (the most common wins)."""
    seen: dict[str, Counter[str]] = {}
    for row in rows:
        found = _COURSE_TITLE.match(row.values["Event context"])
        if found:
            seen.setdefault(row.course, Counter())[html.unescape(found.group(1)).strip()] += 1
    return {course: titles.most_common(1)[0][0] for course, titles in seen.items()}

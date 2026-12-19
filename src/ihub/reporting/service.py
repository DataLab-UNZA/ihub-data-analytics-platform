"""The rules of quarterly reporting: the only entry point the routes use.

Who may do what is decided here from the signed-in :class:`Principal` and the assignments in
the store, never from anything the request claims:

* a **contributor** or **head** of a department creates entries in it; only the author changes,
  submits or deletes an entry, and only while it is a draft or was returned;
* **staffing** returns are for heads of department only (ADR-020);
* the department's **head**, or the school's **dean**, approves or returns a submitted entry,
  never their own;
* people see the entries they wrote or joined, plus the submitted, returned and approved
  entries of the units they review; drafts are private to their authors;
* the school's **dean** or a reporting administrator locks a quarter, after which nothing in it
  changes.

A record the person may not see is reported as missing, so ids cannot be probed.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Collection
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime
from typing import Any

from pydantic import ValidationError

from ihub.auth.errors import (
    ConflictError,
    InvalidRequestError,
    NotFoundError,
    PermissionDeniedError,
    RateLimitedError,
)
from ihub.auth.models import Principal
from ihub.auth.rbac import Permission
from ihub.reporting import payloads
from ihub.reporting.export_docx import to_docx
from ihub.reporting.export_pdf import to_pdf
from ihub.reporting.export_pptx import to_pptx
from ihub.reporting.export_xlsx import to_xlsx
from ihub.reporting.matching import (
    IndexUnavailableError,
    MatchQuery,
    MatchResult,
    NoIndex,
    PublicationIndex,
)
from ihub.reporting.models import (
    CARRIED_FORWARD,
    EDITABLE,
    HEAD_ONLY,
    Assignment,
    AuditEvent,
    Entry,
    EntryKind,
    EntryStatus,
    Period,
    PeriodStatus,
    ReportingYear,
    ReportSpan,
    Unit,
    UnitRole,
)
from ihub.reporting.pdf_details import PdfDetails, PdfUnreadableError
from ihub.reporting.pdf_sandbox import PdfBusyError, PdfReading, SandboxedPdfExtractor
from ihub.reporting.report import build_report
from ihub.reporting.store import DuplicateEntryError, EntryQuery, ReportingStore
from ihub.reporting.suggestions import AuthorFinder, AuthorSuggestion, PublicationFinder, Suggestion
from ihub.reporting.summary import Quarter

#: Returns the units that report: the pilot school and its departments.
UnitDirectory = Callable[[], list[Unit]]


def _no_publications(name: str | None, year: int, search: str) -> list[Suggestion]:
    return []


def _no_authors(text: str) -> list[AuthorSuggestion]:
    return []


@dataclass(frozen=True)
class ResearchLookups:
    """What the service may look up in the harvested research data (all read-only)."""

    find_publications: PublicationFinder = _no_publications
    find_authors: AuthorFinder = _no_authors
    index: PublicationIndex = field(default_factory=NoIndex)


MAX_NOTE = 2000
_WRITERS = {"docx": to_docx, "pdf": to_pdf, "xlsx": to_xlsx, "pptx": to_pptx}


class DuplicateActivityError(ConflictError):
    """The activity is already reported in this department and quarter."""

    def __init__(self, existing_id: str | None, kind: EntryKind | None = None) -> None:
        if kind in HEAD_ONLY:
            message = "Your department already has a staffing return for this quarter."
        else:
            message = (
                "This activity is already reported by your department for this quarter. "
                "Add yourself to that record instead of entering it again."
            )
        super().__init__(message)
        self.existing_id = existing_id


def _now() -> datetime:
    return datetime.now(UTC)


def _snapshot(entry: Entry) -> dict[str, Any]:
    """The audited values of an entry."""
    return {
        "status": entry.status.value,
        "version": entry.version,
        "data": entry.data,
        "review_note": entry.review_note,
    }


def _validated(kind: EntryKind, data: dict[str, Any]) -> tuple[dict[str, Any], str | None]:
    """The cleaned, JSON-ready values of an activity and its duplicate key."""
    try:
        payload = payloads.parse(kind, data)
    except ValidationError as error:
        problems = "; ".join(
            f"{'.'.join(str(part) for part in item['loc']) or 'entry'}: {item['msg']}"
            for item in error.errors()[:5]
        )
        raise InvalidRequestError(problems, reason="invalid_entry") from None
    return payload.model_dump(mode="json"), payloads.dedupe_key(payload)


class ReportingService:
    """Quarterly reporting (ADR-019): records, their review, roles in units and the reports.

    Every method takes the person from the verified token and decides what they may do.
    Collaborators are injected, so the service never reaches the mart, the clock or the PDF
    reader directly: ``read_pdf`` defaults to the sandbox of ADR-033.
    """

    def __init__(
        self,
        store: ReportingStore,
        units: UnitDirectory,
        user_exists: Callable[[str], bool],
        *,
        clock: Callable[[], datetime] = _now,
        name_of: Callable[[str], str | None] = lambda _: None,
        research: ResearchLookups | None = None,
        read_pdf: PdfReading | None = None,
    ) -> None:
        self._store = store
        self._units = units
        self._user_exists = user_exists
        self._clock = clock
        self._name_of = name_of
        lookups = research or ResearchLookups()
        self._find_publications = lookups.find_publications
        self._find_authors = lookups.find_authors
        self._index = lookups.index
        self._read_pdf = read_pdf or SandboxedPdfExtractor()

    # units and roles -----------------------------------------------------------------------

    def units(self) -> list[Unit]:
        """The units that report: the pilot school and its departments."""
        return self._units()

    def _unit(self, unit_id: str) -> Unit:
        for unit in self._units():
            if unit.unit_id == unit_id:
                return unit
        raise InvalidRequestError("That department or school does not report here.", reason="unit")

    def assignments_of(self, principal: Principal) -> list[Assignment]:
        """The person's own roles in reporting units."""
        return self._store.assignments_of(principal.user_id)

    def _held(self, principal: Principal, *roles: UnitRole) -> set[str]:
        """The unit ids in which the person holds one of ``roles``."""
        return {a.unit_id for a in self.assignments_of(principal) if a.role in roles}

    def _reviews(self, principal: Principal, entry: Entry) -> bool:
        return entry.department_id in self._held(principal, UnitRole.HEAD) or (
            entry.school_id in self._held(principal, UnitRole.DEAN)
        )

    def _can_see(self, principal: Principal, entry: Entry) -> bool:
        if principal.user_id in {entry.author_id, *entry.contributors}:
            return True
        if entry.status is EntryStatus.DRAFT:
            return False
        return self._reviews(principal, entry) or principal.has(Permission.REPORTING_OVERVIEW)

    def _event(
        self,
        principal: Principal,
        action: str,
        entity_type: str,
        entity_id: str,
        *,
        before: dict[str, Any] | None = None,
        after: dict[str, Any] | None = None,
    ) -> AuditEvent:
        return AuditEvent(
            self._clock(), principal.user_id, action, entity_type, entity_id, before, after
        )

    def _require_open(self, school_id: str, period: Period) -> None:
        if self._store.period_status(school_id, period) is PeriodStatus.LOCKED:
            raise ConflictError(
                f"Quarter {period.quarter} of {period.year} is locked: nothing in it can change."
            )

    # entries ---------------------------------------------------------------------------------

    def entry(self, principal: Principal, entry_id: str) -> Entry:
        """One record, if the person may see it."""
        found = self._store.get_entry(entry_id)
        if found is None or not self._can_see(principal, found):
            raise NotFoundError("That record does not exist.")
        return found

    def entries(
        self,
        principal: Principal,
        *,
        period: Period | None = None,
        status: EntryStatus | None = None,
        department_id: str | None = None,
        mine: bool = False,
    ) -> list[Entry]:
        """The records the person may see, optionally of one quarter, status or department."""
        everything = principal.has(Permission.REPORTING_OVERVIEW)
        query = EntryQuery(
            mine_of=principal.user_id,
            departments=() if mine else self._held(principal, UnitRole.HEAD),
            schools=() if mine else self._held(principal, UnitRole.DEAN),
            everything=everything and not mine,
            period=period,
            status=status,
            department_id=department_id,
        )
        return self._store.list_entries(query)

    def create(
        self,
        principal: Principal,
        *,
        period: Period,
        department_id: str,
        kind: EntryKind,
        data: dict[str, Any],
    ) -> Entry:
        """Save a new draft for a department the person reports for; audited."""
        self._require_may_enter(principal, department_id, kind)
        unit = self._unit(department_id)
        self._require_open(unit.school_id, period)
        values, key = _validated(kind, data)
        values = self._checked_link(kind, values)
        if key:
            self._refuse_duplicate(period, department_id, kind, key)
        now = self._clock()
        entry = Entry(
            entry_id=uuid.uuid4().hex,
            period=period,
            school_id=unit.school_id,
            department_id=department_id,
            kind=kind,
            status=EntryStatus.DRAFT,
            author_id=principal.user_id,
            data=values,
            dedupe_key=key,
            created_at=now,
            updated_at=now,
        )
        event = self._event(principal, "CREATE", "entry", entry.entry_id, after=_snapshot(entry))
        try:
            self._store.add_entry(entry, event)
        except DuplicateEntryError:  # a colleague saved the same thing a moment ago
            self._refuse_duplicate(period, department_id, kind, key or "")
            raise DuplicateActivityError(None) from None
        return entry

    def _checked_link(
        self, kind: EntryKind, values: dict[str, Any], before: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """A publication's link to the research data, checked against it (ADR-026).

        Every linked record must exist; its link is taken from the research data, not from the
        request. A link the record already had is kept as it is, so a record returned for
        correction can be saved again after the research data changed. Nothing is written to
        the research data.
        """
        match = values.get("source_match") if kind is EntryKind.PUBLICATION else None
        if not match:
            return values
        if before is not None and before.get("source_match") == match:
            return values
        refs = [(r["source_system"], r["source_record_id"]) for r in match["records"]]
        try:
            found = {(r.source_system, r.source_record_id): r for r in self._index.records(refs)}
        except IndexUnavailableError:
            raise InvalidRequestError(
                "The research data cannot be read just now, so the link cannot be checked. "
                "Remove the link or try again later.",
                reason="match_unverifiable",
            ) from None
        if any(ref not in found for ref in refs):
            raise InvalidRequestError(
                "The linked record is not in the research data. Search again or remove the link.",
                reason="match_not_found",
            )
        records = [
            {
                "source_system": system,
                "source_record_id": record_id,
                "url": found[system, record_id].url,
            }
            for system, record_id in dict.fromkeys(refs)
        ]
        return {**values, "source_match": {"records": records}}

    def _require_may_enter(self, principal: Principal, department_id: str, kind: EntryKind) -> None:
        if department_id not in self._held(principal, UnitRole.CONTRIBUTOR, UnitRole.HEAD):
            raise PermissionDeniedError("You can only report for a department you belong to.")
        if kind in HEAD_ONLY and department_id not in self._held(principal, UnitRole.HEAD):
            raise PermissionDeniedError("Only the head of department reports staffing.")

    def _refuse_duplicate(
        self, period: Period, department_id: str, kind: EntryKind, key: str, own: str = ""
    ) -> None:
        existing = self._store.find_duplicate(period, department_id, kind.value, key)
        if existing is not None and existing.entry_id != own:
            raise DuplicateActivityError(existing.entry_id, kind)

    def _mine_to_change(
        self,
        principal: Principal,
        entry_id: str,
        statuses: Collection[EntryStatus] = EDITABLE,
        refusal: str = "Only a draft or a returned record can be changed.",
    ) -> Entry:
        entry = self.entry(principal, entry_id)
        if entry.author_id != principal.user_id:
            raise PermissionDeniedError("Only the person who entered this record can change it.")
        roles = (
            (UnitRole.HEAD,)
            if entry.kind in HEAD_ONLY
            else (
                UnitRole.CONTRIBUTOR,
                UnitRole.HEAD,
            )
        )
        if entry.department_id not in self._held(principal, *roles):
            raise PermissionDeniedError("You no longer report for that department.")
        if entry.status not in statuses:
            raise ConflictError(refusal)
        self._require_open(entry.school_id, entry.period)
        return entry

    def _save(self, old: Entry, new: Entry, version: int, event: AuditEvent) -> Entry:
        stale = ConflictError("This record changed since you opened it. Reload and try again.")
        if old.version != version:
            raise stale
        try:
            saved = self._store.update_entry(new, version, event)
        except DuplicateEntryError:
            raise DuplicateActivityError(None) from None
        if not saved:
            raise stale
        return new

    def update(
        self, principal: Principal, entry_id: str, *, version: int, data: dict[str, Any]
    ) -> Entry:
        """Change your own record, if nobody changed it since ``version``; audited."""
        old = self._mine_to_change(principal, entry_id)
        values, key = _validated(old.kind, data)
        values = self._checked_link(old.kind, values, old.data)
        if key:
            self._refuse_duplicate(old.period, old.department_id, old.kind, key, own=entry_id)
        new = replace(
            old, data=values, dedupe_key=key, version=old.version + 1, updated_at=self._clock()
        )
        event = self._event(
            principal, "UPDATE", "entry", entry_id, before=_snapshot(old), after=_snapshot(new)
        )
        return self._save(old, new, version, event)

    def submit(self, principal: Principal, entry_id: str, *, version: int) -> Entry:
        """Send a draft for approval by the head of department."""
        old = self._mine_to_change(principal, entry_id)
        now = self._clock()
        new = replace(
            old,
            status=EntryStatus.SUBMITTED,
            submitted_at=now,
            updated_at=now,
            reviewed_at=None,
            reviewed_by=None,
            review_note=None,
            version=old.version + 1,
        )
        event = self._event(
            principal, "SUBMIT", "entry", entry_id, before=_snapshot(old), after=_snapshot(new)
        )
        return self._save(old, new, version, event)

    def review(
        self, principal: Principal, entry_id: str, *, version: int, approve: bool, note: str = ""
    ) -> Entry:
        """Approve a submitted record or return it with a note (head or dean); audited."""
        old = self.entry(principal, entry_id)
        if not self._reviews(principal, old):
            raise PermissionDeniedError("Only the head of the department or the dean can review.")
        if old.author_id == principal.user_id:
            raise PermissionDeniedError("Someone else must review a record you entered.")
        if old.status is not EntryStatus.SUBMITTED:
            raise ConflictError("Only a submitted record can be reviewed.")
        self._require_open(old.school_id, old.period)
        note = note.strip()[:MAX_NOTE]
        if not approve and not note:
            raise InvalidRequestError("Say what needs to change.", reason="note_required")
        now = self._clock()
        new = replace(
            old,
            status=EntryStatus.APPROVED if approve else EntryStatus.RETURNED,
            reviewed_at=now,
            reviewed_by=principal.user_id,
            review_note=note or None,
            updated_at=now,
            version=old.version + 1,
        )
        action = "APPROVE" if approve else "REJECT"
        event = self._event(
            principal, action, "entry", entry_id, before=_snapshot(old), after=_snapshot(new)
        )
        return self._save(old, new, version, event)

    def withdraw(self, principal: Principal, entry_id: str, *, version: int) -> Entry:
        """Take a submitted record back to a draft, before anyone has reviewed it.

        Only the author can, and not once the quarter is locked. If a reviewer decides at the
        same moment, the version check lets exactly one of them win.
        """
        old = self._mine_to_change(
            principal,
            entry_id,
            {EntryStatus.SUBMITTED},
            "Only a record that is waiting for approval can be withdrawn.",
        )
        new = replace(
            old,
            status=EntryStatus.DRAFT,
            submitted_at=None,
            updated_at=self._clock(),
            version=old.version + 1,
        )
        event = self._event(
            principal, "WITHDRAW", "entry", entry_id, before=_snapshot(old), after=_snapshot(new)
        )
        return self._save(old, new, version, event)

    def delete(self, principal: Principal, entry_id: str, *, version: int) -> None:
        """Delete a draft or a returned record. Submitted and approved records are not deleted."""
        old = self._mine_to_change(
            principal,
            entry_id,
            EDITABLE,
            "Only a draft or a returned record can be deleted. Withdraw a submitted one first.",
        )
        event = self._event(principal, "DELETE", "entry", entry_id, before=_snapshot(old))
        if not self._store.delete_entry(entry_id, version, event):
            raise ConflictError("This record changed since you opened it. Reload and try again.")

    def join(self, principal: Principal, entry_id: str) -> Entry:
        """Link a colleague of the same department to a record (co-author, co-investigator).

        This is the answer to a duplicate, so it works for a colleague's draft too: the person
        already knows the activity, having just typed it.
        """
        entry = self._store.get_entry(entry_id)
        belongs = self._held(principal, UnitRole.CONTRIBUTOR, UnitRole.HEAD)
        if entry is None or entry.department_id not in belongs or entry.kind in HEAD_ONLY:
            raise NotFoundError("That record does not exist.")
        self._require_open(entry.school_id, entry.period)
        if principal.user_id != entry.author_id:
            event = self._event(
                principal, "JOIN", "entry", entry_id, after={"contributor": principal.user_id}
            )
            self._store.add_contributor(entry_id, principal.user_id, event)
        return self.entry(principal, entry_id)

    def copy_previous(
        self, principal: Principal, *, period: Period, department_id: str, kind: EntryKind
    ) -> list[Entry]:
        """Start this quarter's staffing from last quarter's approved return.

        Each copy is a new draft to check and submit. Records already entered are skipped.
        """
        if kind not in CARRIED_FORWARD:
            raise InvalidRequestError("Only staffing carries over to a new quarter.", reason="kind")
        self._require_may_enter(principal, department_id, kind)
        previous = period.previous()
        if previous is None:
            return []
        # Approved records only; drafts of others are never read.
        approved = self._store.list_entries(
            EntryQuery(
                departments=[department_id],
                period=previous,
                status=EntryStatus.APPROVED,
                department_id=department_id,
            )
        )
        copies = []
        for source in (entry for entry in approved if entry.kind is kind):
            try:
                copies.append(
                    self.create(
                        principal,
                        period=period,
                        department_id=department_id,
                        kind=kind,
                        data=source.data,
                    )
                )
            except DuplicateActivityError:
                continue
        return copies

    # the quarter as a whole ----------------------------------------------------------------------

    def _departments_to_view(self, principal: Principal) -> list[Unit]:
        """The departments whose figures the person may see.

        All of them for the university's readers, a dean's school, or the departments they head.
        """
        departments = [unit for unit in self._units() if unit.kind == "department"]
        if principal.has(Permission.REPORTING_OVERVIEW):
            return departments
        deans = self._held(principal, UnitRole.DEAN)
        heads = self._held(principal, UnitRole.HEAD)
        return [u for u in departments if u.school_id in deans or u.unit_id in heads]

    def may_view_figures(self, principal: Principal) -> bool:
        """Whether the person may see the dashboard's figures for at least one department."""
        return bool(self._departments_to_view(principal))

    def quarter(
        self, principal: Principal, period: Period, department_id: str | None = None
    ) -> Quarter:
        """The approved records behind a quarter's figures, within what the person may see."""
        return self._covering(principal, period, department_id)

    def year(
        self, principal: Principal, year: ReportingYear, department_id: str | None = None
    ) -> Quarter:
        """The approved records of a year's four quarters, for an annual report (ADR-035)."""
        return self._covering(principal, year, department_id)

    def _covering(
        self, principal: Principal, span: ReportSpan, department_id: str | None
    ) -> Quarter:
        """The approved records of every quarter in ``span``, and of the span before it.

        A kind that describes a standing state (staffing) is copied from quarter to quarter,
        so over a year only each department's latest record of it counts, not their sum.
        """
        departments = self._departments_to_view(principal)
        if department_id is not None:
            departments = [u for u in departments if u.unit_id == department_id]
        if not departments:
            raise PermissionDeniedError(
                "Only heads of department, deans and university readers see these figures."
            )
        ids = [unit.unit_id for unit in departments]

        def listed(when: ReportSpan | None, status: EntryStatus) -> list[Entry]:
            if when is None:
                return []
            found = [
                entry
                for period in when.periods()
                for entry in self._store.list_entries(
                    EntryQuery(departments=ids, period=period, status=status)
                )
            ]
            return _latest_standing_state(found)

        return Quarter(
            period=span,
            departments=departments,
            current=listed(span, EntryStatus.APPROVED),
            previous=listed(span.previous(), EntryStatus.APPROVED),
            waiting=len(listed(span, EntryStatus.SUBMITTED)),
        )

    def export(
        self,
        principal: Principal,
        period: ReportSpan,
        file_format: str,
        department_id: str | None = None,
    ) -> bytes:
        """The report of a quarter or a year (ADR-035) as a file, and a record that it was taken.

        The format is Word ("docx"), PDF ("pdf"), Excel ("xlsx") or slides ("pptx"); all four
        come from one ``build_report``.
        """
        writer = _WRITERS.get(file_format)
        if writer is None:
            raise InvalidRequestError("Choose docx, pdf, xlsx or pptx.", reason="format")
        quarter = self._covering(principal, period, department_id)
        school_id = quarter.departments[0].school_id
        units = self._units()
        school = next(u.name for u in units if u.unit_id == school_id)
        total = sum(u.kind == "department" and u.school_id == school_id for u in units)
        report = build_report(quarter, school, self._clock().date(), total)
        content = writer(report)
        covered = [unit.unit_id for unit in quarter.departments]
        self._store.record(
            self._event(
                principal,
                "EXPORT_REPORT",
                "period",
                f"{school_id}:{period.key}",
                after={"format": file_format, "departments": covered},
            )
        )
        return content

    # suggestions ---------------------------------------------------------------------------------

    def person_name(self, user_id: str) -> str | None:
        """What to call a person on a record the viewer is already allowed to see."""
        return self._name_of(user_id)

    def suggestions(
        self, principal: Principal, *, period: Period, department_id: str, search: str = ""
    ) -> list[tuple[Suggestion, str | None]]:
        """Publications to confirm, each with the id of the record that already reports it."""
        if department_id not in self._held(principal, UnitRole.CONTRIBUTOR, UnitRole.HEAD):
            raise PermissionDeniedError("You can only report for a department you belong to.")
        found = self._find_publications(self._name_of(principal.user_id), period.year, search[:200])
        results = []
        for found_one in found:
            suggestion = found_one
            data = {
                "title": suggestion.title,
                "publication_type": suggestion.publication_type,
                "year": suggestion.year,
                "doi": suggestion.doi,
            }
            try:
                _, key = _validated(EntryKind.PUBLICATION, data)
            except InvalidRequestError:  # a malformed DOI in a source record
                suggestion = replace(suggestion, doi=None)  # offer it without the bad DOI
                _, key = _validated(EntryKind.PUBLICATION, {**data, "doi": None})
            existing = self._store.find_duplicate(
                period, department_id, EntryKind.PUBLICATION.value, key or ""
            )
            results.append((suggestion, existing.entry_id if existing else None))
        return results

    def _require_reporter(self, principal: Principal, department_id: str | None = None) -> None:
        held = self._held(principal, UnitRole.CONTRIBUTOR, UnitRole.HEAD)
        if not held or (department_id is not None and department_id not in held):
            raise PermissionDeniedError("You can only report for a department you belong to.")

    def matches(
        self,
        principal: Principal,
        *,
        period: Period,
        department_id: str,
        query: MatchQuery,
        editing: str | None = None,
    ) -> tuple[MatchResult, dict[int, str], list[dict[str, Any]]]:
        """Publications in the research data that may be the one being entered (ADR-026).

        Returns the search result; for each candidate (by position) the record that already
        reports it this quarter in the department; and the department's records this quarter
        with the same DOI or title. ``editing`` is the record being changed, never its own
        duplicate. Only the harvested data is read; no source is called.
        """
        self._require_reporter(principal, department_id)
        result = self._index.match(query)
        kind = EntryKind.PUBLICATION.value

        def reported(doi: str | None, title: str) -> Entry | None:
            for key in payloads.publication_keys(doi, title):
                found = self._store.find_duplicate(period, department_id, kind, key)
                if found is not None and found.entry_id != editing:
                    return found
            return None

        existing = {}
        for position, candidate in enumerate(result.candidates):
            found = reported(payloads.normalise_doi(candidate.doi), candidate.title)
            if found is not None:
                existing[position] = found.entry_id
        duplicates: list[dict[str, Any]] = []
        keys = payloads.publication_keys(query.doi, query.title)
        for key in keys:
            found = self._store.find_duplicate(period, department_id, kind, key)
            if found is None or found.entry_id == editing:
                continue
            if any(d["entry_id"] == found.entry_id for d in duplicates):
                continue
            duplicates.append(
                {
                    "entry_id": found.entry_id,
                    "reason": key.split(":", 1)[0],
                    "mine": principal.user_id in {found.author_id, *found.contributors},
                }
            )
        return result, existing, duplicates

    def pdf_details(self, principal: Principal, data: bytes) -> PdfDetails:
        """Details read from a publication's PDF, proposed for staff to review (ADR-027).

        Only staff who report may ask. The file is read in a limited child process (ADR-033)
        and not kept.
        """
        self._require_reporter(principal)
        try:
            return self._read_pdf(data)
        except PdfUnreadableError as error:
            raise InvalidRequestError(str(error), reason="pdf_unreadable") from None
        except PdfBusyError:
            raise RateLimitedError(
                "Other PDFs are being read just now. Try again in a minute.", retry_after=30
            ) from None

    def author_suggestions(self, principal: Principal, text: str) -> list[AuthorSuggestion]:
        """Authors in the research data whose name contains ``text``, for staff who report.

        Only names, ORCID iDs and whether an author is at UNZA: all public research metadata.
        """
        if not self._held(principal, UnitRole.CONTRIBUTOR, UnitRole.HEAD):
            raise PermissionDeniedError("You can only report for a department you belong to.")
        return self._find_authors(text[:100])

    # periods -------------------------------------------------------------------------------------

    def period_status(self, period: Period, school_id: str) -> PeriodStatus:
        """Whether a school's quarter is open or locked."""
        return self._store.period_status(self._unit(school_id).school_id, period)

    def set_period_status(
        self, principal: Principal, period: Period, school_id: str, status: PeriodStatus
    ) -> None:
        """Open or lock a school's quarter (reporting administration); audited."""
        unit = self._unit(school_id)
        if unit.kind != "school":
            raise InvalidRequestError("Quarters are locked for a school.", reason="unit")
        if not (
            principal.has(Permission.REPORTING_MANAGE)
            or school_id in self._held(principal, UnitRole.DEAN)
        ):
            raise PermissionDeniedError("Only the dean or an administrator can lock a quarter.")
        before = self._store.period_status(school_id, period)
        action = "LOCK_QUARTER" if status is PeriodStatus.LOCKED else "UNLOCK_QUARTER"
        event = self._event(
            principal,
            action,
            "period",
            f"{school_id}:{period.year}-Q{period.quarter}",
            before={"status": before.value},
            after={"status": status.value},
        )
        self._store.set_period_status(school_id, period, status, event)

    # administration -------------------------------------------------------------------------------

    @staticmethod
    def _require_admin(principal: Principal) -> None:
        if not principal.has(Permission.REPORTING_MANAGE):
            raise PermissionDeniedError("Only a reporting administrator can do this.")

    def all_assignments(self, principal: Principal) -> list[Assignment]:
        """Everyone's reporting roles (reporting administration)."""
        self._require_admin(principal)
        return self._store.all_assignments()

    def assign(self, principal: Principal, assignment: Assignment) -> None:
        """Give a person a role in a unit (reporting administration); audited."""
        self._require_admin(principal)
        unit = self._unit(assignment.unit_id)
        wanted = "school" if assignment.role is UnitRole.DEAN else "department"
        if unit.kind != wanted:
            raise InvalidRequestError(f"A {assignment.role} belongs to a {wanted}.", reason="unit")
        if not self._user_exists(assignment.user_id):
            raise NotFoundError("That user does not exist.")
        event = self._event(
            principal, "ASSIGN", "assignment", assignment.user_id, after=asdict(assignment)
        )
        self._store.add_assignment(assignment, event)

    def unassign(self, principal: Principal, assignment: Assignment) -> None:
        """Take a person's role in a unit away (reporting administration); audited."""
        self._require_admin(principal)
        event = self._event(
            principal, "UNASSIGN", "assignment", assignment.user_id, before=asdict(assignment)
        )
        if not self._store.remove_assignment(assignment, event):
            raise NotFoundError("That assignment does not exist.")

    def audit(self, principal: Principal, entity_id: str | None = None) -> list[AuditEvent]:
        """The audit log, or one record's history (reporting administration)."""
        self._require_admin(principal)
        return self._store.events(entity_id)


def _latest_standing_state(entries: list[Entry]) -> list[Entry]:
    """Every entry, but for a carried-forward kind only each department's latest quarter."""
    latest: dict[tuple[str, EntryKind], Period] = {}
    for entry in entries:
        if entry.kind in CARRIED_FORWARD:
            key = (entry.department_id, entry.kind)
            latest[key] = max(latest.get(key, entry.period), entry.period)
    return [
        entry
        for entry in entries
        if entry.kind not in CARRIED_FORWARD
        or entry.period == latest[(entry.department_id, entry.kind)]
    ]

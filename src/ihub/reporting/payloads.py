"""The validated shape of each kind of activity, and how duplicates are recognised.

Every field is allow-listed (unknown fields are refused), text is length-limited and stripped
of control characters, links must be web addresses, and money keeps its original currency as a
whole number of minor units (ngwee, cents), so no amount is ever a floating-point number.
Text is stored as written; anything that renders or exports it must escape it.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import date
from enum import StrEnum
from typing import Annotated, Any

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

from ihub.reporting.models import EntryKind


class Currency(StrEnum):
    ZMW = "ZMW"
    USD = "USD"
    EUR = "EUR"
    GBP = "GBP"
    CAD = "CAD"


class PublicationType(StrEnum):
    JOURNAL_ARTICLE = "journal_article"
    CONFERENCE_PAPER = "conference_paper"
    BOOK = "book"
    BOOK_CHAPTER = "book_chapter"
    OTHER = "other"


class ProjectFunding(StrEnum):
    INTERNAL_COLLABORATIVE = "internal_collaborative"
    EXTERNAL_COLLABORATIVE = "external_collaborative"
    SELF_GENERATED = "self_generated"


class ProjectStatus(StrEnum):
    PROPOSED = "proposed"
    ONGOING = "ongoing"
    COMPLETED = "completed"
    SUSPENDED = "suspended"


class GrantOutcome(StrEnum):
    SUBMITTED = "submitted"  # submitted or under review
    AWARDED = "awarded"
    NOT_AWARDED = "not_awarded"


class ConferenceScope(StrEnum):
    LOCAL = "local"
    INTERNATIONAL = "international"


class ConferenceRole(StrEnum):
    ATTENDED = "attended"
    PRESENTED = "presented"
    ORGANISED = "organised"


class InnovationType(StrEnum):
    INNOVATION = "innovation"
    PATENT = "patent"
    PRODUCT = "product"
    SERVICE = "service"


def _clean(text: str) -> str:
    """Drop control characters (keeping new lines) and surrounding space."""
    kept = "".join(c for c in text if c == "\n" or not unicodedata.category(c).startswith("C"))
    return kept.strip()


def _required(text: str) -> str:
    cleaned = _clean(text)
    if not cleaned:
        raise ValueError("This field cannot be blank.")
    return cleaned


def _web_address(text: str) -> str:
    if not re.fullmatch(r"https?://[^\s<>\"']+", text):
        raise ValueError("A link must start with http:// or https://.")
    return text


def _doi(text: str) -> str:
    bare = re.sub(r"^(https?://(dx\.)?doi\.org/|doi:\s*)", "", text.strip(), flags=re.IGNORECASE)
    if not re.fullmatch(r"10\.\d{4,9}/\S+", bare):
        raise ValueError("A DOI looks like 10.1234/abc.")
    return bare.lower()


Title = Annotated[str, Field(max_length=500), AfterValidator(_required)]
Name = Annotated[str, Field(max_length=300), AfterValidator(_required)]
ShortText = Annotated[str, Field(max_length=300), AfterValidator(_clean)]
LongText = Annotated[str, Field(max_length=4000), AfterValidator(_clean)]
Link = Annotated[str, Field(max_length=500), AfterValidator(_web_address)]
Doi = Annotated[str, Field(max_length=200), AfterValidator(_doi)]


class EquipmentCategory(StrEnum):
    EQUIPMENT = "equipment"
    INFRASTRUCTURE = "infrastructure"  # laboratories, rooms and buildings
    LIBRARY = "library"  # libraries and electronic resources


class EquipmentStatus(StrEnum):
    FUNCTIONAL = "functional"
    NEEDS_REPAIR = "needs_repair"
    NOT_FUNCTIONAL = "not_functional"
    UNDER_REHABILITATION = "under_rehabilitation"


Count = Annotated[int, Field(ge=0, le=10_000, strict=True)]


class _Payload(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Money(_Payload):
    """An amount in its original currency, in minor units (K50,000.00 is 5000000)."""

    currency: Currency
    amount_minor: int = Field(ge=0, le=10**14, strict=True)


class Publication(_Payload):
    title: Title
    publication_type: PublicationType
    year: int = Field(ge=1900, le=2100)
    doi: Doi | None = None
    url: Link | None = None
    citation: LongText = ""


class _Dated(_Payload):
    start_date: date | None = None
    end_date: date | None = None

    @model_validator(mode="after")
    def _ends_after_it_starts(self) -> _Dated:
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValueError("The end date is before the start date.")
        return self


class Project(_Dated):
    title: Title
    funding: ProjectFunding
    status: ProjectStatus
    principal_investigator: Name
    co_investigators: ShortText = ""
    funder: ShortText = ""
    total_value: Money | None = None
    school_allocation: Money | None = None

    @model_validator(mode="after")
    def _allocation_within_total(self) -> Project:
        total, share = self.total_value, self.school_allocation
        comparable = total and share and total.currency == share.currency
        if comparable and share.amount_minor > total.amount_minor:
            raise ValueError("The school's allocation is larger than the total value.")
        return self


class Grant(_Payload):
    title: Title
    funder: Name
    outcome: GrantOutcome
    amount: Money | None = None
    notes: LongText = ""


class Conference(_Dated):
    title: Title
    scope: ConferenceScope
    role: ConferenceRole
    location: ShortText = ""
    paper_title: ShortText = ""


class Collaboration(_Payload):
    partner: Name
    description: LongText = ""


class Innovation(_Payload):
    title: Title
    innovation_type: InnovationType
    description: LongText = ""


class Outreach(_Payload):
    title: Title
    description: LongText = ""
    activity_date: date | None = None


class Plan(_Payload):
    description: Annotated[str, Field(max_length=4000), AfterValidator(_required)]


class Staffing(_Payload):
    """A department's staff and postgraduate students: numbers only, never names (ADR-020).

    The columns are those of Part A of the university's quarterly research form. Every number
    is required, so "none" is typed as 0 and never confused with "not reported".
    """

    professors_female: Count
    professors_male: Count
    senior_lecturers_female: Count
    senior_lecturers_male: Count
    lecturers_phd_female: Count
    lecturers_phd_male: Count
    lecturers_without_phd_female: Count
    lecturers_without_phd_male: Count
    technical_support: Count
    postdocs: Count
    phd_students: Count
    masters_students: Count


#: The ranks of academic staff, as the prefixes of the ``Staffing`` fields.
ACADEMIC_RANKS = ("professors", "senior_lecturers", "lecturers_phd", "lecturers_without_phd")


class Equipment(_Payload):
    name: Name
    category: EquipmentCategory
    quantity: Count
    status: EquipmentStatus
    notes: ShortText = ""


PAYLOADS: dict[EntryKind, type[_Payload]] = {
    EntryKind.PUBLICATION: Publication,
    EntryKind.PROJECT: Project,
    EntryKind.GRANT: Grant,
    EntryKind.CONFERENCE: Conference,
    EntryKind.COLLABORATION: Collaboration,
    EntryKind.INNOVATION: Innovation,
    EntryKind.OUTREACH: Outreach,
    EntryKind.PLAN: Plan,
    EntryKind.STAFFING: Staffing,
    EntryKind.EQUIPMENT: Equipment,
}


def parse(kind: EntryKind, data: dict[str, Any]) -> _Payload:
    """Validate ``data`` for ``kind``. Raises pydantic's ``ValidationError`` (a ValueError)."""
    return PAYLOADS[kind].model_validate(data)


def _words(text: str) -> str:
    """Lower-case letters and digits only, so punctuation and spacing never hide a duplicate."""
    return re.sub(r"[^a-z0-9]+", "", text.casefold())


def dedupe_key(payload: _Payload) -> str | None:
    """A key shared by two entries describing the same activity, or None if it cannot be told.

    A publication is recognised by its DOI, else its title; a project by its title; a grant by
    title and funder; a conference by title and start date; equipment by category and name.
    There is one staffing return for a department and quarter. Notes, plans and the like are
    never treated as duplicates.
    """
    match payload:
        case Publication(doi=str(doi)):
            return f"doi:{doi}"
        case Publication() | Project():
            return f"title:{_words(payload.title)}"
        case Grant():
            return f"grant:{_words(payload.title)}:{_words(payload.funder)}"
        case Conference():
            return f"conference:{_words(payload.title)}:{payload.start_date or ''}"
        case Staffing():
            return "staffing"
        case Equipment():
            return f"{payload.category}:{_words(payload.name)}"
        case _:
            return None


def title_of(data: dict[str, Any]) -> str:
    """A short label for an entry in a list."""
    if "professors_female" in data:
        return "Staffing levels"
    label = data.get("title") or data.get("name") or data.get("partner") or data.get("description")
    return str(label or "")[:500]

"""Cleaning and de-duplicating student records (ADR-022): the staging and intermediate steps.

:func:`clean` turns one raw row into an :class:`Enrolment` with tidy, grouped values;
:func:`deduplicate` keeps one record per student and school. Both are pure functions.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

from ihub.students.extract import RawRow

NOT_RECORDED = "Not recorded"

#: SIS school code -> unit name in the research mart (``marts.dim_org``).
SCHOOL_BY_CODE: dict[str, str] = {
    "AGRICULTURE": "School of Agricultural Sciences",
    "EDUCATION": "School of Education",
    "ENGINEERING": "School of Engineering",
    "H.S.S.": "School of Humanities and Social Sciences",
    "HS": "School of Health Sciences",
    "LAW": "School of Law",
    "MEDICINE": "School of Medicine",
    "MINES": "School of Mines",
    "NAT.SCIENCE": "School of Natural and Applied Sciences",
    "NRS": "School of Nursing Sciences",
    "PH": "School of Public Health",
    "VET.MED.": "School of Veterinary Medicine",
}

# Study levels, in the order charts show them.
UNDERGRADUATE = "Undergraduate"
DIPLOMA = "Postgraduate diploma"
MASTERS = "Master's"
DOCTORATE = "Doctorate"
OTHER_LEVEL = "Other"
LEVELS: tuple[str, ...] = (UNDERGRADUATE, DIPLOMA, MASTERS, DOCTORATE, OTHER_LEVEL)
POSTGRADUATE_LEVELS = frozenset({DIPLOMA, MASTERS, DOCTORATE})

#: Registration status, furthest along first (used to choose between two records).
STATUS_ORDER: tuple[str, ...] = (
    "Registered",
    "Awaiting approval",
    "Awaiting payment",
    "Awaiting student input",
    NOT_RECORDED,
)

# Sponsor groups, in display order.
SELF = "Self-sponsored"
GOVERNMENT = "Government (GRZ)"
WAIVER = "Tuition waiver"
OTHER_SPONSOR = "Other sponsor"
SPONSOR_GROUPS: tuple[str, ...] = (SELF, GOVERNMENT, WAIVER, OTHER_SPONSOR, NOT_RECORDED)

#: Ages outside this range come from mistyped birth years (2, 2015...) and count as unknown.
MIN_AGE, MAX_AGE = 15, 80

_SMALL_WORDS = frozenset({"of", "in", "and", "for", "the", "to", "with", "by", "on", "a", "an"})
_ACRONYMS = frozenset(
    {"ict", "hiv", "aids", "gis", "mba", "llm", "phd", "msc", "grz", "unza", "meng", "ns", "hss"}
)

#: SIS nationality (often an adjective) -> country, for charts. Others are kept as written.
COUNTRY_BY_NATIONALITY: dict[str, str] = {
    "AMERICAN": "United States",
    "ANGOLAN": "Angola",
    "BANGALEE": "Bangladesh",
    "CANADIAN": "Canada",
    "CONGO DR(ZAIRE)": "DR Congo",
    "EGYPTIAN": "Egypt",
    "ENGLISH": "United Kingdom",
    "ETHIOPIAN": "Ethiopia",
    "GHANIAN": "Ghana",
    "INDIAN": "India",
    "IRISH": "Ireland",
    "KENYAN": "Kenya",
    "LIBERIAN": "Liberia",
    "MALAWIAN": "Malawi",
    "NAMIBIAN": "Namibia",
    "NIGERIAN": "Nigeria",
    "RWANDESE": "Rwanda",
    "SOMALIAN": "Somalia",
    "SOUTH AFRICAN": "South Africa",
    "SUDANESE": "Sudan",
    "SWAZI": "Eswatini",
    "TANZANIAN": "Tanzania",
    "UGANDAN": "Uganda",
    "YUGOSLAVIAN": "Former Yugoslavia",
    "ZAMBIAN": "Zambia",
    "ZIMBABWEAN": "Zimbabwe",
}
_ACADEMIC_YEAR = re.compile(r"^(\d{4})(\d)?$")
_YEAR_OF_STUDY = re.compile(r"(\d+)")


@dataclass(frozen=True)
class Enrolment:
    """One student on one programme, with cleaned and grouped values. Never leaves the API."""

    anon_id: str
    academic_year: str
    school: str
    programme: str
    level: str
    major: str | None
    year_of_study: int | None
    gender: str
    age: int | None
    status: str
    sponsor: str
    sponsor_group: str
    nationality: str
    international: bool | None
    mode: str
    outcome: str
    file_order: int


def _text(value: object) -> str:
    """A cell as single-spaced text ('' for empty); floats such as 1995.0 lose their '.0'."""
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return " ".join(str(value).split())


def _int(value: object) -> int | None:
    text = _text(value)
    try:
        return int(float(text)) if text else None
    except ValueError:
        return None


def tidy_name(value: object) -> str:
    """Title case for SIS text that is often in capitals: 'MASTER OF ARTS' -> 'Master of Arts'."""
    words = _text(value).replace(" - ", " – ").lower().split(" ")
    out = []
    for i, word in enumerate(words):
        if word in _ACRONYMS:
            out.append(word.upper())
        elif i > 0 and word in _SMALL_WORDS:
            out.append(word)
        else:
            out.append(word[:1].upper() + word[1:])
    return " ".join(out)


def school_for_code(code: object) -> str:
    """The research-mart unit name for an SIS school code; an unknown code is kept as written."""
    text = _text(code)
    return SCHOOL_BY_CODE.get(text.upper(), text or NOT_RECORDED)


def level_for_programme(programme: object) -> str:
    """The study level a programme name implies (ADR-022, decision 3)."""
    name = " ".join(_text(programme).upper().replace("-", " ").split())
    if name.startswith("BACHELOR"):
        return UNDERGRADUATE
    if "DIPLOMA" in name:
        return DIPLOMA
    if name.startswith(("DOCTOR", "PHD")):
        return DOCTORATE
    if "MASTER" in name:
        return MASTERS
    return OTHER_LEVEL


def academic_year_label(value: object) -> str:
    """'20251' -> '2025, semester 1'; anything else as written."""
    text = _text(value)
    match = _ACADEMIC_YEAR.match(text)
    if not match:
        return text or NOT_RECORDED
    year, term = match.groups()
    return f"{year}, semester {term}" if term else year


def reference_year(academic_year: str) -> int | None:
    """The calendar year at the start of an academic year label, for ages."""
    match = re.match(r"^(\d{4})", academic_year)
    return int(match.group(1)) if match else None


def gender_label(value: object) -> str:
    code = _text(value).upper()
    return {"F": "Female", "FEMALE": "Female", "M": "Male", "MALE": "Male"}.get(code, NOT_RECORDED)


def status_label(value: object) -> str:
    text = _text(value)
    if not text:
        return NOT_RECORDED
    return text[:1].upper() + text[1:].lower()


def sponsor_group(sponsor: object) -> str:
    """Group a sponsor name: self, government, tuition waiver, other or not recorded."""
    text = _text(sponsor).upper()
    if not text:
        return NOT_RECORDED
    if "SELF" in text:
        return SELF
    if "WAIVER" in text:
        return WAIVER
    if text.startswith("GRZ") or "MINISTRY" in text:
        return GOVERNMENT
    return OTHER_SPONSOR


def nationality_label(value: object) -> tuple[str, bool | None]:
    """The country of nationality, and whether the student is international (None if unknown).

    "Refugee status", "Resident status" and "Other" are non-Zambian and kept as written.
    """
    text = _text(value).upper()
    if not text:
        return NOT_RECORDED, None
    label = COUNTRY_BY_NATIONALITY.get(text) or status_label(text)
    return label, text != "ZAMBIAN"


def year_of_study(value: object) -> int | None:
    match = _YEAR_OF_STUDY.search(_text(value))
    return int(match.group(1)) if match else None


def clean(row: RawRow) -> Enrolment | None:
    """Clean one raw row, or None when it has no student id or programme."""
    values = row.values
    anon_id = _text(values.get("AnonId"))
    programme = _text(values.get("Program"))
    if not anon_id or not programme:
        return None
    academic_year = academic_year_label(values.get("Academic Year"))
    birth_year = _int(values.get("BirthYear"))
    ref = reference_year(academic_year)
    age = ref - birth_year if (ref and birth_year) else None
    if age is not None and not MIN_AGE <= age <= MAX_AGE:
        age = None
    sponsor = _text(values.get("Sponsor"))
    nationality, international = nationality_label(values.get("Nationality"))
    major = _text(values.get("MajorDescription"))
    return Enrolment(
        anon_id=anon_id,
        academic_year=academic_year,
        school=school_for_code(values.get("School")),
        programme=tidy_name(programme),
        level=level_for_programme(programme),
        major=tidy_name(major) if major else None,
        year_of_study=year_of_study(values.get("Year Of Study")),
        gender=gender_label(values.get("Gender")),
        age=age,
        status=status_label(values.get("Status")),
        sponsor=tidy_name(sponsor) if sponsor else NOT_RECORDED,
        sponsor_group=sponsor_group(sponsor),
        nationality=nationality,
        international=international,
        mode=tidy_name(values.get("Mode")) or NOT_RECORDED,
        outcome=tidy_name(values.get("Comment")) or NOT_RECORDED,
        file_order=row.file_order,
    )


def _status_rank(status: str) -> int:
    return STATUS_ORDER.index(status) if status in STATUS_ORDER else len(STATUS_ORDER)


def deduplicate(enrolments: Iterable[Enrolment]) -> list[Enrolment]:
    """One record per student, school and academic year (ADR-022, decision 4).

    A later extract can show the same registration further along, or on a corrected
    programme (a diploma upgraded to a master's), so records are matched on the school, not
    the programme name. The record furthest along registration wins; between equals, the
    later file wins.
    """
    best: dict[tuple[str, str, str], Enrolment] = {}
    for item in enrolments:
        key = (item.anon_id, item.school, item.academic_year)
        kept = best.get(key)
        if kept is None:
            best[key] = item
            continue
        mine, theirs = _status_rank(item.status), _status_rank(kept.status)
        if mine < theirs or (mine == theirs and item.file_order >= kept.file_order):
            best[key] = item
    return list(best.values())

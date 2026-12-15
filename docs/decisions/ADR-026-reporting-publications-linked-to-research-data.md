# ADR-026: Reported publications can be linked to the harvested research data

- **Status:** Proposed
- **Date:** December 15, 2026
- **Decided by:** Chilandu Phiri, for review by Bruce Mainza or Joshua Mvula
- **Relates to:** [ADR-004](ADR-004-research-mart-organisations-and-authorships.md) (the research mart), [ADR-019](ADR-019-quarterly-research-reporting.md) (quarterly reporting)

## Context

Staff type their publications into quarterly reporting (ADR-019). Many of them are already in the research data: in OpenAlex, ORCID, the UNZA repository or the OJS journals. Retyping is slow and error-prone. A reviewer also cannot tell whether a reported publication is real without searching for it.

Earlier, the Suggestions drawer only copied values from the mart into a new draft. It kept no record of where they came from. The mart's `publication_key` is `md5` of the match basis, so it changes whenever a DOI is added or a title is corrected at the source. It cannot be stored as a reference.

## Decision

1. **Search the harvested data only.** While a publication is being entered, the form asks `GET /api/reporting/matches`. This happens 800 ms after typing stops, and only once there is a DOI or a title of at least 10 characters. The search reads the DuckDB mart read-only and never calls a source. It follows the pipeline's order: the DOI first (the de-duplicated DOI, or any one source's DOI), then the title normalised exactly as the `normalise_title` macro does it, with the year and the first author's surname. Only after those come very similar titles: Jaro-Winkler ≥ 0.93, within a year. The response names the sources that were searched and those that hold no records.
2. **Show provenance and disagreement.** Each candidate lists the source records behind it, each with its own link. It also lists the title, DOI, year and venue wherever the sources disagree. For this, `bridge_publication_source` gains each source record's own `title`, `doi`, `year` and `venue_name`. Columns are only added, so nothing that reads the table changes.
3. **Staff choose; nothing is automatic.** "Use this record" fills in the form. If it would replace something the person already typed, they confirm first. It also links the publication. "Not this one" hides a candidate. Entering a publication by hand stays fully possible, and an unmatched publication is reviewed like any other.
4. **Link by the sources' own ids.** A publication stores `source_match: {records: [{source_system, source_record_id, url}]}` (OpenAlex work id, ORCID put-code, OAI identifier), never the mart key. On saving, the API checks that every named record exists and takes each `url` from the mart, never from the request. A link the record already had is kept unchanged. This way a returned record can be corrected while the mart is being rebuilt. A link cannot be made while the mart is unreadable (`match_unverifiable`).
5. **Duplicates are a reporting question, scoped to the quarter.** The same endpoint lists the department's records for the quarter that have the same DOI or title. It flags candidates already reported, and offers "Add me to that record" for a colleague's record. The existing duplicate rule (ADR-019: DOI, else title, per department and quarter) is unchanged.
6. **Reporting never writes to the research data.** Linking, submitting and approving change only the reporting store. Approval is a reporting decision and does not consult the mart.

Only people who report for the department (contributors and heads) may search, and the API enforces it.

## Gaps, left for later

- Volume, issue, pages, publisher and ISBN are not in the mart, so they are never filled from a match.
- Authors are kept per publication, not per source, so author disagreements between sources are not shown.
- A record stored under its DOI is not found by a title-only duplicate search. The stored duplicate key is either the DOI or the title, not both.
- The older Suggestions drawer still creates unlinked drafts.
- A mart built before this change has no per-source values. Matching still works with it, but no disagreements are shown until the mart is rebuilt.

## Consequences

- The `bridge_publication_source` change takes effect at the next `dbt build`. `docs/DATA_DICTIONARY.md` lists the new columns.
- Entries keep their JSON shape. `source_match` is optional, so no store migration is needed, and entries saved earlier stay valid.
- A link may point to a record that a later harvest drops. The stored ids and links still say what was chosen at the time.

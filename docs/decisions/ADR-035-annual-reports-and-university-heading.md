# ADR-035: Annual reports, and the University of Zambia heading on every report

- **Status:** Proposed
- **Date:** December 19, 2026
- **Decided by:** Bruce Mainza, for review by Lighton Phiri
- **Related:** [ADR-019](ADR-019-quarterly-research-reporting.md) (quarterly reporting), [ADR-021](ADR-021-quarterly-report-formats-and-no-equipment.md) (report formats)

## Context

Quarterly reporting (ADR-019) produced reports for one quarter at a time. Schools also report to the Research Board once a year, and had to add four quarterly reports together by hand. The reports' covers said "THE UNIVERSITY OF ZAMBIA" in the body font, with no crest, so they did not look like university documents.

## Decision

1. **A report covers a quarter or a whole year.** `ReportingYear` (in `ihub.reporting.models`) sits beside `Period` (a quarter) and offers the same small interface: `key`, `name`, `label`, `unit`, `periods()`, `last_day()` and `previous()`. `ReportSpan = Period | ReportingYear`. The summary, the report builder and the four writers take either, so no writer knows which it was given.
2. **A year is its four quarters' approved records, compared with the year before.** `ReportingService.year()` gathers the records of Q1 to Q4. A record carried into a later quarter is counted once. Staffing is a headcount, not a flow, so a department's staffing is its latest approved return in the year, not the sum of four returns.
3. **The API.** `GET /api/reporting/export` takes `quarter` as optional; without it, the file covers the whole `year`. The file is named `research-report-2026.<format>` (a quarter keeps `research-report-2026-Q4.<format>`), and the audit log records `school:2026`. Permissions, rate limits and department scoping are unchanged.
4. **The web app.** The dashboard's "Download report" menu offers the chosen quarter and the annual report for the chosen year, in all four formats. The dashboard itself still shows one quarter.
5. **The heading.** Every report, quarterly or annual and in every format, opens with the University of Zambia's crest, then "University of Zambia" in Times New Roman, 16 pt, bold and centred. `ihub.reporting.letterhead` holds the name, font, size and the crest (a PNG shipped in the package), and each writer draws it with its own library:
   - Word: a centred picture and run on the cover;
   - PDF: ReportLab's built-in `Times-Bold`, so no font file is added;
   - PowerPoint: on the cover slide, above the title;
   - Excel: at the top of the Summary sheet.

## Consequences

- Annual reports need no new data entry or tables: they are built from the approved quarterly records.
- A new kind of span (for example an academic year) needs only a class with the same interface.
- Readers without Times New Roman installed see their usual serif substitute in Word, PowerPoint and Excel; the PDF always uses Times.
- The dashboard does not yet show yearly figures on screen; only the downloaded report covers the year.

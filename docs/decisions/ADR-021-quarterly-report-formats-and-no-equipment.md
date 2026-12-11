# ADR-021: Quarterly reports in four formats, more chart types, and no equipment

- **Status:** Proposed
- **Date:** December 8, 2026
- **Decided by:** to be confirmed (scope change requested on December 8, 2026); for review by the team

## Context

[ADR-020](ADR-020-departmental-returns-dashboard-and-export.md) added departmental equipment returns (Part D of the university's quarterly research form), a quarterly dashboard and a report in Word and PowerPoint, and left PDF to those programs. The platform's focus is now research and student data only, so equipment and facilities go. Staff who compile the school's report also need a PDF to circulate and a workbook to work in, and the dashboard drew horizontal bars only.

## Decision

1. **Equipment and facilities are no longer collected.** The record kind, its form, figures, chart, Part D table and Research Board slide are removed, and the API refuses the kind. Records already entered in a demonstration database are left in the file, unread, rather than deleted, so nothing changes behind the append-only audit log. Part D keeps its letter: the report keeps the form's lettering (A, B, C, E … J) and says once that Part D is not collected in iHub.
2. **Four formats from one function.** `build_report` (`ihub.reporting.report`) gathers everything a report says: the dashboard's sections, from the same figures the dashboard draws; the form's parts; and the Research Board sections. Each writer only lays that out:
   - Word (`.docx`): editable;
   - PDF: read-only (reportlab), with the "no editing" permission set; it opens without a password, and the permission is honoured by readers but is not protection;
   - Excel (`.xlsx`, openpyxl): a Summary sheet with each chart beside its table, then one sheet per part; text is never written as a formula;
   - PowerPoint (`.pptx`): the Assistant Dean (Research)'s presentation to the Research Board: title, outline, key figures, each section's chart with its numbers and then its table by department, grants and funding, departments, challenges, way forward and a closing slide.
3. **The dashboard's words come from the API.** The headline figures, funding lines and follow-up list are written once in `ihub.reporting.summary`, so the dashboard and the four files say the same thing. A test reads every file back and checks that each holds every figure the dashboard shows.
4. **More chart types.** Research activity is a radar (this quarter over the one before, one scale on every spoke, its numbers in a table beside it); academic staff by rank stays a diverging bar, labelled female and male; publications by type is a donut; research projects by stage are columns stacked by funding. The dashboard draws them with ECharts and the files with matplotlib (Agg canvas, no `pyplot` state), from the same data and the same palette, checked for colour-blind readers in light and dark mode.
5. Everything else in ADR-020 stands: approved records only, the same people and departments as the dashboard, every export audited and limited to ten a minute, files built in memory and not kept.

## Consequences

- The API image gains matplotlib, reportlab and openpyxl (about 60 MB); `pypdf` is a development dependency, used by the tests to read PDFs back.
- A department's staffing return is the only record that can be copied from the quarter before.
- Re-lettering the parts would be a one-line change in `build_report` if the university's form changes.

## Alternatives considered

- **PDF converted from the Word file by LibreOffice.** Rejected: a large system package in the image, for one format.
- **plotly for the images.** Rejected: static export needs a headless browser (kaleido).
- **Re-lettering Parts E–J as D–I.** Rejected: the school copies the figures into the university's form, whose letters do not change.

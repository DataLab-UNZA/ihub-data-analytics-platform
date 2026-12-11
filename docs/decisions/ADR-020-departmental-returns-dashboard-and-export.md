# ADR-020: Departmental staffing and equipment, a quarterly dashboard and report export

- **Status:** Proposed; equipment (points 3 and 4, Part D) and the export formats (point 8) superseded by [ADR-021](ADR-021-quarterly-report-formats-and-no-equipment.md)
- **Date:** December 1, 2026
- **Decided by:** Joshua Mvula (to build without grants and patents while Lighton Phiri is unavailable); for review by the team

## Context

The university's quarterly research form also asks each department for its staffing levels (Part A) and the condition of its research equipment and infrastructure (Part D), and the school then compiles the whole report. [ADR-019](ADR-019-quarterly-research-reporting.md) left these for a later change. `CLAUDE.md` requires a recorded decision, private storage and access control before HR or student data is handled.

## Decision

1. **Staffing is numbers only.** A department reports counts of academic staff by rank and gender, technical staff, postdoctoral fellows and postgraduate students. There is no field for a name or any other detail about a person, and nothing is imported from the HR or student systems.
2. **Access.** Only a head of department enters staffing, and the school's dean approves it. It is visible to its author, that department's head, the dean and holders of `reporting:overview`; never to other staff. Small counts can point to individuals, so it is never published.
3. **Equipment** is one record per item (name, kind, number, condition), entered by department staff and approved by the head.
4. **Copy from last quarter.** Staffing and equipment change slowly, so last quarter's *approved* records can be copied as drafts, to be checked, submitted and approved again.
5. **Same rules as every record** (ADR-019): private SQLite storage, never on Cloud Run, append-only audit, locking, one record for each item and quarter.
6. **Grants, patents and amounts** are collected as described in ADR-019. Designs and trade marks are not.
7. **The dashboard counts approved records only**, compared with the quarter before. It is for heads of department (their department), the dean (the school) and holders of `reporting:overview`. An activity reported by two departments counts once for the school. Departments are listed, not ranked, and no individual is measured.
8. **Export** builds a Word report in the parts of the university's form (A to J) and slides for the Research Board, from the same approved records and for the same people as the dashboard, so a head's file covers only their department and says so. Amounts are listed in the currency entered and never converted; the report says designs and trade marks are not collected. Text is written as text, never as markup, links or formulae, with control characters removed. Each export is recorded in the audit log, and each person is limited to ten a minute. Files are built in memory and not kept. PDF is left to Word or PowerPoint.

## Consequences

- Real staffing figures wait for PostgreSQL, backups and UNZA's confirmation under the Data Protection Act, 2021, like all reporting data.
- A missing staffing return is shown as "not reported", never as zero.

## Alternatives considered

- **Import staffing from the HR system.** Rejected: it is personal data, outside iteration 1.
- **One equipment list per department as free text.** Rejected: it could not be counted by condition.

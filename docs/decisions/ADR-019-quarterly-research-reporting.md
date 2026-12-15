# ADR-019: Quarterly research reporting entered by staff, approved by departments

- **Status:** Proposed
- **Date:** November 30, 2026
- **Decided by:** Joshua Mvula (storage, pilot and workflow), with Lighton Phiri's approval of the scope as reported by Joshua Mvula; for review by the team

## Context

Schools compile a quarterly research report by hand from departmental Word and PowerPoint files. Sample files for one school show the cost: reporting periods and totals disagree within and between files, and the same paper is listed more than once. Yet most listed publications are already in the research data (22 of 28 checked against the 30 November release).

`CLAUDE.md` leaves grants and patents out of iteration 1 and requires a recorded decision before storing sensitive data (see the check below). Reporting needs data that people write, which the research database cannot hold: it is rebuilt weekly and published.

## Decision

1. **Scope.** Quarterly reporting is added to iteration 1: publications, projects, grants, conferences, collaborations, innovations (including patents), community outreach and next-quarter plans. Staffing levels are covered by [ADR-020](ADR-020-departmental-returns-dashboard-and-export.md); laboratory equipment was too, until [ADR-021](ADR-021-quarterly-report-formats-and-no-equipment.md) removed it. Grants and patents were at first left out, as `CLAUDE.md` required; **Lighton Phiri approved adding them** (reported by Joshua Mvula on December 8, 2026), for reporting only. The pilot is the School of Natural and Applied Sciences.
2. **Staff enter, departments approve.** Nothing is read from uploaded documents: the existing files are too inconsistent to parse reliably. A record moves from draft to submitted, then approved, or returned with a note. Until it has been reviewed, its author can **withdraw** a submitted record back to a draft; an author can **delete** a draft or a returned record; an approved record is final. Each of these is logged. The school's dean locks a quarter.
3. **Roles are per unit.** An administrator assigns people as contributor or head of a department, or dean of a school (`ihub.reporting`). The person is taken from the verified token, never from a request. Authors change only their own drafts and returned records; nobody approves their own; drafts are private; a record a person may not see is reported as missing. Two permissions are added: `reporting:overview` (executive, admin: read submitted records everywhere) and `reporting:manage` (admin: assignments, locking, audit log).
4. **One activity, one record.** A publication (by DOI, else title), project (title), grant (title and funder) or conference (title and date) can appear once per department and quarter, enforced by a unique index. A colleague joins the existing record instead. The same activity in two departments is two records, so one department's entry never reveals another's; school totals will count it once.
   **Money** (grant amounts and project values) keeps its original currency as whole minor units and is added up only within one currency. Conversion is a later, separate decision.
5. **Every change is audited** (actor, action, values before and after), in the same transaction as the change. The audit table refuses updates and deletes.
6. **Storage: SQLite behind an interface, for now.** The service depends on `ReportingStore`; `SqliteReportingStore` is for development and demonstrations. **PostgreSQL replaces it in the next iteration, before any real submission is collected.** The module is off unless `IHUB_REPORTING_ENABLED=true`, and does not start on Cloud Run even then, because the disk there is temporary (see [ADR-018](ADR-018-local-account-store.md)).
7. **Reporting data is private.** It never goes into `ihub.duckdb`, a release asset, the repository or a log.

## Checked against `CLAUDE.md`

| Rule | How this decision meets it |
|---|---|
| Leave out grants and patents | Changed with Lighton Phiri's approval: collected in quarterly reporting only, not harvested or analysed elsewhere |
| Leave out individual staff rankings, benchmarking and field-weighted metrics | None are produced |
| Leave out user accounts and editable profiles | No new accounts or profiles: sign-in is as in ADR-010 and ADR-018 |
| Sensitive data is never published or logged, and has private storage and access control, recorded first | Points 3, 6 and 7 |
| Iteration 1 is research information from four sources | **An addition:** records typed by staff are a new kind of input, approved by Lighton Phiri as reported by Joshua Mvula |

## Consequences

- The weekly pipeline, the research database and existing screens are unchanged.
- Q4 2026 is still reported the existing way; iHub demonstrates the new way.
- Moving to PostgreSQL means one new store class, a schema migration and running the same tests against it.
- Staff screens suggest publications of the reporting year whose UNZA author name matches the signed-in person's profile name, or that match a title or DOI search. A name is not proof of identity, so the person chooses what to add, and confirms the quarter (the research data records only the year).
- Each person is limited to 60 changes a minute, counted in memory, which suits the single instance.
- Reviewers and administrators see the name of the person who entered a record; user ids are not sent with records.
- So that the team can try each level easily until sign-in by email is working again, `scripts/reporting_demo.py` lets four demo addresses sign in without a code. This is deliberately outside the application, whose sign-in ([ADR-010](ADR-010-token-authentication-and-rbac.md)) is unchanged: a local server in front of the web app answers the sign-in form for those addresses only. It listens on 127.0.0.1, checks where requests come from, refuses to run on Cloud Run and is left out of the container images. It is temporary: it is removed once sign-in by email code works for the team.
- Not yet built when this was written: staffing, a dashboard and document export (since added by ADR-020 and ADR-021).
- Before real data: PostgreSQL, backups, and UNZA's confirmation under the Data Protection Act, 2021 ([ADR-009](ADR-009-user-store-and-staff-data.md)).

## Alternatives considered

- **Upload and parse departmental documents.** Rejected: layouts, periods and totals differ between files.
- **PostgreSQL now.** Deferred: it arrives with the next iteration's other data areas; collecting real data waits for it.
- **SQLite replicated to cloud storage.** Rejected: extra set-up that would be discarded within one iteration.
- **Global roles only.** Rejected: a head must be limited to their own department.

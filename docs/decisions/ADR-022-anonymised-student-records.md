# ADR-022: Anonymised student records in a private database, shown only as totals

- **Status:** Proposed
- **Date:** December 12, 2026
- **Decided by:** Bruce Mainza; for review by the team and Lighton Phiri

## Context

The Dashboards page shows student information as sample data. The team now has three anonymised extracts of the Student Information System (SIS) for the 2025 first semester, as Excel files (`AnonId`, birth year, gender, academic period, year of study, school, programme, major, minor, registration status, sponsor, nationality, comment, category, mode).

The names and student numbers are replaced by an `AnonId`, but the records are still **personal data** under the Data Protection Act, 2021: birth year, gender, nationality and programme together can single out a person (for example, the only student of one nationality on one doctoral programme). `CLAUDE.md` says sensitive sources such as student records must never be published as release assets or in public workflow logs, and need private storage and access control recorded in an ADR before work starts.

Every schema of `ihub.duckdb` is published in the public data release (ADR-017), so student data cannot go there.

## Decision

1. **Private files, private database.** The Excel extracts stay on the machine that builds the student data, in the git-ignored folder `data/private/sis/` (`IHUB_SIS_EXPORT_DIR`). They are loaded into a separate DuckDB file, `data/private/students.duckdb` (`IHUB_STUDENTS_DUCKDB_PATH`), never into `ihub.duckdb`. The Pipeline workflow never builds or uploads it.
2. **Same layers as every source.** The `unza_sis` connector reads the files and stores every row unchanged (`raw_unza_sis`). dbt models in `transform/models/students/` clean the rows (`stg_unza_sis__enrolments`), keep one record per student and period (`int_student__enrolments_deduplicated`) and build `fact_student_enrolment`. These models are switched off unless the build sets the `students` variable, and they run against the `students` dbt target, so the research build cannot touch them. `python -m ihub.students` runs the load and the build in one step.
3. **One record per student and period.** The extracts overlap (one file is wholly contained in another, taken at a different moment). When a student appears more than once, the most advanced registration status wins (registered, then awaiting approval, student input or payment, then not recorded), then the larger file.
4. **Only totals leave the API.** `/api/students/summary` returns counts and shares, never a row about a student and never an `AnonId`. Any count below 5 is hidden (returned as null and marked as suppressed), and small groups such as rare nationalities are merged into "Other". Ages are given only as bands and a median.
5. **Access control.** The route needs the new `students:read` permission, held by unit heads, executives and administrators.
6. **Where it runs.** Production has no student database, so the student dashboard says it needs the private data. Showing it online waits for the hosting requested from iHub, where the private database can live under the University's control.

## Consequences

- The student dashboard shows real figures wherever the private database is present (a team member's machine, or the iHub server later), with clearly stated coverage: these extracts hold the Computer Science undergraduates and the postgraduates, not the whole university.
- There is one academic period, so the dashboard shows a snapshot, not trends. Later extracts add periods with no change to the code.
- Data-quality problems in the extracts (mixed-case gender, impossible birth years, missing status and sponsor, inconsistent programme spelling) are cleaned in staging and counted on the dashboard, so they can be reported back to the SIS owners.
- The anonymised extracts must still be handled as personal data: never committed, never emailed in clear and never loaded into a shared environment without this ADR's controls.

# ADR-022: A student dashboard from anonymised student records extracts

- **Status:** Proposed
- **Date:** December 12, 2026
- **Decided by:** (author to add), for review by Lighton Phiri

## Context

The Student information module shows made-up sample charts until the student records system (SIS) is connected. UNZA has now provided three anonymised extracts of SIS registration reports (Excel, one row per student and programme) for academic year 2025, semester 1 (the SIS writes it `20251`):

| Extract | Rows | Who it covers |
|---|---|---|
| `sis_reports` | 1,344 | Bachelor of Computer Science students |
| `sis_reports_1` | 457 | Postgraduates in Natural Sciences, an earlier extract |
| `sis_reports_2` | 5,137 | Postgraduates in all 12 schools |

The columns are `AnonId, BirthYear, Gender, Academic Year, Year Of Study, School, Program, MajorDescription, MinorDescription, Status, Sponsor, Nationality, Comment, Category, Mode`. Names and student numbers were replaced by `AnonId` (`STU00001`) before the files reached the team.

`CLAUDE.md` requires that student data never be published as a release asset or printed in a public workflow log, and that its storage and access control be recorded in an ADR before any work starts. Anonymised records are still personal data: a birth year, gender, nationality and a small programme together can point to one person.

## Decision

1. **The extracts stay local and private.** They are read from the git-ignored folder `data/private/students/` (`IHUB_STUDENT_RECORDS_DIR`), like the staff roster ([ADR-012](ADR-012-school-output-from-the-staff-roster.md)). They never enter `ihub.duckdb`, dbt, the pipeline, a release asset or a log. Production has no extract, so there the dashboard says it needs one. The Data Protection Act, 2021 question in [ADR-009](ADR-009-user-store-and-staff-data.md) must be settled with UNZA before any extract is loaded into a shared environment.
2. **Python, not dbt.** dbt builds the public research mart, so the student layers live in `ihub.students`, in the same steps: `extract` only reads the workbooks (raw); `records` cleans one row into an `Enrolment` (staging); `records.deduplicate` keeps one record per student and programme (intermediate); `analytics` makes the aggregates the API serves (mart). The folder is read behind `StudentRecordsSource`, so a later SIS API or database is one more class.
3. **Cleaning rules.**
   - **Study level** comes from the programme name: Bachelor → undergraduate; Postgraduate Diploma → postgraduate diploma; Doctor of Philosophy → doctorate; any other programme with "Master" → master's. An unrecognised programme is counted as "Other", not dropped.
   - **Schools** map from SIS codes (`NAT.SCIENCE`, `H.S.S.`, `NRS`, `PH`, `HS`, `VET.MED.`...) to the unit names in the research mart, so the two can be compared. An unknown code is kept as written.
   - **Age** is 2025 minus the birth year, and is unknown outside 15 to 80 (the extracts contain birth years such as 2 and 2024).
   - **Gender**, **status**, **sponsor**, **nationality** and **mode** are normalised (case, spacing) and grouped for charts: sponsor into self-sponsored, government (GRZ), tuition waiver, other sponsor and not recorded; nationality into Zambian and international. A missing status or sponsor is shown as "Not recorded", never guessed.
4. **One record per student and school.** Students appear in more than one extract (all 457 of `sis_reports_1` are also in `sis_reports_2`, which is later: 34 moved from "Awaiting payment" to "Registered"). Registration only moves forward within a semester, so when one student has two records in the same school, the record furthest along registration wins (Registered, then Awaiting approval, Awaiting payment, Awaiting student input, not recorded), and the later file breaks a tie. Matching on the school rather than the programme name lets a corrected programme (a diploma upgraded to a master's between extracts) replace the old one. A student in two schools is two enrolments and one student.
5. **Aggregates only, with small numbers hidden.** No route returns a row, an `AnonId` or a birth year. Every count of 1 to 4 in a breakdown is suppressed (sent as null, shown as "fewer than 5"), and a share is only shown when it rests on at least 10 students and its own count is not suppressed (a share and a total together would give the count back). Lists with a long tail (nationalities, programmes) fold small groups into "Other".
6. **Access.** The routes need the new `students:read` permission, held by the unit head, executive and admin roles (`ihub.auth.rbac`), as with named staff ([ADR-014](ADR-014-members-directory-from-the-staff-roster.md)). Without it the API answers 403 and the web app shows the access-restricted page.
7. **The dashboard says what the data covers.** The undergraduate figures cover Computer Science only, so the page never presents an undergraduate-to-postgraduate ratio as university-wide, and the institutional dashboard uses only figures that hold for the extract.

## Consequences

- The Student information card on the institutional dashboard shows real figures when an extract is present, and the sample figures (labelled as samples) when not, as in production.
- Insights are for one semester only: there are no trends until a second semester's extract arrives. Dropping a new extract in the folder is enough; the cache notices the change.
- The Explore sample charts for students stay as samples; connecting them to the extracts would put student data in the explore query layer, which is public research data, and is not done.
- Suppression hides real small groups (a nationality with three students), which is intended.
- Suppression is primary only: a hidden cell can sometimes be worked out by subtracting the shown cells from a total. That is acceptable for anonymised extracts on an authorised screen; complementary suppression is needed before any of this is published more widely.

## Alternatives considered

- **Load the extracts into `ihub.duckdb` through dbt.** Rejected: that file is published as a public release asset.
- **A separate private DuckDB built by dbt.** Possible later, when the SIS is a real source with history. For three spreadsheets, a second dbt project and its build step add more than they give.
- **Show row-level records to admins.** Rejected: nothing on the dashboard needs them, and they are the most identifying form of the data.

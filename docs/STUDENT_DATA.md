# Student data: loading the anonymised SIS extracts

The Students dashboard (`/students`) and the student card on the Dashboards page read a **private** database built from anonymised Student Information System (SIS) extracts. See [ADR-022](decisions/ADR-022-anonymised-student-records.md) for why it is kept apart from the research data.

The extracts are personal data even though names and student numbers are replaced: never commit them, never email them in clear, and never copy them to a shared or public place.

## Load or refresh the data

1. Put the Excel extracts (`.xlsx`, first sheet, headings in the first row) in `data/private/sis/`. This folder is git-ignored.
2. From the repository root, run:

   ```bash
   uv run python -m ihub.students
   ```

   This reads every extract, stores the rows unchanged, cleans them, keeps one record per student and academic period, and builds `data/private/students.duckdb`. A new extract for another period simply adds that period.
3. Restart the API. The dashboard shows the latest academic period in the database.

Both paths can be changed with `IHUB_SIS_EXPORT_DIR` and `IHUB_STUDENTS_DUCKDB_PATH` (see `.env.example`).

## Who can see it

Only users whose role has `students:read` (unit heads, executives and administrators). The API returns totals only: no student identifiers, and any count below 5 is hidden.

## What the extracts cover

The current extracts hold the Computer Science undergraduates and the postgraduate students for 2025 semester 1, not the whole university. The dashboard says so on the page.

## When a school code is new

School codes such as `NAT.SCIENCE` or `H.S.S.` are mapped to schools in `transform/seeds/sis_school_codes.csv`. A code that is not listed appears as "Unmapped school (CODE)" and is counted under data quality; add a row to the seed and rebuild.

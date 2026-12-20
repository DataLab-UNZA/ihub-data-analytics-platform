# ADR-036: Learning analytics from Moodle activity logs

- **Status:** Proposed
- **Date:** December 19, 2026
- **Decided by:** Joshua Mvula, for review by Lighton Phiri
- **Related:** [ADR-022](ADR-022-student-records-dashboard.md) (the pattern this follows), [ADR-031](ADR-031-two-step-sign-in.md) (second step), [ADR-032](ADR-032-least-privilege-for-data.md) (least privilege)

## Context

UNZA's Moodle can export a course's activity log as a CSV file. The first five exports (CSC 2202, CSC 4505, CSC 4792, ICT 3020 and LIS 2034, 22 June to 19 December 2026, about 43,700 rows) show how learners use course material. The export is personal data: each row carries a full name and an IP address, and the acting user's Moodle id sits inside a free-text description. It has no event id, role or course column, and times have minute resolution.

## Decision

1. **A private path, as for student records.** `ihub.learning` reads the files, never DuckDB, dbt or a release asset. The folder is `IHUB_LEARNING_LOGS_DIR` (default `data/private/learning`), outside the repository. No log file is ever committed.
2. **Pseudonymise on read.** A learner is the first 16 hex characters of HMAC-SHA-256 of the Moodle user id, keyed from `IHUB_AUTH_SECRET` (a random per-process key in development). Names, IP addresses and descriptions are dropped as the row is read; an `Event` cannot hold them. The hash is used only to count distinct learners and weeks, and is never stored or returned.
3. **Aggregates only, with small-count suppression.** Counts under 5 are hidden and shares need a base of 10 or more, as in ADR-022. There is no per-learner view.
4. **Cleaning.** The course comes from the file name and from "Course:" context rows. Re-downloads of a course are merged by keeping, for each distinct row, the largest count found in any one file; identical rows in one file are real events. Events by Moodle itself (negative user id, or CLI and restore origins) are set aside, as are accounts that perform editing events (staff). Unreadable times are counted and reported, not guessed.
5. **Access.** The `learning:read` permission, held by unit head, executive and admin, needs the second step (TOTP). Routes: `GET /api/learning/dashboard?course=` and `GET /api/learning/headline`. Without data the API answers `available: false` and the page says so.
6. **The page.** `/learning` shows learners, events, courses, median active weeks, quiz attempts and interaction share; weekly activity, material mix, when learners are online, how long they stay active, activity by course and top materials; plain-language insights; and a data-quality note.
7. **Later sources.** `LearningLogSource` is an abstract class, so a Moodle web-service or database source can replace the folder without changing the analytics.

## Consequences

- The numbers are views and clicks, not learning. Only 1.3 per cent of events are interactions, and the sample has one forum post and one submission, so the page says "activity", never "engagement" or "performance".
- Staff detection is a heuristic and may miss accounts. A participants export with roles would replace it.
- Course codes are not yet mapped to schools or departments; that needs a seed.
- **Open item:** the Data Protection Act position, retention and the approved storage for the real logs must be agreed with UNZA before the files are placed on the VM. Until then only a local demo uses them.
- Moodle's export has no event id, so exact duplicates cannot be told from real repeats beyond the rule in point 4.

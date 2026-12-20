# ADR-037: Build your own chart, across research, student and Moodle data

- **Status:** Proposed
- **Date:** December 20, 2026
- **Decided by:** Bruce Mainza, for review by Lighton Phiri
- **Related:** [ADR-015](ADR-015-ready-made-charts-in-explore.md) (the Explore semantic layer), [ADR-022](ADR-022-student-records-dashboard.md) (student records), [ADR-032](ADR-032-least-privilege-for-data.md) (least privilege), [ADR-036](ADR-036-learning-analytics-from-moodle-logs.md) (Moodle logs)

## Context

"Build your own chart" on Explore linked to `/explore/build`, which did not exist, so it gave a 404. The chart builder that did exist (`/explore?chart=<id>`) worked only on research data and asked people to know the Superset vocabulary (metrics, group-by, filters). The Students and Learning pages showed fixed charts that could not be changed or drilled into. Leadership wanted something closer to Power BI: make your own chart from any of the platform's data by clicking, without SQL.

Student records and Moodle logs are personal data. They are read from private folders into memory (ADR-022, ADR-036), never into the public mart. Anything that queries them must keep the rules of those ADRs: aggregates only, small counts hidden, and the `students:read` or `learning:read` permission, with the second sign-in step.

## Decision

1. **One query engine for every module.** The Explore semantic layer (`ihub.mart.explore`) stays the only place SQL is written. Other modules **register** datasets (`explore.register`) whose `source` names an in-memory table set. `ihub.mart.memory_tables.MemoryTables` turns a module's records into a locked-down in-memory DuckDB database, rebuilt only when the source's version changes; the API passes these as connectors. Adding HR or payroll later is one module with its datasets and tables; nothing existing changes.
2. **Two new datasets.**
   - `student_enrolment` (`ihub.students.explore`), from the student records extract.
   - `moodle_activity` (`ihub.learning.explore`), from the pseudonymised Moodle events.

   The student id and the learner hash are loaded only so people can be **counted** (`COUNT(DISTINCT …)`). They are not columns a request can name, so nobody can be listed or ranked. Exact age and birth year are not loaded; only an age band is.
3. **Sensitive datasets have rules in the engine, not the page:**
   - only their named measures (no ad hoc aggregates);
   - no raw rows (`/samples` refused);
   - at least one measure per query;
   - each query also counts the people in each group: under 5, the group's measures are blank; under 10, its shares and averages are blank;
   - filter pick-lists offer only values shared by at least 5 people.

   The result says how many groups were hidden.
4. **Permissions per dataset.** Each dataset names its permission. The Explore routes keep `research:read`. They also check the dataset's own permission, and the second step where it is required, through `ihub.auth.api.DataAccess`. So the same routes serve every module, and a dashboard tile on student data answers 403 to a viewer without `students:read`. `/api/explore/datasets` lists only what the caller may read. `/api/explore/modules` says, for each module, whether it is open to the caller and whether it has data.
5. **Building a chart by clicking.** `/explore/build` (the page that was missing) asks four things:
   - the data: Research, Students or Learning (Moodle);
   - a pattern: trend over time, compare groups, share of a whole, two-way breakdown, top N, headline number, or build from scratch;
   - what to count and how to split it, as chips, plus "Only include" filters picked from the data;
   - and then shows the chart.

   The chart redraws on each click. It offers the chart types that suit it and greys out the rest with the reason. Under the chart sit a plain-language "What this chart shows", the generated query (read-only, under "How this was calculated"), Save or add to a dashboard, CSV, and the advanced builder. The patterns and the click-to-query rules are pure functions in `web/src/lib/chart-builder.js`, tested with `node --test`.
6. **Depth on the Students and Learning pages.**
   - Clicking a school, level or course in a chart narrows the whole page to it, through the URL.
   - Every chart has **View data**: its numbers, with small groups blank, and CSV.
   - Where the builder can draw the same picture, every chart also has **Change this chart**, which opens it in the builder with the page's filters. "How long learners stay active" has no such button, because it needs one row per learner, which the builder never offers.

## Consequences

- Saved charts, dashboards, ready-made guides and the advanced builder are unchanged; a chart made by clicking is an ordinary saved query.
- Without a student extract or Moodle logs (CI and production today), the modules say "no data loaded", the datasets answer 400 with that message, and nothing else changes.
- Hiding small groups limits disclosure but cannot prevent it entirely: someone with the permission could subtract one total from another. The permissions, the second sign-in step and aggregate-only results keep this to the same people who already see the Students and Learning pages.
- Moodle courses and student records cannot be joined: they use different pseudonyms, and joining them would need its own decision.
- The in-memory tables cost memory in the API process: about the size of the records, built once per change of the source.

## Alternatives considered

- **A SQL editor (Superset's SQL Lab).** Rejected for now. Most users should not have to write SQL, and free SQL on personal data cannot keep the small-count rule. It may come later for research data, for administrators.
- **Separate builders per module.** Rejected: it would duplicate the query engine, saved charts and dashboards for each source.
- **Loading student and Moodle data into the mart.** Rejected for the reasons in ADR-022 and ADR-036: the mart is published, and these data must stay private.

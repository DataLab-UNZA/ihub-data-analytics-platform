# Plan: "Build your own chart" for research, student and learning (LMS) data

Status: draft for the team, 20 December 2026. Not yet an ADR. Module 2 needs ADR-035 first (see below).

## 1. What the code shows today

| Finding | Evidence |
|---|---|
| **Why the 404 happens:** "Build your own chart" and "Change it in the chart builder" both link to `/explore/build`, and that route does not exist. | `ExploreHome.js:48`, `GuideView.js:153`; there is no `web/src/app/(app)/explore/build/page.js` |
| **The chart builder already exists.** It has 12 chart types, metrics, group-by, filters, ad hoc aggregates, save, add to dashboard and CSV. Today it opens only for a saved chart (`/explore?chart=<id>`). | `ExploreView.js` (624 lines, takes `chart` **and** `preset`), `lib/viz.js` `VIZ_TYPES` |
| The semantic layer is safe and reusable: no SQL from users, bound parameters, and a 400 for anything not allowed. It reads only the research DuckDB mart. | `ihub/mart/explore.py` (`DATASETS`, `build_query`, `run_query(db_path, …)`) |
| Student data is real but sits outside that layer. Python builds the charts by hand, so they cannot be changed, drilled into or opened in the builder. Small counts (under 5) are suppressed. | `ihub/students/analytics.py` (`_charts`, `shown`, `MIN_COUNT = 5`), `/api/students/dashboard` |
| **LMS (Moodle) has no data at all.** It has two made-up sample charts only. | `web/src/data/sample-charts.json` → `lms` |

So most of this is wiring and extension, not new building. The builder engine is already there.

## 2. Design (SOLID, and the patterns used)

```
 Builder UI (ExploreView) ── one form for every module
        │  POST /api/explore/query {dataset, metrics, groupby, filters, viz}
        ▼
 explore_routes ──► DatasetRegistry  (Registry + Strategy)
                      ├─ ResearchProvider  → DuckDB mart file          (existing code, wrapped)
                      ├─ StudentProvider   → in-memory DuckDB from Enrolment list (+ suppression)
                      └─ LmsProvider       → in-memory DuckDB from LMS source (sample until Moodle)
        ▲
 explore.build_query(spec)  ← unchanged SQL compiler, shared by all providers
```

- **Single responsibility:** a provider only supplies its datasets and a DuckDB connection. `build_query` only compiles. Routes only dispatch. Privacy rules sit in one place, the `ResultPolicy` (Decorator pattern) wrapped around a provider's results.
- **Open/closed:** a new source (HR, payroll) is one new provider plus one `registry.register(...)` line. No existing provider changes, as CLAUDE.md requires.
- **Liskov and interface segregation:** each provider implements one small `DatasetProvider` protocol: `datasets()`, `connect()`, `permission`, `policy`.
- **Dependency inversion:** routes depend on the registry protocol and not on DuckDB paths. Tests inject fake providers.
- **Reuse over rewrite:** student and LMS rows are loaded into an **in-memory DuckDB table**, so the same compiler, chart types, transforms, CSV, saved charts and dashboards work unchanged.
- **Guides are presets:** every hand-made student chart becomes a `QuerySpec` guide, as ADR-015 did for research. Each one can then be clicked, changed and saved.

## 3. Modules, in build order

Each module is one prompt, one commit and one pull request. Every module keeps all existing tests green. Rough size is given so you can budget tokens.

### Module 0: fix the 404 (about 30 lines, quick win, no backend)
- Add `web/src/app/(app)/explore/build/page.js`. It loads `/api/explore/datasets`, `currentUser`, `/api/dashboards` and, if `?guide=<id>`, that guide's query as `preset`, then renders `<ExploreView chart={null} preset={…} />`.
- Guard: no `research:read` sends the user to `/access-restricted`, matching `canBuild`.
- **Result:** "Build your own chart" works today for all nine research datasets and all 12 chart types.
- Test: a Playwright smoke test opens `/explore/build`, draws a bar chart and finds no 404.

### Module 1: provider registry refactor (backend, behaviour unchanged)
- `src/ihub/mart/explore_providers.py`: the `DatasetProvider` protocol, `DatasetRegistry` and `ResearchProvider`, which wraps today's `DATASETS` and `db_path`.
- `explore.run_query / samples / column_values` take a `connect: Callable[[], duckdb.DuckDBPyConnection]` in place of `db_path`. Keep a thin `db_path` wrapper so callers are unchanged.
- Add `module` (`research` | `students` | `lms`) and `sensitive: bool` to `Dataset`.
- `explore_routes`: look up the dataset in the registry, check `provider.permission` per request (403), and filter `/datasets` to what this user may see.
- Tests: the existing `test_explore*.py` pass unchanged, plus a registry test with a fake provider.

### Module 2: student datasets in the builder (privacy first, **ADR-035 first**)
- **ADR-035 "Student and LMS data in the chart builder"** must exist before any code (CLAUDE.md rule for sensitive sources). It records the rules below.
- `src/ihub/students/explore.py`: `StudentProvider`. `Enrolment` rows go into an in-memory DuckDB table `enrolment`. The table **excludes** `anon_id` (it keeps only an opaque row hash for distinct counts), exact `age` (only `age_band`) and birth year. The connection is cached until the extract changes.
- Datasets:
  - `student_enrolment`: columns are academic year, school, programme, level, year of study, gender, age band, status, sponsor group, nationality, international, mode and outcome. Metrics: students, female share, international share, sponsored share, median year of study.
  - `student_progression`: the status and outcome funnel per cohort. Metrics: progression rate, completion rate, withdrawal rate, each with a base count.
- **`SuppressionPolicy`** (Decorator over the result) applies to every sensitive dataset:
  - any cell under 5 becomes `null`, shown as "<5";
  - a share whose base is under 10 becomes `null`;
  - a complementary-suppression check stops a suppressed cell being worked out from the row total;
  - `/samples` (raw rows) and `IS NULL` filters on identifying columns are **refused** (400);
  - CSV exports the suppressed aggregates only;
  - ad hoc `MIN` and `MAX` are refused on sensitive datasets.
- Permission: `students:read`. Saved charts on student datasets can be shared only with users who also hold `students:read`; this is checked when the chart is read.
- Tests (fixture extract, no real data): suppression, the refused samples endpoint, 403 without the permission, a check that no `anon_id` appears in any response, and that every guide runs.

### Module 3: learning (LMS) datasets
- Moodle is not connected, so `src/ihub/lms/` gets an `LmsSource` interface with two parts:
  - (a) `SampleLmsSource`, a **deterministic, seeded synthetic** generator: about 40 courses, linked to real school names, over 2 semesters. Its rows are weekly active learners, activity type (quiz, forum, resource view, assignment), submissions on time or late, and grade band.
  - (b) a `MoodleSource` stub, the later connector built from Moodle's standard logstore and gradebook export.
- `LmsProvider` datasets:
  - `lms_activity`: week, course, school, activity type. Metrics: active learners, events, events per learner.
  - `lms_assessment`: on-time rate, late rate, grade-band distribution.
- **Every LMS dataset and chart is marked "Sample data"** in the API (`is_sample: true`) and the UI until `MoodleSource` is live. Fake figures are never shown as real.
- The same `SuppressionPolicy` applies, under the new permission `lms:read` (added to the leadership role).

### Module 4: builder UX upgrade (front end)
- A step rail on the left: **1 Data → 2 Measure → 3 Break down → 4 Filter → 5 Chart type**, with a live preview after each change. The form state is in the URL, so every chart can be shared as a link.
- A data picker grouped by module (Research, Students, Learning). It shows a lock icon for modules the user cannot open and a "Sample" badge on LMS.
- A chart-type gallery that greys out types the selection cannot draw. `requirementProblem` in `lib/viz.js` already knows the rules; each greyed type says why (for example, "Heatmap needs two Break down fields").
- **"Explain this chart"** panel: an automatic plain-English summary from the result (highest and lowest value, trend direction, year-on-year change, share of top 3, suppressed cells). It reuses the "what stands out" logic of the guides, moved to `lib/insights.js`.
- A Chart / Table / Both toggle and a "Show SQL-free definition" box that lists the dataset, measures and filters, for teaching.
- Existing save, dashboard and CSV are kept unchanged.

### Module 5: in-depth, interactive student and learning pages
- Rebuild `StudentDashboard.js` and a new `LmsDashboard.js` on **guide presets** (from Modules 2 and 3), in place of the hand-built `_charts`. Headline numbers and insights stay.
- Interactions on every chart:
  1. **Drill-down:** click a bar or slice to add that value as a page filter. The breadcrumb reads: All schools › School of Medicine › Undergraduate.
  2. **Break down by** switcher on each chart: gender, level, sponsor, mode, year of study.
  3. **Cross-filter:** a click on one chart filters the others.
  4. **Change measure:** count or percent.
  5. **"Open in chart builder"** opens the same spec, ready to change.
  6. **View data** shows the suppressed table with CSV.
- Each chart has a "How to read this" note and an auto-explanation (Module 4).
- Charts are wired with the ECharts `onEvents.click` in `EChart.js`, a single `useDrill` hook (Observer pattern via URL state) and no new chart library.

### Module 6: hardening and documentation
- Rate-limit `/api/explore/query` for sensitive datasets with `rate_limit(...)` and a new policy in `ihub.security.policies`.
- Write a security event when a student query is refused.
- Before each pull request: `uv run ruff check .`, `ruff format --check`, `basedpyright` (baseline may only shrink) and `pytest`, plus `npm run lint` and `build` in `web/`.
- Update `docs/ROADMAP.md`, the ADR-015 note and the "Build your own chart" section in `STUDENT_GUIDE.md`.

### Next iteration (not in this plan): SQL Lab, Superset-style
Read-only DuckDB connection to the **research mart only**, statement allow-list (`SELECT` and `WITH`), a time-out and row cap, and admin only. Student and LMS data are **never** reachable by free SQL, because suppression cannot be guaranteed there. Record it in its own ADR.

## 4. Things that must not break
- `/explore?chart=<id>` editing, saved charts, dashboards, guides and CSV: the API contract is unchanged, and new fields are only added.
- The student dashboard keeps its headline route (`/api/students/headline`) used by the institutional dashboard.
- Production has no student extract. Student datasets must not appear (they are not listed) and must not error.
- No individual rankings: `anon_id` and author names are never a group-by.

## 5. One prompt per module (paste one per session to save tokens)
0. "Implement Module 0 of docs/plans/BUILD_YOUR_OWN_CHART_PLAN.md: add the /explore/build page that renders ExploreView with a preset from ?guide, plus a Playwright smoke test."
1. "Implement Module 1 of the plan: the DatasetProvider registry, with behaviour unchanged. All existing explore tests must pass."
2. "Write ADR-035 from the plan, then implement Module 2 (student datasets with SuppressionPolicy) and its tests."
3. "Implement Module 3 of the plan (LMS provider with a seeded sample source, labelled as sample)."
4. "Implement Module 4 of the plan (builder step rail, module picker, chart-type rules, Explain this chart)."
5. "Implement Module 5 of the plan (interactive student and LMS pages with drill-down, cross-filter and open in builder)."
6. "Implement Module 6 of the plan (rate limit, security events, docs) and run every check."

For the demo tomorrow, Module 0 alone makes the button work. Modules 0 to 2 give a builder over real student data.

## 6. Self-assessment: 9.2 / 10
- **Why it scores high:** it rests on code that already exists (the builder, `preset`, the semantic layer and suppression), so the risk of breaking things is low. Each module can ship and be undone on its own. The privacy rules are explicit and tested. New sources plug in without editing old ones.
- **Why not 10:**
  - (a) LMS can only be sample data until Moodle is connected. That is unavoidable, and it is labelled.
  - (b) Complementary suppression in Module 2 is the hardest part. It may need a second pass once real extracts are tested.

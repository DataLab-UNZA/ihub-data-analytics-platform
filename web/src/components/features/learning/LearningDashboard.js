'use client';

import Link from 'next/link';
import { useCallback } from 'react';
import ChartView from '@/components/charts/ChartView';
import ChartActions from '@/components/features/charts/ChartActions';
import useDrill from '@/components/features/charts/useDrill';
import Alert from '@/components/ui/Alert';
import Button from '@/components/ui/Button';
import Card, { CardHeader } from '@/components/ui/Card';
import { SelectLink } from '@/components/ui/Form';
import Grid from '@/components/ui/Grid';
import KpiGrid from '@/components/ui/Kpi';
import { formatNumber, formatShare } from '@/lib/format';
import { LEARNING_CHARTS, LEARNING_DRILL, withPageFilters } from '@/config/page-charts';
import { DEFAULT_OPTIONS } from '@/lib/viz';

/** Charts drawn across the full width, because they have many categories or weeks. */
const WIDE = new Set(['weekly-active', 'top-materials']);
/** The chart shown beside the insights. */
const BESIDE_INSIGHTS = 'material-mix';

const HEIGHTS = { 'weekly-active': 380, 'top-materials': 420, 'when-online': 360 };

/** A headline value as shown: counts under 5 and shares on too few people are withheld. */
function kpiValue(kpi) {
  if (kpi.value === null || kpi.value === undefined) return kpi.format === 'percent' ? '–' : 'Fewer than 5';
  return kpi.format === 'percent' ? formatShare(kpi.value) : formatNumber(kpi.value);
}

function Filters({ data, query }) {
  const courses = [['', 'All courses'], ...data.options.courses.map((c) => [c.code, c.title || c.code])];
  return (
    <Card className="mb-24" aria-labelledby="learning-view-title">
      <CardHeader
        id="learning-view-title"
        title="Learning activity"
        subtitle="Authorised view · aggregates only: counts under 5 are hidden and no individual learner is shown"
        className="mb-8"
      />
      <form className="toolbar" action="/learning" method="get" aria-label="Filter learning activity">
        <div className="toolbar__filters">
          <SelectLink id="learning-course" name="course" label="Course" options={courses} defaultValue={query.course} />
        </div>
        <Button type="submit" variant="secondary" size="sm">
          Apply
        </Button>
        {query.course && <Link href="/learning">Clear filter</Link>}
      </form>
    </Card>
  );
}

function Insights({ insights }) {
  return (
    <Card aria-labelledby="learning-insights-title">
      <CardHeader id="learning-insights-title" title="What the logs show" subtitle="Worked out from the current selection" />
      {insights.length === 0 ? (
        <p className="text-muted">Too few learners in this selection to draw conclusions safely.</p>
      ) : (
        <ul className="highlights">
          {insights.map((item) => (
            <li key={item.title}>
              <p className="eyebrow">{item.topic}</p>
              <h3>{item.title}</h3>
              <p className="card__sub">{item.text}</p>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

/** A course's code from its label in a chart (the label is the course title, which starts with the code). */
function courseCode(courses, label) {
  const found = courses.find((c) => label === c.code || label === c.title || label.toUpperCase().startsWith(c.code.toUpperCase()));
  return found?.code ?? null;
}

function LearningChart({ chart, height = 340, courses, query }) {
  const hidden = chart.result.suppressed;
  const resolve = useCallback((param, label) => (param === 'course' ? courseCode(courses, label) : label), [courses]);
  const onClick = useDrill(chart.result, query.course ? {} : LEARNING_DRILL, resolve);
  const preset = LEARNING_CHARTS[chart.id];
  return (
    <Card className="dash-chart" aria-labelledby={`learning-${chart.id}`}>
      <header className="card__head">
        <p className="dash-chart__meta">
          <span className="dash-chart__source">Moodle logs</span>
        </p>
        <h3 className="card__title" id={`learning-${chart.id}`}>
          {chart.title}
        </h3>
        <p className="card__sub">{chart.question}</p>
      </header>
      <ChartView viz={chart.viz} result={chart.result} options={{ ...DEFAULT_OPTIONS, ...chart.options }} height={height} onClick={onClick} />
      {onClick && <p className="text-muted text-small">Click a course to see the whole page for that course.</p>}
      {hidden > 0 && (
        <p className="text-muted text-small">
          {hidden === 1 ? 'One group has' : `${hidden} groups have`} fewer than 5 learners and {hidden === 1 ? 'is' : 'are'}{' '}
          not shown.
        </p>
      )}
      <ChartActions
        result={chart.result}
        title={chart.title}
        viz={preset?.viz}
        spec={preset ? withPageFilters(preset, { course: query.course }) : undefined}
      />
    </Card>
  );
}

function DataNotes({ data }) {
  return (
    <Card aria-labelledby="learning-notes-title">
      <CardHeader
        id="learning-notes-title"
        title="About this data"
        subtitle="Moodle course logs, read privately on the server and made anonymous as they are read (ADR-036)"
      />
      <ul className="ratios">
        {data.quality.map((item) => (
          <li className="ratios__item" key={item.label}>
            <span>{item.label}</span>
            <strong>{formatNumber(item.value)}</strong>
          </li>
        ))}
      </ul>
      <p className="text-muted text-small">
        Names and network addresses are dropped when a log is read, and each person becomes a code that cannot be traced
        back. A learner is counted once across courses. Shares need at least 10 learners or events behind them.
      </p>
      {data.skipped_files.length > 0 && <p className="text-muted text-small">Not read: {data.skipped_files.join('; ')}</p>}
    </Card>
  );
}

/** The Learning dashboard: filter, coverage notes, headline figures, insights, charts and data notes. */
export default function LearningDashboard({ data, query }) {
  const charts = Object.fromEntries(data.charts.map((chart) => [chart.id, chart]));
  const beside = charts[BESIDE_INSIGHTS];
  const wide = data.charts.filter((chart) => WIDE.has(chart.id));
  const paired = data.charts.filter((chart) => !WIDE.has(chart.id) && chart.id !== BESIDE_INSIGHTS);
  const kpis = data.kpis.map((kpi) => ({ label: kpi.label, value: kpiValue(kpi), note: kpi.note, neutral: true }));

  return (
    <div className="dash">
      <Filters data={data} query={query} />

      {data.coverage.length > 0 && (
        <Alert id="learning-coverage" title="What this data covers" variant="banner" role="note">
          {data.coverage.join(' ')}
        </Alert>
      )}

      <div className="mb-24">
        <KpiGrid items={kpis} titled label="Learning headline figures" />
      </div>

      <Grid variant="main-aside" className="mb-24">
        <Insights insights={data.insights} />
        {beside && <LearningChart chart={beside} courses={data.options.courses} query={query} height={380} />}
      </Grid>

      {wide.slice(0, 1).map((chart) => (
        <div className="mb-24" key={chart.id}>
          <LearningChart chart={chart} courses={data.options.courses} query={query} height={HEIGHTS[chart.id]} />
        </div>
      ))}

      <Grid variant="halves" className="mb-24">
        {paired.map((chart) => (
          <LearningChart key={chart.id} chart={chart} courses={data.options.courses} query={query} height={HEIGHTS[chart.id]} />
        ))}
      </Grid>

      {wide.slice(1).map((chart) => (
        <div className="mb-24" key={chart.id}>
          <LearningChart chart={chart} courses={data.options.courses} query={query} height={HEIGHTS[chart.id]} />
        </div>
      ))}

      <DataNotes data={data} />
    </div>
  );
}

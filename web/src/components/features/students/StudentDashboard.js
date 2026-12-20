'use client';

import Link from 'next/link';
import ChartView from '@/components/charts/ChartView';
import ChartActions from '@/components/features/charts/ChartActions';
import useDrill from '@/components/features/charts/useDrill';
import { STUDENT_CHARTS, STUDENT_DRILL, withPageFilters } from '@/config/page-charts';
import Alert from '@/components/ui/Alert';
import Button from '@/components/ui/Button';
import Card, { CardHeader } from '@/components/ui/Card';
import { SelectLink } from '@/components/ui/Form';
import Grid from '@/components/ui/Grid';
import KpiGrid from '@/components/ui/Kpi';
import { formatNumber, formatShare } from '@/lib/format';
import { DEFAULT_OPTIONS } from '@/lib/viz';

/** Charts drawn across the full width, because they have many categories. */
const WIDE = new Set(['school-level', 'top-programmes']);
/** The chart shown beside the insights. */
const BESIDE_INSIGHTS = 'level-mix';

const HEIGHTS = { 'school-level': 460, 'top-programmes': 420 };

/** A headline value as shown: counts under 5 and shares on too few students are withheld. */
function kpiValue(kpi) {
  if (kpi.value === null || kpi.value === undefined) return kpi.format === 'percent' ? '–' : 'Fewer than 5';
  return kpi.format === 'percent' ? formatShare(kpi.value) : formatNumber(kpi.value);
}

function Filters({ data, query }) {
  const schools = [['', 'All schools'], ...data.options.schools.map((s) => [s, s])];
  const levels = [['', 'All levels'], ...data.options.levels.map((l) => [l, l])];
  const filtered = Boolean(query.school || query.level);
  return (
    <Card className="mb-24" aria-labelledby="student-view-title">
      <CardHeader
        id="student-view-title"
        title="Student information"
        subtitle="Authorised view · aggregates only: counts under 5 are hidden and no individual record is shown"
        className="mb-8"
      />
      <form className="toolbar" action="/students" method="get" aria-label="Filter students">
        <div className="toolbar__filters">
          <SelectLink id="student-school" name="school" label="School" options={schools} defaultValue={query.school} />
          <SelectLink id="student-level" name="level" label="Level of study" options={levels} defaultValue={query.level} />
        </div>
        <Button type="submit" variant="secondary" size="sm">
          Apply
        </Button>
        {filtered && <Link href="/students">Clear filters</Link>}
      </form>
    </Card>
  );
}

function Insights({ insights }) {
  return (
    <Card aria-labelledby="student-insights-title">
      <CardHeader id="student-insights-title" title="What the records show" subtitle="Worked out from the current selection" />
      {insights.length === 0 ? (
        <p className="text-muted">Too few students in this selection to draw conclusions safely.</p>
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

function StudentChart({ chart, height = 340, query }) {
  const hidden = chart.result.suppressed;
  // Drill only into what the page is not already narrowed to.
  const drill = Object.fromEntries(Object.entries(STUDENT_DRILL).filter(([, param]) => !query[param]));
  const onClick = useDrill(chart.result, drill);
  const preset = STUDENT_CHARTS[chart.id];
  return (
    <Card className="dash-chart" aria-labelledby={`student-${chart.id}`}>
      <header className="card__head">
        <p className="dash-chart__meta">
          <span className="dash-chart__source">Student records</span>
        </p>
        <h3 className="card__title" id={`student-${chart.id}`}>
          {chart.title}
        </h3>
        <p className="card__sub">{chart.question}</p>
      </header>
      <ChartView viz={chart.viz} result={chart.result} options={{ ...DEFAULT_OPTIONS, ...chart.options }} height={height} onClick={onClick} />
      {onClick && <p className="text-muted text-small">Click a bar or slice to see the whole page for it.</p>}
      {hidden > 0 && (
        <p className="text-muted text-small">
          {hidden === 1 ? 'One group has' : `${hidden} groups have`} fewer than 5 students and {hidden === 1 ? 'is' : 'are'}{' '}
          not shown.
        </p>
      )}
      <ChartActions
        result={chart.result}
        title={chart.title}
        viz={preset?.viz}
        spec={preset ? withPageFilters(preset, { school: query.school, level: query.level }) : undefined}
      />
    </Card>
  );
}

function DataNotes({ data }) {
  return (
    <Card aria-labelledby="student-notes-title">
      <CardHeader
        id="student-notes-title"
        title="About this data"
        subtitle="Anonymised extracts from the student records system, read privately on the server (ADR-022)"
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
        One record is kept per student and school: when extracts repeat a student, the record furthest along registration
        is used. A student in two schools counts in each. Shares need at least 10 students behind them.
      </p>
      {data.skipped_files.length > 0 && (
        <p className="text-muted text-small">Not read: {data.skipped_files.join('; ')}</p>
      )}
    </Card>
  );
}

/** The student dashboard: filters, coverage notes, headline figures, insights, charts and data notes. */
export default function StudentDashboard({ data, query }) {
  const charts = Object.fromEntries(data.charts.map((chart) => [chart.id, chart]));
  const beside = charts[BESIDE_INSIGHTS];
  const wide = data.charts.filter((chart) => WIDE.has(chart.id));
  const paired = data.charts.filter((chart) => !WIDE.has(chart.id) && chart.id !== BESIDE_INSIGHTS);
  const kpis = data.kpis.map((kpi) => ({ label: kpi.label, value: kpiValue(kpi), note: kpi.note, neutral: true }));

  return (
    <div className="dash">
      <Filters data={data} query={query} />

      {data.coverage.length > 0 && (
        <Alert id="student-coverage" title="What this data covers" variant="banner" role="note">
          {data.coverage.join(' ')}
        </Alert>
      )}

      <div className="mb-24">
        <KpiGrid items={kpis} titled label="Student headline figures" />
      </div>

      <Grid variant="main-aside" className="mb-24">
        <Insights insights={data.insights} />
        {beside && <StudentChart chart={beside} query={query} height={380} />}
      </Grid>

      {wide.slice(0, 1).map((chart) => (
        <div className="mb-24" key={chart.id}>
          <StudentChart chart={chart} query={query} height={HEIGHTS[chart.id]} />
        </div>
      ))}

      <Grid variant="halves" className="mb-24">
        {paired.map((chart) => (
          <StudentChart key={chart.id} chart={chart} query={query} />
        ))}
      </Grid>

      {wide.slice(1).map((chart) => (
        <div className="mb-24" key={chart.id}>
          <StudentChart chart={chart} query={query} height={HEIGHTS[chart.id]} />
        </div>
      ))}

      <DataNotes data={data} />
    </div>
  );
}

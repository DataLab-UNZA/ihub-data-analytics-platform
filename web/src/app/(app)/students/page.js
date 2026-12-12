import { Fragment } from 'react';
import PageHeader from '@/components/layout/PageHeader';
import Alert from '@/components/ui/Alert';
import BarList from '@/components/ui/BarList';
import Button from '@/components/ui/Button';
import Card, { CardHeader } from '@/components/ui/Card';
import DataTable from '@/components/ui/DataTable';
import { SelectLink } from '@/components/ui/Form';
import Grid from '@/components/ui/Grid';
import KpiGrid from '@/components/ui/Kpi';
import { formatNumber, formatShare } from '@/lib/format';
import { loadStudents, readStudentQuery, titleCase } from '@/services/students';

export const metadata = {
  title: 'Students',
  description: 'Enrolment, registration, funding and diversity from anonymised student records, as totals only.',
};

/** A count the API may have hidden (null when below 5). */
const count = (value) => (value === null || value === undefined ? 'fewer than 5' : formatNumber(value));
const pct = (value) => (value === null || value === undefined ? '–' : formatShare(value));

/** Bars for one breakdown; a hidden group (fewer than 5) is left out and noted below the list. */
function Breakdown({ id, title, subtitle, items, unit = 'students', label = (text) => text }) {
  const shown = items.filter((item) => item.count !== null);
  const hidden = items.length - shown.length;
  const max = Math.max(1, ...shown.map((item) => item.count));
  return (
    <Card aria-labelledby={id}>
      <CardHeader id={id} title={title} subtitle={subtitle} />
      <BarList
        unit={unit}
        max={max}
        items={shown.map((item) => ({
          label: `${label(item.label)}${item.share !== null ? ` · ${formatShare(item.share)}` : ''}`,
          value: item.count,
        }))}
      />
      {hidden > 0 && <p className="text-muted">One group of fewer than 5 students is not shown.</p>}
    </Card>
  );
}

const SCHOOL_COLUMNS = [
  { key: 'school', header: 'School', rowHeader: true },
  { key: 'students', header: 'Students' },
  { key: 'registered', header: 'Fully registered' },
  { key: 'payment', header: 'Awaiting payment' },
  { key: 'postgraduate', header: 'Postgraduate' },
  { key: 'female', header: 'Women' },
];

const GENDER_COLUMNS = [
  { key: 'level', header: 'Level of study', rowHeader: true },
  { key: 'students', header: 'Students' },
  { key: 'female', header: 'Women' },
  { key: 'male', header: 'Men' },
];

const QUALITY = [
  ['rows_read', 'Rows read from the extracts'],
  ['students', 'Students after removing duplicates'],
  ['students_in_several_files', 'Students found in more than one extract'],
  ['conflicting_status', 'Of those, with different statuses (the most advanced was kept)'],
  ['missing_status', 'Rows with no registration status'],
  ['missing_sponsor', 'Rows with no sponsor'],
  ['invalid_birth_years', 'Impossible birth years, treated as unknown'],
  ['unmapped_school', 'School codes not matched to a school'],
];

function Filters({ data, query }) {
  const schools = [['', 'All schools'], ...data.schools.map((s) => [s.id, s.name])];
  const levels = [['', 'All levels'], ...data.levels.map((level) => [level, level])];
  return (
    <form className="toolbar mb-24" action="/students" method="get" aria-label="Filter students">
      <div className="toolbar__filters">
        <SelectLink id="student-school" name="school" label="School" options={schools} defaultValue={query.school} />
        <SelectLink id="student-level" name="level" label="Level of study" options={levels} defaultValue={query.level} />
      </div>
      <Button type="submit">Apply</Button>
    </form>
  );
}

export default async function StudentsPage({ searchParams }) {
  const query = readStudentQuery(await searchParams);
  const data = await loadStudents(query);

  if (!data.available) {
    return (
      <>
        <PageHeader title="Students" filters={false} />
        <Alert id="students-unavailable" variant="banner" role="status" title="Student data is not on this server">
          {data.reason}
        </Alert>
      </>
    );
  }

  const head = data.headline;
  const kpis = [
    { label: 'Students', value: count(head.students), note: data.period, neutral: true },
    {
      label: 'Fully registered',
      value: pct(head.registered_share),
      note: `${count(head.registered)} students`,
      neutral: true,
    },
    { label: 'Postgraduates', value: pct(head.postgraduate_share), note: 'Masters, doctorates and diplomas', neutral: true },
    { label: 'Women', value: pct(head.female_share), note: 'Of all students', neutral: true },
  ];
  const more = [
    { label: 'Self-sponsored', value: pct(head.self_sponsored_share), note: 'Pay their own fees', neutral: true },
    { label: 'From outside Zambia', value: pct(head.international_share), note: 'By nationality', neutral: true },
    {
      label: 'Median age',
      value: head.median_age === null ? '–' : String(Math.round(head.median_age)),
      note: 'Years, at the start of the period',
      neutral: true,
    },
    { label: 'Repeating a year', value: count(head.repeat_year), note: 'Students', neutral: true },
  ];

  const schoolRows = data.school_table.map((row) => ({
    school: row.school,
    students: count(row.students),
    registered: pct(row.registered_share),
    payment: pct(row.awaiting_payment_share),
    postgraduate: pct(row.postgraduate_share),
    female: pct(row.female_share),
  }));
  const genderRows = data.gender_by_level.map((row) => ({
    level: row.level,
    students: count(row.students),
    female: pct(row.female_share),
    male: pct(row.male_share),
  }));
  const quality = data.quality;

  return (
    <>
      <PageHeader title="Students" filters={false} />
      <p className="text-muted mb-16">
        {data.coverage} {data.period}. Totals only: counts below {data.min_count} are hidden to protect privacy.
      </p>

      <Filters data={data} query={query} />

      <KpiGrid items={kpis} titled label="Student figures" />
      <KpiGrid items={more} label="More student figures" />

      <Card className="mb-24" aria-labelledby="student-insights">
        <CardHeader id="student-insights" title="What stands out" subtitle="Worked out from the figures on this page" />
        <ul className="insight-list">
          {data.insights.map((text) => (
            <li key={text}>{text}</li>
          ))}
        </ul>
      </Card>

      <Grid variant="halves" className="mb-24" start>
        <Breakdown
          id="student-status"
          title="Registration status"
          subtitle="Where each student is in registration"
          items={data.status}
        />
        <Breakdown
          id="student-sponsor"
          title="Who pays the fees"
          subtitle="Sponsors, grouped"
          items={data.sponsor}
        />
      </Grid>

      <Grid variant="halves" className="mb-24" start>
        <Breakdown id="student-level" title="Level of study" items={data.level} />
        <Breakdown id="student-age" title="Age" subtitle="At the start of the academic year" items={data.age_band} />
      </Grid>

      <Card className="mb-24" aria-labelledby="student-schools">
        <CardHeader
          id="student-schools"
          title="Schools"
          subtitle="Registration, funding pressure and who studies there, by school"
        />
        <DataTable caption="Students by school" columns={SCHOOL_COLUMNS} rows={schoolRows} />
      </Card>

      <Grid variant="halves" className="mb-24" start>
        <Card aria-labelledby="student-gender">
          <CardHeader id="student-gender" title="Women and men by level" subtitle="Gender balance at each level" />
          <DataTable caption="Gender by level of study" columns={GENDER_COLUMNS} rows={genderRows} variant="compact" />
        </Card>
        <Breakdown
          id="student-year"
          title="Year of study"
          items={data.year_of_study}
          label={(value) => (/^\d+$/.test(value) ? `Year ${value}` : value)}
        />
      </Grid>

      <Grid variant="halves" className="mb-24" start>
        <Breakdown
          id="student-programmes"
          title="Largest programmes"
          subtitle="The ten largest; the rest together"
          items={data.programmes}
          label={titleCase}
        />
        <Breakdown
          id="student-nationalities"
          title="Students from outside Zambia"
          subtitle="By nationality; smaller groups together"
          items={data.nationalities}
          label={titleCase}
        />
      </Grid>

      <Card aria-labelledby="student-quality">
        <CardHeader
          id="student-quality"
          title="Data quality"
          subtitle="What cleaning found in the SIS extracts, to report back to the records office"
        />
        <dl className="account-facts">
          {QUALITY.map(([key, label]) => (
            <Fragment key={key}>
              <dt>{label}</dt>
              <dd>{formatNumber(quality[key] ?? 0)}</dd>
            </Fragment>
          ))}
        </dl>
      </Card>
    </>
  );
}

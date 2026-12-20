'use client';

import { useEffect, useState } from 'react';
import Link from 'next/link';
import { Alert, App, Button, Dropdown, Empty, Select, Spin, Table } from 'antd';
import { DownloadOutlined, FileExcelOutlined, FilePdfOutlined, FilePptOutlined, FileWordOutlined } from '@ant-design/icons';
import EChart from '@/components/charts/EChart';
import { bff, download } from '@/components/features/explore/client';
import Card, { CardHeader } from '@/components/ui/Card';
import KpiGrid from '@/components/ui/Kpi';
import { exportRequest } from '@/lib/reporting';
import { activityOption, projectsOption, publicationsOption, quarterName, staffingOption } from '@/lib/reporting-charts';

const FIRST_YEAR = 2025;

/** The four formats of the report, each from the same figures as this dashboard (ADR-021). */
export const FORMATS = [
  { key: 'docx', label: 'Word (.docx)', detail: 'Editable report, parts A to J', icon: <FileWordOutlined /> },
  { key: 'pdf', label: 'PDF', detail: 'Read-only report, parts A to J', icon: <FilePdfOutlined /> },
  { key: 'xlsx', label: 'Excel (.xlsx)', detail: 'A sheet for each part', icon: <FileExcelOutlined /> },
  { key: 'pptx', label: 'PowerPoint (.pptx)', detail: 'Research Board presentation', icon: <FilePptOutlined /> },
];

/** The headline figures, worded by the API so the reports say the same. */
const headline = (data) => data.headline.map((item) => ({ ...item, neutral: true }));

function Attention({ lines }) {
  return (
    <Card aria-labelledby="attention-title">
      <CardHeader id="attention-title" title="Needs attention" subtitle="From the records of this quarter" />
      {lines.length ? (
        <ul className="reporting-attention">
          {lines.map((line, index) => (
            <li key={`${index}-${line}`}>{line}</li>
          ))}
        </ul>
      ) : (
        <Empty description="Nothing to follow up." />
      )}
    </Card>
  );
}

/** Money is listed for each currency: amounts in different currencies are never added together. */
function Funding({ facts }) {
  return (
    <Card aria-labelledby="funding-title">
      <CardHeader id="funding-title" title="Grants, patents and funding" subtitle="Approved records; amounts in the currency entered, not converted" />
      <dl className="reporting-facts">
        {facts.map(({ label, value }) => (
          <div key={label}>
            <dt>{label}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>
    </Card>
  );
}

/** A small table of the numbers a chart draws, so they never rest on colour or shape alone. */
function Numbers({ caption, header, rows }) {
  return (
    <table className="reporting-numbers">
      <caption className="sr-only">{caption}</caption>
      <thead>
        <tr>
          {header.map((text, index) => (
            <th key={text} scope="col" className={index ? 'num' : undefined}>
              {text}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {rows.map(([name, ...values]) => (
          <tr key={name}>
            <th scope="row">{name}</th>
            {values.map((value, index) => (
              <td key={index} className="num">
                {value}
              </td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function ActivityCard({ data }) {
  const header = ['Kind', ...(data.previous ? [quarterName(data.previous)] : []), quarterName(data.period)];
  const rows = data.activity.map((row) => [row.label, ...(data.previous ? [row.previous] : []), row.current]);
  return (
    <Card aria-labelledby="activity-title">
      <CardHeader id="activity-title" title="Research activity" subtitle="Approved records, compared with the quarter before" />
      <EChart option={activityOption(data)} height={320} ariaLabel="Approved activities by kind, this quarter and the one before, as a radar chart" />
      <Numbers caption="Approved activities by kind" header={header} rows={rows} />
    </Card>
  );
}

function PublicationsCard({ types }) {
  const total = types.reduce((sum, row) => sum + row.count, 0);
  return (
    <Card aria-labelledby="publications-title">
      <CardHeader id="publications-title" title="Publications by type" subtitle="Approved publications of this quarter" />
      {total ? (
        <>
          <EChart option={publicationsOption(types)} height={260} ariaLabel="Publications by type, as a donut chart" />
          <Numbers caption="Publications by type" header={['Type', 'Publications']} rows={types.map((row) => [row.label, row.count])} />
        </>
      ) : (
        <Empty description="No approved publications for this choice." />
      )}
    </Card>
  );
}

function ProjectsCard({ projects }) {
  const any = projects.funding.some((row) => row.counts.some(Boolean));
  const rows = projects.stages.map((stage, index) => [stage.label, ...projects.funding.map((row) => row.counts[index])]);
  return (
    <Card aria-labelledby="projects-title">
      <CardHeader id="projects-title" title="Research projects by stage" subtitle="Each stage split by how the project is funded" />
      {any ? (
        <>
          <EChart option={projectsOption(projects)} height={280} ariaLabel="Research projects by stage and funding, as stacked columns" />
          <Numbers caption="Research projects by stage and funding" header={['Stage', ...projects.funding.map((row) => row.label)]} rows={rows} />
        </>
      ) : (
        <Empty description="No approved research projects for this choice." />
      )}
    </Card>
  );
}

function Departments({ departments, activity }) {
  const columns = [
    { title: 'Department', dataIndex: 'name', key: 'name', fixed: 'left', width: 220 },
    ...activity.map((row) => ({ title: row.label, key: row.kind, align: 'right', render: (_, d) => d.counts[row.kind] })),
    { title: 'Academic staff', key: 'staff', align: 'right', render: (_, d) => d.staffing?.academic ?? 'Not reported' },
    { title: 'Students per academic', key: 'ratio', align: 'right', render: (_, d) => d.staffing?.students_per_academic || '–' },
  ];
  return (
    <Card aria-labelledby="departments-title">
      <CardHeader id="departments-title" title="Departments" subtitle="Approved records, listed by name (not ranked)" />
      <Table rowKey="unit_id" size="small" columns={columns} dataSource={departments} pagination={false} scroll={{ x: 1250 }} />
    </Card>
  );
}

/**
 * The report of the chosen departments, for the chosen quarter or the whole year (ADR-035),
 * in the format chosen from the menu.
 */
function Exports({ period, departmentId }) {
  const { message } = App.useApp();
  const [busy, setBusy] = useState(null);

  const take = async (choice) => {
    const [span, format] = choice.split(':');
    const { query, name } = exportRequest(period, departmentId, format, span);
    setBusy(choice);
    try {
      const response = await fetch(`/bff/reporting/export?${query}`, { cache: 'no-store' });
      if (!response.ok) {
        const problem = await response.json().catch(() => null);
        throw new Error(problem?.detail ?? 'The report could not be made. Try again.');
      }
      download(await response.blob(), name);
    } catch (error) {
      message.error(error.message);
    } finally {
      setBusy(null);
    }
  };

  const formats = (span) =>
    FORMATS.map((format) => ({
      key: `${span}:${format.key}`,
      icon: format.icon,
      label: (
        <span className="reporting-format">
          <span>{format.label}</span>
          <span className="reporting-help">{format.detail}</span>
        </span>
      ),
    }));
  const items = [
    { type: 'group', key: 'quarter', label: `Quarter ${period.quarter}, ${period.year}`, children: formats('quarter') },
    { type: 'divider' },
    { type: 'group', key: 'year', label: `Annual report, ${period.year}`, children: formats('year') },
  ];
  return (
    <Dropdown trigger={['click']} disabled={Boolean(busy)} menu={{ items, onClick: ({ key }) => take(key) }}>
      <Button type="primary" icon={<DownloadOutlined />} loading={Boolean(busy)}>
        Download report
      </Button>
    </Dropdown>
  );
}

/**
 * The quarter at a glance, from approved records. The API limits the figures to the
 * departments the signed-in person may see.
 *
 * @param {Array} departments The departments that report: `{ unit_id, name }`.
 * @param {object} start The quarter shown first, `{ year, quarter }`.
 */
export default function QuarterDashboard({ departments, start }) {
  const [period, setPeriod] = useState(start);
  const [departmentId, setDepartmentId] = useState('');
  const [answer, setAnswer] = useState(null);
  const query = new URLSearchParams({ ...period, ...(departmentId ? { department_id: departmentId } : {}) }).toString();

  useEffect(() => {
    let current = true;
    bff(`reporting/summary?${query}`)
      .then((data) => current && setAnswer({ query, data }))
      .catch((error) => current && setAnswer({ query, error: error.message }));
    return () => {
      current = false; // a slower answer for an earlier choice is ignored
    };
  }, [query]);

  const loading = answer?.query !== query;
  const data = loading ? null : answer.data;
  const years = Array.from({ length: start.year - FIRST_YEAR + 1 }, (_, i) => start.year - i);

  return (
    <>
      <div className="reporting-toolbar">
        <Select aria-label="Year" value={period.year} onChange={(year) => setPeriod({ ...period, year })} options={years.map((y) => ({ value: y, label: y }))} />
        <Select aria-label="Quarter" value={period.quarter} onChange={(quarter) => setPeriod({ ...period, quarter })} options={[1, 2, 3, 4].map((q) => ({ value: q, label: `Quarter ${q}` }))} />
        <Select
          className="reporting-department"
          aria-label="Department"
          value={departmentId}
          onChange={setDepartmentId}
          options={[{ value: '', label: 'All I may see' }, ...departments.map((d) => ({ value: d.unit_id, label: d.name }))]}
        />
        <span className="reporting-toolbar__space" />
        <Exports period={period} departmentId={departmentId} />
        <Link href="/reporting">Back to records</Link>
      </div>

      {loading && <Spin />}
      {!loading && answer.error && <Alert type="error" showIcon title={answer.error} />}
      {data && (
        <>
          <KpiGrid items={headline(data)} />
          <div className="reporting-charts">
            <ActivityCard data={data} />
            <Card aria-labelledby="staff-title">
              <CardHeader id="staff-title" title="Academic staff by rank" subtitle="From approved staffing returns" />
              {data.staffing ? (
                <EChart option={staffingOption(data.staffing)} height={320} ariaLabel="Academic staff by rank, female and male" />
              ) : (
                <Empty description="No approved staffing return for this choice." />
              )}
            </Card>
            <PublicationsCard types={data.publications_by_type} />
            <ProjectsCard projects={data.projects_by_stage} />
          </div>
          <Funding facts={data.funding_facts} />
          <Attention lines={data.follow_up} />
          <Departments departments={data.departments} activity={data.activity} />
        </>
      )}
    </>
  );
}

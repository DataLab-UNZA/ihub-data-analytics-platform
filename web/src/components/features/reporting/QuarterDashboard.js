'use client';

import { useEffect, useState } from 'react';
import Link from 'next/link';
import { Alert, App, Button, Empty, Select, Spin, Table } from 'antd';
import { FilePptOutlined, FileWordOutlined } from '@ant-design/icons';
import EChart from '@/components/charts/EChart';
import { bff, download } from '@/components/features/explore/client';
import Card, { CardHeader } from '@/components/ui/Card';
import KpiGrid from '@/components/ui/Kpi';
import { EQUIPMENT_STATUSES, KINDS } from '@/config/reporting';
import { formatMoney } from '@/lib/reporting';
import { activityOption, equipmentOption, quarterName, staffingOption } from '@/lib/reporting-charts';

const FIRST_YEAR = 2025;
const sum = (values) => values.reduce((total, value) => total + value, 0);
const conditionName = Object.fromEntries(EQUIPMENT_STATUSES);

function headline(data) {
  const count = (kind) => data.activity.find((row) => row.kind === kind);
  const change = ({ current, previous }) =>
    data.previous ? `${current - previous >= 0 ? '+' : ''}${current - previous} on ${quarterName(data.previous)}` : 'No earlier quarter';
  const { staffing, departments } = data;
  const items = sum(Object.values(data.equipment));
  return [
    { label: 'Publications', value: count('publication').current, note: change(count('publication')), neutral: true },
    { label: 'Research projects', value: count('project').current, note: change(count('project')), neutral: true },
    {
      label: 'Academic staff',
      value: staffing ? staffing.academic : 'Not reported',
      note: staffing
        ? `${staffing.departments_reporting} of ${departments.length} department(s) · ${staffing.students_per_academic ?? '–'} postgraduate students each`
        : 'No approved staffing return',
      neutral: true,
    },
    {
      label: 'Equipment working',
      value: items ? `${data.equipment.functional} of ${items}` : 'Not reported',
      note: items ? `${items - data.equipment.functional} item(s) not in working order` : 'No approved equipment record',
      neutral: true,
    },
  ];
}

function Attention({ attention, waiting }) {
  const lines = [
    ...(waiting ? [`${waiting} submitted record(s) waiting for approval (not counted here)`] : []),
    ...attention.overdue_projects.map((p) => `Past its end date but still "ongoing": ${p.title} (${p.department}, ended ${p.end_date})`),
    ...attention.equipment_down.map((e) => `${conditionName[e.status]}: ${e.quantity} × ${e.name} (${e.department})`),
    ...attention.nothing_approved.map((name) => `Nothing approved yet: ${name}`),
    ...attention.no_staffing.map((name) => `No staffing return: ${name}`),
  ];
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
function Funding({ funding }) {
  const list = (amounts) => (amounts.length ? amounts.map(formatMoney).join('; ') : 'None recorded');
  const rows = [
    ['Grant applications waiting for an answer', funding.grants.submitted],
    ['Grants awarded', funding.grants.awarded],
    ['Grants not awarded', funding.grants.not_awarded],
    ['Amount awarded', list(funding.awarded)],
    ['Total value of research projects', list(funding.project_value)],
    ["School's share of that value", list(funding.school_share)],
    ['Patents', funding.patents],
  ];
  return (
    <Card aria-labelledby="funding-title">
      <CardHeader id="funding-title" title="Grants, patents and funding" subtitle="Approved records; amounts in the currency entered, not converted" />
      <dl className="reporting-facts">
        {rows.map(([label, value]) => (
          <div key={label}>
            <dt>{label}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>
    </Card>
  );
}

function Departments({ departments }) {
  const kinds = KINDS.filter((kind) => departments[0].counts[kind.value] !== undefined);
  const columns = [
    { title: 'Department', dataIndex: 'name', key: 'name', fixed: 'left', width: 220 },
    ...kinds.map((kind) => ({ title: kind.label, key: kind.value, align: 'right', render: (_, d) => d.counts[kind.value] })),
    { title: 'Academic staff', key: 'staff', align: 'right', render: (_, d) => d.staffing?.academic ?? 'Not reported' },
    { title: 'Students per academic', key: 'ratio', align: 'right', render: (_, d) => d.staffing?.students_per_academic ?? '–' },
    {
      title: 'Equipment not working',
      key: 'down',
      align: 'right',
      render: (_, d) => {
        const items = sum(Object.values(d.equipment));
        return items ? items - d.equipment.functional : 'Not reported';
      },
    },
  ];
  return (
    <Card aria-labelledby="departments-title">
      <CardHeader id="departments-title" title="Departments" subtitle="Approved records, listed by name (not ranked)" />
      <Table rowKey="unit_id" size="small" columns={columns} dataSource={departments} pagination={false} scroll={{ x: 1250 }} />
    </Card>
  );
}

/** Takes the report of the chosen quarter and departments as a file. */
function Exports({ query, period }) {
  const { message } = App.useApp();
  const [busy, setBusy] = useState(null);

  const take = async (format) => {
    setBusy(format);
    try {
      const response = await fetch(`/bff/reporting/export?${query}&format=${format}`, { cache: 'no-store' });
      if (!response.ok) {
        const problem = await response.json().catch(() => null);
        throw new Error(problem?.detail ?? 'The report could not be made. Try again.');
      }
      download(await response.blob(), `research-report-${period.year}-Q${period.quarter}.${format}`);
    } catch (error) {
      message.error(error.message);
    } finally {
      setBusy(null);
    }
  };

  return (
    <>
      <Button icon={<FileWordOutlined />} loading={busy === 'docx'} onClick={() => take('docx')}>
        Word report
      </Button>
      <Button icon={<FilePptOutlined />} loading={busy === 'pptx'} onClick={() => take('pptx')}>
        Research Board slides
      </Button>
    </>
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
        <Exports query={query} period={period} />
        <Link href="/reporting">Back to records</Link>
      </div>

      {loading && <Spin />}
      {!loading && answer.error && <Alert type="error" showIcon title={answer.error} />}
      {data && (
        <>
          <KpiGrid items={headline(data)} />
          <div className="reporting-charts">
            <Card aria-labelledby="activity-title">
              <CardHeader id="activity-title" title="Research activity" subtitle="Approved records, compared with the quarter before" />
              <EChart option={activityOption(data)} height={320} ariaLabel="Approved activities by kind, this quarter and the one before" />
            </Card>
            <Card aria-labelledby="staff-title">
              <CardHeader id="staff-title" title="Academic staff by rank" subtitle="From approved staffing returns" />
              {data.staffing ? (
                <EChart option={staffingOption(data.staffing)} height={320} ariaLabel="Academic staff by rank, women and men" />
              ) : (
                <Empty description="No approved staffing return for this choice." />
              )}
            </Card>
            <Card aria-labelledby="equipment-title">
              <CardHeader id="equipment-title" title="Equipment and facilities" subtitle="Number of items by condition" />
              {sum(Object.values(data.equipment)) ? (
                <EChart option={equipmentOption(data.equipment)} height={220} ariaLabel="Equipment and facilities by condition" />
              ) : (
                <Empty description="No approved equipment records for this choice." />
              )}
            </Card>
            <Funding funding={data.funding} />
          </div>
          <Attention attention={data.attention} waiting={data.waiting} />
          <Departments departments={data.departments} />
        </>
      )}
    </>
  );
}

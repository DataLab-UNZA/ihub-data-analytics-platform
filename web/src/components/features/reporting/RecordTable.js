'use client';

import { Table, Tag } from 'antd';
import { KINDS, STATUSES, kindOf } from '@/config/reporting';
import { describe } from '@/lib/reporting';

/**
 * A list of reported activities; open a row to see everything it holds.
 *
 * @param {Array} entries Records from the API.
 * @param {(id: string) => string} unitName The name of a department.
 * @param {boolean} showAuthor Whether to say who entered each record.
 * @param {(entry: object) => import('react').ReactNode} actions Buttons for a record.
 */
export default function RecordTable({ entries = [], loading, unitName, showAuthor = false, actions, empty }) {
  const columns = [
    {
      title: 'Record',
      key: 'title',
      filters: KINDS.filter((k) => entries.some((e) => e.kind === k.value)).map((k) => ({ text: k.label, value: k.value })),
      onFilter: (kind, entry) => entry.kind === kind,
      render: (_, entry) => (
        <>
          <p className="reporting-record__title">{entry.title}</p>
          <p className="reporting-help">
            {kindOf(entry.kind).label} · {unitName(entry.department_id)}
            {entry.contributor_count > 0 && ` · ${entry.contributor_count} colleague(s) added`}
          </p>
          {entry.kind === 'publication' && (
            <Tag className="reporting-record__link" color={entry.data?.source_match ? 'green' : 'default'}>
              {entry.data?.source_match ? 'Linked to research data' : 'Entered by hand'}
            </Tag>
          )}
          {entry.status === 'returned' && entry.review_note && (
            <p className="reporting-record__note">Reviewer: {entry.review_note}</p>
          )}
        </>
      ),
    },
    ...(showAuthor ? [{ title: 'Entered by', key: 'author', width: 180, render: (_, entry) => entry.author ?? 'Unknown' }] : []),
    {
      title: 'Status',
      key: 'status',
      width: 180,
      render: (_, entry) => <Tag color={STATUSES[entry.status].color}>{STATUSES[entry.status].label}</Tag>,
    },
    { title: 'Actions', key: 'actions', width: 260, render: (_, entry) => <div className="reporting-actions">{actions(entry)}</div> },
  ];

  return (
    <Table
      rowKey="entry_id"
      columns={columns}
      dataSource={entries}
      loading={loading}
      pagination={{ pageSize: 20, hideOnSinglePage: true }}
      scroll={{ x: 760 }}
      locale={{ emptyText: empty }}
      expandable={{
        expandedRowRender: (entry) => (
          <dl className="reporting-facts">
            {describe(entry.kind, entry.data).map(([label, value]) => (
              <div key={label}>
                <dt>{label}</dt>
                <dd>{value}</dd>
              </div>
            ))}
          </dl>
        ),
      }}
    />
  );
}

'use client';

import { Alert, Button, Popconfirm, Space, Spin, Tag } from 'antd';
import { MATCH_BASES, SOURCE_NAMES } from '@/config/reporting';
import { doiNotice, linkSummary } from '@/lib/reporting';

const candidateId = (candidate) => candidate.records.map((r) => `${r.source_system}:${r.source_record_id}`).join('|');

const FIELD_LABELS = { title: 'Title', doi: 'DOI', year: 'Year', venue: 'Venue' };

function Differences({ differences }) {
  const fields = Object.keys(differences ?? {});
  if (!fields.length) return null;
  return (
    <div className="reporting-match__differences">
      <p className="reporting-help">The sources disagree:</p>
      <table>
        <tbody>
          {fields.map((field) =>
            differences[field].map((group, index) => (
              <tr key={`${field}-${index}`}>
                <th scope="row">{index === 0 ? FIELD_LABELS[field] : ''}</th>
                <td>{String(group.value)}</td>
                <td className="reporting-help">{group.sources.join(', ')}</td>
              </tr>
            )),
          )}
        </tbody>
      </table>
    </div>
  );
}

function Candidate({ candidate, linked, replacing, onUse, onIgnore }) {
  const replaced = replacing(candidate);
  const use = (
    <Button size="small" type="primary" disabled={linked}>
      {linked ? 'Linked' : 'Use this record'}
    </Button>
  );
  return (
    <li className="reporting-match">
      <p className="reporting-record__title">{candidate.title}</p>
      <p className="reporting-help">
        {[candidate.year, candidate.venue, candidate.doi && `DOI ${candidate.doi}`].filter(Boolean).join(' · ')}
      </p>
      {candidate.authors.length > 0 && <p className="reporting-help">{candidate.authors.join('; ')}</p>}
      <Space size={[4, 4]} wrap>
        <Tag color={candidate.basis === 'doi' || candidate.basis === 'title_year_author' ? 'green' : 'gold'}>
          {MATCH_BASES[candidate.basis]}
        </Tag>
        {candidate.other_first_author && <Tag color="orange">Different first author</Tag>}
        {candidate.existing_entry_id && <Tag color="blue">Already reported this quarter</Tag>}
      </Space>
      <p className="reporting-help reporting-match__sources">
        Found in:{' '}
        {candidate.records.map((record, index) => (
          <span key={`${record.source_system}:${record.source_record_id}`}>
            {index > 0 && ', '}
            {record.url ? (
              <a href={record.url} target="_blank" rel="noopener noreferrer">
                {SOURCE_NAMES[record.source_system] ?? record.source_name}
              </a>
            ) : (
              (SOURCE_NAMES[record.source_system] ?? record.source_name)
            )}
          </span>
        ))}
      </p>
      <Differences differences={candidate.differences} />
      <Space>
        {replaced.length && !linked ? (
          <Popconfirm
            title="Replace what you typed?"
            description={`This changes: ${replaced.join(', ')}.`}
            okText="Replace"
            cancelText="Keep mine"
            onConfirm={() => onUse(candidate)}
          >
            {use}
          </Popconfirm>
        ) : (
          <span onClick={() => !linked && onUse(candidate)}>{use}</span>
        )}
        <Button size="small" onClick={() => onIgnore(candidateId(candidate))}>
          Not this one
        </Button>
      </Space>
    </li>
  );
}

/**
 * Publications in the harvested research data that may be the one being entered (ADR-026).
 * Nothing is used until the person chooses a record; entering by hand is always possible.
 */
export default function MatchPanel({ result, searching, link, ignored, replacing, onUse, onIgnore, onRemoveLink, onJoin, joining, editing }) {
  const linkedIds = new Set((link?.records ?? []).map((r) => `${r.source_system}:${r.source_record_id}`));
  const isLinked = (candidate) => candidate.records.every((r) => linkedIds.has(`${r.source_system}:${r.source_record_id}`));
  const shown = (result?.candidates ?? []).filter((c) => !ignored.has(candidateId(c)));
  const duplicates = result?.possible_duplicates ?? [];

  return (
    <section className="reporting-matches" aria-label="Matches in the research data">
      {link && (
        <Alert
          type="success"
          showIcon
          title={`Linked to the research data (${linkSummary(link)}).`}
          description="The link is kept with this record. It does not change the research data."
          action={
            <Button size="small" onClick={onRemoveLink}>
              Remove link
            </Button>
          }
        />
      )}
      {duplicates.map((duplicate) => (
        <Alert
          key={duplicate.entry_id}
          type="warning"
          showIcon
          title={
            duplicate.mine
              ? `You already have a record this quarter with the same ${duplicate.reason === 'doi' ? 'DOI' : 'title'}.`
              : `A colleague already reported a publication this quarter with the same ${duplicate.reason === 'doi' ? 'DOI' : 'title'}.`
          }
          description={duplicate.mine ? 'Edit that record instead of adding another.' : 'If it is the same publication, add yourself to it instead.'}
          action={
            !duplicate.mine && !editing ? (
              <Button size="small" loading={joining} onClick={() => onJoin(duplicate.entry_id)}>
                Add me to that record
              </Button>
            ) : null
          }
        />
      ))}
      {searching && (
        <p className="reporting-help">
          <Spin size="small" /> Looking in the research data…
        </p>
      )}
      {result && !searching && !result.available && (
        <Alert
          type="info"
          showIcon
          title="The research data cannot be searched just now."
          description="Enter the publication by hand; it will be reviewed as usual."
        />
      )}
      {result?.available && !searching && doiNotice(result.doi_status) && (
        <Alert showIcon {...doiNotice(result.doi_status)} />
      )}
      {result?.available && !searching && (
        <>
          <p className="reporting-help">
            {shown.length
              ? 'These may be the publication you are entering. Use one to fill in the form and link it, or carry on by hand.'
              : 'Nothing in the research data matches yet. You can enter it by hand.'}{' '}
            Searched: {result.searched.join(', ') || 'no sources'}.
            {result.not_searched?.length > 0 && ` Not searched (no records harvested yet): ${result.not_searched.join(', ')}.`}
            {' '}Only data iHub has already harvested is searched; Google Scholar is not.
          </p>
          {shown.length > 0 && (
            <ul className="reporting-matches__list">
              {shown.map((candidate) => (
                <Candidate
                  key={candidateId(candidate)}
                  candidate={candidate}
                  linked={isLinked(candidate)}
                  replacing={replacing}
                  onUse={onUse}
                  onIgnore={onIgnore}
                />
              ))}
            </ul>
          )}
        </>
      )}
    </section>
  );
}

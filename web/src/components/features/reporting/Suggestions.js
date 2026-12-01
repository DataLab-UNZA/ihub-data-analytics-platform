'use client';

import { useCallback, useEffect, useState } from 'react';
import { Alert, App, Button, Drawer, Empty, Input, Spin, Tag } from 'antd';
import { bff } from '@/components/features/explore/client';
import { PUBLICATION_TYPES } from '@/config/reporting';

const typeLabel = (value) => PUBLICATION_TYPES.find((type) => type.value === value)?.label ?? value;

/**
 * Publications the research data already holds, to add without retyping them.
 *
 * @param {object} period `{ year, quarter }` the drafts are added to.
 * @param {string} departmentId The department they are reported for.
 * @param {() => void} onChanged Called after a record is added or joined.
 */
export default function Suggestions({ period, departmentId, onClose, onChanged }) {
  const { message } = App.useApp();
  const [search, setSearch] = useState('');
  const [found, setFound] = useState(null);
  const [problem, setProblem] = useState(null);
  const [busy, setBusy] = useState(null);

  const load = useCallback(
    async (text) => {
      const query = new URLSearchParams({ ...period, department_id: departmentId, q: text });
      try {
        setFound(await bff(`reporting/suggestions?${query}`));
        setProblem(null);
      } catch (error) {
        setFound([]);
        setProblem(error.message);
      }
    },
    [period, departmentId],
  );

  useEffect(() => {
    // Loading when the panel opens; state is set after the request answers.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    load('');
  }, [load]);

  const find = (text) => {
    setSearch(text);
    setFound(null);
    load(text);
  };

  const act = async (key, action, done) => {
    setBusy(key);
    try {
      await action();
      message.success(done);
      onChanged();
      await load(search);
    } catch (error) {
      message.error(error.message);
    } finally {
      setBusy(null);
    }
  };

  const add = (item, key) => {
    const data = Object.fromEntries(Object.entries(item).filter(([name, value]) => value !== null && name !== 'existing_entry_id'));
    return act(
      key,
      () => bff('reporting/entries', { method: 'POST', body: { ...period, department_id: departmentId, kind: 'publication', data } }),
      'Added to your drafts.',
    );
  };

  const join = (item, key) =>
    act(
      key,
      () => bff(`reporting/entries/${item.existing_entry_id}/contributors`, { method: 'POST' }),
      'You are listed on that record.',
    );

  return (
    <Drawer title={`Suggested publications from ${period.year}`} open onClose={onClose} size="large">
      <p className="reporting-help">
        These come from the research data iHub already collects, matched to the name on your profile. The data records the
        year but not the quarter, so add only what belongs in Q{period.quarter}. Not listed? Search by title or DOI.
      </p>
      <Input.Search placeholder="Search by title or DOI (at least 3 characters)" allowClear enterButton="Search" onSearch={find} maxLength={200} />
      {problem && <Alert className="reporting-gap" type="error" showIcon title={problem} />}
      {found === null && <Spin className="reporting-gap" />}
      {found?.length === 0 && !problem && (
        <Empty className="reporting-gap" description={search ? 'Nothing matches that search.' : 'No publication matches your name. Try a search.'} />
      )}
      <ul className="reporting-suggestions">
        {found?.map((item, index) => {
          const key = item.doi ?? `${item.title}-${index}`;
          return (
            <li key={key}>
              <div>
                <p className="reporting-suggestions__title">{item.title}</p>
                <p className="reporting-help">
                  {typeLabel(item.publication_type)} · {item.year}
                  {item.doi && ` · ${item.doi}`}
                </p>
              </div>
              {item.existing_entry_id ? (
                <div className="reporting-suggestions__side">
                  <Tag color="success">Already reported</Tag>
                  <Button size="small" loading={busy === key} onClick={() => join(item, key)}>
                    I am an author
                  </Button>
                </div>
              ) : (
                <Button type="primary" size="small" loading={busy === key} onClick={() => add(item, key)}>
                  Add
                </Button>
              )}
            </li>
          );
        })}
      </ul>
    </Drawer>
  );
}

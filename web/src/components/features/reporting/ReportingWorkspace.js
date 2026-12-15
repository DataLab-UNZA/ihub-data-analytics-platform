'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import Link from 'next/link';
import { Alert, App, Button, Input, Modal, Popconfirm, Select, Tabs, Tag } from 'antd';
import { BarChartOutlined, BulbOutlined, CopyOutlined, LockOutlined, PlusOutlined, TeamOutlined, UnlockOutlined } from '@ant-design/icons';
import { bff } from '@/components/features/explore/client';
import EntryForm from './EntryForm';
import RecordTable from './RecordTable';
import Suggestions from './Suggestions';

const FIRST_YEAR = 2025;
const EDITABLE = new Set(['draft', 'returned']);

/** The ids of the units in which the person holds one of `roles`. */
const heldIn = (assignments, ...roles) => new Set(assignments.filter((a) => roles.includes(a.role)).map((a) => a.unit_id));

/**
 * Quarterly reporting: a person's own records, and the records they review. Everything shown
 * and every button is decided again by the API; this only avoids offering what it would refuse.
 *
 * @param {object} me Units, the person's assignments and whether they administer reporting.
 * @param {boolean} oversees Whether the person may read submitted records everywhere.
 * @param {object} start The quarter shown first, `{ year, quarter }`.
 */
export default function ReportingWorkspace({ me, oversees, start }) {
  const { message } = App.useApp();
  const { school_id: schoolId } = me.units[0];
  const reportsIn = heldIn(me.assignments, 'contributor', 'head');
  const heads = heldIn(me.assignments, 'head');
  const isDean = heldIn(me.assignments, 'dean').has(schoolId);
  const reviews = heads.size > 0 || isDean;
  const departments = me.units.filter((unit) => reportsIn.has(unit.unit_id));
  const unitName = (id) => me.units.find((unit) => unit.unit_id === id)?.name ?? id;

  const [period, setPeriod] = useState(start);
  const [departmentId, setDepartmentId] = useState(departments[0]?.unit_id);
  const [entries, setEntries] = useState(null);
  const [locked, setLocked] = useState(false);
  const [problem, setProblem] = useState(null);
  const [busy, setBusy] = useState(null);
  const [editing, setEditing] = useState(null); // { entry } while the form is open
  const [suggesting, setSuggesting] = useState(false);
  const [returning, setReturning] = useState(null); // { entry, note }
  const latest = useRef(0);

  const load = useCallback(async () => {
    const request = ++latest.current;
    const { year, quarter } = period;
    try {
      const [found, state] = await Promise.all([
        bff(`reporting/entries?year=${year}&quarter=${quarter}`),
        bff(`reporting/periods/${year}/${quarter}?school_id=${encodeURIComponent(schoolId)}`),
      ]);
      if (request !== latest.current) return; // an older quarter answered late
      setEntries(found);
      setLocked(state.status === 'locked');
      setProblem(null);
    } catch (error) {
      if (request !== latest.current) return;
      setEntries([]);
      setProblem(error.message);
    }
  }, [period, schoolId]);

  useEffect(() => {
    // Loading when the quarter changes; state is set after the requests answer.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    load();
  }, [load]);

  const changePeriod = (change) => {
    setEntries(null);
    setPeriod((current) => ({ ...current, ...change }));
  };

  /** Runs a change, says how it went, and reloads (also after a refusal: the list may be stale). */
  const act = async (key, action, done) => {
    setBusy(key);
    try {
      await action();
      message.success(done);
      return true;
    } catch (error) {
      message.error(error.message);
      return false;
    } finally {
      setBusy(null);
      load();
    }
  };

  const post = (path, body, method = 'POST') => bff(`reporting/${path}`, { method, body });

  /** Starts this quarter's staffing return from last quarter's approved one (heads only). */
  const copyPrevious = async ({ key: kind }) => {
    setBusy('copy');
    try {
      const { copied } = await post('copy-previous', { ...period, department_id: departmentId, kind });
      if (copied) message.success(`${copied} record(s) copied as drafts. Check them, then submit.`);
      else message.info('There was nothing new to copy from the quarter before.');
    } catch (error) {
      message.error(error.message);
    } finally {
      setBusy(null);
      load();
    }
  };

  const mine = (entries ?? []).filter((entry) => entry.mine || entry.joined);
  const reviewable = (entry) => heads.has(entry.department_id) || isDean;
  const others = (entries ?? []).filter((entry) => entry.status !== 'draft' && (reviewable(entry) || oversees));
  const waiting = others.filter((entry) => entry.status === 'submitted' && !entry.mine && reviewable(entry)).length;

  const myActions = (entry) => {
    if (!entry.mine) return <span className="reporting-help">Entered by {entry.author ?? 'a colleague'}</span>;
    if (locked || !reportsIn.has(entry.department_id)) return null;
    if (entry.status === 'submitted') {
      return (
        <Popconfirm
          title="Take it back to a draft?"
          description="Your head of department will no longer see it until you submit it again."
          okText="Withdraw"
          onConfirm={() => act(entry.entry_id, () => post(`entries/${entry.entry_id}/withdraw`, { version: entry.version }), 'Withdrawn. It is a draft again.')}
        >
          <Button size="small" loading={busy === entry.entry_id}>
            Withdraw
          </Button>
        </Popconfirm>
      );
    }
    if (!EDITABLE.has(entry.status)) return null;
    return (
      <>
        <Popconfirm
          title="Submit for approval?"
          description="You can still withdraw it until it has been reviewed."
          okText="Submit"
          onConfirm={() => act(entry.entry_id, () => post(`entries/${entry.entry_id}/submit`, { version: entry.version }), 'Submitted for approval.')}
        >
          <Button type="primary" size="small" loading={busy === entry.entry_id}>
            Submit
          </Button>
        </Popconfirm>
        <Button size="small" onClick={() => setEditing({ entry })}>
          Edit
        </Button>
        <Popconfirm
          title="Delete this record?"
          description="It is removed for good. The deletion is logged."
          okText="Delete"
          okButtonProps={{ danger: true }}
          onConfirm={() => act(entry.entry_id, () => bff(`reporting/entries/${entry.entry_id}?version=${entry.version}`, { method: 'DELETE' }), 'Record deleted.')}
        >
          <Button size="small" danger>
            Delete
          </Button>
        </Popconfirm>
      </>
    );
  };

  const review = (entry, decision, note = '') =>
    act(
      entry.entry_id,
      () => post(`entries/${entry.entry_id}/review`, { version: entry.version, decision, note }),
      decision === 'approve' ? 'Approved.' : 'Returned to the author.',
    );

  const reviewActions = (entry) => {
    if (entry.status !== 'submitted' || !reviewable(entry)) return null;
    if (entry.mine) return <span className="reporting-help">Someone else must approve yours</span>;
    if (locked) return null;
    return (
      <>
        <Popconfirm title="Approve this record?" okText="Approve" onConfirm={() => review(entry, 'approve')}>
          <Button type="primary" size="small" loading={busy === entry.entry_id}>
            Approve
          </Button>
        </Popconfirm>
        <Button size="small" onClick={() => setReturning({ entry, note: '' })}>
          Return
        </Button>
      </>
    );
  };

  const sendBack = async () => {
    if (await review(returning.entry, 'return', returning.note)) setReturning(null);
  };

  const myTab = (
    <>
      {departments.length > 0 ? (
        <div className="reporting-toolbar">
          {departments.length > 1 && (
            <Select
              className="reporting-department"
              aria-label="Department to report for"
              value={departmentId}
              onChange={setDepartmentId}
              options={departments.map((unit) => ({ value: unit.unit_id, label: unit.name }))}
            />
          )}
          <Button type="primary" icon={<PlusOutlined />} disabled={locked} onClick={() => setEditing({ entry: null })}>
            Add record
          </Button>
          <Button icon={<BulbOutlined />} disabled={locked} onClick={() => setSuggesting(true)}>
            Suggested publications
          </Button>
          {heads.has(departmentId) && (
            <Button icon={<CopyOutlined />} disabled={locked} loading={busy === 'copy'} onClick={() => copyPrevious({ key: 'staffing' })}>
              Copy staffing from last quarter
            </Button>
          )}
        </div>
      ) : (
        <p className="reporting-help reporting-gap">
          You are not listed as staff of a department, so you cannot add records. A reporting administrator can add you.
        </p>
      )}
      <RecordTable
        entries={mine}
        loading={entries === null}
        unitName={unitName}
        actions={myActions}
        empty="Nothing reported for this quarter yet."
      />
    </>
  );

  const tabs = [{ key: 'mine', label: `My records (${mine.length})`, children: myTab }];
  if (reviews || oversees) {
    tabs.push({
      key: 'review',
      label: reviews ? `To review (${waiting} waiting)` : 'All submitted records',
      children: (
        <RecordTable
          entries={others}
          loading={entries === null}
          unitName={unitName}
          showAuthor
          actions={reviewActions}
          empty="No submitted records for this quarter yet."
        />
      ),
    });
  }

  const years = Array.from({ length: start.year - FIRST_YEAR + 1 }, (_, i) => start.year - i);

  return (
    <>
      <div className="reporting-toolbar">
        <Select
          aria-label="Year"
          value={period.year}
          onChange={(year) => changePeriod({ year })}
          options={years.map((year) => ({ value: year, label: year }))}
        />
        <Select
          aria-label="Quarter"
          value={period.quarter}
          onChange={(quarter) => changePeriod({ quarter })}
          options={[1, 2, 3, 4].map((quarter) => ({ value: quarter, label: `Quarter ${quarter}` }))}
        />
        {locked && (
          <Tag color="warning" icon={<LockOutlined />}>
            Locked: nothing can change
          </Tag>
        )}
        <span className="reporting-toolbar__space" />
        {(isDean || me.can_manage) && (
          <Popconfirm
            title={locked ? 'Open this quarter again?' : 'Lock this quarter?'}
            description={locked ? 'Records can be changed again.' : 'Nobody can add, change or approve records in it.'}
            okText={locked ? 'Unlock' : 'Lock'}
            onConfirm={() =>
              act(
                'period',
                () => post(`periods/${period.year}/${period.quarter}`, { school_id: schoolId, status: locked ? 'open' : 'locked' }, 'PUT'),
                locked ? 'Quarter opened.' : 'Quarter locked.',
              )
            }
          >
            <Button icon={locked ? <UnlockOutlined /> : <LockOutlined />} loading={busy === 'period'}>
              {locked ? 'Unlock quarter' : 'Lock quarter'}
            </Button>
          </Popconfirm>
        )}
        {me.can_view_figures && (
          <Link href="/reporting/dashboard">
            <Button icon={<BarChartOutlined />}>Dashboard</Button>
          </Link>
        )}
        {me.can_manage && (
          <Link href="/reporting/people">
            <Button icon={<TeamOutlined />}>Who reports where</Button>
          </Link>
        )}
      </div>

      {problem && <Alert className="reporting-gap" type="error" showIcon title={problem} />}

      <Tabs items={tabs} defaultActiveKey={departments.length === 0 && tabs.length > 1 ? 'review' : 'mine'} />

      {editing && (
        <EntryForm
          entry={editing.entry}
          period={editing.entry ? { year: editing.entry.year, quarter: editing.entry.quarter } : period}
          departmentId={departmentId}
          isHead={heads.has(editing.entry?.department_id ?? departmentId)}
          onClose={() => setEditing(null)}
          onSaved={load}
        />
      )}
      {suggesting && <Suggestions period={period} departmentId={departmentId} onClose={() => setSuggesting(false)} onChanged={load} />}
      <Modal
        title="Return for changes"
        open={returning !== null}
        onCancel={() => setReturning(null)}
        onOk={sendBack}
        okText="Return to author"
        okButtonProps={{ disabled: !returning?.note.trim() }}
        confirmLoading={busy === returning?.entry.entry_id}
      >
        <p className="reporting-help">Say what needs to change. The author sees this note.</p>
        <Input.TextArea
          rows={4}
          maxLength={2000}
          aria-label="What needs to change"
          value={returning?.note ?? ''}
          onChange={(event) => setReturning({ ...returning, note: event.target.value })}
        />
      </Modal>
    </>
  );
}

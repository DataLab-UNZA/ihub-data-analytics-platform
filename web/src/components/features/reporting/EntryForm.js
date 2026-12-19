'use client';

import { useEffect, useRef, useState } from 'react';
import { Alert, App, Button, Form, Input, Modal, Select, Space } from 'antd';
import { bff } from '@/components/features/explore/client';
import { CURRENCIES, KINDS, fieldApplies, kindOf } from '@/config/reporting';
import { linkTo, toData, toForm, toMinor, valuesFrom, wouldReplace } from '@/lib/reporting';
import AuthorList from './AuthorList';
import MatchPanel from './MatchPanel';
import PdfDetails from './PdfDetails';

const SEARCH_DELAY = 800; // ms after typing stops; never a request per keystroke
const MIN_TITLE = 10;

const amountRule = {
  validator: (_, value) =>
    !value?.trim() || toMinor(value) !== null
      ? Promise.resolve()
      : Promise.reject(new Error('Enter an amount such as 50000 or 50,000.50')),
};

const linkRule = { pattern: /^https?:\/\/\S+$/, message: 'A link starts with http:// or https://' };

const yearRule = {
  validator: (_, value) => {
    const year = Number(value);
    return Number.isInteger(year) && year >= 1900 && year <= 2100
      ? Promise.resolve()
      : Promise.reject(new Error('Enter a year such as 2026'));
  },
};

const countRule = {
  validator: (_, value) =>
    value === undefined || value === '' || /^(\d{1,4}|10000)$/.test(String(value).trim())
      ? Promise.resolve()
      : Promise.reject(new Error('Enter a whole number from 0 to 10000')),
};

function Field({ field }) {
  if (field.type === 'authors') return <AuthorList field={field} />;
  const text = !['select', 'count'].includes(field.type);
  const required = field.required ? [{ required: true, whitespace: text, message: `${field.label} is needed` }] : [];
  if (field.type === 'money') {
    return (
      <Form.Item label={field.label}>
        <Space.Compact block>
          <Form.Item name={[field.name, 'currency']} noStyle>
            <Select className="reporting-currency" aria-label={`${field.label}: currency`} options={CURRENCIES.map((c) => ({ value: c, label: c }))} />
          </Form.Item>
          <Form.Item name={[field.name, 'amount']} noStyle rules={[amountRule]}>
            <Input inputMode="decimal" placeholder="Leave blank if unknown" aria-label={`${field.label}: amount`} />
          </Form.Item>
        </Space.Compact>
      </Form.Item>
    );
  }
  const extra = { url: linkRule, year: yearRule, count: countRule }[field.type];
  const rules = [...required, ...(extra ? [extra] : [])];
  let control = <Input maxLength={field.max} />;
  if (field.type === 'select') control = <Select options={field.options} placeholder="Choose one" />;
  if (field.type === 'long') control = <Input.TextArea rows={3} maxLength={4000} />;
  if (field.type === 'date') control = <Input type="date" />;
  if (field.type === 'year') control = <Input type="number" min={1900} max={2100} />;
  if (field.type === 'count') control = <Input type="number" min={0} max={10000} inputMode="numeric" />;
  return (
    <Form.Item label={field.label} name={field.name} rules={rules} extra={field.hint}>
      {control}
    </Form.Item>
  );
}

/**
 * Adds an activity as a draft, or edits one that is still a draft or was returned.
 *
 * @param {object|null} entry The record being edited; null to add a new one.
 * @param {object} period `{ year, quarter }` the record belongs to.
 * @param {string} departmentId The department a new record is reported for.
 * @param {boolean} isHead Whether the person heads that department (staffing is theirs).
 * @param {() => void} onSaved Called after a change, so the list reloads.
 */
export default function EntryForm({ entry, period, departmentId, isHead, onClose, onSaved }) {
  const { message } = App.useApp();
  const [form] = Form.useForm();
  const [kind, setKind] = useState(entry?.kind ?? 'publication');
  const [saving, setSaving] = useState(false);
  const [problem, setProblem] = useState(null);
  // A publication shows the details of the kind chosen (a journal for an article, say).
  const publicationType = Form.useWatch('publication_type', form);
  // Matching against the research data (ADR-026): a chosen record is linked; nothing is automatic.
  const [link, setLink] = useState(entry?.data?.source_match ?? null);
  const [matches, setMatches] = useState(null);
  const [searching, setSearching] = useState(false);
  const [ignored, setIgnored] = useState(() => new Set());
  const watchedTitle = Form.useWatch('title', form) ?? '';
  const watchedDoi = Form.useWatch('doi', form) ?? '';
  const watchedYear = Form.useWatch('year', form) ?? '';
  const watchedAuthors = Form.useWatch('authors', form);
  const firstAuthor = watchedAuthors?.[0]?.name ?? '';
  const searchRun = useRef(0);
  // The department of the record itself when editing, not the one selected in the workspace.
  const department = entry?.department_id ?? departmentId;
  const editingId = entry?.entry_id;
  const { year: periodYear, quarter: periodQuarter } = period;

  const searchTitle = String(watchedTitle).trim();
  const searchDoi = String(watchedDoi).trim();
  const searchable = kind === 'publication' && (searchTitle.length >= MIN_TITLE || Boolean(searchDoi));
  // What the shown matches were found for: results of an earlier DOI or title are never shown,
  // so a stale publication cannot be used while the new search is still running.
  const searchKey = JSON.stringify([searchTitle, searchDoi, String(watchedYear), String(firstAuthor).trim()]);

  useEffect(() => {
    if (!searchable) return undefined;
    const title = searchTitle;
    const doi = searchDoi;
    const key = searchKey;
    const run = ++searchRun.current;
    const timer = setTimeout(async () => {
      setSearching(true);
      const params = new URLSearchParams({ year: periodYear, quarter: periodQuarter, department_id: department, title, doi, first_author: String(firstAuthor).trim() });
      const year = Number(watchedYear);
      if (Number.isInteger(year) && year >= 1900 && year <= 2100) params.set('publication_year', String(year));
      if (editingId) params.set('editing', editingId);
      try {
        const found = await bff(`reporting/matches?${params}`);
        if (run === searchRun.current) setMatches({ ...found, key });
      } catch {
        if (run === searchRun.current) setMatches({ key, available: false, searched: [], candidates: [], possible_duplicates: [] });
      } finally {
        if (run === searchRun.current) setSearching(false);
      }
    }, SEARCH_DELAY);
    return () => clearTimeout(timer);
  }, [searchable, searchKey, searchTitle, searchDoi, watchedYear, firstAuthor, periodYear, periodQuarter, department, editingId]);
  const currentMatches = searchable && matches?.key === searchKey ? matches : null;

  // A link made from a chosen publication belongs to its DOI: typing another DOI removes it.
  const linkedFromChoice = useRef(false);
  const valuesChanged = (changed) => {
    if ('doi' in changed && link && linkedFromChoice.current) {
      setLink(null);
      linkedFromChoice.current = false;
      message.info('The DOI changed, so the link to the research data was removed. Choose a match again if it fits.');
    }
  };

  const replacing = (candidate) => wouldReplace(form.getFieldsValue(true), valuesFrom(candidate));
  const chooseCandidate = (candidate) => {
    form.setFieldsValue(valuesFrom(candidate));
    setLink(linkTo(candidate));
    linkedFromChoice.current = Boolean(candidate.doi);
    message.success('Filled in from the research data. Check the values before saving.');
  };
  const ignore = (id) => setIgnored((before) => new Set([...before, id]));

  const initial = (next) => toForm(next, entry?.data ?? (next === 'publication' ? { year: period.year } : {}));

  const changeKind = (next) => {
    setKind(next);
    setProblem(null);
    setLink(null);
    form.resetFields();
    form.setFieldsValue(initial(next));
  };

  const run = async (action, done) => {
    setSaving(true);
    setProblem(null);
    try {
      await action();
      message.success(done);
      onSaved();
      onClose();
    } catch (error) {
      setProblem({ text: error.message, existing: error.data?.existing_entry_id });
    } finally {
      setSaving(false);
    }
  };

  const save = (values) => {
    const data = toData(kind, { ...values, publication_type: values.publication_type ?? publicationType });
    if (kind === 'publication' && link) data.source_match = link;
    return run(
      () =>
        entry
          ? bff(`reporting/entries/${entry.entry_id}`, { method: 'PATCH', body: { version: entry.version, data } })
          : bff('reporting/entries', { method: 'POST', body: { ...period, department_id: departmentId, kind, data } }),
      entry ? 'Changes saved.' : 'Saved as a draft. Submit it when it is ready.',
    );
  };

  const joinRecord = (entryId) =>
    run(() => bff(`reporting/entries/${entryId}/contributors`, { method: 'POST' }), 'You are now listed on that record.');
  const join = () => joinRecord(problem.existing);

  return (
    <Modal
      title={`${entry ? 'Edit' : 'Add'} record · Q${period.quarter} ${period.year}`}
      open
      onCancel={onClose}
      onOk={() => form.submit()}
      okText={entry ? 'Save changes' : 'Save draft'}
      confirmLoading={saving}
      width={kind === 'publication' ? 760 : 640}
    >
      <Form form={form} layout="vertical" initialValues={initial(kind)} onFinish={save} onValuesChange={valuesChanged} scrollToFirstError>
        {!entry && (
          <Form.Item label="What are you reporting?">
            <Select value={kind} onChange={changeKind} options={KINDS.filter((k) => isHead || !k.headOnly).map(({ value, label }) => ({ value, label }))} aria-label="Kind of record" />
          </Form.Item>
        )}
        {kind === 'publication' && (
          <PdfDetails
            current={() => form.getFieldsValue(true)}
            onApply={(values) => {
              form.setFieldsValue(values);
              const count = Object.keys(values).length;
              message.success(count ? `Filled in ${count} value(s) from the PDF. Check them before saving.` : 'Nothing was filled in.');
            }}
          />
        )}
        {kindOf(kind)
          .fields.filter((field) => fieldApplies(field, { publication_type: publicationType }))
          .map((field) => (
            <Field key={`${kind}-${field.name}`} field={field} />
          ))}
      </Form>
      {kind === 'publication' && (
        <MatchPanel
          result={currentMatches}
          searching={searchable && (searching || matches?.key !== searchKey)}
          link={link}
          ignored={ignored}
          replacing={replacing}
          onUse={chooseCandidate}
          onIgnore={ignore}
          onRemoveLink={() => setLink(null)}
          onJoin={joinRecord}
          joining={saving}
          editing={Boolean(entry)}
        />
      )}
      {problem && (
        <Alert
          type="error"
          showIcon
          title={problem.text}
          action={
            problem.existing && !entry && !kindOf(kind).headOnly ? (
              <Button size="small" onClick={join} loading={saving}>
                Add me to that record
              </Button>
            ) : null
          }
        />
      )}
    </Modal>
  );
}

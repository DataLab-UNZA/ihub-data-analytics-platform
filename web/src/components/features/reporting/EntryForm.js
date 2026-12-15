'use client';

import { useState } from 'react';
import { Alert, App, Button, Form, Input, Modal, Select, Space } from 'antd';
import { bff } from '@/components/features/explore/client';
import { CURRENCIES, KINDS, fieldApplies, kindOf } from '@/config/reporting';
import { toData, toForm, toMinor } from '@/lib/reporting';
import AuthorList from './AuthorList';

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

  const initial = (next) => toForm(next, entry?.data ?? (next === 'publication' ? { year: period.year } : {}));

  const changeKind = (next) => {
    setKind(next);
    setProblem(null);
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
    return run(
      () =>
        entry
          ? bff(`reporting/entries/${entry.entry_id}`, { method: 'PATCH', body: { version: entry.version, data } })
          : bff('reporting/entries', { method: 'POST', body: { ...period, department_id: departmentId, kind, data } }),
      entry ? 'Changes saved.' : 'Saved as a draft. Submit it when it is ready.',
    );
  };

  const join = () =>
    run(
      () => bff(`reporting/entries/${problem.existing}/contributors`, { method: 'POST' }),
      'You are now listed on that record.',
    );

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
      <Form form={form} layout="vertical" initialValues={initial(kind)} onFinish={save} scrollToFirstError>
        {!entry && (
          <Form.Item label="What are you reporting?">
            <Select value={kind} onChange={changeKind} options={KINDS.filter((k) => isHead || !k.headOnly).map(({ value, label }) => ({ value, label }))} aria-label="Kind of record" />
          </Form.Item>
        )}
        {kindOf(kind)
          .fields.filter((field) => fieldApplies(field, { publication_type: publicationType }))
          .map((field) => (
            <Field key={`${kind}-${field.name}`} field={field} />
          ))}
      </Form>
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

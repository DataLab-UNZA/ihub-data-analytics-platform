'use client';

import { useState } from 'react';
import { useRouter } from 'next/navigation';
import { App, Button, Form, Popconfirm, Select, Table } from 'antd';
import { bff } from '@/components/features/explore/client';
import { ROLE_LABELS } from '@/config/reporting';

/**
 * Who reports for which department, and who approves (reporting administrators only).
 *
 * @param {Array} users Accounts that have signed in: `{ id, email, name }`.
 * @param {Array} units The school and its departments.
 * @param {Array} assignments `{ user_id, unit_id, role }`.
 */
export default function PeopleManager({ users, units, assignments }) {
  const router = useRouter();
  const { message } = App.useApp();
  const [form] = Form.useForm();
  const [busy, setBusy] = useState(null);
  const role = Form.useWatch('role', form);

  const person = (id) => {
    const user = users.find((u) => u.id === id);
    if (!user) return 'Removed account';
    return user.name ? `${user.name} · ${user.email}` : user.email;
  };
  const unitName = (id) => units.find((unit) => unit.unit_id === id)?.name ?? id;
  // A dean belongs to the school; everyone else to a department.
  const unitsFor = units.filter((unit) => unit.kind === (role === 'dean' ? 'school' : 'department'));

  const change = async (key, method, body, done) => {
    setBusy(key);
    try {
      await bff('reporting/assignments', { method, body });
      message.success(done);
      router.refresh();
      return true;
    } catch (error) {
      message.error(error.message);
      return false;
    } finally {
      setBusy(null);
    }
  };

  const add = async (values) => {
    if (await change('add', 'POST', values, 'Saved.')) form.resetFields(['user_id']);
  };

  const columns = [
    { title: 'Person', key: 'person', render: (_, a) => person(a.user_id) },
    { title: 'Role', key: 'role', render: (_, a) => ROLE_LABELS[a.role] },
    { title: 'Department or school', key: 'unit', render: (_, a) => unitName(a.unit_id) },
    {
      title: 'Actions',
      key: 'actions',
      width: 120,
      render: (_, a) => (
        <Popconfirm
          title="Remove this role?"
          okText="Remove"
          okButtonProps={{ danger: true }}
          onConfirm={() => change(`${a.user_id}-${a.unit_id}-${a.role}`, 'DELETE', a, 'Removed.')}
        >
          <Button size="small" danger loading={busy === `${a.user_id}-${a.unit_id}-${a.role}`}>
            Remove
          </Button>
        </Popconfirm>
      ),
    },
  ];

  return (
    <>
      <Form form={form} layout="vertical" className="reporting-assign" initialValues={{ role: 'contributor' }} onFinish={add}>
        <Form.Item label="Person" name="user_id" rules={[{ required: true, message: 'Choose a person' }]}>
          <Select
            showSearch={{ optionFilterProp: 'label' }}
            placeholder="Choose someone who has signed in"
            options={users.map((u) => ({ value: u.id, label: person(u.id) }))}
          />
        </Form.Item>
        <Form.Item label="Role" name="role">
          <Select
            onChange={() => form.resetFields(['unit_id'])}
            options={Object.entries(ROLE_LABELS).map(([value, label]) => ({ value, label }))}
          />
        </Form.Item>
        <Form.Item label="Department or school" name="unit_id" rules={[{ required: true, message: 'Choose a unit' }]}>
          <Select placeholder="Choose one" options={unitsFor.map((unit) => ({ value: unit.unit_id, label: unit.name }))} />
        </Form.Item>
        <Button type="primary" htmlType="submit" loading={busy === 'add'}>
          Add role
        </Button>
      </Form>
      <Table
        rowKey={(a) => `${a.user_id}-${a.unit_id}-${a.role}`}
        columns={columns}
        dataSource={assignments}
        pagination={{ pageSize: 20, hideOnSinglePage: true }}
        scroll={{ x: 720 }}
        locale={{ emptyText: 'Nobody has a reporting role yet.' }}
      />
    </>
  );
}

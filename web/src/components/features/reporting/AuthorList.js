'use client';

import { Button, Form, Input, Tooltip } from 'antd';
import { ArrowDownOutlined, ArrowUpOutlined, DeleteOutlined, PlusOutlined } from '@ant-design/icons';

const MAX_AUTHORS = 200;
const orcidRule = {
  pattern: /^(https?:\/\/orcid\.org\/)?\d{4}-\d{4}-\d{4}-\d{3}[\dX]$/i,
  message: 'An ORCID iD looks like 0000-0002-1825-0097',
};

/**
 * A publication's authors, in the order the publication lists them: add, remove, and move
 * each one up or down. Any name may be entered, at UNZA or not; the ORCID iD is optional.
 */
export default function AuthorList({ field }) {
  return (
    <Form.Item label={field.label} extra={field.hint}>
      <Form.List name={field.name}>
        {(rows, { add, remove, move }) => (
          <>
            {rows.length > 0 && (
              <ol className="reporting-authors">
                {rows.map((row, index) => (
                  <li key={row.key}>
                    <span className="reporting-authors__position" aria-hidden="true">
                      {index + 1}
                    </span>
                    <Form.Item
                      name={[row.name, 'name']}
                      noStyle
                      rules={[{ required: true, whitespace: true, message: 'Enter a name, or remove this author' }]}
                    >
                      <Input placeholder="Name" maxLength={300} aria-label={`Author ${index + 1}: name`} />
                    </Form.Item>
                    <Form.Item name={[row.name, 'orcid']} noStyle rules={[orcidRule]}>
                      <Input placeholder="ORCID iD (optional)" maxLength={60} aria-label={`Author ${index + 1}: ORCID iD`} />
                    </Form.Item>
                    <Tooltip title="Move up">
                      <Button aria-label={`Move author ${index + 1} up`} icon={<ArrowUpOutlined />} disabled={index === 0} onClick={() => move(index, index - 1)} />
                    </Tooltip>
                    <Tooltip title="Move down">
                      <Button
                        aria-label={`Move author ${index + 1} down`}
                        icon={<ArrowDownOutlined />}
                        disabled={index === rows.length - 1}
                        onClick={() => move(index, index + 1)}
                      />
                    </Tooltip>
                    <Tooltip title="Remove">
                      <Button aria-label={`Remove author ${index + 1}`} icon={<DeleteOutlined />} onClick={() => remove(row.name)} />
                    </Tooltip>
                  </li>
                ))}
              </ol>
            )}
            <Button icon={<PlusOutlined />} onClick={() => add({ name: '', orcid: '' })} disabled={rows.length >= MAX_AUTHORS}>
              Add author
            </Button>
          </>
        )}
      </Form.List>
    </Form.Item>
  );
}

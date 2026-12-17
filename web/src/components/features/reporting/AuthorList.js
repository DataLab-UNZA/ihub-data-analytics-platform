'use client';

import { useEffect, useRef, useState } from 'react';
import { AutoComplete, Button, Form, Input, Tag, Tooltip } from 'antd';
import { ArrowDownOutlined, ArrowUpOutlined, DeleteOutlined, PlusOutlined } from '@ant-design/icons';
import { bff } from '@/components/features/explore/client';

const MAX_AUTHORS = 200;
const WAIT_MS = 300; // ask once typing pauses, not on every key
const MIN_SEARCH = 2;
const SEPARATOR = '\u001f'; // between the name and ORCID iD in an option's value

/**
 * An author's name, with authors already in the research data suggested while typing. Choosing
 * one also fills the ORCID iD; any other name can still be typed. Suggestions come from iHub's
 * own data, never from an outside service, and a failed request only means no suggestions.
 */
function AuthorName({ value, onChange, onPick, position }) {
  const [options, setOptions] = useState([]);
  const timer = useRef(null);
  const latest = useRef(0);
  const picked = useRef(null); // the suggestion chosen, so retyping the name drops its ORCID iD

  useEffect(() => () => clearTimeout(timer.current), []);

  const search = (text) => {
    clearTimeout(timer.current);
    const wanted = text.trim();
    if (wanted.length < MIN_SEARCH) {
      latest.current += 1; // an answer still on its way is no longer wanted
      setOptions([]);
      return;
    }
    timer.current = setTimeout(async () => {
      const request = ++latest.current;
      try {
        const found = await bff(`reporting/authors?q=${encodeURIComponent(wanted)}`);
        if (request !== latest.current) return; // a later search has started
        setOptions(
          found.map((author) => ({
            value: `${author.name}${SEPARATOR}${author.orcid ?? ''}`,
            label: (
              <span className="reporting-author-option">
                <span>{author.name}</span>
                {author.unza && <Tag>UNZA</Tag>}
                {author.orcid && <span className="reporting-help">ORCID {author.orcid}</span>}
              </span>
            ),
          })),
        );
      } catch {
        if (request === latest.current) setOptions([]);
      }
    }, WAIT_MS);
  };

  return (
    <AutoComplete
      value={value}
      options={options}
      onSearch={search}
      onChange={(text) => {
        const name = String(text).split(SEPARATOR)[0];
        if (picked.current && name !== picked.current.name) {
          if (picked.current.orcid) onPick(''); // that ORCID iD belongs to the suggested person
          picked.current = null;
        }
        onChange(name);
      }}
      onSelect={(choice) => {
        const [name, orcid = ''] = String(choice).split(SEPARATOR);
        picked.current = { name, orcid };
        onChange(name);
        onPick(orcid);
      }}
      placeholder="Start typing a name"
      maxLength={300}
      aria-label={`Author ${position}: name`}
    />
  );
}

const orcidRule = {
  // eslint-disable-next-line security/detect-unsafe-regex -- fixed-length groups: linear time
  pattern: /^(https?:\/\/orcid\.org\/)?\d{4}-\d{4}-\d{4}-\d{3}[\dX]$/i,
  message: 'An ORCID iD looks like 0000-0002-1825-0097',
};

/**
 * A publication's authors, in the order the publication lists them: add, remove, and move
 * each one up or down. Names already in the research data are suggested while typing; any name
 * may be entered, at UNZA or not, and the ORCID iD is optional.
 */
export default function AuthorList({ field }) {
  const form = Form.useFormInstance();
  const setOrcid = (row, orcid) => form.setFieldValue([field.name, row, 'orcid'], orcid);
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
                      <AuthorName position={index + 1} onPick={(orcid) => setOrcid(row.name, orcid)} />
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

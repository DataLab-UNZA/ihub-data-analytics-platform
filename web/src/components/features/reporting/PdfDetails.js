'use client';

import { useState } from 'react';
import { Alert, Button, Checkbox, Space, Upload } from 'antd';
import { InboxOutlined } from '@ant-design/icons';
import { bff } from '@/components/features/explore/client';
import { pdfProblem, pdfReview, pdfValues } from '@/lib/reporting';

/**
 * Drop a publication's PDF to propose its details (ADR-027). The file is sent once to be read
 * and is not kept, here or by the API. Nothing is filled in until the person ticks values and
 * applies them, a value already entered is never replaced, and nothing is saved or submitted.
 *
 * @param {() => object} current The form's values now.
 * @param {(values: object) => void} onApply Fill these (empty) fields.
 */
export default function PdfDetails({ current, onApply }) {
  const [reading, setReading] = useState(false);
  const [problem, setProblem] = useState(null);
  const [read, setRead] = useState(null); // { name, pages, rows }
  const [chosen, setChosen] = useState([]);

  const readFile = async (file) => {
    setProblem(null);
    setRead(null);
    const refusal = pdfProblem(file);
    if (refusal) {
      setProblem(refusal);
      return;
    }
    setReading(true);
    try {
      const found = await bff('reporting/pdf-details', { method: 'POST', file });
      const rows = pdfReview(found.proposals, current());
      setRead({ name: file.name, pages: found.pages, rows });
      setChosen(rows.filter((row) => !row.blocked).map((row) => row.field));
    } catch (error) {
      setProblem(error.message);
    } finally {
      setReading(false);
    }
  };

  const apply = () => {
    const values = pdfValues(read.rows, chosen, current());
    onApply(values);
    setRead(null);
  };

  return (
    <div className="reporting-pdf">
      <Upload.Dragger
        accept=".pdf,application/pdf"
        multiple={false}
        showUploadList={false}
        disabled={reading}
        beforeUpload={(file) => {
          readFile(file);
          return Upload.LIST_IGNORE; // never uploaded or kept by the component itself
        }}
      >
        <p className="ant-upload-drag-icon">
          <InboxOutlined />
        </p>
        <p className="ant-upload-text">{reading ? 'Reading the PDF…' : 'Drop the publication’s PDF here, or click to choose it'}</p>
        <p className="ant-upload-hint">Optional. Up to 20 MB. The details are read on iHub’s own server, shown for you to check, and the file is not kept.</p>
      </Upload.Dragger>
      {problem && <Alert type="error" showIcon title={problem} closable onClose={() => setProblem(null)} />}
      {read && (
        <div className="reporting-pdf__review" aria-live="polite">
          {read.rows.length === 0 ? (
            <Alert type="info" showIcon title={`Nothing could be read from ${read.name}.`} description="Enter the details by hand." />
          ) : (
            <>
              <p className="reporting-help">
                Found in {read.name} ({read.pages} page{read.pages === 1 ? '' : 's'}). Tick the values to use; check them first.
              </p>
              <ul className="reporting-pdf__rows">
                {read.rows.map((row) => (
                  <li key={row.field}>
                    <Checkbox
                      checked={chosen.includes(row.field) && !row.blocked}
                      disabled={Boolean(row.blocked)}
                      onChange={(event) => setChosen((before) => (event.target.checked ? [...before, row.field] : before.filter((f) => f !== row.field)))}
                    >
                      <strong>{row.label}:</strong> {row.shown}
                    </Checkbox>
                    <span className="reporting-help">
                      {' '}
                      · from the {row.source}
                      {row.blocked && ` · ${row.blocked}`}
                    </span>
                  </li>
                ))}
              </ul>
              <Space>
                <Button type="primary" size="small" disabled={!read.rows.some((r) => chosen.includes(r.field) && !r.blocked)} onClick={apply}>
                  Fill in the ticked values
                </Button>
                <Button size="small" onClick={() => setRead(null)}>
                  Discard
                </Button>
              </Space>
            </>
          )}
        </div>
      )}
    </div>
  );
}

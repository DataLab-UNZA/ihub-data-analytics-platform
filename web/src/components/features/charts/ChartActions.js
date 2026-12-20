'use client';

import { useState } from 'react';
import { Modal } from 'antd';
import { DownloadOutlined, EditOutlined, TableOutlined } from '@ant-design/icons';
import { ResultTable } from '@/components/charts/ChartView';
import Button from '@/components/ui/Button';
import { download } from '@/components/features/explore/client';
import { builderHref, resultToCsv } from '@/lib/chart-builder';

/**
 * The two actions under a chart on the Students and Learning pages: "View data" shows the
 * numbers behind the chart (small groups stay hidden), and "Change this chart" opens it in
 * "Build your own chart" with the same query and the page's filters.
 *
 * @param {object} result  The chart's result (columns and rows).
 * @param {string} title   The chart's title, for the dialog and the file name.
 * @param {object} [spec]  The chart-builder query; without it there is no "Change this chart".
 * @param {string} [viz]   The chart type to open with.
 */
export default function ChartActions({ result, title, spec, viz }) {
  const [open, setOpen] = useState(false);
  const fileName = `${title.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '') || 'chart'}.csv`;
  return (
    <div className="chart-actions">
      <Button type="button" variant="secondary" size="sm" onClick={() => setOpen(true)} aria-haspopup="dialog">
        <TableOutlined aria-hidden /> View data
      </Button>
      {spec && (
        <Button variant="secondary" size="sm" href={builderHref(spec, viz)}>
          <EditOutlined aria-hidden /> Change this chart
        </Button>
      )}
      <Modal
        title={title}
        open={open}
        onCancel={() => setOpen(false)}
        width={760}
        footer={
          <Button
            type="button"
            variant="secondary"
            size="sm"
            onClick={() => download(new Blob([resultToCsv(result)], { type: 'text/csv' }), fileName)}
          >
            <DownloadOutlined aria-hidden /> Download CSV
          </Button>
        }
      >
        <p className="text-muted text-small">The numbers behind the chart. Groups too small to show safely are left blank.</p>
        <ResultTable result={result} height={420} pageSize={20} />
      </Modal>
    </div>
  );
}

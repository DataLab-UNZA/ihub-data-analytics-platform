'use client';

import { useEffect, useMemo, useState } from 'react';
import { Alert, Collapse, InputNumber, Modal, Segmented, Select, Spin, Tag, Tooltip } from 'antd';
import { AppstoreAddOutlined, DeleteOutlined, DownloadOutlined, LockOutlined, PlusOutlined, SaveOutlined, ToolOutlined } from '@ant-design/icons';
import ChartView, { ResultTable } from '@/components/charts/ChartView';
import Button from '@/components/ui/Button';
import {
  PATTERNS,
  buildSpec,
  builderHref,
  columnsForSlot,
  defaultsFor,
  missingChoice,
  patternByKey,
  startState,
  stateFromSpec,
  withViz,
} from '@/lib/chart-builder';
import { takeaways } from '@/lib/guides';
import { DEFAULT_OPTIONS, VIZ_TYPES, requirementProblem, suggestedHeight } from '@/lib/viz';
import { bff, download } from './client';
import { VIZ_ICONS } from './icons';
import SaveChartModal from './SaveChartModal';

const PREVIEW_DELAY_MS = 300;

function Step({ number, title, hint, children }) {
  return (
    <section className="wizard-step" aria-labelledby={`wizard-step-${number}`}>
      <header className="wizard-step__head">
        <span className="wizard-step__number" aria-hidden>
          {number}
        </span>
        <div>
          <h2 id={`wizard-step-${number}`}>{title}</h2>
          {hint && <p>{hint}</p>}
        </div>
      </header>
      {children}
    </section>
  );
}

/** Step 1: the module cards (Research, Students, Learning) and, inside one, its datasets. */
function DataStep({ modules, datasets, state, onDataset }) {
  const current = datasets.find((d) => d.name === state.dataset);
  const inModule = datasets.filter((d) => d.module === current?.module);
  return (
    <Step number={1} title="Pick your data">
      <div className="wizard-cards" role="radiogroup" aria-label="Data">
        {modules.map((module) => {
          const usable = module.allowed && module.available;
          const selected = current?.module === module.key;
          const reason = !module.allowed ? 'Your role cannot see this data.' : 'No data is loaded here yet.';
          return (
            <button
              key={module.key}
              type="button"
              role="radio"
              aria-checked={selected}
              className={`wizard-card${selected ? ' is-selected' : ''}`}
              disabled={!usable}
              title={usable ? module.source : reason}
              onClick={() => onDataset(datasets.find((d) => d.module === module.key)?.name)}
            >
              <strong>
                {!module.allowed && <LockOutlined aria-hidden />} {module.label}
              </strong>
              <small>{usable ? module.source : reason}</small>
            </button>
          );
        })}
      </div>
      {inModule.length > 1 && (
        <Select
          className="wizard-datasets"
          aria-label="Which data"
          value={state.dataset}
          onChange={onDataset}
          options={inModule.map((d) => ({ value: d.name, label: d.label }))}
        />
      )}
      {current && <p className="text-muted text-small wizard-note">{current.description}</p>}
    </Step>
  );
}

/** Step 2: the patterns, as cards with their chart icon. */
function PatternStep({ state, onPattern }) {
  return (
    <Step number={2} title="Pick a kind of chart">
      <div className="wizard-cards wizard-cards--patterns" role="radiogroup" aria-label="Kind of chart">
        {PATTERNS.map((pattern) => (
          <button
            key={pattern.key}
            type="button"
            role="radio"
            aria-checked={state.pattern === pattern.key}
            className={`wizard-card${state.pattern === pattern.key ? ' is-selected' : ''}`}
            onClick={() => onPattern(pattern.key)}
          >
            <strong>
              <span aria-hidden>{VIZ_ICONS[pattern.viz]}</span> {pattern.label}
            </strong>
            <small>{pattern.hint}</small>
          </button>
        ))}
      </div>
    </Step>
  );
}

/** One "Only include" row: a column and the values to keep, picked from the data. */
function FilterRow({ dataset, filter, onChange, onRemove }) {
  const [options, setOptions] = useState([]);
  const column = dataset.columns.find((c) => c.name === filter.column);
  useEffect(() => {
    if (!column) return undefined;
    let cancelled = false;
    bff(`explore/datasets/${dataset.name}/values/${column.name}`)
      .then((values) => !cancelled && setOptions(values.map((v) => ({ value: v, label: String(v) }))))
      .catch(() => !cancelled && setOptions([]));
    return () => {
      cancelled = true;
    };
  }, [dataset.name, column]);
  return (
    <div className="wizard-filter">
      <Select
        aria-label="Column to filter on"
        className="wizard-filter__column"
        value={filter.column || undefined}
        placeholder="Choose a column"
        onChange={(value) => onChange({ ...filter, column: value, values: [] })}
        options={dataset.columns.map((c) => ({ value: c.name, label: c.label }))}
        showSearch
        optionFilterProp="label"
      />
      <Select
        aria-label="Values to keep"
        className="wizard-filter__values"
        mode="multiple"
        value={filter.values}
        placeholder={column ? `Any ${column.label.toLowerCase()}` : 'Choose a column first'}
        disabled={!column}
        onChange={(values) => onChange({ ...filter, values })}
        options={options}
        optionFilterProp="label"
        maxTagCount="responsive"
      />
      <Button type="button" variant="secondary" size="sm" onClick={onRemove} aria-label="Remove this filter">
        <DeleteOutlined aria-hidden />
      </Button>
    </div>
  );
}

/** Step 3: what to count (measure chips), the pattern's slots, filters and years. */
function FillStep({ dataset, state, update }) {
  const pattern = patternByKey(state.pattern);
  const formatOf = (name) => dataset.metrics.find((m) => m.name === name)?.format ?? 'number';
  const toggleMetric = (name, checked) => {
    if (pattern.maxMetrics === 1) return update({ metrics: [name] });
    if (!checked) return update({ metrics: state.metrics.filter((m) => m !== name) });
    // Counts and shares cannot share one axis, so a measure of another kind replaces the others.
    const sameKind = state.metrics.filter((m) => formatOf(m) === formatOf(name));
    return update({ metrics: [...sameKind, name].slice(-pattern.maxMetrics) });
  };
  const setSlot = (key, value) => update({ slots: { ...state.slots, [key]: value ?? undefined } });
  const setFilter = (index, value) => update({ filters: state.filters.map((f, i) => (i === index ? value : f)) });

  return (
    <Step
      number={3}
      title="Choose what to count and how to split it"
      hint={
        pattern.maxMetrics > 1
          ? `Pick up to ${pattern.maxMetrics} measures of the same kind (counts, or shares).`
          : 'Pick one measure.'
      }
    >
      <h3 className="wizard-label">What to count</h3>
      <div className="wizard-chips" role="group" aria-label="What to count">
        {dataset.metrics.map((metric) => (
          <Tooltip key={metric.name} title={metric.description || null}>
            <Tag.CheckableTag checked={state.metrics.includes(metric.name)} onChange={(checked) => toggleMetric(metric.name, checked)}>
              {metric.label}
            </Tag.CheckableTag>
          </Tooltip>
        ))}
      </div>

      {pattern.slots.map((slot) => (
        <div key={slot.key} className="wizard-slot">
          <h3 className="wizard-label">{slot.label}</h3>
          <div className="wizard-chips" role="group" aria-label={slot.label}>
            {columnsForSlot(dataset, slot).map((column) => (
              <Tag.CheckableTag
                key={column.name}
                checked={state.slots[slot.key] === column.name}
                onChange={(checked) => setSlot(slot.key, checked ? column.name : null)}
              >
                {column.label}
              </Tag.CheckableTag>
            ))}
          </div>
        </div>
      ))}

      {pattern.topN && (
        <label className="wizard-inline">
          How many to show{' '}
          <InputNumber min={1} max={100} value={state.topN} onChange={(value) => update({ topN: value })} aria-label="How many to show" />
        </label>
      )}

      <h3 className="wizard-label">Only include</h3>
      {state.filters.map((filter, index) => (
        <FilterRow
          key={filter.id}
          dataset={dataset}
          filter={filter}
          onChange={(value) => setFilter(index, value)}
          onRemove={() => update({ filters: state.filters.filter((_, i) => i !== index) })}
        />
      ))}
      <Button type="button" variant="secondary" size="sm" onClick={() => update({ filters: [...state.filters, { id: `f${Date.now()}`, column: '', values: [] }] })}>
        <PlusOutlined aria-hidden /> Add a filter
      </Button>

      {dataset.time_column && (
        <div className="wizard-inline">
          <span>Years</span>
          <InputNumber min={1900} max={2100} placeholder="From" value={state.yearFrom} onChange={(value) => update({ yearFrom: value })} aria-label="From year" />
          <InputNumber min={1900} max={2100} placeholder="To" value={state.yearTo} onChange={(value) => update({ yearTo: value })} aria-label="To year" />
        </div>
      )}
    </Step>
  );
}

/** Plain-language notes on the chart: what stands out, and what is hidden or cut. */
function ExplainPanel({ viz, result }) {
  const notes = takeaways(viz, result);
  if (result.suppressed > 0) {
    notes.push(
      `${result.suppressed === 1 ? 'One group has' : `${result.suppressed} groups have`} too few people to show safely, so ${result.suppressed === 1 ? 'its' : 'their'} figures are left blank.`,
    );
  }
  if (result.truncated) notes.push('Only the first rows are shown. Add a filter to narrow the chart.');
  if (!notes.length) return null;
  return (
    <div className="wizard-explain" role="note" aria-label="What this chart shows">
      <h3 className="wizard-label">What this chart shows</h3>
      <ul>
        {notes.map((note) => (
          <li key={note}>{note}</li>
        ))}
      </ul>
    </div>
  );
}

/**
 * Every chart type, grouped, as cards. Any type can be picked: one the chart cannot draw yet
 * says what to add, and the chart area repeats it.
 */
function ChartGallery({ open, onClose, viz, result, onViz }) {
  const groups = [...new Set(VIZ_TYPES.map((v) => v.group))];
  return (
    <Modal title="All chart types" open={open} onCancel={onClose} footer={null} width={820}>
      {groups.map((group) => (
        <section key={group} className="chart-gallery__group" aria-label={group}>
          <h3 className="wizard-label">{group}</h3>
          <div className="viz-gallery" role="radiogroup" aria-label={group}>
            {VIZ_TYPES.filter((v) => v.group === group).map((v) => {
              const problem = result ? requirementProblem(v.key, result) : null;
              return (
                <button
                  key={v.key}
                  type="button"
                  role="radio"
                  aria-checked={viz === v.key}
                  className={`viz-gallery__item${viz === v.key ? ' viz-gallery__item--active' : ''}`}
                  onClick={() => {
                    onViz(v.key);
                    onClose();
                  }}
                >
                  <span className="viz-gallery__icon" aria-hidden>
                    {VIZ_ICONS[v.key]}
                  </span>
                  <strong>{v.label}</strong>
                  <small>{v.hint}</small>
                  {problem && <small className="chart-gallery__needs">Needs more: {problem}</small>}
                </button>
              );
            })}
          </div>
        </section>
      ))}
    </Modal>
  );
}

/** Step 4: the chart, its type, the table, the explanation and what to do with it. */
function ResultStep({ state, spec, result, loading, error, dataset, dashboards, user, onViz }) {
  const [view, setView] = useState('chart');
  const [saveOpen, setSaveOpen] = useState(false);
  const [galleryOpen, setGalleryOpen] = useState(false);
  const pattern = patternByKey(state.pattern);
  // The pattern's suggestions (every type when building from scratch, which the gallery also
  // offers), plus the chosen type if it came from the gallery.
  const suggested = pattern.vizChoices ?? ['bar', 'line', 'area', 'pie', 'table'];
  const choices = VIZ_TYPES.filter((v) => suggested.includes(v.key) || v.key === state.viz);
  const canSave = user ? user.permissions?.includes('reports:manage') : true;
  const canExport = user ? user.permissions?.includes('research:export') : true;
  const options = { ...DEFAULT_OPTIONS, stacked: Boolean(state.slots.split) && state.pattern === 'compare' };
  const height = result ? Math.max(360, suggestedHeight(state.viz, result, options) || 0) : 360;
  const name = `${dataset.metrics.find((m) => m.name === state.metrics[0])?.label ?? 'Chart'}${spec.groupby.length ? ` by ${spec.groupby.map((g) => dataset.columns.find((c) => c.name === g)?.label.toLowerCase()).join(' and ')}` : ''}`;

  const csv = async () => {
    const response = await fetch('/bff/explore/query.csv', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(spec) });
    if (response.ok) download(await response.blob(), 'ihub-chart-data.csv');
  };

  return (
    <Step number={4} title="Your chart">
      <div className="wizard-viz" role="radiogroup" aria-label="Chart type">
        {choices.map((v) => {
          const problem = result ? requirementProblem(v.key, result) : null;
          return (
            <Tooltip key={v.key} title={problem ? `${v.hint}. Needs more: ${problem}` : v.hint}>
              <button
                type="button"
                role="radio"
                aria-checked={state.viz === v.key}
                className={`wizard-viz__item${state.viz === v.key ? ' is-selected' : ''}${problem ? ' needs-more' : ''}`}
                onClick={() => onViz(v.key)}
              >
                <span aria-hidden>{VIZ_ICONS[v.key]}</span> {v.label}
              </button>
            </Tooltip>
          );
        })}
        <button type="button" className="wizard-viz__item wizard-viz__all" onClick={() => setGalleryOpen(true)}>
          <AppstoreAddOutlined aria-hidden /> All chart types ({VIZ_TYPES.length})
        </button>
        <Segmented className="wizard-view" value={view} onChange={setView} options={[{ value: 'chart', label: 'Chart' }, { value: 'table', label: 'Table' }, { value: 'both', label: 'Both' }]} />
      </div>

      {error && <Alert type="warning" showIcon message={error} className="mb-16" />}
      <Spin spinning={loading}>
        <div className="wizard-result" aria-live="polite">
          {view !== 'table' && <ChartView viz={state.viz} result={result} options={options} height={height} />}
          {view !== 'chart' && result && <ResultTable result={result} height={360} />}
        </div>
      </Spin>
      {result && <ExplainPanel viz={state.viz} result={result} />}

      <div className="chart-actions">
        {canSave && (
          <Button type="button" size="sm" onClick={() => setSaveOpen(true)} disabled={!result}>
            <SaveOutlined aria-hidden /> Save or add to a dashboard
          </Button>
        )}
        {canExport && (
          <Button type="button" variant="secondary" size="sm" onClick={csv} disabled={!result}>
            <DownloadOutlined aria-hidden /> Download CSV
          </Button>
        )}
        <Button variant="secondary" size="sm" href={`${builderHref(spec, state.viz)}&advanced=1`}>
          <ToolOutlined aria-hidden /> Open in the advanced builder
        </Button>
      </div>

      {result?.sql && (
        <Collapse
          className="wizard-sql"
          items={[
            {
              key: 'sql',
              label: 'How this was calculated',
              children: (
                <>
                  <p className="text-muted text-small">
                    Your choices were turned into this database query. Values you picked are passed separately, never written
                    into it.
                  </p>
                  <pre>{result.sql}</pre>
                </>
              ),
            },
          ]}
        />
      )}

      <ChartGallery open={galleryOpen} onClose={() => setGalleryOpen(false)} viz={state.viz} result={result} onViz={onViz} />

      <SaveChartModal
        open={saveOpen}
        onClose={() => setSaveOpen(false)}
        name={name}
        description=""
        getBody={() => ({ viz_type: state.viz, params: spec, options })}
        dashboards={dashboards}
      />
    </Step>
  );
}

/** The first dataset a person may use, preferring the one a link asked for. */
function firstUsable(modules, datasets, wanted) {
  const usable = new Set(modules.filter((m) => m.allowed && m.available).map((m) => m.key));
  return datasets.find((d) => d.name === wanted && usable.has(d.module)) ?? datasets.find((d) => usable.has(d.module)) ?? null;
}

/**
 * "Build your own chart" (ADR-037): data, pattern, measures and slots, then the chart, all by
 * clicking. Each change redraws the chart; the query is written and run by the API.
 *
 * @param {Array} modules   /api/explore/modules: what the person may use and what has data.
 * @param {Array} datasets  /api/explore/datasets: the datasets the person may read.
 * @param {object} [start]  { spec, viz } from a link ("Change this chart" or a ready-made chart).
 */
export default function ChartWizard({ modules, datasets, dashboards, start, user }) {
  const [state, setState] = useState(() => {
    const dataset = firstUsable(modules, datasets, start?.spec?.dataset);
    if (start && dataset?.name === start.spec.dataset) return stateFromSpec(start.spec, start.viz, dataset);
    return startState(dataset);
  });
  const [result, setResult] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);

  const dataset = datasets.find((d) => d.name === state.dataset) ?? null;
  const missing = dataset ? missingChoice(state) : 'No data you may use is loaded yet.';
  const spec = useMemo(() => (dataset ? buildSpec(state, dataset) : null), [state, dataset]);
  const specKey = JSON.stringify(spec);

  useEffect(() => {
    if (missing || !spec) return undefined;
    let cancelled = false;
    const timer = setTimeout(() => {
      setLoading(true);
      setError(null);
      bff('explore/query', { method: 'POST', body: spec })
        .then((data) => !cancelled && setResult(data))
        .catch((err) => !cancelled && (setError(err.message), setResult(null)))
        .finally(() => !cancelled && setLoading(false));
    }, PREVIEW_DELAY_MS);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
    // specKey stands for spec: the query runs again only when it really changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [specKey, missing]);

  const update = (changes) => setState((current) => ({ ...current, ...changes }));
  const onDataset = (name) => {
    const next = datasets.find((d) => d.name === name);
    if (next) setState((current) => ({ ...startState(next, current.pattern), viz: current.viz }));
  };
  const onPattern = (key) => {
    const pattern = patternByKey(key);
    setState((current) => ({ ...current, pattern: key, viz: pattern.viz, ...defaultsFor(dataset, pattern) }));
  };

  if (!dataset) {
    return <Alert type="info" showIcon message="No data you may use is loaded yet." description="Ask the data team to load the research mart, student records or Moodle logs." />;
  }

  return (
    <div className="wizard">
      <div className="wizard__controls">
        <DataStep modules={modules} datasets={datasets} state={state} onDataset={onDataset} />
        <PatternStep state={state} onPattern={onPattern} />
        <FillStep dataset={dataset} state={state} update={update} />
      </div>
      <div className="wizard__result">
        {missing ? (
          <Step number={4} title="Your chart">
            <Alert type="info" showIcon message={missing} />
          </Step>
        ) : (
          <ResultStep
            state={state}
            spec={spec}
            result={result}
            loading={loading}
            error={error}
            dataset={dataset}
            dashboards={dashboards}
            user={user}
            onViz={(viz) => setState((current) => withViz(current, viz))}
          />
        )}
      </div>
    </div>
  );
}

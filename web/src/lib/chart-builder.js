/**
 * "Build your own chart" (ADR-037): the patterns a person picks from, and the pure functions
 * that turn their clicks into a query for /api/explore/query. No SQL is written here or by
 * the person: the API compiles the query from its own catalogue of columns and measures.
 *
 * Kept free of `@/` imports so `node --test` can load it.
 */
import { VIZ_TYPES } from './viz.js';

/** Columns that are points in time, so they suit a trend (beyond any column of type `year`). */
const TIME_COLUMNS = new Set(['year', 'decade', 'academic_year', 'month', 'week', 'weekday', 'hour']);

/** What a slot accepts: a point in time, a category, or either. */
export const SLOT_KINDS = Object.freeze({ time: 'time', category: 'category', any: 'any' });

/**
 * The patterns of a chart. Each sets a chart type (and the types it may switch to), the
 * slots to fill with columns, and how many measures it takes.
 */
export const PATTERNS = Object.freeze([
  {
    key: 'trend',
    label: 'Trend over time',
    hint: 'How something changes from one period to the next',
    viz: 'line',
    vizChoices: ['line', 'line_smooth', 'line_step', 'area', 'area_stacked', 'bar', 'bar_stacked', 'combo', 'theme_river'],
    slots: [
      { key: 'x', label: 'Over', kind: SLOT_KINDS.time, required: true },
      { key: 'split', label: 'One line for each (optional)', kind: SLOT_KINDS.category, required: false },
    ],
    maxMetrics: 3,
  },
  {
    key: 'compare',
    label: 'Compare groups',
    hint: 'Which group has the most, side by side',
    viz: 'bar',
    vizChoices: ['bar', 'bar_horizontal', 'bar_stacked', 'bar_percent', 'pictorial_bar', 'polar_bar', 'radar', 'line', 'table'],
    slots: [
      { key: 'x', label: 'Group by', kind: SLOT_KINDS.any, required: true },
      { key: 'split', label: 'Split each bar by (optional)', kind: SLOT_KINDS.category, required: false },
    ],
    maxMetrics: 3,
  },
  {
    key: 'share',
    label: 'Share of a whole',
    hint: 'How a total divides into parts',
    viz: 'pie',
    vizChoices: ['pie', 'donut', 'rose', 'funnel', 'treemap', 'sunburst', 'bar'],
    slots: [{ key: 'x', label: 'Divided by', kind: SLOT_KINDS.any, required: true }],
    maxMetrics: 1,
  },
  {
    key: 'two_way',
    label: 'Two-way breakdown',
    hint: 'One measure across two things at once, as a heatmap',
    viz: 'heatmap',
    vizChoices: ['heatmap', 'sankey', 'bar_stacked', 'sunburst', 'tree', 'table'],
    slots: [
      { key: 'x', label: 'Across', kind: SLOT_KINDS.any, required: true },
      { key: 'split', label: 'And down', kind: SLOT_KINDS.any, required: true },
    ],
    maxMetrics: 1,
  },
  {
    key: 'top',
    label: 'Top N',
    hint: 'The largest few groups, ranked',
    viz: 'bar',
    vizChoices: ['bar', 'bar_horizontal', 'funnel', 'pictorial_bar', 'polar_bar', 'table'],
    slots: [{ key: 'x', label: 'Rank', kind: SLOT_KINDS.any, required: true }],
    maxMetrics: 1,
    topN: true,
  },
  {
    key: 'headline',
    label: 'Headline number',
    hint: 'One figure for the whole selection',
    viz: 'big_number',
    vizChoices: ['big_number', 'gauge', 'table'],
    slots: [],
    maxMetrics: 1,
  },
  {
    key: 'scratch',
    label: 'Build from scratch',
    hint: 'Any chart type, up to three ways to break down',
    viz: 'bar',
    vizChoices: null, // every chart type
    slots: [
      { key: 'x', label: 'Break down by', kind: SLOT_KINDS.any, required: false },
      { key: 'split', label: 'Then by', kind: SLOT_KINDS.any, required: false },
      { key: 'third', label: 'Then by', kind: SLOT_KINDS.any, required: false },
    ],
    maxMetrics: 3,
  },
]);

export const DEFAULT_TOP_N = 10;
/** Series shown when a chart is split by a second column (the largest ones are kept). */
export const SPLIT_SERIES_LIMIT = 10;

export function patternByKey(key) {
  return PATTERNS.find((pattern) => pattern.key === key) ?? PATTERNS[1];
}

/** Whether a column is a point in time. */
export function isTime(column) {
  return column.type === 'year' || TIME_COLUMNS.has(column.name);
}

/** The columns of a dataset that may fill a slot. */
export function columnsForSlot(dataset, slot) {
  const usable = (dataset?.columns ?? []).filter((column) => column.groupable !== false);
  if (slot.kind === SLOT_KINDS.time) return usable.filter(isTime);
  if (slot.kind === SLOT_KINDS.category) return usable.filter((column) => !isTime(column));
  return usable;
}

/** A first choice of measure and slots, so a chart appears as soon as a pattern is picked. */
export function defaultsFor(dataset, pattern) {
  const slots = {};
  const taken = new Set();
  pattern.slots
    .filter((slot) => slot.required)
    .forEach((slot) => {
      const choice = columnsForSlot(dataset, slot).find((column) => !taken.has(column.name));
      if (choice) {
        slots[slot.key] = choice.name;
        taken.add(choice.name);
      }
    });
  const firstMetric = dataset?.metrics?.[0]?.name;
  return { metrics: firstMetric ? [firstMetric] : [], slots };
}

/** The builder's state when a person picks a dataset and a pattern. */
export function startState(dataset, patternKey = 'compare') {
  const pattern = patternByKey(patternKey);
  return {
    dataset: dataset?.name ?? '',
    pattern: pattern.key,
    viz: pattern.viz,
    filters: [],
    yearFrom: null,
    yearTo: null,
    topN: DEFAULT_TOP_N,
    ...defaultsFor(dataset, pattern),
  };
}

/** The group-by columns of a state, in slot order, without blanks or repeats. */
export function groupbyOf(state) {
  const pattern = patternByKey(state.pattern);
  const names = pattern.slots.map((slot) => state.slots?.[slot.key]).filter(Boolean);
  return [...new Set(names)];
}

/** What still has to be chosen before a chart can be drawn, in plain words (null when ready). */
export function missingChoice(state) {
  const pattern = patternByKey(state.pattern);
  if (!state.dataset) return 'Choose the data to chart.';
  if (!state.metrics?.length) return 'Choose what to count.';
  const empty = pattern.slots.find((slot) => slot.required && !state.slots?.[slot.key]);
  if (empty) return `Choose "${empty.label.replace(/ \(optional\)$/, '')}".`;
  if (pattern.slots.length > 1 && groupbyOf(state).length < pattern.slots.filter((s) => state.slots?.[s.key]).length) {
    return 'Choose two different columns.';
  }
  return null;
}

/**
 * The /api/explore query for a state. Trends run in time order; Top N keeps the N largest;
 * a split keeps its largest series.
 */
export function buildSpec(state, dataset) {
  const pattern = patternByKey(state.pattern);
  const groupby = groupbyOf(state);
  const metrics = (state.metrics ?? []).slice(0, pattern.maxMetrics);
  const spec = {
    dataset: state.dataset,
    metrics,
    groupby,
    filters: (state.filters ?? [])
      .filter((f) => f.column && f.values?.length)
      .map((f) => ({ column: f.column, op: 'IN', value: f.values })),
    order_desc: true,
    row_limit: 1000,
  };
  if (dataset?.time_column) {
    if (state.yearFrom) spec.year_from = Number(state.yearFrom);
    if (state.yearTo) spec.year_to = Number(state.yearTo);
  }
  const first = dataset?.columns?.find((column) => column.name === groupby[0]);
  const timeFirst = first && isTime(first);
  if (pattern.key === 'trend' || (timeFirst && pattern.key !== 'top')) {
    spec.order_by = 'c0';
    spec.order_desc = false;
  }
  if (pattern.topN) spec.row_limit = Math.max(1, Math.min(100, Number(state.topN) || DEFAULT_TOP_N));
  if (groupby.length >= 2 && pattern.key !== 'two_way') spec.series_limit = SPLIT_SERIES_LIMIT;
  return spec;
}

/** The pattern that best describes a saved query, so "Change this chart" opens on it. */
export function patternForSpec(spec, viz, dataset) {
  const groupby = spec.groupby ?? [];
  const suits = (key) => patternByKey(key).vizChoices.includes(viz);
  if (!groupby.length) return 'headline';
  if (groupby.length === 2 && ['heatmap', 'sankey', 'tree'].includes(viz)) return 'two_way';
  if (groupby.length === 1 && ['pie', 'donut', 'rose', 'funnel', 'treemap'].includes(viz)) return 'share';
  const first = dataset?.columns?.find((column) => column.name === groupby[0]);
  if (first && isTime(first) && groupby.length <= 2 && (suits('trend') || viz === 'line')) return 'trend';
  if (groupby.length <= 2 && suits('compare')) return 'compare';
  return 'scratch';
}

/** Whether a chart type exists (a link may carry any text). */
export function isKnownViz(viz) {
  return VIZ_TYPES.some((type) => type.key === viz);
}

/**
 * The state after a person picks a chart type. A type the current pattern does not offer
 * moves the builder to "Build from scratch", which offers every type, keeping the choices
 * made so far (the slots share their keys).
 */
export function withViz(state, viz) {
  if (!isKnownViz(viz)) return state;
  const pattern = patternByKey(state.pattern);
  if (!pattern.vizChoices || pattern.vizChoices.includes(viz)) return { ...state, viz };
  const scratch = patternByKey('scratch');
  return { ...state, viz, pattern: scratch.key, metrics: (state.metrics ?? []).slice(0, scratch.maxMetrics) };
}

/** The builder's state for a query from elsewhere (a page's chart, or a guide). */
export function stateFromSpec(spec, viz, dataset) {
  let patternKey = patternForSpec(spec, viz, dataset);
  // A known type the pattern does not offer opens in "Build from scratch", keeping the type.
  if (isKnownViz(viz) && !(patternByKey(patternKey).vizChoices ?? [viz]).includes(viz)) patternKey = 'scratch';
  const pattern = patternByKey(patternKey);
  const slots = {};
  (spec.groupby ?? []).forEach((name, index) => {
    const slot = pattern.slots[index];
    if (slot) slots[slot.key] = name;
  });
  const choices = pattern.vizChoices;
  return {
    dataset: spec.dataset,
    pattern: patternKey,
    viz: isKnownViz(viz) && (!choices || choices.includes(viz)) ? viz : pattern.viz,
    metrics: (spec.metrics ?? []).filter((m) => typeof m === 'string').slice(0, pattern.maxMetrics),
    slots,
    filters: (spec.filters ?? [])
      .filter((f) => f.op === 'IN' || f.op === '==')
      .map((f, i) => ({ id: `f${i}`, column: f.column, values: Array.isArray(f.value) ? f.value : [f.value] })),
    yearFrom: spec.year_from ?? null,
    yearTo: spec.year_to ?? null,
    topN: DEFAULT_TOP_N,
  };
}

/** A query (and chart type) as a link to the builder, for "Change this chart". */
export function builderHref(spec, viz) {
  const params = new URLSearchParams({ spec: JSON.stringify({ ...spec, viz }) });
  return `/explore/build?${params.toString()}`;
}

/** The query and chart type from a builder link (null when absent or not valid). */
export function specFromParam(text) {
  if (!text || text.length > 4000) return null;
  try {
    const parsed = JSON.parse(text);
    if (!parsed || typeof parsed.dataset !== 'string') return null;
    const { viz, ...spec } = parsed;
    return { spec, viz: typeof viz === 'string' ? viz : 'bar' };
  } catch {
    return null;
  }
}

/** A query result as CSV text (for "View data"), with spreadsheet formulas neutralised. */
export function resultToCsv(result) {
  const cell = (value) => {
    if (value === null || value === undefined) return '';
    let text = String(value);
    if (/^[=+\-@\t\r]/.test(text)) text = `'${text}`;
    return /[",\n]/.test(text) ? `"${text.replaceAll('"', '""')}"` : text;
  };
  const lines = [result.columns.map((column) => cell(column.label)).join(',')];
  result.rows.forEach((row) => lines.push(row.map(cell).join(',')));
  return `${lines.join('\n')}\n`;
}

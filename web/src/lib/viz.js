/**
 * Chart types and how a query result becomes an Apache ECharts option, in the style of
 * Apache Superset. Pure functions: the same result always draws the same chart, on Explore
 * and on dashboards.
 *
 * A result has `columns` ({key, label, type, is_metric, format}) and `rows` (arrays in
 * column order), as returned by /api/explore/query.
 */
// Relative, not '@/lib/countries', so `node --test` can load this file.
import { countryName } from './countries.js';

/**
 * Every chart type a person can pick, grouped as in the chart gallery. They cover the
 * Apache ECharts series that suit aggregated figures; candlestick (prices), box plot (raw
 * values), lines (routes) and graph (networks, left out of iteration 1) do not apply.
 */
export const VIZ_TYPES = [
  { key: 'table', label: 'Table', group: 'Table', hint: 'Rows and columns, sortable' },
  { key: 'big_number', label: 'Big Number', group: 'Single value', hint: 'One headline value, with a trend over years' },
  { key: 'gauge', label: 'Gauge', group: 'Single value', hint: 'One value on a dial (the latest year, or the largest group)' },
  { key: 'bar', label: 'Bar Chart', group: 'Compare', hint: 'Compare values across a category or over years' },
  { key: 'bar_horizontal', label: 'Horizontal Bars', group: 'Compare', hint: 'Bars across the page, for long names' },
  { key: 'bar_stacked', label: 'Stacked Bars', group: 'Compare', hint: 'Each bar split into its parts (add a second column)' },
  { key: 'bar_percent', label: '100% Stacked Bars', group: 'Compare', hint: 'Each bar as shares adding up to 100% (add a second column)' },
  { key: 'pictorial_bar', label: 'Pictorial Bars', group: 'Compare', hint: 'Bars drawn as stacks of blocks' },
  { key: 'polar_bar', label: 'Polar Bars', group: 'Compare', hint: 'Bars around a circle' },
  { key: 'radar', label: 'Radar Chart', group: 'Compare', hint: 'A shape across three or more groups; one per measure or split' },
  { key: 'funnel', label: 'Funnel', group: 'Compare', hint: 'Groups from largest to smallest, as a funnel' },
  { key: 'line', label: 'Line Chart', group: 'Over time', hint: 'A trend over years' },
  { key: 'line_smooth', label: 'Smooth Line', group: 'Over time', hint: 'A trend drawn as a smooth curve' },
  { key: 'line_step', label: 'Step Line', group: 'Over time', hint: 'A trend that changes in steps' },
  { key: 'area', label: 'Area Chart', group: 'Over time', hint: 'A trend with its volume' },
  { key: 'area_stacked', label: 'Stacked Area', group: 'Over time', hint: 'Areas piled up to a total (add a second column)' },
  { key: 'combo', label: 'Bars and Line', group: 'Over time', hint: 'Bars for the first measure, lines for the others' },
  { key: 'theme_river', label: 'Theme River', group: 'Over time', hint: 'Streams that swell and shrink over years (year first, then a split)' },
  { key: 'pie', label: 'Pie Chart', group: 'Part of a whole', hint: 'Shares of a total' },
  { key: 'donut', label: 'Donut Chart', group: 'Part of a whole', hint: 'Shares of a total, as a ring' },
  { key: 'rose', label: 'Rose Chart', group: 'Part of a whole', hint: 'Shares as petals whose length shows the value' },
  { key: 'treemap', label: 'Treemap', group: 'Part of a whole', hint: 'Shares as nested rectangles' },
  { key: 'sunburst', label: 'Sunburst', group: 'Part of a whole', hint: 'Nested rings, from a broad group to the detail' },
  { key: 'tree', label: 'Tree', group: 'Part of a whole', hint: 'Branches from a broad group to the detail, with values' },
  { key: 'heatmap', label: 'Heatmap', group: 'Relationships', hint: 'One metric across two categories' },
  { key: 'scatter', label: 'Bubble Chart', group: 'Relationships', hint: 'Two measures against each other, bubble size for a third' },
  { key: 'parallel', label: 'Parallel Coordinates', group: 'Relationships', hint: 'Each group as a line across two or more measures' },
  { key: 'sankey', label: 'Sankey Diagram', group: 'Relationships', hint: 'Flows from one column to the next (two or three columns)' },
  { key: 'world_map', label: 'World Map', group: 'Map', hint: 'A metric by country (group by Country)' },
];

/** Chart types drawn as another type with some options fixed (for example, stacked bars). */
const VARIANTS = {
  bar_horizontal: ['bar', { horizontal: true }],
  bar_stacked: ['bar', { stacked: true }],
  bar_percent: ['bar', { stacked: true, stack_percent: true }],
  line_smooth: ['line', { smooth: true }],
  line_step: ['line', { step: true }],
  area_stacked: ['area', { stacked: true }],
  donut: ['pie', { donut: true }],
  rose: ['pie', { rose: true }],
};

/** The type a chart is drawn as, and the options its variant fixes. */
export function resolveViz(viz) {
  const [base, fixed] = VARIANTS[viz] ?? [viz, {}];
  return { base, fixed };
}

export const DEFAULT_OPTIONS = {
  show_legend: true,
  show_values: false,
  stacked: false,
  horizontal: false,
  donut: false,
  stack_percent: false,
  log_scale: false,
  x_label: '',
  y_label: '',
  subheader: '',
};

const compact = new Intl.NumberFormat('en-GB', { notation: 'compact', maximumFractionDigits: 2 });
const whole = new Intl.NumberFormat('en-GB', { maximumFractionDigits: 0 });
const decimal = new Intl.NumberFormat('en-GB', { maximumFractionDigits: 2 });
const percent = new Intl.NumberFormat('en-GB', { style: 'percent', maximumFractionDigits: 1 });

/** A value as Superset would show it: compact numbers (6.19k), percentages, plain text. */
export function formatValue(value, format = 'number', { full = false } = {}) {
  if (value === null || value === undefined) return '–';
  if (typeof value === 'boolean') return value ? 'Yes' : 'No';
  if (typeof value !== 'number') return String(value);
  if (format === 'percent') return percent.format(value);
  if (format === 'decimal') return decimal.format(value);
  if (full || Math.abs(value) < 1000) return Number.isInteger(value) ? whole.format(value) : decimal.format(value);
  return compact.format(value).toLowerCase();
}

export function splitColumns(result) {
  const columns = result?.columns ?? [];
  return {
    dims: columns.map((c, i) => ({ ...c, index: i })).filter((c) => !c.is_metric),
    metrics: columns.map((c, i) => ({ ...c, index: i })).filter((c) => c.is_metric),
  };
}

const label = (value) => {
  if (value === null || value === undefined) return '(empty)';
  if (typeof value === 'boolean') return value ? 'Yes' : 'No';
  return String(value);
};

/** What a chart type needs, as a message, or null when the result fits. */
export function requirementProblem(viz, result) {
  if (!result) return null;
  const { dims, metrics } = splitColumns(result);
  const need = (cond, message) => (cond ? null : message);
  const groups = dims[0] ? new Set(result.rows.map((row) => row[dims[0].index])).size : 0;
  switch (resolveViz(viz).base) {
    case 'table':
      return null;
    case 'big_number':
      return need(metrics.length >= 1, 'A Big Number needs a metric.');
    case 'gauge':
      return need(metrics.length >= 1, 'A gauge needs a metric.');
    case 'funnel':
    case 'polar_bar':
    case 'pictorial_bar':
    case 'tree':
      return need(dims.length >= 1 && metrics.length >= 1, 'Add a metric and a group-by column.');
    case 'radar':
      return need(dims.length >= 1 && metrics.length >= 1 && groups >= 3, 'A radar chart needs a metric and a column with at least three groups.');
    case 'parallel':
      return need(dims.length >= 1 && metrics.length >= 2, 'Parallel coordinates need a group-by column and two or more metrics.');
    case 'sankey':
      return need(dims.length >= 2 && metrics.length >= 1, 'A sankey diagram needs two or three group-by columns and a metric.');
    case 'theme_river':
      return need(
        dims.length >= 2 && metrics.length >= 1 && (dims[0].type === 'year' || dims[0].type === 'number'),
        'A theme river needs a year (or another number) first, a second column to split by, and a metric.',
      );
    case 'bar':
      // With no group-by column each metric becomes a bar (for example, shares of complete records).
      return need(metrics.length >= 1 && (dims.length >= 1 || result.rows.length === 1), 'Add a metric and a group-by column.');
    case 'line':
    case 'area':
    case 'pie':
    case 'treemap':
    case 'combo':
    case 'sunburst':
      return need(dims.length >= 1 && metrics.length >= 1, 'Add a metric and a group-by column.');
    case 'scatter':
      return need(dims.length >= 1 && metrics.length >= 2, 'A bubble chart needs a group-by column and two or three metrics.');
    case 'heatmap':
      return need(dims.length >= 2 && metrics.length >= 1, 'A heatmap needs two group-by columns and a metric.');
    case 'world_map':
      return need(
        dims.length >= 1 && metrics.length >= 1 && dims[0].label === 'Country',
        'A world map needs Country as the first group-by column and a metric.',
      );
    default:
      return 'Choose a chart type.';
  }
}

/**
 * The first group-by column as categories, and the series to draw over them: one per value of
 * the second group-by column (first metric), or else one per metric.
 */
function pivot(result) {
  const { dims, metrics } = splitColumns(result);
  const [x] = dims;
  const rows = [...result.rows];
  if (x.type === 'year' || x.type === 'number') rows.sort((a, b) => (a[x.index] ?? 0) - (b[x.index] ?? 0));
  const categories = [...new Set(rows.map((row) => label(row[x.index])))];
  const metric = metrics[0];

  let series;
  if (dims.length >= 2) {
    // Pivot: one series per value of the second group-by column, first metric.
    const by = dims[1];
    const groups = new Map();
    for (const row of rows) {
      const key = label(row[by.index]);
      if (!groups.has(key)) groups.set(key, new Map());
      groups.get(key).set(label(row[x.index]), row[metric.index]);
    }
    series = [...groups.entries()].map(([name, values]) => ({ name, values: categories.map((c) => values.get(c) ?? null) }));
  } else {
    series = metrics.map((m) => {
      const values = new Map(rows.map((row) => [label(row[x.index]), row[m.index]]));
      return { name: m.label, values: categories.map((c) => values.get(c) ?? null) };
    });
  }
  return { x, categories, metric, series };
}

function axisSeries(result, opts, kind) {
  const { dims } = splitColumns(result);
  if (dims.length === 0) return metricBars(result, opts);
  const pivoted = pivot(result);
  const { x, categories, metric } = pivoted;
  let { series } = pivoted;

  const percentStack = Boolean(opts.stacked && opts.stack_percent && series.length > 1);
  if (percentStack) {
    // Every bar adds up to 100%: show each series as its share of that category.
    const totals = categories.map((_, i) => series.reduce((sum, item) => sum + (item.values[i] ?? 0), 0));
    series = series.map((item) => ({ ...item, values: item.values.map((v, i) => (v === null || !totals[i] ? null : v / totals[i])) }));
  }
  const format = percentStack ? 'percent' : metric.format;
  const horizontal = kind === 'bar' && opts.horizontal;
  const valueAxis = {
    type: opts.log_scale && !percentStack ? 'log' : 'value',
    name: opts.y_label || (series.length === 1 ? metric.label : ''),
    nameLocation: 'middle',
    nameGap: 48,
    max: percentStack ? 1 : undefined,
    axisLabel: { formatter: (v) => formatValue(v, format) },
  };
  const categoryAxis = {
    type: 'category',
    data: categories,
    name: horizontal && !opts.x_label ? '' : opts.x_label || x.label,
    nameLocation: 'middle',
    nameGap: 32,
    axisLabel: {
      hideOverlap: true,
      rotate: !horizontal && categories.length > 12 && x.type === 'string' ? 35 : 0,
      ...(horizontal ? { width: 170, overflow: 'truncate' } : {}),
    },
  };
  return {
    grid: { left: 64, right: 24, top: opts.show_legend ? 48 : 24, bottom: 56, containLabel: true },
    legend: opts.show_legend ? { type: 'scroll', top: 0, right: 0 } : undefined,
    tooltip: {
      trigger: 'axis',
      axisPointer: { type: kind === 'bar' ? 'shadow' : 'line' },
      valueFormatter: (v) => formatValue(v, format, { full: true }),
    },
    xAxis: horizontal ? valueAxis : categoryAxis,
    yAxis: horizontal ? { ...categoryAxis, inverse: true } : valueAxis,
    series: series.map((s) => ({
      name: s.name,
      type: kind === 'area' ? 'line' : kind,
      data: s.values,
      stack: opts.stacked || percentStack ? 'total' : undefined,
      areaStyle: kind === 'area' ? { opacity: 0.35 } : undefined,
      smooth: kind !== 'bar' && Boolean(opts.smooth),
      step: kind !== 'bar' && opts.step ? 'middle' : undefined,
      showSymbol: kind !== 'bar' && categories.length < 40,
      label: opts.show_values ? { show: true, position: opts.stacked ? 'inside' : 'top', formatter: (p) => formatValue(p.value, format) } : undefined,
      emphasis: { focus: 'series' },
      barMaxWidth: 48,
    })),
  };
}


/** Bars with one bar per metric (no group-by column), for example the share of records with each field. */
function metricBars(result, opts) {
  const { metrics } = splitColumns(result);
  const row = result.rows[0] ?? [];
  const format = metrics[0].format;
  const horizontal = opts.horizontal;
  const names = metrics.map((m) => m.label);
  const values = metrics.map((m) => row[m.index] ?? null);
  const categoryAxis = { type: 'category', data: names, axisLabel: { interval: 0, width: 150, overflow: 'truncate' } };
  const valueAxis = { type: 'value', axisLabel: { formatter: (v) => formatValue(v, format) }, max: format === 'percent' ? 1 : undefined };
  return {
    grid: { left: 24, right: 24, top: 24, bottom: 24, containLabel: true },
    tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' }, valueFormatter: (v) => formatValue(v, format, { full: true }) },
    xAxis: horizontal ? valueAxis : categoryAxis,
    yAxis: horizontal ? { ...categoryAxis, inverse: true } : valueAxis,
    series: [{ type: 'bar', data: values, barMaxWidth: 64, label: { show: true, position: horizontal ? 'right' : 'top', formatter: (p) => formatValue(p.value, format) } }],
  };
}

/** Bars for the first metric and lines for the others; a second axis when the units differ. */
function comboChart(result, opts) {
  const { dims, metrics } = splitColumns(result);
  const [x] = dims;
  const rows = [...result.rows];
  if (x.type === 'year' || x.type === 'number') rows.sort((a, b) => (a[x.index] ?? 0) - (b[x.index] ?? 0));
  const categories = rows.map((row) => label(row[x.index]));
  const [first, ...others] = metrics;
  const top = (m) => Math.max(0, ...rows.map((row) => Math.abs(row[m.index] ?? 0)));
  // A line needs its own axis when its unit differs (a share against a count) or it is dwarfed by the bars.
  const apart = (m) => (m.format === 'percent') !== (first.format === 'percent') || top(first) > 8 * top(m) || top(m) > 8 * top(first);
  const secondary = others.some(apart);
  const axis = (m, position) => ({
    type: 'value',
    name: m.label,
    nameLocation: 'middle',
    nameGap: 48,
    position,
    axisLabel: { formatter: (v) => formatValue(v, m.format) },
    splitLine: { show: position !== 'right' },
  });
  const sideMetric = others.find(apart);
  return {
    grid: { left: 64, right: secondary ? 64 : 24, top: opts.show_legend ? 48 : 24, bottom: 56, containLabel: true },
    legend: opts.show_legend ? { type: 'scroll', top: 0, right: 0 } : undefined,
    tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' }, valueFormatter: (v) => (v === null || v === undefined ? '–' : String(v)) },
    xAxis: { type: 'category', data: categories, name: opts.x_label || x.label, nameLocation: 'middle', nameGap: 32, axisLabel: { hideOverlap: true, rotate: categories.length > 12 && x.type === 'string' ? 35 : 0, width: 110, overflow: 'truncate' } },
    yAxis: secondary ? [axis(first, 'left'), axis(sideMetric, 'right')] : axis(first, 'left'),
    series: metrics.map((m, i) => ({
      name: m.label,
      type: i === 0 ? 'bar' : 'line',
      yAxisIndex: secondary && i > 0 && apart(m) ? 1 : 0,
      data: rows.map((row) => row[m.index] ?? null),
      barMaxWidth: 48,
      showSymbol: categories.length < 40,
      connectNulls: false,
      tooltip: { valueFormatter: (v) => formatValue(v, m.format, { full: true }) },
    })),
  };
}

const SCHOOL_PREFIX = /^(School of|Institute of|Directorate of|Graduate School of)\s+/;

/** Bubbles: first metric across, second up, third (optional) as the bubble size. */
function bubbleChart(result, opts) {
  const { dims, metrics } = splitColumns(result);
  const [xMetric, yMetric, sizeMetric] = metrics;
  const points = result.rows
    .map((row) => ({ name: label(row[dims[0].index]), x: row[xMetric.index], y: row[yMetric.index], size: sizeMetric ? row[sizeMetric.index] : null }))
    .filter((p) => p.x !== null && p.y !== null);
  const sizes = points.map((p) => p.size ?? 0);
  const [low, high] = [Math.min(...sizes), Math.max(...sizes)];
  const scale = (v) => (sizeMetric && high > low ? 14 + (36 * (v - low)) / (high - low) : 22);
  return {
    grid: { left: 64, right: 32, top: 24, bottom: 56, containLabel: true },
    tooltip: {
      trigger: 'item',
      formatter: (p) =>
        [`<strong>${p.data.name}</strong>`, `${xMetric.label}: ${formatValue(p.data.value[0], xMetric.format, { full: true })}`, `${yMetric.label}: ${formatValue(p.data.value[1], yMetric.format, { full: true })}`]
          .concat(sizeMetric ? [`${sizeMetric.label}: ${formatValue(p.data.value[2], sizeMetric.format, { full: true })}`] : [])
          .join('<br/>'),
    },
    xAxis: { type: 'value', name: xMetric.label, nameLocation: 'middle', nameGap: 32, scale: true, axisLabel: { formatter: (v) => formatValue(v, xMetric.format) } },
    yAxis: { type: 'value', name: yMetric.label, nameLocation: 'middle', nameGap: 48, scale: true, axisLabel: { formatter: (v) => formatValue(v, yMetric.format) } },
    series: [
      {
        type: 'scatter',
        data: points.map((p) => ({ name: p.name, value: [p.x, p.y, p.size ?? 0] })),
        symbolSize: (value) => scale(value[2]),
        itemStyle: { opacity: 0.75 },
        label: { show: true, position: 'right', formatter: (p) => p.name.replace(SCHOOL_PREFIX, ''), fontSize: 11 },
        labelLayout: { hideOverlap: true },
        emphasis: { focus: 'self', label: { show: true } },
      },
    ],
  };
}

/** The group-by columns as a hierarchy (first column at the top), the first metric on the leaves. */
function hierarchy(result) {
  const { dims, metrics } = splitColumns(result);
  const metric = metrics[0];
  const root = new Map();
  for (const row of result.rows) {
    let level = root;
    dims.forEach((dim, depth) => {
      const name = label(row[dim.index]);
      if (!level.has(name)) level.set(name, { name, children: new Map(), value: 0 });
      const node = level.get(name);
      if (depth === dims.length - 1) node.value += row[metric.index] ?? 0;
      level = node.children;
    });
  }
  const toData = (level) =>
    [...level.values()].map((node) => (node.children.size ? { name: node.name, children: toData(node.children) } : { name: node.name, value: node.value }));
  return { metric, data: toData(root) };
}

/** Rings from the first group-by column (inside) to the last (outside). */
function sunburstChart(result) {
  const { dims } = splitColumns(result);
  const { metric, data } = hierarchy(result);
  return {
    tooltip: { trigger: 'item', valueFormatter: (v) => formatValue(v, metric.format, { full: true }) },
    series: [
      {
        type: 'sunburst',
        data,
        radius: ['12%', '95%'],
        sort: undefined,
        label: { rotate: 'radial', minAngle: 8, fontSize: 11 },
        itemStyle: { borderColor: '#fff', borderWidth: 1 },
        emphasis: { focus: 'ancestor' },
        levels: [{}, { r0: '12%', r: '38%', label: { rotate: 'tangential' } }, { r0: '38%', r: '68%', label: { minAngle: 10 } }, { r0: '68%', r: '95%', label: { show: false } }].slice(0, dims.length + 1),
      },
    ],
  };
}

/** A round number at or above a value, for the top of a gauge (1,240 gives 2,000). */
function niceCeiling(value) {
  if (!(value > 0)) return 1;
  const step = 10 ** Math.floor(Math.log10(value));
  return Math.ceil(value / step) * step;
}

/** One value on a dial: the latest year when grouped by year, else the first (largest) group. */
function gaugeChart(result) {
  const { dims, metrics } = splitColumns(result);
  const metric = metrics[0];
  const [dim] = dims;
  let row = result.rows[0] ?? [];
  if (dim && (dim.type === 'year' || dim.type === 'number')) {
    row = [...result.rows].sort((a, b) => (a[dim.index] ?? 0) - (b[dim.index] ?? 0)).at(-1) ?? [];
  }
  const value = row[metric.index] ?? 0;
  const largest = Math.max(value, ...result.rows.map((r) => r[metric.index] ?? 0));
  const top = metric.format === 'percent' ? 1 : niceCeiling(largest);
  return {
    tooltip: { formatter: (p) => `${p.name}: ${formatValue(p.value, metric.format, { full: true })}` },
    series: [
      {
        type: 'gauge',
        min: 0,
        max: top,
        center: ['50%', '58%'],
        radius: '88%',
        progress: { show: true, width: 14 },
        axisLine: { lineStyle: { width: 14 } },
        axisTick: { show: false },
        splitLine: { length: 10 },
        axisLabel: { distance: 22, formatter: (v) => formatValue(v, metric.format) },
        anchor: { show: true, size: 12 },
        title: { offsetCenter: [0, '72%'], fontSize: 13 },
        detail: { offsetCenter: [0, '42%'], fontSize: 28, valueAnimation: true, formatter: (v) => formatValue(v, metric.format, { full: true }) },
        data: [{ value, name: dim ? `${metric.label}, ${label(row[dim.index])}` : metric.label }],
      },
    ],
  };
}

/** Groups as a funnel, largest at the top. */
function funnelChart(pairs, metric, opts) {
  return {
    legend: opts.show_legend ? { type: 'scroll', top: 0, right: 0 } : undefined,
    tooltip: { trigger: 'item', valueFormatter: (v) => formatValue(v, metric.format, { full: true }) },
    series: [
      {
        type: 'funnel',
        top: opts.show_legend ? 40 : 16,
        bottom: 16,
        left: '10%',
        width: '80%',
        sort: 'descending',
        minSize: '4%',
        gap: 2,
        data: pairs.filter((p) => p.value !== null && p.value !== undefined),
        label: { position: 'inside', formatter: opts.show_values ? (p) => `${p.name}: ${formatValue(p.value, metric.format)}` : '{b}' },
        itemStyle: { borderColor: '#fff', borderWidth: 1 },
      },
    ],
  };
}

/** A web with one spoke per group: one shape per metric, or per value of the second column. */
function radarChart(result, opts) {
  const { categories, metric, series } = pivot(result);
  const largest = Math.max(0, ...series.flatMap((s) => s.values.map((v) => v ?? 0)));
  const max = metric.format === 'percent' ? 1 : niceCeiling(largest);
  const short = (name) => (name.length > 24 ? `${name.slice(0, 23)}…` : name);
  return {
    legend: opts.show_legend ? { type: 'scroll', top: 0, right: 0 } : undefined,
    tooltip: { trigger: 'item', valueFormatter: (v) => formatValue(v, metric.format, { full: true }) },
    radar: { indicator: categories.map((name) => ({ name: short(name), max })), radius: '62%', center: ['50%', '55%'] },
    series: [
      {
        type: 'radar',
        data: series.map((s) => ({ name: s.name, value: s.values.map((v) => v ?? 0) })),
        areaStyle: { opacity: 0.15 },
        symbolSize: 4,
        label: opts.show_values ? { show: true, formatter: (p) => formatValue(p.value, metric.format) } : undefined,
      },
    ],
  };
}

/** Bars around a circle, one sector per group. */
function polarBarChart(result, opts) {
  const { categories, metric, series } = pivot(result);
  return {
    legend: opts.show_legend && series.length > 1 ? { type: 'scroll', top: 0, right: 0 } : undefined,
    tooltip: { trigger: 'item', valueFormatter: (v) => formatValue(v, metric.format, { full: true }) },
    polar: { radius: ['8%', '72%'], center: ['50%', '55%'] },
    angleAxis: { type: 'category', data: categories, axisLabel: { hideOverlap: true, width: 90, overflow: 'truncate' } },
    radiusAxis: { axisLabel: { formatter: (v) => formatValue(v, metric.format) } },
    series: series.map((s) => ({
      name: s.name,
      type: 'bar',
      coordinateSystem: 'polar',
      data: s.values,
      stack: opts.stacked || series.length > 1 ? 'total' : undefined,
      emphasis: { focus: 'series' },
    })),
  };
}

/** Bars drawn as stacks of blocks, for the first metric (or the first value of a split). */
function pictorialBarChart(result, opts) {
  const { x, categories, metric, series } = pivot(result);
  return {
    grid: { left: 64, right: 24, top: 24, bottom: 56, containLabel: true },
    tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' }, valueFormatter: (v) => formatValue(v, metric.format, { full: true }) },
    xAxis: {
      type: 'category',
      data: categories,
      name: opts.x_label || x.label,
      nameLocation: 'middle',
      nameGap: 32,
      axisLabel: { hideOverlap: true, rotate: categories.length > 12 && x.type === 'string' ? 35 : 0, width: 110, overflow: 'truncate' },
    },
    yAxis: { type: 'value', name: opts.y_label || series[0].name, nameLocation: 'middle', nameGap: 48, axisLabel: { formatter: (v) => formatValue(v, metric.format) } },
    series: [
      {
        name: series[0].name,
        type: 'pictorialBar',
        data: series[0].values,
        symbol: 'roundRect',
        symbolRepeat: true,
        symbolSize: ['70%', 8],
        symbolMargin: 2,
        symbolClip: true,
        barCategoryGap: '30%',
        label: opts.show_values ? { show: true, position: 'top', formatter: (p) => formatValue(p.value, metric.format) } : undefined,
      },
    ],
  };
}

/** Streams over years: the first column is the year, the second splits the streams. */
function themeRiverChart(result, opts) {
  const { dims, metrics } = splitColumns(result);
  const [x, by] = dims;
  const metric = metrics[0];
  const times = [...new Set(result.rows.map((row) => row[x.index]).filter((v) => v !== null))].sort((a, b) => a - b);
  const names = [...new Set(result.rows.map((row) => label(row[by.index])))];
  const values = new Map(result.rows.map((row) => [`${row[x.index]}|${label(row[by.index])}`, row[metric.index] ?? 0]));
  // Every stream needs a value at every point in time, or the river tears.
  const data = names.flatMap((name) => times.map((time) => [time, values.get(`${time}|${name}`) ?? 0, name]));
  return {
    legend: opts.show_legend ? { type: 'scroll', top: 0, right: 0 } : undefined,
    tooltip: { trigger: 'axis', axisPointer: { type: 'line' } },
    singleAxis: {
      type: 'value',
      min: 'dataMin',
      max: 'dataMax',
      top: opts.show_legend ? 48 : 24,
      bottom: 40,
      name: opts.x_label || x.label,
      axisLabel: { formatter: (v) => String(v) },
    },
    series: [{ type: 'themeRiver', data, label: { show: false }, emphasis: { focus: 'series' } }],
  };
}

/** Flows from each column to the next (two or three columns), sized by the first metric. */
function sankeyChart(result) {
  const { dims, metrics } = splitColumns(result);
  const metric = metrics[0];
  const levels = dims.slice(0, 3);
  // A sankey needs unique node names: a value that appears in two columns is named with its column.
  const seen = levels.map((dim) => new Set(result.rows.map((row) => label(row[dim.index]))));
  const nodeName = (row, depth) => {
    const name = label(row[levels[depth].index]);
    const elsewhere = seen.some((set, i) => i !== depth && set.has(name));
    return elsewhere && depth > 0 ? `${name} (${levels[depth].label})` : name;
  };
  const nodes = new Set();
  const links = new Map();
  for (const row of result.rows) {
    const value = row[metric.index];
    if (!(value > 0)) continue;
    for (let depth = 0; depth < levels.length - 1; depth += 1) {
      const source = nodeName(row, depth);
      const target = nodeName(row, depth + 1);
      nodes.add(source).add(target);
      const key = `${source}\u0000${target}`;
      links.set(key, (links.get(key) ?? 0) + value);
    }
  }
  return {
    tooltip: { trigger: 'item', valueFormatter: (v) => formatValue(v, metric.format, { full: true }) },
    series: [
      {
        type: 'sankey',
        left: 16,
        right: '18%',
        top: 16,
        bottom: 16,
        data: [...nodes].map((name) => ({ name })),
        links: [...links.entries()].map(([key, value]) => {
          const [source, target] = key.split('\u0000');
          return { source, target, value };
        }),
        emphasis: { focus: 'adjacency' },
        nodeAlign: 'justify',
        label: { fontSize: 11, width: 160, overflow: 'truncate' },
        lineStyle: { color: 'gradient', curveness: 0.5, opacity: 0.35 },
      },
    ],
  };
}

/** Branches from the first column to the last, each leaf with its value. */
function treeChart(result) {
  const { metric, data } = hierarchy(result);
  return {
    tooltip: { trigger: 'item', formatter: (p) => (p.value === undefined ? p.name : `${p.name}: ${formatValue(p.value, metric.format, { full: true })}`) },
    series: [
      {
        type: 'tree',
        data: [{ name: metric.label, children: data }],
        top: 16,
        bottom: 16,
        left: '12%',
        right: '24%',
        orient: 'LR',
        symbolSize: 8,
        initialTreeDepth: -1,
        expandAndCollapse: true,
        label: { position: 'left', verticalAlign: 'middle', align: 'right', fontSize: 11 },
        leaves: {
          label: {
            position: 'right',
            align: 'left',
            formatter: (p) => `${p.name}: ${formatValue(p.value, metric.format)}`,
          },
        },
      },
    ],
  };
}

/** One line per group across an axis for each metric (and one for the group itself). */
function parallelChart(result, opts) {
  const { dims, metrics } = splitColumns(result);
  const [x] = dims;
  const categories = [...new Set(result.rows.map((row) => label(row[x.index])))];
  return {
    tooltip: { trigger: 'item', formatter: (p) => p.value[0] },
    parallel: { left: 96, right: 72, top: opts.show_legend ? 56 : 40, bottom: 32 },
    parallelAxis: [
      { dim: 0, name: x.label, type: 'category', data: categories, axisLabel: { width: 90, overflow: 'truncate' } },
      ...metrics.map((m, i) => ({ dim: i + 1, name: m.label, axisLabel: { formatter: (v) => formatValue(v, m.format) } })),
    ],
    series: [
      {
        type: 'parallel',
        data: result.rows.map((row) => [label(row[x.index]), ...metrics.map((m) => row[m.index])]),
        lineStyle: { width: 1.5, opacity: 0.6 },
        emphasis: { lineStyle: { width: 3, opacity: 1 } },
      },
    ],
  };
}

/**
 * A height that suits the chart: tall lists of bars and heatmaps need room for every label.
 *
 * @param {string} viz The chart type.
 * @param {object} result The query result.
 * @param {object} options Customise options.
 */
const WEEKDAY_ORDER = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];

/**
 * The order of a heatmap axis: days of the week in calendar order, numbers (such as hours) in
 * numeric order; otherwise alphabetical when `sortText`, else as the rows give them.
 */
export function axisOrder(values, sortText) {
  if (values.every((v) => WEEKDAY_ORDER.includes(v))) return [...values].sort((a, b) => WEEKDAY_ORDER.indexOf(a) - WEEKDAY_ORDER.indexOf(b));
  if (values.every((v) => v !== '' && Number.isFinite(Number(v)))) return [...values].sort((a, b) => Number(a) - Number(b));
  return sortText ? [...values].sort() : values;
}

export function suggestedHeight(chosen, result, chosenOptions = {}) {
  const { base: viz, fixed } = resolveViz(chosen);
  const options = { ...chosenOptions, ...fixed };
  const { dims } = splitColumns(result);
  const categories = dims[0] ? new Set(result.rows.map((row) => row[dims[0].index])).size : 0;
  if (viz === 'bar' && options.horizontal) return Math.min(900, Math.max(360, categories * 30 + 120));
  if (viz === 'heatmap' && dims[1]) {
    const ys = new Set(result.rows.map((row) => row[dims[1].index])).size;
    return Math.min(900, Math.max(400, ys * 26 + 170));
  }
  if (viz === 'tree') return Math.min(1400, Math.max(420, (result?.rows?.length ?? 0) * 22 + 60));
  if (viz === 'sankey') return Math.min(900, Math.max(480, (result?.rows?.length ?? 0) * 14));
  if (viz === 'sunburst' || viz === 'scatter' || viz === 'radar' || viz === 'polar_bar') return 520;
  if (viz === 'world_map' || viz === 'parallel' || viz === 'theme_river') return 460;
  return 420;
}

/** The ECharts option for a result, or null for chart types drawn without ECharts. */
export function buildOption(chosen, result, options = {}) {
  const { base: viz, fixed } = resolveViz(chosen);
  const opts = { ...DEFAULT_OPTIONS, ...options, ...fixed };
  if (!result || requirementProblem(viz, result) || viz === 'table' || viz === 'big_number') return null;
  const { dims, metrics } = splitColumns(result);
  const metric = metrics[0];
  const pairs = dims[0] ? result.rows.map((row) => ({ name: label(row[dims[0].index]), value: row[metric.index] })) : [];

  switch (viz) {
    case 'bar':
    case 'line':
    case 'area':
      return axisSeries(result, opts, viz);
    case 'combo':
      return comboChart(result, opts);
    case 'scatter':
      return bubbleChart(result, opts);
    case 'sunburst':
      return sunburstChart(result);
    case 'gauge':
      return gaugeChart(result);
    case 'funnel':
      return funnelChart(pairs, metric, opts);
    case 'radar':
      return radarChart(result, opts);
    case 'polar_bar':
      return polarBarChart(result, opts);
    case 'pictorial_bar':
      return pictorialBarChart(result, opts);
    case 'theme_river':
      return themeRiverChart(result, opts);
    case 'sankey':
      return sankeyChart(result);
    case 'tree':
      return treeChart(result);
    case 'parallel':
      return parallelChart(result, opts);
    case 'pie':
      return {
        legend: opts.show_legend ? { type: 'scroll', top: 0, right: 0 } : undefined,
        tooltip: { trigger: 'item', valueFormatter: (v) => formatValue(v, metric.format, { full: true }) },
        series: [
          {
            type: 'pie',
            radius: opts.rose ? ['12%', '72%'] : opts.donut ? ['42%', '70%'] : '70%',
            roseType: opts.rose ? 'area' : undefined,
            center: ['50%', '55%'],
            data: pairs,
            label: { formatter: opts.show_values ? '{b}: {d}%' : '{b}' },
            itemStyle: { borderColor: '#fff', borderWidth: 1 },
          },
        ],
      };
    case 'treemap':
      return {
        tooltip: { valueFormatter: (v) => formatValue(v, metric.format, { full: true }) },
        series: [
          {
            type: 'treemap',
            data: pairs,
            roam: false,
            breadcrumb: { show: false },
            label: { formatter: '{b}' },
            itemStyle: { borderColor: '#fff', borderWidth: 2, gapWidth: 2 },
          },
        ],
      };
    case 'heatmap': {
      const [x, y] = dims;
      const xs = axisOrder([...new Set(result.rows.map((r) => label(r[x.index])))], true);
      const ys = axisOrder([...new Set(result.rows.map((r) => label(r[y.index])))], false);
      const values = result.rows.map((r) => r[metric.index] ?? 0);
      return {
        tooltip: { valueFormatter: (v) => formatValue(v, metric.format, { full: true }) },
        grid: { left: 24, right: 24, top: 16, bottom: 72, containLabel: true },
        xAxis: { type: 'category', data: xs, name: x.label, nameLocation: 'middle', nameGap: xs.length > 8 ? 70 : 32, splitArea: { show: true }, axisLabel: { interval: 0, rotate: xs.length > 8 ? 40 : 0, width: 130, overflow: 'truncate' } },
        yAxis: { type: 'category', data: ys, splitArea: { show: true }, axisLabel: { interval: 0, width: 170, overflow: 'truncate' } },
        visualMap: {
          min: Math.min(...values),
          max: Math.max(...values),
          calculable: true,
          orient: 'horizontal',
          left: 'center',
          bottom: 0,
          inRange: { color: ['#e9f4f7', '#1FA8C9', '#454E7C'] },
        },
        series: [
          {
            type: 'heatmap',
            data: result.rows.map((r) => [xs.indexOf(label(r[x.index])), ys.indexOf(label(r[y.index])), r[metric.index]]),
            label: { show: opts.show_values, formatter: (p) => formatValue(p.value[2], metric.format) },
          },
        ],
      };
    }
    case 'world_map': {
      // Cap the colour scale at the 90th percentile, so one dominant country (often Zambia
      // itself) does not wash out the differences between the others.
      const values = pairs.map((p) => p.value ?? 0).sort((a, b) => a - b);
      const cap = values.length ? values[Math.floor((values.length - 1) * 0.9)] : 1;
      return {
        tooltip: {
          trigger: 'item',
          formatter: (p) => `${countryName(p.name)}: ${p.value === undefined || Number.isNaN(p.value) ? 'no data' : formatValue(p.value, metric.format, { full: true })}`,
        },
        visualMap: {
          min: 0,
          max: Math.max(1, cap),
          left: 16,
          bottom: 16,
          calculable: true,
          formatter: (v) => formatValue(v, metric.format),
          text: [`${formatValue(cap, metric.format)}+`, '0'],
          inRange: { color: ['#d6eef5', '#1FA8C9', '#454E7C'] },
        },
        series: [
          {
            type: 'map',
            map: 'world',
            roam: true,
            data: pairs,
            itemStyle: { areaColor: '#e5e5e5', borderColor: '#fff', borderWidth: 0.5 },
            emphasis: { label: { show: false }, itemStyle: { areaColor: '#FCC700' } },
          },
        ],
      };
    }
    default:
      return null;
  }
}

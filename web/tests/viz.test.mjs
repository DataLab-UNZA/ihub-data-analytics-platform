import assert from 'node:assert/strict';
import test from 'node:test';
import { VIZ_TYPES, buildOption, requirementProblem, resolveViz, suggestedHeight } from '../src/lib/viz.js';

const dim = (key, label, type = 'string') => ({ key, label, type, is_metric: false });
const metric = (key, label, format = 'number') => ({ key, label, type: 'number', is_metric: true, format });

/** Publications by year and OA status, with one gap (2021 has no closed works). */
const byYearAndStatus = {
  columns: [dim('year', 'Year', 'year'), dim('oa_status', 'OA status'), metric('count', 'Publications')],
  rows: [
    [2020, 'gold', 10],
    [2020, 'closed', 4],
    [2021, 'gold', 12],
    [2022, 'gold', 15],
    [2022, 'closed', 6],
  ],
};
/** Students by school, with two measures. */
const bySchool = {
  columns: [dim('school', 'School'), metric('students', 'Students'), metric('programmes', 'Programmes')],
  rows: [
    ['Natural Sciences', 900, 12],
    ['Medicine', 700, 9],
    ['Education', 500, 7],
    ['Law', 200, 3],
  ],
};
/** Learners by course and kind; "Quiz" is both a course and a kind, to test sankey names. */
const twoLevels = {
  columns: [dim('course', 'Course'), dim('kind', 'Kind'), metric('learners', 'Learners')],
  rows: [
    ['CSC 2202', 'Quiz', 40],
    ['CSC 2202', 'Page', 25],
    ['Quiz', 'Page', 5],
  ],
};
const headline = { columns: [metric('share', 'Open access share', 'percent')], rows: [[0.42]] };

/** A sample result each chart type can draw, and the ECharts series type it should give. */
const CASES = {
  gauge: [headline, 'gauge'],
  bar: [bySchool, 'bar'],
  bar_horizontal: [bySchool, 'bar'],
  bar_stacked: [byYearAndStatus, 'bar'],
  bar_percent: [byYearAndStatus, 'bar'],
  pictorial_bar: [bySchool, 'pictorialBar'],
  polar_bar: [bySchool, 'bar'],
  radar: [bySchool, 'radar'],
  funnel: [bySchool, 'funnel'],
  line: [byYearAndStatus, 'line'],
  line_smooth: [byYearAndStatus, 'line'],
  line_step: [byYearAndStatus, 'line'],
  area: [byYearAndStatus, 'line'],
  area_stacked: [byYearAndStatus, 'line'],
  combo: [bySchool, 'bar'],
  theme_river: [byYearAndStatus, 'themeRiver'],
  pie: [bySchool, 'pie'],
  donut: [bySchool, 'pie'],
  rose: [bySchool, 'pie'],
  treemap: [bySchool, 'treemap'],
  sunburst: [twoLevels, 'sunburst'],
  tree: [twoLevels, 'tree'],
  heatmap: [twoLevels, 'heatmap'],
  scatter: [bySchool, 'scatter'],
  parallel: [bySchool, 'parallel'],
  sankey: [twoLevels, 'sankey'],
};

test('every chart type has a unique key, a label, a group and a hint', () => {
  const keys = VIZ_TYPES.map((v) => v.key);
  assert.equal(new Set(keys).size, keys.length);
  VIZ_TYPES.forEach((v) => assert.ok(v.label && v.group && v.hint, v.key));
});

test('every ECharts chart type draws from data that suits it', () => {
  const drawn = VIZ_TYPES.map((v) => v.key).filter((key) => !['table', 'big_number', 'world_map'].includes(key));
  assert.deepEqual(drawn.filter((key) => !CASES[key]), [], 'a chart type without a test case');
  for (const key of drawn) {
    const [result, seriesType] = CASES[key];
    assert.equal(requirementProblem(key, result), null, key);
    const option = buildOption(key, result, {});
    assert.ok(option, key);
    assert.equal(option.series[0].type, seriesType, key);
    assert.ok(suggestedHeight(key, result) >= 360, key);
    assert.doesNotThrow(() => JSON.stringify(option), key);
  }
});

test('variants fix their options: stacked, 100%, horizontal, smooth, step, donut, rose', () => {
  assert.equal(buildOption('bar_stacked', byYearAndStatus).series[0].stack, 'total');
  assert.equal(buildOption('bar_percent', byYearAndStatus).yAxis.max, 1);
  assert.equal(buildOption('bar_horizontal', bySchool).yAxis.type, 'category');
  assert.equal(buildOption('line_smooth', byYearAndStatus).series[0].smooth, true);
  assert.equal(buildOption('line_step', byYearAndStatus).series[0].step, 'middle');
  assert.deepEqual(buildOption('donut', bySchool).series[0].radius, ['42%', '70%']);
  assert.equal(buildOption('rose', bySchool).series[0].roseType, 'area');
  assert.equal(buildOption('bar', bySchool).series[0].stack, undefined);
  assert.deepEqual(resolveViz('bar'), { base: 'bar', fixed: {} });
});

test('a chart that needs more says what to add', () => {
  const oneColumn = { columns: bySchool.columns.slice(0, 2), rows: bySchool.rows.map((r) => r.slice(0, 2)) };
  assert.match(requirementProblem('sankey', oneColumn), /two or three group-by columns/);
  assert.match(requirementProblem('theme_river', twoLevels), /year/);
  assert.match(requirementProblem('parallel', oneColumn), /two or more metrics/);
  const twoGroups = { ...oneColumn, rows: oneColumn.rows.slice(0, 2) };
  assert.match(requirementProblem('radar', twoGroups), /at least three groups/);
  assert.equal(buildOption('sankey', oneColumn), null);
  assert.match(requirementProblem('not_a_chart', bySchool), /Choose a chart type/);
});

test('a sankey names a value found in two columns apart, so it has no loops', () => {
  const option = buildOption('sankey', twoLevels);
  const names = option.series[0].data.map((node) => node.name);
  assert.equal(new Set(names).size, names.length);
  assert.ok(names.includes('Quiz') && names.includes('Quiz (Kind)'));
  option.series[0].links.forEach((link) => assert.notEqual(link.source, link.target));
});

test('a theme river gives every stream a value in every year', () => {
  const data = buildOption('theme_river', byYearAndStatus).series[0].data;
  assert.equal(data.length, 6); // 2 streams x 3 years
  assert.deepEqual(data.find(([year, , name]) => year === 2021 && name === 'closed'), [2021, 0, 'closed']);
});

test('a gauge shows the latest year, on a round scale', () => {
  const byYear = { columns: [dim('year', 'Year', 'year'), metric('count', 'Publications')], rows: [[2022, 15], [2020, 10], [2021, 12]] };
  const series = buildOption('gauge', byYear).series[0];
  assert.equal(series.data[0].value, 15);
  assert.equal(series.max, 20);
  assert.equal(buildOption('gauge', headline).series[0].max, 1);
});

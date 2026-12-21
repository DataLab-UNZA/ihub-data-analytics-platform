import assert from 'node:assert/strict';
import { existsSync } from 'node:fs';
import test from 'node:test';
import {
  PATTERNS,
  buildSpec,
  builderHref,
  columnsForSlot,
  isKnownViz,
  missingChoice,
  patternForSpec,
  resultToCsv,
  specFromParam,
  startState,
  stateFromSpec,
  withViz,
} from '../src/lib/chart-builder.js';

const moodle = {
  name: 'moodle_activity',
  time_column: '',
  columns: [
    { name: 'course', label: 'Course', type: 'string' },
    { name: 'week', label: 'Week starting', type: 'string' },
    { name: 'weekday', label: 'Day of the week', type: 'string' },
    { name: 'hour', label: 'Hour of the day', type: 'number' },
    { name: 'kind', label: 'Kind of material', type: 'string' },
  ],
  metrics: [
    { name: 'learners', label: 'Active learners' },
    { name: 'events', label: 'Events' },
  ],
};
const publications = {
  name: 'publications',
  time_column: 'year',
  columns: [
    { name: 'year', label: 'Year', type: 'year' },
    { name: 'oa_status', label: 'OA status', type: 'string' },
  ],
  metrics: [{ name: 'count', label: 'Publications' }],
};

test('every pattern names a chart type and its slots', () => {
  assert.deepEqual(
    PATTERNS.map((p) => p.key),
    ['trend', 'compare', 'share', 'two_way', 'top', 'headline', 'scratch'],
  );
  PATTERNS.forEach((p) => assert.ok(p.viz && p.maxMetrics >= 1));
});

test('a trend offers only points in time, a comparison only categories for its split', () => {
  const trend = PATTERNS.find((p) => p.key === 'trend');
  assert.deepEqual(columnsForSlot(moodle, trend.slots[0]).map((c) => c.name), ['week', 'weekday', 'hour']);
  assert.deepEqual(columnsForSlot(moodle, trend.slots[1]).map((c) => c.name), ['course', 'kind']);
});

test('picking data and a pattern gives a chart straight away', () => {
  const state = startState(moodle, 'trend');
  assert.equal(missingChoice(state), null);
  assert.deepEqual(buildSpec(state, moodle), {
    dataset: 'moodle_activity',
    metrics: ['learners'],
    groupby: ['week'],
    filters: [],
    order_desc: false,
    order_by: 'c0',
    row_limit: 1000,
  });
});

test('clicks become filters, top N and a split with its largest series', () => {
  const state = {
    ...startState(moodle, 'compare'),
    slots: { x: 'course', split: 'kind' },
    filters: [{ id: 'f0', column: 'weekday', values: ['Monday'] }, { id: 'f1', column: 'hour', values: [] }],
  };
  const spec = buildSpec(state, moodle);
  assert.deepEqual(spec.groupby, ['course', 'kind']);
  assert.deepEqual(spec.filters, [{ column: 'weekday', op: 'IN', value: ['Monday'] }]);
  assert.equal(spec.series_limit, 10);
  const top = buildSpec({ ...startState(moodle, 'top'), topN: 5 }, moodle);
  assert.equal(top.row_limit, 5);
  assert.equal(top.order_desc, true);
});

test('years apply only to data that has years', () => {
  const state = { ...startState(publications, 'trend'), yearFrom: 2015, yearTo: 2020 };
  const spec = buildSpec(state, publications);
  assert.equal(spec.year_from, 2015);
  assert.equal(spec.year_to, 2020);
  assert.equal(buildSpec({ ...startState(moodle, 'trend'), yearFrom: 2015 }, moodle).year_from, undefined);
});

test('the builder says what is still missing', () => {
  assert.equal(missingChoice({ ...startState(moodle, 'compare'), metrics: [] }), 'Choose what to count.');
  assert.equal(missingChoice({ ...startState(moodle, 'two_way'), slots: { x: 'course' } }), 'Choose "And down".');
});

test('a page chart reopens on the right pattern, with its filters', () => {
  assert.equal(patternForSpec({ groupby: ['week'] }, 'area', moodle), 'trend');
  assert.equal(patternForSpec({ groupby: ['weekday', 'hour'] }, 'heatmap', moodle), 'two_way');
  assert.equal(patternForSpec({ groupby: ['kind'] }, 'pie', moodle), 'share');
  assert.equal(patternForSpec({ groupby: [] }, 'big_number', moodle), 'headline');
  const spec = { dataset: 'moodle_activity', metrics: ['learners', 'events'], groupby: ['course'], filters: [{ column: 'course', op: 'IN', value: ['CSC 1000'] }] };
  const state = stateFromSpec(spec, 'bar', moodle);
  assert.equal(state.pattern, 'compare');
  assert.deepEqual(state.slots, { x: 'course' });
  assert.deepEqual(state.filters, [{ id: 'f0', column: 'course', values: ['CSC 1000'] }]);
  assert.deepEqual(buildSpec(state, moodle).metrics, ['learners', 'events']);
});

test('a builder link carries the query and survives bad input', () => {
  const href = builderHref({ dataset: 'moodle_activity', metrics: ['events'], groupby: ['kind'] }, 'pie');
  assert.ok(href.startsWith('/explore/build?spec='));
  const parsed = specFromParam(new URLSearchParams(href.split('?')[1]).get('spec'));
  assert.deepEqual(parsed, { spec: { dataset: 'moodle_activity', metrics: ['events'], groupby: ['kind'] }, viz: 'pie' });
  assert.equal(specFromParam('not json'), null);
  assert.equal(specFromParam('{"x":1}'), null);
  assert.equal(specFromParam('x'.repeat(5000)), null);
});

test('View data downloads CSV with hidden cells blank and formulas neutralised', () => {
  const csv = resultToCsv({
    columns: [{ label: 'Course' }, { label: 'Active learners' }],
    rows: [['CSC 1000', 8], ['=cmd()', null], ['A, "B"', 5]],
  });
  assert.equal(csv, 'Course,Active learners\nCSC 1000,8\n\'=cmd(),\n"A, ""B""",5\n');
});

test('the page the builder links to is in the checkout', () => {
  // An unanchored build/ rule in .gitignore once kept this page out of git, so every link to it gave a 404.
  const path = new URL(builderHref({ dataset: 'x', metrics: ['y'] }), 'http://host').pathname;
  assert.equal(path, '/explore/build');
  assert.ok(existsSync(new URL('../src/app/(app)/explore/build/page.js', import.meta.url)));
});

test('any chart type can be picked: one the pattern lacks moves to "Build from scratch"', () => {
  const state = { ...startState(moodle, 'compare'), slots: { x: 'course', split: 'kind' } };
  assert.equal(withViz(state, 'bar_horizontal').pattern, 'compare');
  const sankey = withViz(state, 'sankey');
  assert.equal(sankey.pattern, 'scratch');
  assert.equal(sankey.viz, 'sankey');
  assert.deepEqual(sankey.slots, { x: 'course', split: 'kind' });
  assert.deepEqual(buildSpec(sankey, moodle).groupby, ['course', 'kind']);
  assert.equal(withViz(state, 'not_a_chart'), state);
  // Every pattern offers only chart types that exist.
  PATTERNS.forEach((p) => (p.vizChoices ?? []).forEach((viz) => assert.ok(isKnownViz(viz), `${p.key}: ${viz}`)));
});

test('a saved chart of any type reopens with its type', () => {
  const spec = { dataset: 'moodle_activity', metrics: ['learners', 'events'], groupby: ['course'] };
  const scatter = stateFromSpec(spec, 'scatter', moodle);
  assert.equal(scatter.pattern, 'scratch');
  assert.equal(scatter.viz, 'scatter');
  assert.equal(stateFromSpec({ ...spec, groupby: ['kind'] }, 'rose', moodle).pattern, 'share');
  assert.equal(stateFromSpec({ ...spec, groupby: ['course', 'kind'] }, 'sankey', moodle).pattern, 'two_way');
  assert.equal(stateFromSpec(spec, 'nonsense', moodle).viz, 'bar');
});

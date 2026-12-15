/**
 * ECharts options for the quarterly dashboard. Pure functions.
 *
 * The labels and numbers come from the API's figures (src/ihub/reporting/summary.py), which the
 * report exports also draw (src/ihub/reporting/charts.py), so the dashboard and the files agree.
 * The palette is fixed and in this order (checked for colour-blind readers on light and dark
 * surfaces); a colour follows its entity, never its rank. Every chart has a legend or direct
 * labels, and the same numbers are in a table beside it.
 */
export const PALETTE = ['#2893B3', '#C2571A', '#6A4CE2', '#008A17', '#E24D8B'];
export const PAIR = PALETTE.slice(0, 2);
/** "Other" is drawn neutral, so the named kinds keep the five checked colours (the exports too). */
export const OTHER = '#8C8C8C';

const bar = { type: 'bar', barMaxWidth: 18, itemStyle: { borderRadius: 2 } };
const grid = { left: 8, right: 24, top: 40, bottom: 8, containLabel: true };
const valueLabel = { show: true, color: '#8c8c8c', textBorderWidth: 0 };

export const quarterName = (period) => `Q${period.quarter} ${period.year}`;

/** 1, 2, 5, 10, 20, 50 … at or above `value`: one scale for every spoke of the radar. */
export function niceCeiling(value) {
  if (value <= 1) return 1;
  const step = 10 ** Math.floor(Math.log10(value));
  return [1, 2, 5, 10].map((n) => n * step).find((n) => n >= value);
}

/** Approved activities by kind as a radar: this quarter over the one before, on one scale. */
export function activityOption({ activity, period, previous }) {
  const series = [{ name: quarterName(period), value: activity.map((row) => row.current) }];
  if (previous) series.unshift({ name: quarterName(previous), value: activity.map((row) => row.previous) });
  const max = niceCeiling(Math.max(...series.flatMap((item) => item.value)));
  return {
    color: PAIR,
    legend: { top: 0 },
    tooltip: { trigger: 'item' },
    radar: {
      center: ['50%', '56%'],
      radius: '62%',
      indicator: activity.map((row) => ({ name: row.label, max, min: 0 })),
      splitNumber: 2,
      axisName: { color: 'inherit' },
    },
    series: [
      {
        type: 'radar',
        symbolSize: 8,
        lineStyle: { width: 2 },
        areaStyle: { opacity: 0.15 },
        data: series,
      },
    ],
  };
}

/** Academic staff by rank: female to the left of the line, male to the right. */
export function staffingOption({ ranks }) {
  const absolute = (value) => String(Math.abs(value));
  return {
    color: PAIR,
    grid,
    legend: { top: 0 },
    tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' }, valueFormatter: absolute },
    xAxis: { type: 'value', minInterval: 1, axisLabel: { formatter: absolute } },
    yAxis: { type: 'category', inverse: true, data: ranks.map((row) => row.label), axisLabel: { width: 130, overflow: 'break' } },
    series: [
      { ...bar, name: 'Female', stack: 'staff', label: { ...valueLabel, position: 'left', formatter: ({ value }) => absolute(value) }, data: ranks.map((row) => -row.female) },
      { ...bar, name: 'Male', stack: 'staff', label: { ...valueLabel, position: 'right' }, data: ranks.map((row) => row.male) },
    ],
  };
}

/** Publications by type as a donut; each type keeps its colour, and an empty type has no slice. */
export function publicationsOption(types) {
  const total = types.reduce((sum, row) => sum + row.count, 0);
  return {
    tooltip: { trigger: 'item', formatter: '{b}: {c} ({d}%)' },
    legend: { orient: 'vertical', right: 0, top: 'middle' },
    title: { text: String(total), subtext: 'publications', left: '34%', top: '40%', textAlign: 'center' },
    series: [
      {
        type: 'pie',
        radius: ['45%', '72%'],
        center: ['35%', '52%'],
        itemStyle: { borderColor: 'transparent', borderWidth: 2 },
        label: { show: false },
        data: types
          .map((row, index) => ({
            name: row.label,
            value: row.count,
            itemStyle: { color: row.type === 'other' ? OTHER : PALETTE[index % PALETTE.length] },
          }))
          .filter((slice) => slice.value),
      },
    ],
  };
}

/** Research projects by stage, in columns stacked by how each project is funded. */
export function projectsOption({ stages, funding }) {
  return {
    color: PALETTE,
    grid,
    legend: { top: 0 },
    tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
    xAxis: { type: 'category', data: stages.map((stage) => stage.label) },
    yAxis: { type: 'value', minInterval: 1 },
    series: funding.map((row) => ({
      type: 'bar',
      barMaxWidth: 48,
      stack: 'projects',
      name: row.label,
      itemStyle: { borderColor: 'transparent', borderWidth: 1 },
      data: row.counts,
    })),
  };
}

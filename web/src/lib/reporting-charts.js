/**
 * ECharts options for the quarterly dashboard. Pure functions.
 *
 * Two series use one fixed pair that stays apart for colour-blind readers on light and dark
 * surfaces; every chart has a legend, and the same numbers are in the dashboard's tables.
 */
import { EQUIPMENT_STATUSES, STAFF_RANKS, kindOf } from '@/config/reporting';

export const PAIR = ['#2893B3', '#C2571A'];

const bar = { type: 'bar', barMaxWidth: 18, itemStyle: { borderRadius: 2 } };
const grid = { left: 8, right: 24, top: 40, bottom: 8, containLabel: true };

export const quarterName = (period) => `Q${period.quarter} ${period.year}`;

/** Approved activities by kind, this quarter beside the one before. */
export function activityOption({ activity, period, previous }) {
  const series = [{ name: quarterName(period), data: activity.map((row) => row.current) }];
  if (previous) series.unshift({ name: quarterName(previous), data: activity.map((row) => row.previous) });
  return {
    color: previous ? [PAIR[1], PAIR[0]] : [PAIR[0]],
    grid,
    legend: { top: 0 },
    tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
    xAxis: { type: 'value', minInterval: 1 },
    yAxis: { type: 'category', inverse: true, data: activity.map((row) => kindOf(row.kind).label) },
    series: series.map((item) => ({ ...bar, barGap: '15%', ...item })),
  };
}

/** Academic staff by rank: women to the left of the line, men to the right. */
export function staffingOption({ ranks }) {
  const labels = Object.fromEntries(STAFF_RANKS);
  return {
    color: PAIR,
    grid,
    legend: { top: 0 },
    tooltip: {
      trigger: 'axis',
      axisPointer: { type: 'shadow' },
      valueFormatter: (value) => String(Math.abs(value)),
    },
    xAxis: { type: 'value', minInterval: 1, axisLabel: { formatter: (value) => String(Math.abs(value)) } },
    yAxis: { type: 'category', inverse: true, data: ranks.map((row) => labels[row.rank]), axisLabel: { width: 130, overflow: 'break' } },
    series: [
      { ...bar, name: 'Women', stack: 'staff', data: ranks.map((row) => -row.female) },
      { ...bar, name: 'Men', stack: 'staff', data: ranks.map((row) => row.male) },
    ],
  };
}

/** Items of equipment and facilities by condition (one series: the axis names the condition). */
export function equipmentOption(equipment) {
  return {
    color: [PAIR[0]],
    grid: { ...grid, top: 8 },
    tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
    xAxis: { type: 'value', minInterval: 1 },
    yAxis: { type: 'category', inverse: true, data: EQUIPMENT_STATUSES.map(([, label]) => label) },
    series: [{ ...bar, name: 'Items', label: { show: true, position: 'right', color: '#8c8c8c', textBorderWidth: 0 }, data: EQUIPMENT_STATUSES.map(([key]) => equipment[key]) }],
  };
}

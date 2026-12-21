import { redirect } from 'next/navigation';
import PageHeader from '@/components/layout/PageHeader';
import ChartWizard from '@/components/features/explore/ChartWizard';
import ExploreView from '@/components/features/explore/ExploreView';
import { apiGet, apiTry, currentUser } from '@/lib/api';
import { specFromParam } from '@/lib/chart-builder';
import { filtersFromParams, guideSpec } from '@/lib/guides';
import { can } from '@/lib/permissions';

export const metadata = {
  title: 'Build your own chart',
  description: 'Make a chart from research, student or Moodle data by clicking: pick the data, a pattern and what to count.',
};

const first = (value) => (Array.isArray(value) ? value[0] : value);

/** The query a link brings: a ready-made chart (?guide=) or a page's chart (?spec=). */
async function startingPoint(params) {
  const guideId = first(params.guide);
  if (guideId) {
    const themes = (await apiTry('/api/explore/guides')) ?? [];
    const guide = themes.flatMap((theme) => theme.guides ?? []).find((item) => item.id === guideId);
    if (guide) {
      return { spec: guideSpec(guide, filtersFromParams(params)), viz: guide.viz, options: guide.options, name: guide.title };
    }
  }
  return specFromParam(first(params.spec));
}

/**
 * "Build your own chart" (ADR-037). The person picks the data (research, students, Moodle),
 * a pattern and what to count, by clicking; the API writes and runs the query. With
 * ?advanced=1 the same starting point opens in the full chart builder instead.
 */
export default async function BuildChartPage({ searchParams }) {
  const params = await searchParams;
  const user = await currentUser();
  if (!can(user, 'research:read')) redirect('/access-restricted');

  const [modules, datasets, dashboards, start] = await Promise.all([
    apiGet('/api/explore/modules'),
    apiGet('/api/explore/datasets'),
    apiTry('/api/dashboards'),
    startingPoint(params),
  ]);

  if (first(params.advanced)) {
    const preset = start ? { ...start, params: start.spec, viz_type: start.viz, options: start.options ?? {} } : null;
    return <ExploreView key="advanced" datasets={datasets} chart={null} user={user} dashboards={dashboards ?? []} preset={preset} />;
  }

  return (
    <>
      <PageHeader title="Build your own chart" filters={false} />
      <p className="guide-intro">
        Pick the data, then a kind of chart, then what to count and how to split it. The chart redraws as you click: no
        formulas or code needed.
      </p>
      <ChartWizard modules={modules} datasets={datasets} dashboards={dashboards ?? []} start={start} user={user} />
    </>
  );
}

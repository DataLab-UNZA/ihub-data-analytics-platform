import { redirect } from 'next/navigation';
import PageHeader from '@/components/layout/PageHeader';
import QuarterDashboard from '@/components/features/reporting/QuarterDashboard';
import { currentQuarter } from '@/lib/reporting';
import { signInRequired } from '@/lib/session';
import { loadReporting } from '@/services/reporting';

export const metadata = {
  title: 'Quarterly dashboard',
  description: 'The quarter at a glance, from approved research records.',
};

/** Heads, deans and university readers only: checked here, and again by the API. */
export default async function ReportingDashboardPage() {
  if (!signInRequired()) {
    redirect('/reporting');
  }
  const { me } = await loadReporting();
  if (!me?.can_view_figures) {
    redirect(me ? '/access-restricted' : '/reporting');
  }
  return (
    <>
      <PageHeader title="Quarterly dashboard" filters={false} />
      <QuarterDashboard departments={me.units.filter((unit) => unit.kind === 'department')} start={currentQuarter()} />
    </>
  );
}

import Link from 'next/link';
import { redirect } from 'next/navigation';
import PageHeader from '@/components/layout/PageHeader';
import PeopleManager from '@/components/features/reporting/PeopleManager';
import { signInRequired } from '@/lib/session';
import { loadAssignments, loadReporting } from '@/services/reporting';

export const metadata = {
  title: 'Who reports where',
  description: 'Assign staff, heads of department and the dean for quarterly reporting.',
};

/** Administrators only: checked here, and again by the API on every call. */
export default async function ReportingPeoplePage() {
  if (!signInRequired()) {
    redirect('/reporting');
  }
  const { me } = await loadReporting();
  if (!me?.can_manage) {
    redirect('/access-restricted');
  }
  const [assignments, users] = await loadAssignments();
  return (
    <>
      <PageHeader title="Who reports where" filters={false} />
      <p className="guide-intro">
        Staff members enter activities for their department. A head or research coordinator approves them. The dean can
        approve across the school and lock a quarter. People appear in the list once they have signed in.{' '}
        <Link href="/reporting">Back to reporting</Link>
      </p>
      <PeopleManager users={users} units={me.units} assignments={assignments} />
    </>
  );
}

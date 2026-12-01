import Link from 'next/link';
import PageHeader from '@/components/layout/PageHeader';
import ReportingWorkspace from '@/components/features/reporting/ReportingWorkspace';
import StateCard from '@/components/ui/StateCard';
import { currentUser } from '@/lib/api';
import { can } from '@/lib/permissions';
import { currentQuarter } from '@/lib/reporting';
import { signInRequired } from '@/lib/session';
import { loadReporting } from '@/services/reporting';

export const metadata = {
  title: 'Quarterly reporting',
  description: 'Staff enter research activities each quarter and departments approve them.',
};

function Unavailable({ title, children }) {
  return (
    <>
      <PageHeader title="Quarterly reporting" filters={false} />
      <StateCard id="reporting-state" title={title} short>
        <p>{children}</p>
      </StateCard>
    </>
  );
}

export default async function ReportingPage() {
  if (!signInRequired()) {
    return <Unavailable title="Sign-in is needed">Quarterly reporting needs sign-in, which is switched off here.</Unavailable>;
  }
  const [{ me, unavailable }, user] = await Promise.all([loadReporting(), currentUser()]);
  if (unavailable) {
    return <Unavailable title="Reporting is not available">{unavailable}</Unavailable>;
  }
  const school = me.units.find((unit) => unit.kind === 'school');
  if (!school) {
    return (
      <Unavailable title="No departments yet">The research data does not list the reporting school and its departments.</Unavailable>
    );
  }
  const oversees = can(user, 'reporting:overview');
  if (!me.assignments.length && !oversees && !me.can_manage) {
    return (
      <Unavailable title="You are not on a department yet">
        Ask a reporting administrator to add you to your department. Then you can enter your activities here.
      </Unavailable>
    );
  }
  return (
    <>
      <PageHeader title="Quarterly reporting" filters={false} />
      <p className="guide-intro">
        {school.name}. Enter each activity once, submit it, and your head of department approves it. No more compiling
        reports by hand.
        {me.can_manage && !me.assignments.length && (
          <>
            {' '}
            Start by saying <Link href="/reporting/people">who reports where</Link>.
          </>
        )}
      </p>
      <ReportingWorkspace me={me} oversees={oversees} start={currentQuarter()} />
    </>
  );
}

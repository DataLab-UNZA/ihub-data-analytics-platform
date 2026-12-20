import PageHeader from '@/components/layout/PageHeader';
import LearningDashboard from '@/components/features/learning/LearningDashboard';
import StateCard from '@/components/ui/StateCard';
import { loadLearningDashboard, readLearningQuery } from '@/services/learning';

export const metadata = {
  title: 'Learning',
  description: 'How courses are used on Moodle: active learners, what they open and when, from course activity logs.',
};

/** The Learning dashboard (ADR-036). Authorised roles only; aggregates with small counts hidden. */
export default async function LearningPage({ searchParams }) {
  const query = readLearningQuery(await searchParams);
  const data = await loadLearningDashboard(query);

  if (!data.available) {
    return (
      <>
        <PageHeader title="Learning" filters={false} />
        <StateCard id="learning-missing" title="Moodle logs are not loaded here" subtitle="Learning analytics · ADR-036">
          <p className="text-muted">
            The Learning dashboard reads Moodle course activity logs, which name people and are kept private, so they are
            not part of this environment. Ask the data team to place the course log downloads in the private learning
            logs folder.
          </p>
        </StateCard>
      </>
    );
  }

  return (
    <>
      <PageHeader title="Learning" aside="Moodle course logs" filters={false} />
      <LearningDashboard data={data} query={query} />
    </>
  );
}

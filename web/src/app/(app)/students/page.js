import PageHeader from '@/components/layout/PageHeader';
import StudentDashboard from '@/components/features/students/StudentDashboard';
import StateCard from '@/components/ui/StateCard';
import { loadStudentDashboard, readStudentQuery } from '@/services/students';

export const metadata = {
  title: 'Students',
  description: 'Student enrolment, registration, sponsorship and equity, from anonymised student records extracts.',
};

/** The student dashboard (ADR-022). Authorised roles only; aggregates with small counts hidden. */
export default async function StudentsPage({ searchParams }) {
  const query = readStudentQuery(await searchParams);
  const data = await loadStudentDashboard(query);

  if (!data.available) {
    return (
      <>
        <PageHeader title="Students" filters={false} />
        <StateCard id="students-missing" title="Student records are not loaded here" subtitle="Student information · ADR-022">
          <p className="text-muted">
            The student dashboard reads anonymised extracts from the student records system, which are kept private and
            are not part of this environment. Ask the data team to place the extracts in the private student records
            folder.
          </p>
        </StateCard>
      </>
    );
  }

  return (
    <>
      <PageHeader title="Students" aside={`Student records · ${data.academic_year}`} filters={false} />
      <StudentDashboard data={data} query={query} />
    </>
  );
}

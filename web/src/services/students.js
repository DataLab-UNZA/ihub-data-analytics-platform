import { redirect } from 'next/navigation';
import { ApiError, apiGet } from '@/lib/api';

const first = (value) => (Array.isArray(value) ? value[0] : value);

/** The school and level chosen on the student dashboard, read from the URL (strings only). */
export function readStudentQuery(searchParams) {
  return {
    school: (first(searchParams.school) ?? '').trim(),
    level: (first(searchParams.level) ?? '').trim(),
  };
}

/**
 * Totals for the student dashboard (ADR-022). The API hides any count below 5 (as null), so
 * the page shows "fewer than 5" there. Without `students:read` the user goes to the
 * access-restricted page; without the private student database, `available` is false.
 */
export async function loadStudents(query) {
  const params = new URLSearchParams();
  if (query.school) params.set('school', query.school);
  if (query.level) params.set('level', query.level);
  const text = params.toString();
  try {
    return await apiGet(`/api/students/summary${text ? `?${text}` : ''}`);
  } catch (error) {
    if (error instanceof ApiError && error.status === 403) redirect('/access-restricted');
    throw error;
  }
}

/** Upper-case SIS names in title case for display ("MASTER OF ARTS" becomes "Master of Arts"). */
export function titleCase(text) {
  const small = new Set(['of', 'and', 'in', 'for', 'the', 'to', 'with']);
  return String(text ?? '')
    .toLowerCase()
    .replace(/\b([a-z])([a-z]*)/g, (word, head, rest, offset) =>
      offset > 0 && small.has(word) ? word : head.toUpperCase() + rest,
    )
    .replace(/\b(Phd|Meng|Ns|Ph|Hss|Dr|Grz|Unza|Sis)\b/g, (word) => word.toUpperCase());
}

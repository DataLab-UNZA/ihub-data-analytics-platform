import { redirect } from 'next/navigation';
import { ApiError, apiGet, apiTry } from '@/lib/api';

const first = (value) => (Array.isArray(value) ? value[0] : value);

/** The dashboard's filters (one school and one study level), read from the URL. */
export function readStudentQuery(searchParams) {
  return {
    school: (first(searchParams.school) ?? '').trim(),
    level: (first(searchParams.level) ?? '').trim(),
  };
}

/**
 * The student dashboard (ADR-022): aggregates from the anonymised student records extracts.
 * Student data needs `students:read`, so a 403 shows the access-restricted page.
 */
export async function loadStudentDashboard(query) {
  const params = {};
  if (query.school) params.school = query.school;
  if (query.level) params.level = query.level;
  try {
    return await apiGet('/api/students/dashboard', params);
  } catch (error) {
    if (error instanceof ApiError && error.status === 403) redirect('/access-restricted');
    throw error;
  }
}

/**
 * The few student figures the institutional dashboard shows, or null when there is no extract
 * or the user may not see student data (the dashboard then keeps its sample figures).
 */
export async function loadStudentHeadline() {
  const headline = await apiTry('/api/students/headline');
  return headline?.available ? headline : null;
}

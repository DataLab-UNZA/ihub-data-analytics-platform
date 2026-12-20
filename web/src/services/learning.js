import { redirect } from 'next/navigation';
import { ApiError, apiGet } from '@/lib/api';

const first = (value) => (Array.isArray(value) ? value[0] : value);

/** The dashboard's filter (one course), read from the URL. */
export function readLearningQuery(searchParams) {
  return { course: (first(searchParams.course) ?? '').trim() };
}

/**
 * The Learning dashboard (ADR-036): aggregates from Moodle course logs.
 * Learning data needs `learning:read`, so a 403 shows the access-restricted page.
 */
export async function loadLearningDashboard(query) {
  const params = {};
  if (query.course) params.course = query.course;
  try {
    return await apiGet('/api/learning/dashboard', params);
  } catch (error) {
    if (error instanceof ApiError && error.status === 403) redirect('/access-restricted');
    throw error;
  }
}

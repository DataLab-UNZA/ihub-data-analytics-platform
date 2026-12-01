/** Server-side data for the quarterly reporting pages (ADR-019). */
import { ApiError, apiGet } from '@/lib/api';

/**
 * True where this deployment offers quarterly reporting. Never on Cloud Run (which sets
 * K_SERVICE): the API refuses to start reporting there (ADR-019).
 */
export function reportingEnabled() {
  return process.env.IHUB_REPORTING_ENABLED === 'true' && !process.env.K_SERVICE;
}

/**
 * What the signed-in person may do: `{ me }`, or `{ unavailable }` with the reason when the
 * service is switched off or cannot answer. A 401 still sends the person to sign in.
 */
export async function loadReporting() {
  try {
    return { me: await apiGet('/api/reporting/me') };
  } catch (error) {
    if (error instanceof ApiError) return { unavailable: error.message };
    throw error;
  }
}

export const loadAssignments = () =>
  Promise.all([apiGet('/api/reporting/assignments'), apiGet('/api/admin/users')]);

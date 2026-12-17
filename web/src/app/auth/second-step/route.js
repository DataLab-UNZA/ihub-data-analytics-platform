import { localRedirect } from '@/lib/redirect';
import { apiPost } from '@/lib/api';
import { STEP_COOKIE, forbiddenOrigin, formCode, readStep, sameOrigin, setFlash, setTokens } from '@/lib/session';

/** Sign-in, last step (form POST from /verify-app-code): the app code turns the ticket into tokens. */
export async function POST(request) {
  if (!sameOrigin(request)) {
    return forbiddenOrigin();
  }
  const step = readStep(request.cookies.get(STEP_COOKIE)?.value);
  if (!step) {
    const response = localRedirect('/login');
    setFlash(response, request, 'Your sign-in attempt expired. Sign in again.');
    return response;
  }
  const form = await request.formData();
  const result = await apiPost('/api/auth/second-step', { ticket: step.ticket, code: formCode(form) });
  if (!result.ok) {
    // An expired or invalid ticket means starting again; a wrong code means trying again.
    const again = result.status === 400 && /expired/i.test(result.data?.detail ?? '');
    const response = localRedirect(again ? '/login' : '/verify-app-code');
    if (again) response.cookies.delete(STEP_COOKIE);
    setFlash(response, request, result.data?.detail ?? 'That code did not work.');
    return response;
  }
  const response = localRedirect(step.next);
  response.cookies.delete(STEP_COOKIE);
  setTokens(response, request, result.data);
  return response;
}

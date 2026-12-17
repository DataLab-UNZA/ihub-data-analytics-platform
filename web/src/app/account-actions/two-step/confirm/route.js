import { NextResponse } from 'next/server';
import { apiSend } from '@/lib/api';
import { RECOVERY_PATH, formCode, forbiddenOrigin, sameOrigin, setFlash, setRecoveryCodes, setTokens } from '@/lib/session';

/**
 * Two-step set-up, last step (ADR-031): the app's first code turns it on. Every earlier
 * session ends, this browser gets new tokens, and the recovery codes are shown once.
 */
export async function POST(request) {
  if (!sameOrigin(request)) {
    return forbiddenOrigin();
  }
  const form = await request.formData();
  const result = await apiSend('POST', '/api/auth/me/second-factor/confirm', { json: { code: formCode(form) } });
  if (result.status === 401) {
    return NextResponse.redirect(new URL('/login?next=/account', request.url), 303);
  }
  if (!result.ok) {
    const response = NextResponse.redirect(new URL('/account/two-step', request.url), 303);
    setFlash(response, request, result.data?.detail ?? 'That code did not work.');
    return response;
  }
  const response = NextResponse.redirect(new URL(RECOVERY_PATH, request.url), 303);
  setTokens(response, request, result.data.tokens);
  setRecoveryCodes(response, request, result.data.recovery_codes);
  return response;
}

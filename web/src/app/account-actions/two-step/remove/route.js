import { NextResponse } from 'next/server';
import { apiSend } from '@/lib/api';
import { clearSession, formCode, forbiddenOrigin, sameOrigin, setFlash } from '@/lib/session';

/** Account page: turn two-step sign-in off with a current code (ADR-031); every session ends. */
export async function POST(request) {
  if (!sameOrigin(request)) {
    return forbiddenOrigin();
  }
  const form = await request.formData();
  const result = await apiSend('POST', '/api/auth/me/second-factor/remove', { json: { code: formCode(form) } });
  if (result.status === 401) {
    return NextResponse.redirect(new URL('/login?next=/account', request.url), 303);
  }
  if (!result.ok) {
    const response = NextResponse.redirect(new URL('/account#two-step', request.url), 303);
    setFlash(response, request, result.data?.detail ?? 'Two-step sign-in is still on.');
    return response;
  }
  const response = NextResponse.redirect(new URL('/login', request.url), 303);
  clearSession(response);
  setFlash(response, request, 'Two-step sign-in is off. Sign in again.', 'info');
  return response;
}

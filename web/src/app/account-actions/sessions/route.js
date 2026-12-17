import { NextResponse } from 'next/server';
import { apiSend } from '@/lib/api';
import { forbiddenOrigin, sameOrigin, setFlash } from '@/lib/session';

const SESSION_ID = /^[A-Za-z0-9_-]{1,128}$/;

/** Account page: sign out one other session, or every other one (`session=others`) (ADR-031). */
export async function POST(request) {
  if (!sameOrigin(request)) {
    return forbiddenOrigin();
  }
  const session = String((await request.formData()).get('session') ?? '');
  const path =
    session === 'others'
      ? '/api/auth/me/sessions/revoke-others'
      : SESSION_ID.test(session)
        ? `/api/auth/me/sessions/${encodeURIComponent(session)}/revoke`
        : null;
  const result = path ? await apiSend('POST', path) : { ok: false, status: 400, data: { detail: 'No such session.' } };
  if (result.status === 401) {
    return NextResponse.redirect(new URL('/login?next=/account', request.url), 303);
  }
  const response = NextResponse.redirect(new URL('/account#sessions', request.url), 303);
  setFlash(response, request, result.ok ? 'Signed out.' : (result.data?.detail ?? 'Not signed out.'), result.ok ? 'info' : 'error');
  return response;
}

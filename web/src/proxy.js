import { NextResponse } from 'next/server';
import { showPreviews } from '@/lib/previews';
import { proxyRedirect } from '@/lib/redirect';
import { applySecurityHeaders, contentSecurityPolicy, makeNonce } from '@/lib/security-headers';
import {
  ACCESS_COOKIE,
  DEFAULT_NEXT,
  REFRESH_COOKIE,
  clearSession,
  secondsLeft,
  setTokens,
  signInRequired,
} from '@/lib/session';

/**
 * Runs before every page (ADR-010):
 *
 * 1. Signed-out visitors are sent to /login, which brings them back afterwards.
 * 2. When the access token has expired (15 minutes) but the refresh token is valid, the
 *    proxy refreshes both silently. The new cookies reach the page in the same request.
 * 3. Signed-in visitors skip /login and /verify-code.
 * 4. The developer screen index at "/" opens the overview in production.
 * 5. Every response gets a fresh script nonce and the security headers (lib/security-headers).
 *
 * With IHUB_REQUIRE_SIGN_IN=false (production until ADR-009's store exists) pages stay
 * open and the sign-in screens send visitors to the overview.
 */
const SIGN_IN_PAGES = ['/login', '/verify-code', '/verify-app-code'];
const PUBLIC_PREFIXES = ['/auth/', '/healthz', '/health/ready', '/foundations'];
const API_URL = (process.env.IHUB_API_URL ?? 'http://127.0.0.1:8000').replace(/\/$/, '');
const REFRESH_MARGIN_SECONDS = 30;

function isSignInPage(pathname) {
  return SIGN_IN_PAGES.some((path) => pathname === path || pathname.startsWith(`${path}/`));
}

async function refreshTokens(refreshToken) {
  try {
    const response = await fetch(`${API_URL}/api/auth/refresh`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ refresh_token: refreshToken }),
      cache: 'no-store',
    });
    return response.ok ? response.json() : null;
  } catch {
    return null;
  }
}

function toLogin(request) {
  const url = new URL('/login', request.url);
  const { pathname, search } = request.nextUrl;
  if (pathname !== '/' && pathname !== DEFAULT_NEXT) {
    url.searchParams.set('next', `${pathname}${search}`);
  }
  return proxyRedirect(`${url.pathname}${url.search}`, request);
}

export async function proxy(request) {
  const policy = contentSecurityPolicy(makeNonce());
  // Next.js reads the nonce from this request header and adds it to its own script tags.
  const headers = new Headers(request.headers);
  headers.set('content-security-policy', policy);
  const pass = () => NextResponse.next({ request: { headers } });
  return applySecurityHeaders(await route(request, pass), policy);
}

/** Decide what happens to one request; `pass` lets it through to the page. */
async function route(request, pass) {
  const { pathname } = request.nextUrl;

  if (pathname === '/' && !showPreviews()) {
    return proxyRedirect(DEFAULT_NEXT, request);
  }
  if (PUBLIC_PREFIXES.some((prefix) => pathname.startsWith(prefix))) {
    return pass();
  }
  if (!signInRequired()) {
    // A code may have been requested just before the setting changed or on a revision
    // that has not restarted yet. Let the code screen read its pending cookie; without
    // one it redirects safely through /login to the public overview.
    return pathname === '/login' ? proxyRedirect(DEFAULT_NEXT, request) : pass();
  }

  const access = request.cookies.get(ACCESS_COOKIE)?.value;
  const refresh = request.cookies.get(REFRESH_COOKIE)?.value;
  const accessValid = Boolean(access) && secondsLeft(access) > REFRESH_MARGIN_SECONDS;

  if (accessValid) {
    return isSignInPage(pathname) ? proxyRedirect(DEFAULT_NEXT, request) : pass();
  }
  if (refresh) {
    const tokens = await refreshTokens(refresh);
    if (tokens) {
      const response = isSignInPage(pathname)
        ? proxyRedirect(DEFAULT_NEXT, request)
        : pass();
      setTokens(response, request, tokens);
      return response;
    }
  }
  if (isSignInPage(pathname)) {
    return pass();
  }
  const response = toLogin(request);
  if (access || refresh) {
    clearSession(response); // expired or revoked: start clean
  }
  return response;
}

export const config = {
  // Every page and route except Next.js assets and static files.
  matcher: ['/((?!_next/static|_next/image|img/|favicon.ico).*)'],
};

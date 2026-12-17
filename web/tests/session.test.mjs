import assert from 'node:assert/strict';
import test from 'node:test';
import { NextResponse } from 'next/server.js';
import {
  ACCESS_COOKIE,
  RECOVERY_COOKIE,
  RECOVERY_PATH,
  REFRESH_COOKIE,
  STEP_COOKIE,
  formCode,
  isSecure,
  readRecoveryCodes,
  readStep,
  setRecoveryCodes,
  setTokens,
  signInResponse,
} from '../src/lib/session.js';

const TOKENS = { access_token: 'a.b.c', expires_in: 900, refresh_token: 'r', refresh_expires_in: 86400 };

function signedIn(proto) {
  const request = new Request('http://web:8080/auth/email/verify', {
    headers: { host: 'ihub.example', 'x-forwarded-proto': proto },
  });
  const response = NextResponse.redirect('https://ihub.example/overview', 303);
  setTokens(response, request, TOKENS);
  return { request, cookies: response.headers.getSetCookie() };
}

test('over HTTPS (Nginx says so) the sign-in cookies are Secure, HttpOnly and SameSite=Lax', () => {
  const { request, cookies } = signedIn('https');
  assert.equal(isSecure(request), true);
  for (const name of [ACCESS_COOKIE, REFRESH_COOKIE]) {
    const cookie = cookies.find((value) => value.startsWith(`${name}=`));
    assert.ok(cookie, `${name} was not set`);
    assert.match(cookie, /; Secure/i);
    assert.match(cookie, /; HttpOnly/i);
    assert.match(cookie, /; SameSite=lax/i);
    assert.match(cookie, /; Path=\//i);
  }
});

test('over plain HTTP (before a certificate) the cookies still work, without Secure', () => {
  const { request, cookies } = signedIn('http');
  assert.equal(isSecure(request), false);
  assert.equal(cookies.length, 2);
  for (const cookie of cookies) {
    assert.doesNotMatch(cookie, /; Secure/i);
    assert.match(cookie, /; HttpOnly/i);
  }
});

const REQUEST = () => new Request('https://ihub.example/auth/email/verify', { headers: { host: 'ihub.example' } });
const redirectTo = (path) => NextResponse.redirect(new URL(path, 'https://ihub.example'), 303);
const cookieValue = (cookies, name) => decodeURIComponent(cookies.find((c) => c.startsWith(`${name}=`))?.split(';')[0].slice(name.length + 1) ?? '');

test('a sign-in that needs the app code sets only a short-lived step ticket, never tokens', () => {
  const response = signInResponse(REQUEST(), { second_step_required: true, ticket: 't.k.n', expires_in: 300, next: '/admin/users' }, redirectTo);
  const cookies = response.headers.getSetCookie();
  assert.equal(new URL(response.headers.get('location')).pathname, '/verify-app-code');
  assert.ok(!cookies.some((c) => c.startsWith(`${ACCESS_COOKIE}=`) || c.startsWith(`${REFRESH_COOKIE}=`)));
  assert.match(cookies.find((c) => c.startsWith(`${STEP_COOKIE}=`)), /Max-Age=300; .*HttpOnly/i);
  assert.deepEqual(readStep(cookieValue(cookies, STEP_COOKIE)), { ticket: 't.k.n', next: '/admin/users' });
});

test('a sign-in without two-step sets the tokens and goes to a safe next page', () => {
  const response = signInResponse(REQUEST(), { ...TOKENS, next: 'https://evil.example/' }, redirectTo);
  assert.equal(new URL(response.headers.get('location')).origin, 'https://ihub.example');
  assert.ok(response.headers.getSetCookie().some((c) => c.startsWith(`${ACCESS_COOKIE}=`)));
});

test('a tampered or foreign step cookie is ignored, and its next page is made safe', () => {
  assert.equal(readStep('not json'), null);
  assert.equal(readStep(JSON.stringify({ ticket: 42 })), null);
  assert.equal(readStep(undefined), null);
  assert.notEqual(readStep(JSON.stringify({ ticket: 't', next: '//evil.example' })).next, '//evil.example');
});

test('recovery codes live two minutes, only on their own page, and bad values read as none', () => {
  const response = redirectTo(RECOVERY_PATH);
  setRecoveryCodes(response, REQUEST(), ['aaaaa-bbbbb', 'ccccc-ddddd']);
  const cookies = response.headers.getSetCookie();
  const cookie = cookies.find((c) => c.startsWith(`${RECOVERY_COOKIE}=`));
  assert.ok(cookie.includes(`Path=${RECOVERY_PATH}`));
  assert.match(cookie, /Max-Age=120/i);
  assert.match(cookie, /HttpOnly/i);
  assert.deepEqual(readRecoveryCodes(cookieValue(cookies, RECOVERY_COOKIE)), ['aaaaa-bbbbb', 'ccccc-ddddd']);
  assert.deepEqual(readRecoveryCodes('{"a":1}'), []);
  assert.deepEqual(readRecoveryCodes('[1,2]'), []);
  assert.deepEqual(readRecoveryCodes(undefined), []);
});

test('a code comes from one field, or from the six boxes in order', () => {
  const boxes = new FormData();
  ['1', '2', '3', '4', '5', '6'].forEach((digit, i) => boxes.set(`code-${i + 1}`, digit));
  assert.equal(formCode(boxes), '123456');
  const single = new FormData();
  single.set('code', '  abcde-fghij ');
  assert.equal(formCode(single), 'abcde-fghij');
  assert.equal(formCode(new FormData()), '');
});

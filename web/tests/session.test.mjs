import assert from 'node:assert/strict';
import test from 'node:test';
import { NextResponse } from 'next/server.js';
import { ACCESS_COOKIE, REFRESH_COOKIE, isSecure, setTokens } from '../src/lib/session.js';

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

import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import test from 'node:test';
import { NextResponse } from 'next/server.js';
import { showPreviews } from '../src/lib/previews.js';
import {
  STATIC_HEADERS,
  applySecurityHeaders,
  contentSecurityPolicy,
  makeNonce,
} from '../src/lib/security-headers.js';
import { safeNext, sameOrigin } from '../src/lib/session.js';

const APP = new URL('../src/app/', import.meta.url).pathname;

function withEnv(values, run) {
  const saved = Object.fromEntries(Object.keys(values).map((key) => [key, process.env[key]]));
  try {
    for (const [key, value] of Object.entries(values)) {
      if (value === undefined) delete process.env[key];
      else process.env[key] = value;
    }
    return run();
  } finally {
    for (const [key, value] of Object.entries(saved)) {
      if (value === undefined) delete process.env[key];
      else process.env[key] = value;
    }
  }
}

function filesNamed(dir, name) {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const path = join(dir, entry.name);
    if (entry.isDirectory()) return filesNamed(path, name);
    return entry.name === name ? [path] : [];
  });
}

// --- Content-Security-Policy ------------------------------------------------------------

test('each response gets a fresh 128-bit nonce', () => {
  const nonces = new Set(Array.from({ length: 50 }, makeNonce));
  assert.equal(nonces.size, 50);
  for (const nonce of nonces) {
    assert.match(nonce, /^[A-Za-z0-9+/]{22}==$/);
    assert.equal(Buffer.from(nonce, 'base64').length, 16);
  }
});

test('the production policy allows only nonce scripts and forbids framing, plugins and <base>', () => {
  const policy = contentSecurityPolicy('abc', false);
  const directives = Object.fromEntries(
    policy.split('; ').map((part) => [part.split(' ')[0], part.split(' ').slice(1).join(' ')]),
  );
  assert.equal(directives['default-src'], `'self'`);
  assert.equal(directives['script-src'], `'self' 'nonce-abc' 'strict-dynamic'`);
  assert.equal(directives['frame-ancestors'], `'none'`);
  assert.equal(directives['object-src'], `'none'`);
  assert.equal(directives['base-uri'], `'none'`);
  assert.equal(directives['form-action'], `'self'`);
  assert.equal(directives['connect-src'], `'self'`);
  assert.doesNotMatch(policy, /unsafe-eval/);
  assert.doesNotMatch(directives['script-src'], /unsafe-inline/);
});

test('only development allows eval and the reload socket', () => {
  const policy = contentSecurityPolicy('abc', true);
  assert.match(policy, /script-src [^;]*'unsafe-eval'/);
  assert.match(policy, /connect-src 'self' ws:/);
});

test('the policy follows NODE_ENV when no mode is given', () => {
  withEnv({ NODE_ENV: 'production' }, () => {
    assert.doesNotMatch(contentSecurityPolicy('n'), /unsafe-eval/);
  });
  withEnv({ NODE_ENV: 'development' }, () => {
    assert.match(contentSecurityPolicy('n'), /unsafe-eval/);
  });
});

test('every response carries the policy and the fixed security headers', () => {
  const response = applySecurityHeaders(NextResponse.next(), 'default-src x');
  assert.equal(response.headers.get('content-security-policy'), 'default-src x');
  for (const [name, value] of Object.entries(STATIC_HEADERS)) {
    assert.equal(response.headers.get(name), value);
  }
  assert.equal(response.headers.get('x-frame-options'), 'DENY');
  assert.equal(response.headers.get('cross-origin-opener-policy'), 'same-origin');
});

test('the proxy puts the nonce on the request (for Next) and the headers on every response', () => {
  const source = readFileSync(join(APP, '..', 'proxy.js'), 'utf8');
  assert.match(source, /headers\.set\('content-security-policy', policy\)/);
  assert.match(source, /applySecurityHeaders\(await route\(request, pass\), policy\)/);
  const routeBody = source.slice(source.indexOf('async function route('));
  assert.doesNotMatch(routeBody, /NextResponse\.next\(/, 'every pass-through must keep the nonce header');
});

// --- Cross-site request forgery -----------------------------------------------------------

function post(headers) {
  return new Request('http://web:8080/auth/email', { method: 'POST', headers: { host: 'ihub.example', ...headers } });
}

const CSRF_CASES = [
  ['same-origin Origin', { origin: 'https://ihub.example' }, true],
  ['same-origin Origin and Sec-Fetch-Site', { origin: 'https://ihub.example', 'sec-fetch-site': 'same-origin' }, true],
  ['Referer only, same host', { referer: 'https://ihub.example/login?next=%2F' }, true],
  ['forwarded host matches', { origin: 'https://public.example', 'x-forwarded-host': 'public.example' }, true],
  ['no Origin and no Referer', {}, false],
  ['another site', { origin: 'https://evil.example' }, false],
  ['a look-alike host', { origin: 'https://ihub.example.evil.example' }, false],
  ['a sibling subdomain', { origin: 'https://www.ihub.example' }, false],
  ['Origin null (sandboxed frame)', { origin: 'null' }, false],
  ['garbled Origin', { origin: 'not a url' }, false],
  ['Referer from another site', { referer: 'https://evil.example/ihub.example' }, false],
  ['same Origin but Sec-Fetch-Site cross-site', { origin: 'https://ihub.example', 'sec-fetch-site': 'cross-site' }, false],
  ['same Origin but Sec-Fetch-Site same-site', { origin: 'https://ihub.example', 'sec-fetch-site': 'same-site' }, false],
  ['Sec-Fetch-Site none (typed or bookmarked)', { origin: 'https://ihub.example', 'sec-fetch-site': 'none' }, false],
  ['Origin port differs', { origin: 'https://ihub.example:8443' }, false],
];

for (const [name, headers, allowed] of CSRF_CASES) {
  test(`CSRF: ${name} is ${allowed ? 'allowed' : 'refused'}`, () => {
    assert.equal(sameOrigin(post(headers)), allowed);
  });
}

test('CSRF: a request with no Host is refused', () => {
  const request = { headers: new Headers({ origin: 'https://ihub.example' }) };
  assert.equal(sameOrigin(request), false);
});

test('every route handler that writes checks the origin first', () => {
  const routes = filesNamed(APP, 'route.js');
  assert.ok(routes.length >= 10, 'the route files were not found');
  const writers = routes.filter((path) =>
    /export async function (POST|PUT|PATCH|DELETE)\b/.test(readFileSync(path, 'utf8')),
  );
  assert.ok(writers.length >= 9, `only ${writers.length} writing routes found`);
  for (const path of writers) {
    const source = readFileSync(path, 'utf8');
    assert.match(source, /if \([^)]*!sameOrigin\(request\)\) \{\s*return forbiddenOrigin\(\);/, path);
  }
});

// --- Open redirects ------------------------------------------------------------------------

for (const value of [
  'https://evil.example',
  '//evil.example/x',
  '/\\evil.example',
  '\\\\evil.example',
  'javascript:alert(1)',
  '/ok\u0000x',
  '/ok\nLocation: https://evil.example',
  '',
  undefined,
  42,
]) {
  test(`safeNext refuses ${JSON.stringify(value)}`, () => {
    assert.equal(safeNext(value), '/overview');
  });
}

test('safeNext keeps a same-site path with its query', () => {
  assert.equal(safeNext('/publications?year=2024&type=article'), '/publications?year=2024&type=article');
});

// --- Design previews -------------------------------------------------------------------------

test('previews are hidden in production unless switched on, and shown in development unless off', () => {
  const cases = [
    ['production', undefined, false],
    ['production', 'false', false],
    ['production', 'yes', false],
    ['production', 'true', true],
    ['development', undefined, true],
    ['development', 'false', false],
  ];
  for (const [mode, flag, shown] of cases) {
    withEnv({ NODE_ENV: mode, IHUB_SHOW_PREVIEWS: flag }, () => {
      assert.equal(showPreviews(), shown, `${mode} with IHUB_SHOW_PREVIEWS=${flag}`);
    });
  }
});

test('every design preview page returns "not found" when previews are hidden', () => {
  const previews = [
    '(app)/overview/error-preview',
    '(app)/overview/loading-preview',
    '(app)/publications/no-matches',
    'foundations',
  ];
  for (const page of previews) {
    const source = readFileSync(join(APP, page, 'page.js'), 'utf8');
    assert.match(source, /if \(!showPreviews\(\)\) \{\s*notFound\(\);/, page);
  }
});

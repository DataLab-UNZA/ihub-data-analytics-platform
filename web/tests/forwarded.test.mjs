// Which X-Forwarded-For values the web server passes on to the API (ADR-030).
import assert from 'node:assert/strict';
import test from 'node:test';

import { forwardedFor } from '../src/lib/forwarded.js';

test('address chains from Nginx are passed on as they are', () => {
  assert.equal(forwardedFor('198.51.100.1'), '198.51.100.1');
  assert.equal(forwardedFor(' 6.6.6.6, 198.51.100.1 '), '6.6.6.6, 198.51.100.1');
  assert.equal(forwardedFor('[2001:db8::7]:443, 10.0.0.2'), '[2001:db8::7]:443, 10.0.0.2');
});

test('missing or malformed values are dropped', () => {
  for (const value of [undefined, null, '', '   ', 'evil.example', '1.2.3.4\r\nX-Injected: 1', 'a'.repeat(600)]) {
    assert.equal(forwardedFor(value), null, String(value));
  }
});

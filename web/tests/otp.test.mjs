import assert from 'node:assert/strict';
import test from 'node:test';
import { completeCode } from '../src/lib/otp.js';

test('a code is complete only when all six boxes hold a digit', () => {
  assert.equal(completeCode(['4', '8', '2', '9', '1', '3']), '482913');
  assert.equal(completeCode(['4', '8', '2', '9', '1', '']), null);
  assert.equal(completeCode(['4', '8', '2', '9', '1', 'x']), null);
  assert.equal(completeCode(['4', '8', '2', '9', '1']), null);
});

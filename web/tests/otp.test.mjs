import assert from 'node:assert/strict';
import test from 'node:test';
import { isComplete, shouldAutoSubmit } from '../src/lib/otp.js';

const full = ['1', '2', '3', '4', '5', '6'];

test('a code is complete only with six single digits', () => {
  assert.equal(isComplete(full), true);
  assert.equal(isComplete(['1', '2', '3', '4', '5', '']), false);
  assert.equal(isComplete(['1', '2', '3', '4', '5', 'x']), false);
  assert.equal(isComplete(full.slice(0, 5)), false);
});

test('the form is sent once the person has typed or pasted the last digit', () => {
  assert.equal(shouldAutoSubmit({ enabled: true, digits: full, typed: true, alreadySent: false }), true);
});

test('never twice for one code, never when switched off, never for a code the page filled in', () => {
  assert.equal(shouldAutoSubmit({ enabled: true, digits: full, typed: true, alreadySent: true }), false);
  assert.equal(shouldAutoSubmit({ enabled: false, digits: full, typed: true, alreadySent: false }), false);
  assert.equal(shouldAutoSubmit({ enabled: true, digits: full, typed: false, alreadySent: false }), false);
});

test('an unfinished code is not sent', () => {
  const five = ['1', '2', '3', '4', '5', ''];
  assert.equal(shouldAutoSubmit({ enabled: true, digits: five, typed: true, alreadySent: false }), false);
});

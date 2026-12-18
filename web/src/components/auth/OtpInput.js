'use client';

import { useEffect, useRef, useState } from 'react';
import { CODE_LENGTH as LENGTH, shouldAutoSubmit } from '@/lib/otp';

/**
 * Six single-digit inputs for a one-time code.
 * Supports auto-advance, backspace, arrow keys and pasting the whole code.
 * With `autoSubmit`, the form is sent as soon as the last digit is typed or pasted (lib/otp.js),
 * through requestSubmit, so the browser's checks and the form's own action still apply.
 *
 * @param {string} defaultValue Digits to prefill (design preview only; never sent by itself).
 * @param {boolean} autoSubmit Send the form once the code is complete.
 */
export default function OtpInput({ defaultValue = '', autoSubmit = false }) {
  const [digits, setDigits] = useState(() => Array.from({ length: LENGTH }, (_, i) => defaultValue[i] ?? ''));
  const refs = useRef([]);
  const fieldset = useRef(null);
  const typed = useRef(false);
  const sent = useRef(false);

  useEffect(() => {
    if (shouldAutoSubmit({ enabled: autoSubmit, digits, typed: typed.current, alreadySent: sent.current })) {
      sent.current = true;
      fieldset.current?.form?.requestSubmit();
    } else if (digits.some((digit) => !digit)) {
      sent.current = false; // a digit was cleared: the corrected code may be sent again
    }
  }, [autoSubmit, digits]);

  const focus = (index) => refs.current[Math.max(0, Math.min(LENGTH - 1, index))]?.focus();

  const update = (index, value) =>
    setDigits((current) => current.map((digit, i) => (i === index ? value : digit)));

  const handleChange = (index, event) => {
    const value = event.target.value.replace(/\D/g, '').slice(-1);
    typed.current = true;
    update(index, value);
    if (value) focus(index + 1);
  };

  const handleKeyDown = (index, event) => {
    if (event.key === 'Backspace' && !digits[index]) focus(index - 1);
    if (event.key === 'ArrowLeft') focus(index - 1);
    if (event.key === 'ArrowRight') focus(index + 1);
  };

  const handlePaste = (index, event) => {
    const pasted = event.clipboardData.getData('text').replace(/\D/g, '');
    if (!pasted) return;
    event.preventDefault();
    typed.current = true;
    setDigits((current) => current.map((digit, i) => (i >= index && pasted[i - index] ? pasted[i - index] : digit)));
    focus(index + pasted.length);
  };

  return (
    <fieldset className="otp" ref={fieldset}>
      <legend className="sr-only">6-digit verification code</legend>
      {digits.map((digit, index) => (
        <input
          className="otp__input"
          key={index}
          ref={(node) => {
            refs.current[index] = node;
          }}
          type="text"
          name={`code-${index + 1}`}
          inputMode="numeric"
          pattern="[0-9]"
          maxLength={1}
          autoComplete={index === 0 ? 'one-time-code' : 'off'}
          placeholder="–"
          aria-label={`Digit ${index + 1}`}
          value={digit}
          onChange={(event) => handleChange(index, event)}
          onKeyDown={(event) => handleKeyDown(index, event)}
          onPaste={(event) => handlePaste(index, event)}
          required
        />
      ))}
    </fieldset>
  );
}

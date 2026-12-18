/**
 * When a six-box code form sends itself: once the person has typed or pasted the last digit,
 * so they need not reach for the button. Only once per complete code (no repeat while the
 * page loads), never for digits filled in by the page itself (design previews), and again
 * after a digit is changed.
 */
export const CODE_LENGTH = 6;

/** True when every box holds one digit. */
export function isComplete(digits) {
  return digits.length === CODE_LENGTH && digits.every((digit) => /^\d$/.test(digit));
}

/** True when the form should be sent now. */
export function shouldAutoSubmit({ enabled, digits, typed, alreadySent }) {
  return Boolean(enabled && typed && !alreadySent && isComplete(digits));
}

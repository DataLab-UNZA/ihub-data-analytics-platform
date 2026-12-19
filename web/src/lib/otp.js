/** The length of a one-time sign-in code. */
export const CODE_LENGTH = 6;

/**
 * The whole code when every box holds a digit, otherwise null. The code input submits
 * its form once, by itself, when this first gives a code.
 */
export function completeCode(digits) {
  return digits.length === CODE_LENGTH && digits.every((digit) => /^\d$/.test(digit)) ? digits.join('') : null;
}

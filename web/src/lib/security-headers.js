/**
 * Security headers for every page, set by Next.js itself (ADR-028, M4), so a host without
 * Nginx in front (the Cloud Run standby) sends them too. On the VM, Nginx hides the four
 * headers it also sets (app.inc) and sends its own copy, so none is sent twice.
 *
 * Content-Security-Policy: scripts run only with this request's nonce, or when loaded by a
 * script that had it ('strict-dynamic'); Next.js adds the nonce to its own script tags when
 * it finds it in the request's Content-Security-Policy header. Styles allow 'unsafe-inline'
 * because Ant Design writes its CSS-in-JS into <style> tags at run time; a style cannot run
 * code, so this keeps the protection against script injection (XSS).
 */

/** A fresh, unguessable nonce for one response (128 random bits, base64). */
export function makeNonce() {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  return btoa(String.fromCharCode(...bytes));
}

/** The Content-Security-Policy for a page; development adds what Next's dev server needs. */
export function contentSecurityPolicy(nonce, development = process.env.NODE_ENV !== 'production') {
  const scripts = [`'self'`, `'nonce-${nonce}'`, `'strict-dynamic'`];
  if (development) {
    scripts.push(`'unsafe-eval'`); // React's development build rebuilds call stacks with eval
  }
  return [
    `default-src 'self'`,
    `script-src ${scripts.join(' ')}`,
    `style-src 'self' 'unsafe-inline'`,
    `img-src 'self' data: blob:`,
    `font-src 'self' data:`,
    `connect-src 'self'${development ? ' ws:' : ''}`,
    `frame-ancestors 'none'`,
    `frame-src 'none'`,
    `object-src 'none'`,
    `base-uri 'none'`,
    `form-action 'self'`,
  ].join('; ');
}

/** Headers that are the same on every response; Nginx sends the first four on the VM. */
export const STATIC_HEADERS = Object.freeze({
  'X-Content-Type-Options': 'nosniff',
  'X-Frame-Options': 'DENY',
  'Referrer-Policy': 'strict-origin-when-cross-origin',
  'Permissions-Policy': 'camera=(), microphone=(), geolocation=()',
  'Cross-Origin-Opener-Policy': 'same-origin',
  'Cross-Origin-Resource-Policy': 'same-origin',
});

/** Put the policy and the fixed headers on a response; returns the response. */
export function applySecurityHeaders(response, policy) {
  response.headers.set('Content-Security-Policy', policy);
  for (const [name, value] of Object.entries(STATIC_HEADERS)) {
    response.headers.set(name, value);
  }
  return response;
}

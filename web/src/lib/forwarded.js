/**
 * The client address chain to pass on to the API (ADR-030).
 *
 * Nginx (or Cloud Run's front end) puts the browser's address in X-Forwarded-For. The web
 * server passes that header on unchanged, so the API can limit each client separately; the
 * API decides which entries to believe. Anything that is not a plain list of IPv4 or IPv6
 * addresses (with ports) is dropped rather than forwarded.
 */
const ADDRESS_LIST = /^[0-9A-Fa-f:.,[\] ]{1,512}$/;

/** The header value to forward, or null when there is none or it is malformed. */
export function forwardedFor(value) {
  const text = typeof value === 'string' ? value.trim() : '';
  return text && ADDRESS_LIST.test(text) ? text : null;
}

/**
 * Design previews (the screen index at "/", Foundations and the state previews) are for
 * the team, not for visitors: they are hidden in production unless IHUB_SHOW_PREVIEWS=true,
 * and shown in development unless it is "false".
 */

/** True when design previews may be shown. */
export function showPreviews() {
  const flag = process.env.IHUB_SHOW_PREVIEWS;
  return flag === undefined ? process.env.NODE_ENV !== 'production' : flag === 'true';
}

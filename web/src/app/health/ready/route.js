// Cloud Run's front end intercepts /healthz, so its deploy checks this path instead (ADR-038).
export const dynamic = 'force-dynamic';
export { GET } from '../../healthz/route';

/** Empty base URL = same origin; the dev server and the production proxy both route /api and /ws. */
export const apiBaseUrl: string = (import.meta.env.VITE_API_BASE_URL ?? '').replace(/\/$/, '');

/** WebSocket URL for a path such as `/ws?matchId=demo`, on the same host as the API. */
export function socketUrl(path: string): string {
  const base = apiBaseUrl || window.location.origin;
  return `${base.replace(/^http/, 'ws')}${path}`;
}

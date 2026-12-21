/** Empty base URL = same origin; the dev server and the production proxy both route /api and /ws. */
export const apiBaseUrl: string = (import.meta.env.VITE_API_BASE_URL ?? '').replace(/\/$/, '');

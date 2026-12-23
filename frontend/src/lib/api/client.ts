import { apiBaseUrl } from '@/lib/config';

/** Error body shared by every non-2xx API response. */
interface ErrorBody {
  detail?: string;
  code?: string;
}

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly data: unknown;
  readonly retryAfterSeconds: number | null;

  constructor(
    status: number,
    code: string,
    detail: string,
    data?: unknown,
    retryAfterSeconds: number | null = null,
  ) {
    super(detail);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
    this.data = data;
    this.retryAfterSeconds = retryAfterSeconds;
  }

  /** True when no HTTP response was received at all (offline, refused, timed out). */
  get isNetworkError(): boolean {
    return this.status === 0;
  }
}

function parseRetryAfter(header: string | null): number | null {
  if (!header) return null;
  const trimmed = header.trim();
  if (!/^\d+$/.test(trimmed)) return null;
  const seconds = Number(trimmed);
  return Number.isFinite(seconds) && seconds > 0 ? seconds : null;
}

const REQUEST_TIMEOUT_MS = 5000;

/** Codes meaning the bearer token itself was refused; the stored session must be dropped. */
const DEAD_TOKEN_CODES = new Set(['TOKEN_INVALID', 'TOKEN_EXPIRED', 'ACCOUNT_DISABLED']);

type UnauthorizedHandler = () => void;
let onUnauthorized: UnauthorizedHandler | null = null;

/** Registers the callback that clears the stored session when the server refuses our token. */
export function setUnauthorizedHandler(handler: UnauthorizedHandler | null): void {
  onUnauthorized = handler;
}

interface RequestOptions {
  method?: 'GET' | 'POST';
  body?: unknown;
  /** Sent as `Authorization: Bearer` to the API origin only. */
  token?: string | null;
  signal?: AbortSignal;
}

/** Only same-API paths are allowed, so a token can never be sent to another origin. */
function apiUrl(path: string): string {
  if (!path.startsWith('/') || path.startsWith('//') || path.includes('\\')) {
    throw new Error(`API paths must be absolute-path references, got: ${path}`);
  }
  return `${apiBaseUrl}${path}`;
}

/** Request a JSON resource. Non-2xx responses and network failures both surface as ApiError. */
export async function apiRequest<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const { method = 'GET', body, token, signal } = options;
  const url = apiUrl(path);
  const headers: Record<string, string> = { Accept: 'application/json' };
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  if (token) headers.Authorization = `Bearer ${token}`;

  const timeout = AbortSignal.timeout(REQUEST_TIMEOUT_MS);
  let response: Response;
  try {
    response = await fetch(url, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
      credentials: 'omit',
      signal: signal ? AbortSignal.any([signal, timeout]) : timeout,
    });
  } catch {
    throw new ApiError(0, 'NETWORK_ERROR', 'Could not reach the server');
  }

  if (!response.ok) {
    const errorBody = (await response.json().catch(() => ({}))) as ErrorBody;
    const code = errorBody.code ?? 'HTTP_ERROR';
    if (token && response.status === 401 && DEAD_TOKEN_CODES.has(code)) onUnauthorized?.();
    throw new ApiError(
      response.status,
      code,
      errorBody.detail ?? `Request failed (${response.status})`,
      errorBody,
      parseRetryAfter(response.headers.get('retry-after')),
    );
  }
  return (await response.json()) as T;
}

/** GET a JSON resource. */
export function apiGet<T>(path: string, signal?: AbortSignal): Promise<T> {
  return apiRequest<T>(path, { signal });
}

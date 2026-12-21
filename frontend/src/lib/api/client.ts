import { apiBaseUrl } from '@/lib/config';

/** Error body shared by every non-2xx API response. */
interface ErrorBody {
  detail?: string;
  code?: string;
}

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;

  constructor(status: number, code: string, detail: string) {
    super(detail);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
  }

  /** True when no HTTP response was received at all (offline, refused, timed out). */
  get isNetworkError(): boolean {
    return this.status === 0;
  }
}

const REQUEST_TIMEOUT_MS = 5000;

/** GET a JSON resource. Non-2xx responses and network failures both surface as ApiError. */
export async function apiGet<T>(path: string, signal?: AbortSignal): Promise<T> {
  const timeout = AbortSignal.timeout(REQUEST_TIMEOUT_MS);
  let response: Response;
  try {
    response = await fetch(`${apiBaseUrl}${path}`, {
      headers: { Accept: 'application/json' },
      signal: signal ? AbortSignal.any([signal, timeout]) : timeout,
    });
  } catch {
    throw new ApiError(0, 'NETWORK_ERROR', 'Could not reach the server');
  }

  if (!response.ok) {
    const body = (await response.json().catch(() => ({}))) as ErrorBody;
    throw new ApiError(
      response.status,
      body.code ?? 'HTTP_ERROR',
      body.detail ?? `Request failed (${response.status})`,
    );
  }
  return (await response.json()) as T;
}

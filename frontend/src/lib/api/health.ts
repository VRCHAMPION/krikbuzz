import { ApiError, apiGet } from './client';

export interface HealthResponse {
  status: 'ok';
}

export interface ReadyResponse {
  ready: boolean;
}

/** Liveness: GET /api/health, the organizer contract. */
export function getHealth(signal?: AbortSignal): Promise<HealthResponse> {
  return apiGet<HealthResponse>('/api/health', signal);
}

/** Readiness: 503 is a normal "not ready" answer, not an error. */
export async function getReady(signal?: AbortSignal): Promise<ReadyResponse> {
  try {
    return await apiGet<ReadyResponse>('/api/ready', signal);
  } catch (error) {
    if (error instanceof ApiError && error.status === 503) return { ready: false };
    throw error;
  }
}

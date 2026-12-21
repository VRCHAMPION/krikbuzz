import { useQueries } from '@tanstack/react-query';
import { getHealth, getReady } from '@/lib/api/health';

/**
 * checking      first request still in flight
 * connected     liveness and readiness both OK
 * degraded      the API answers but reports it is not ready (for example, no database)
 * disconnected  the API cannot be reached
 */
export type BackendState = 'checking' | 'connected' | 'degraded' | 'disconnected';

export function useBackendStatus() {
  const [health, ready] = useQueries({
    queries: [
      { queryKey: ['health'], queryFn: ({ signal }) => getHealth(signal), retry: false },
      { queryKey: ['ready'], queryFn: ({ signal }) => getReady(signal), retry: false },
    ],
  });

  let state: BackendState;
  if (health.isError) state = 'disconnected';
  else if (health.isPending) state = 'checking';
  else if (ready.data?.ready === true) state = 'connected';
  else state = 'degraded';

  return {
    state,
    health,
    ready,
    isFetching: health.isFetching || ready.isFetching,
    retry: () => Promise.all([health.refetch(), ready.refetch()]),
  };
}

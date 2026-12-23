import { AuthPanel } from '@/features/auth/AuthPanel';
import { MatchCentre } from '@/features/predictions/MatchCentre';
import { useBackendStatus, type BackendState } from './useBackendStatus';

const LABELS: Record<BackendState, { text: string; className: string }> = {
  checking: { text: 'Checking backend…', className: 'text-muted' },
  connected: { text: 'Connected', className: 'text-ok' },
  degraded: { text: 'Backend reachable, but not ready', className: 'text-warn' },
  disconnected: { text: 'Disconnected', className: 'text-bad' },
};

/** Development status screen: shows the real result of the backend health checks. */
export function StatusPage() {
  const { state, health, ready, isFetching, retry } = useBackendStatus();
  const label = LABELS[state];
  const canRetry = state === 'disconnected' || state === 'degraded';

  return (
    <section aria-labelledby="page-title" className="mx-auto max-w-xl px-4 py-10">
      <h1 id="page-title" className="text-3xl font-bold tracking-tight">
        Krikbuzz Live
      </h1>
      <p className="mt-2 text-muted">
        Development build. The match centre arrives in a later phase.
      </p>

      <div className="mt-8 rounded-lg border border-line bg-surface p-4">
        <p role="status" className={`text-lg font-semibold ${label.className}`}>
          {label.text}
        </p>

        <dl className="mt-4 space-y-3 text-sm">
          <div>
            <dt className="text-muted">Health check (GET /api/health)</dt>
            <dd className="mt-1 font-mono">
              {health.isError
                ? `Failed: ${health.error.message}`
                : health.data
                  ? JSON.stringify(health.data)
                  : 'Waiting…'}
            </dd>
          </div>
          <div>
            <dt className="text-muted">Readiness (GET /api/ready)</dt>
            <dd className="mt-1 font-mono">
              {ready.isError
                ? `Failed: ${ready.error.message}`
                : ready.data
                  ? JSON.stringify(ready.data)
                  : 'Waiting…'}
            </dd>
          </div>
        </dl>

        {canRetry && (
          <button
            type="button"
            onClick={() => void retry()}
            disabled={isFetching}
            className="mt-5 min-h-11 rounded-md bg-accent px-4 font-semibold text-[#1a1200] disabled:opacity-60"
          >
            {isFetching ? 'Retrying…' : 'Retry connection'}
          </button>
        )}
      </div>

      <MatchCentre matchId="demo" />
      <AuthPanel />
    </section>
  );
}

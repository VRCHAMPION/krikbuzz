import { Link } from 'react-router';
import { useBackendStatus, type BackendState } from './useBackendStatus';

const LABELS: Record<BackendState, { text: string; className: string }> = {
  checking: { text: 'Checking backend…', className: 'text-muted' },
  connected: { text: 'Connected', className: 'text-ok' },
  degraded: { text: 'Backend reachable, but not ready', className: 'text-warn' },
  disconnected: { text: 'Disconnected', className: 'text-bad' },
};

/** System diagnostics route (/status): live health and readiness endpoint checks. */
export function StatusPage() {
  const { state, health, ready, isFetching, retry } = useBackendStatus();
  const label = LABELS[state];
  const canRetry = state === 'disconnected' || state === 'degraded';

  return (
    <section aria-labelledby="page-title" className="mx-auto max-w-xl px-4 py-10">
      <div className="flex items-center justify-between gap-3">
        <div>
          <h1 id="page-title" className="text-2xl font-bold tracking-tight text-ink">
            System Diagnostics
          </h1>
          <p className="mt-1 text-sm text-ink-2">
            Real-time health and database readiness status for Krikbuzz Live.
          </p>
        </div>
        <Link
          to="/"
          className="shrink-0 rounded-lg border border-line-strong bg-surface px-3 py-1.5 text-xs font-semibold text-ink hover:bg-surface-2"
        >
          Live match
        </Link>
      </div>

      <div className="mt-6 rounded-xl border border-line bg-surface p-5">
        <p role="status" className={`text-lg font-semibold ${label.className}`}>
          {label.text}
        </p>

        <dl className="mt-4 space-y-3 text-sm">
          <div>
            <dt className="text-xs font-semibold tracking-wider text-muted uppercase">
              Health check (GET /api/health)
            </dt>
            <dd className="mt-1 rounded-lg bg-surface-2 px-3 py-2 font-mono text-xs text-ink">
              {health.isError
                ? `Failed: ${health.error.message}`
                : health.data
                  ? JSON.stringify(health.data)
                  : 'Waiting…'}
            </dd>
          </div>
          <div>
            <dt className="text-xs font-semibold tracking-wider text-muted uppercase">
              Readiness (GET /api/ready)
            </dt>
            <dd className="mt-1 rounded-lg bg-surface-2 px-3 py-2 font-mono text-xs text-ink">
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
            className="mt-5 min-h-11 rounded-lg bg-accent px-4 text-sm font-bold text-accent-ink disabled:opacity-60"
          >
            {isFetching ? 'Retrying…' : 'Retry connection'}
          </button>
        )}
      </div>
    </section>
  );
}

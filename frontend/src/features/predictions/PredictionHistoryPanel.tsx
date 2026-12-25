import { useState } from 'react';
import type { HistoryScope } from '@/lib/api/predictions';
import { useAuth } from '@/lib/auth/useAuth';
import { useMyPredictions } from './usePredictions';

interface PredictionHistoryPanelProps {
  matchId?: string;
}

const FILTERS: ReadonlyArray<{ value: HistoryScope; label: string }> = [
  { value: 'recent', label: 'Recent' },
  { value: 'pending', label: 'Pending' },
  { value: 'settled', label: 'Settled' },
  { value: 'void', label: 'Voided' },
];

export function PredictionHistoryPanel({ matchId = 'demo' }: PredictionHistoryPanelProps) {
  const { status } = useAuth();
  const [scope, setScope] = useState<HistoryScope>('recent');
  const query = useMyPredictions(matchId, scope, 50);

  if (status !== 'authenticated') {
    return null;
  }

  const stats = query.data?.stats;
  const predictions = query.data?.predictions ?? [];

  return (
    <section
      aria-labelledby="my-predictions-title"
      className="rounded-xl border border-line bg-surface p-4"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 id="my-predictions-title" className="text-lg font-semibold">
          My Predictions
        </h2>
        <span className="text-xs text-muted">Lifetime statistics</span>
      </div>

      {stats && (
        <dl className="mt-3 grid grid-cols-3 gap-2 text-xs tabular-nums sm:grid-cols-4">
          <div className="rounded bg-bg p-2">
            <dt className="text-muted">Lifetime Pts</dt>
            <dd className="text-base font-bold">{stats.points}</dd>
          </div>
          <div className="rounded bg-bg p-2">
            <dt className="text-muted">Rank</dt>
            <dd className="text-base font-bold">{stats.rank ? `#${stats.rank}` : '–'}</dd>
          </div>
          <div className="rounded bg-bg p-2">
            <dt className="text-muted">Accuracy</dt>
            <dd className="text-base font-bold">{stats.accuracy}%</dd>
          </div>
          <div className="rounded bg-bg p-2">
            <dt className="text-muted">Streak / Best</dt>
            <dd className="text-base font-bold">
              {stats.currentStreak} / {stats.longestStreak}
            </dd>
          </div>
          <div className="rounded bg-bg p-2">
            <dt className="text-muted">Submitted</dt>
            <dd className="font-semibold">{stats.submitted}</dd>
          </div>
          <div className="rounded bg-bg p-2">
            <dt className="text-muted">Settled</dt>
            <dd className="font-semibold">{stats.settled}</dd>
          </div>
          <div className="rounded bg-bg p-2">
            <dt className="text-muted">Exact / Adj / Miss</dt>
            <dd className="font-semibold">
              {stats.exact} / {stats.adjacent} / {stats.incorrect}
            </dd>
          </div>
          <div className="rounded bg-bg p-2">
            <dt className="text-muted">Pending / Void</dt>
            <dd className="font-semibold">
              {stats.pending} / {stats.void}
            </dd>
          </div>
        </dl>
      )}

      <div
        role="tablist"
        aria-label="Prediction history filter"
        className="mt-4 flex flex-wrap gap-1"
      >
        {FILTERS.map((f) => (
          <button
            key={f.value}
            type="button"
            role="tab"
            aria-selected={scope === f.value}
            onClick={() => setScope(f.value)}
            className={`min-h-8 rounded-lg border px-2.5 text-xs font-bold transition ${
              scope === f.value
                ? 'border-predict bg-predict text-predict-ink'
                : 'border-line bg-surface-2 text-ink-2 hover:text-ink'
            }`}
          >
            {f.label}
          </button>
        ))}
      </div>

      {query.isLoading && <p className="mt-3 text-sm text-muted">Loading prediction history…</p>}
      {query.isError && (
        <p role="alert" className="mt-3 text-sm text-bad">
          Could not load your predictions.
        </p>
      )}
      {!query.isLoading && !query.isError && predictions.length === 0 && (
        <p className="mt-3 text-sm text-muted">No predictions found for this filter.</p>
      )}

      {!query.isLoading && !query.isError && predictions.length > 0 && (
        <ul className="mt-3 divide-y divide-line/60 text-sm">
          {predictions.map((p) => (
            <li key={p.id} className="flex flex-wrap items-center justify-between gap-2 py-2">
              <div>
                <p className="font-medium">
                  Match {p.cycle} · Inn {p.innings} Over {p.over} · Pick <strong>{p.bucket}</strong>
                </p>
                <p className="text-xs text-muted">
                  {p.status === 'settled'
                    ? `Actual: ${p.actualRuns} runs (${p.actualBucket})${p.truncated ? ' · truncated' : ''}`
                    : p.status === 'void'
                      ? `Voided (${p.voidReason === 'cycle_abandoned' ? 'match abandoned' : 'innings ended'})`
                      : 'Pending settlement'}
                </p>
              </div>
              <span
                className={`text-xs font-semibold tabular-nums ${
                  p.status === 'settled'
                    ? p.points === 10
                      ? 'text-ok'
                      : p.points === 3
                        ? 'text-accent'
                        : 'text-bad'
                    : 'text-muted'
                }`}
              >
                {p.status === 'settled' ? `+${p.points ?? 0} pts` : p.status.toUpperCase()}
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

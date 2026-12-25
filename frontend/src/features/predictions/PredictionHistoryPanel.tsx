import { useState } from 'react';
import { IconChevron, IconChevronUp } from '@/components/Icons';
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
  { value: 'void', label: 'Cancelled' },
];

export function PredictionHistoryPanel({ matchId = 'demo' }: PredictionHistoryPanelProps) {
  const { status } = useAuth();
  const [scope, setScope] = useState<HistoryScope>('recent');
  const [showMoreStats, setShowMoreStats] = useState(false);
  const query = useMyPredictions(matchId, scope, 50);

  if (status !== 'authenticated') {
    return null;
  }

  const stats = query.data?.stats;
  const predictions = query.data?.predictions ?? [];

  return (
    <section aria-labelledby="my-predictions-title" className="ed-card p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 id="my-predictions-title" className="text-sm font-bold tracking-tight text-ink">
          My Predictions
        </h2>
        <span className="text-xs text-muted">Lifetime totals</span>
      </div>

      {stats && (
        <div className="mt-3">
          {/* Primary balanced 2×2 / 4-col summary */}
          <dl className="grid grid-cols-2 gap-2 text-xs tabular-nums sm:grid-cols-4">
            <div className="rounded-xl bg-surface-2 px-3 py-2">
              <dt className="text-[11px] font-medium text-muted">Points</dt>
              <dd className="font-display text-2xl font-extrabold leading-tight text-ink">
                {stats.points}
              </dd>
            </div>
            <div className="rounded-xl bg-surface-2 px-3 py-2">
              <dt className="text-[11px] font-medium text-muted">Rank</dt>
              <dd className="font-display text-2xl font-extrabold leading-tight text-ink">
                {stats.rank ? `#${stats.rank}` : '–'}
              </dd>
            </div>
            <div className="rounded-xl bg-surface-2 px-3 py-2">
              <dt className="text-[11px] font-medium text-muted">Accuracy</dt>
              <dd className="font-display text-2xl font-extrabold leading-tight text-accent">
                {stats.accuracy}%
              </dd>
            </div>
            <div className="rounded-xl bg-surface-2 px-3 py-2">
              <dt className="text-[11px] font-medium text-muted">Streak</dt>
              <dd className="font-display text-2xl font-extrabold leading-tight text-ink">
                {stats.currentStreak}
                <span className="ml-1 font-sans text-[11px] font-normal text-muted">
                  (best {stats.longestStreak})
                </span>
              </dd>
            </div>
          </dl>

          <button
            type="button"
            aria-expanded={showMoreStats}
            onClick={() => setShowMoreStats((v) => !v)}
            className="mt-2 inline-flex items-center gap-1 text-xs font-semibold text-accent hover:underline"
          >
            {showMoreStats ? 'Hide breakdown' : 'More stats'}
            {showMoreStats ? <IconChevronUp /> : <IconChevron />}
          </button>

          {showMoreStats && (
            <dl className="mt-2 grid grid-cols-2 gap-2 text-xs tabular-nums sm:grid-cols-4">
              <div className="rounded-lg border border-line px-2.5 py-1.5">
                <dt className="text-[11px] text-muted">Submitted</dt>
                <dd className="font-bold text-ink">{stats.submitted}</dd>
              </div>
              <div className="rounded-lg border border-line px-2.5 py-1.5">
                <dt className="text-[11px] text-muted">Settled</dt>
                <dd className="font-bold text-ink">{stats.settled}</dd>
              </div>
              <div className="rounded-lg border border-line px-2.5 py-1.5">
                <dt className="text-[11px] text-muted">Exact / Close / Miss</dt>
                <dd className="font-bold text-ink">
                  {stats.exact} / {stats.adjacent} / {stats.incorrect}
                </dd>
              </div>
              <div className="rounded-lg border border-line px-2.5 py-1.5">
                <dt className="text-[11px] text-muted">Pending / Void</dt>
                <dd className="font-bold text-ink">
                  {stats.pending} / {stats.void}
                </dd>
              </div>
            </dl>
          )}
        </div>
      )}

      <div
        role="tablist"
        aria-label="Prediction history filter"
        className="mt-3 flex flex-wrap gap-1 rounded-xl border border-line bg-surface-2 p-1"
      >
        {FILTERS.map((f) => (
          <button
            key={f.value}
            type="button"
            role="tab"
            aria-selected={scope === f.value}
            onClick={() => setScope(f.value)}
            className={`min-h-8 flex-1 rounded-lg px-2 text-xs font-bold transition ${
              scope === f.value ? 'bg-surface text-accent shadow-xs' : 'text-ink-2 hover:text-ink'
            }`}
          >
            {f.label}
          </button>
        ))}
      </div>

      {query.isLoading && <p className="mt-3 text-xs text-muted">Loading prediction history…</p>}
      {query.isError && (
        <p role="alert" className="mt-3 text-xs text-bad">
          Could not load your predictions.
        </p>
      )}
      {!query.isLoading && !query.isError && predictions.length === 0 && (
        <p className="mt-3 text-center text-xs text-muted">No predictions found for this filter.</p>
      )}

      {!query.isLoading && !query.isError && predictions.length > 0 && (
        <ul className="mt-3 space-y-2 text-xs">
          {predictions.map((p) => (
            <li
              key={p.id}
              className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-line bg-surface-2 px-3 py-2.5"
            >
              <div>
                <p className="font-semibold text-ink">
                  Match {p.cycle} · Inn {p.innings} Over {p.over} · Pick <strong>{p.bucket}</strong>
                </p>
                <p className="mt-0.5 text-[11px] text-muted">
                  {p.status === 'settled'
                    ? `Actual: ${p.actualRuns} runs (${p.actualBucket})${p.truncated ? ' · truncated' : ''}`
                    : p.status === 'void'
                      ? `Cancelled (${p.voidReason === 'cycle_abandoned' ? 'match abandoned' : 'innings ended'})`
                      : 'Waiting for the over to finish.'}
                </p>
              </div>
              <span
                className={`rounded-full px-2.5 py-0.5 text-[11px] font-extrabold tabular-nums ${
                  p.status === 'settled'
                    ? p.points === 10
                      ? 'bg-ok/15 text-ok'
                      : p.points === 3
                        ? 'bg-accent-soft text-accent'
                        : 'bg-bad/15 text-bad'
                    : 'bg-line/70 text-ink-2'
                }`}
              >
                {p.status === 'settled'
                  ? `+${p.points ?? 0} pts`
                  : p.status === 'void'
                    ? 'CANCELLED'
                    : 'PENDING'}
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

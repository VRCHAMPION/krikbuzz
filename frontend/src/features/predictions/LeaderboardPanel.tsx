import { useState } from 'react';
import { TrophyIllustration } from '@/components/Illustrations';
import type { LeaderboardScope } from '@/lib/api/predictions';
import { useAuth } from '@/lib/auth/useAuth';
import { useLeaderboard } from './usePredictions';

interface LeaderboardPanelProps {
  matchId?: string;
  onPredictClick?: () => void;
  previewLimit?: number;
  onViewAll?: () => void;
}

function initials(name: string): string {
  return name
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((p) => p[0]?.toUpperCase() ?? '')
    .join('');
}

export function LeaderboardPanel({
  matchId = 'demo',
  onPredictClick,
  previewLimit,
  onViewAll,
}: LeaderboardPanelProps) {
  const [scope, setScope] = useState<LeaderboardScope>('cycle');
  const { user } = useAuth();
  const query = useLeaderboard(matchId, scope, 50);

  const allEntries = query.data?.leaderboard ?? [];
  const isPreview = typeof previewLimit === 'number' && previewLimit > 0;
  const entries = isPreview ? allEntries.slice(0, previewLimit) : allEntries;
  const me = query.data?.me ?? null;
  const meInList = me !== null && entries.some((e) => e.userId === me.userId);
  const podium = !isPreview && entries.length >= 2 ? entries.slice(0, 3) : [];
  const hasTiesInPodium = podium.length >= 2 && podium[0]!.rank === podium[1]!.rank;

  return (
    <section aria-labelledby="leaderboard-title" className="ed-card p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 id="leaderboard-title" className="text-sm font-bold tracking-tight text-ink">
          Leaderboard
        </h2>
        <div
          role="tablist"
          aria-label="Leaderboard scope"
          className="inline-flex rounded-xl border border-line bg-surface-2 p-1"
        >
          {(
            [
              ['cycle', 'Current Match'],
              ['all', 'All Time'],
            ] as const
          ).map(([value, label]) => (
            <button
              key={value}
              type="button"
              role="tab"
              aria-selected={scope === value}
              onClick={() => setScope(value)}
              className={`min-h-7 rounded-lg px-2.5 text-[11px] font-bold transition ${
                scope === value ? 'bg-surface text-accent shadow-xs' : 'text-ink-2 hover:text-ink'
              }`}
            >
              {label}
            </button>
          ))}
        </div>
      </div>

      {query.isLoading && <p className="mt-4 text-center text-xs text-muted">Loading rankings…</p>}

      {query.isError && (
        <div role="alert" className="mt-4 flex items-center justify-between gap-2 text-xs text-bad">
          <span>Could not load leaderboard.</span>
          <button
            type="button"
            onClick={() => void query.refetch()}
            className="font-semibold underline"
          >
            Retry
          </button>
        </div>
      )}

      {!query.isLoading && !query.isError && entries.length === 0 && (
        <div className="flex flex-col items-center px-3 py-4 text-center">
          <TrophyIllustration className="h-11 w-11" />
          <p className="mt-2 text-sm font-bold text-ink">No rankings yet</p>
          <p className="mt-0.5 max-w-xs text-xs text-muted">
            {scope === 'cycle'
              ? 'Rankings update automatically once an over prediction settles.'
              : 'No settled predictions recorded yet.'}
          </p>
          {onPredictClick && !isPreview && (
            <button
              type="button"
              onClick={onPredictClick}
              className="mt-3 rounded-lg bg-accent px-3.5 py-2 text-xs font-bold text-accent-ink transition hover:brightness-105"
            >
              Predict next over
            </button>
          )}
        </div>
      )}

      {!query.isLoading && !query.isError && entries.length > 0 && (
        <>
          {/* Compact Top-3 Podium Highlight (when at least 2 distinct ranked fans exist) */}
          {podium.length >= 2 && !hasTiesInPodium && (
            <div className="mt-3 grid grid-cols-3 gap-2">
              {podium.map((entry) => {
                const isMe = user?.id === entry.userId;
                return (
                  <div
                    key={`pod-${entry.userId}`}
                    className={`flex flex-col items-center rounded-xl border px-2 py-2.5 text-center ${
                      entry.rank === 1
                        ? 'border-predict/40 bg-predict-bg/70'
                        : 'border-line bg-surface-2'
                    }`}
                  >
                    <span
                      className={`grid h-8 w-8 place-items-center rounded-full text-xs font-extrabold ${
                        entry.rank === 1 ? 'bg-hero text-lime' : 'bg-line text-ink'
                      }`}
                      aria-hidden="true"
                    >
                      {initials(entry.name)}
                    </span>
                    <p className="mt-1.5 max-w-full truncate text-[11px] font-bold text-ink">
                      {entry.name}
                      {isMe ? ' (You)' : ''}
                    </p>
                    <p className="font-display text-lg font-extrabold leading-tight text-ink tabular-nums">
                      {entry.points}
                      <span className="ml-0.5 font-sans text-[10px] font-medium text-muted">
                        pts
                      </span>
                    </p>
                    <span className="text-[10px] font-bold text-muted">#{entry.rank}</span>
                  </div>
                );
              })}
            </div>
          )}

          {/* Full ranked standings table (keeps shared-rank ties completely clear) */}
          <div className="mt-3 overflow-x-auto">
            <table className="w-full text-left text-xs tabular-nums">
              <caption className="sr-only">
                {scope === 'cycle' ? 'Current match rankings' : 'All-time rankings'}
              </caption>
              <thead className="border-b border-line text-[11px] font-bold tracking-wider text-muted uppercase">
                <tr>
                  <th scope="col" className="py-1.5 pr-2">
                    Rank
                  </th>
                  <th scope="col" className="py-1.5 pr-2">
                    Fan
                  </th>
                  <th scope="col" className="py-1.5 pr-2 text-right">
                    Pts
                  </th>
                  <th scope="col" className="py-1.5 pr-2 text-right">
                    Exact
                  </th>
                  <th scope="col" className="py-1.5 text-right">
                    Acc
                  </th>
                </tr>
              </thead>
              <tbody className="divide-y divide-line/60">
                {entries.map((entry) => {
                  const isMe = user?.id === entry.userId;
                  return (
                    <tr
                      key={entry.userId}
                      className={isMe ? 'bg-accent-soft/60 font-bold' : undefined}
                    >
                      <td className="py-2 pr-2">
                        <span
                          className={`inline-grid h-6 w-6 place-items-center rounded-md text-[11px] font-extrabold ${
                            entry.rank === 1
                              ? 'bg-predict-bg text-predict'
                              : entry.rank === 2
                                ? 'bg-line text-ink'
                                : entry.rank === 3
                                  ? 'bg-[#FFEDD5] text-[#9A3412]'
                                  : 'text-ink-2'
                          }`}
                        >
                          {entry.rank}
                        </span>
                      </td>
                      <td className="max-w-36 truncate py-2 pr-2 text-ink" title={entry.name}>
                        {entry.name}
                        {isMe ? ' (You)' : ''}
                      </td>
                      <td className="py-2 pr-2 text-right font-bold text-ink">{entry.points}</td>
                      <td className="py-2 pr-2 text-right text-ink-2">
                        {entry.exact}/{entry.settled}
                      </td>
                      <td className="py-2 text-right text-ink-2">{entry.accuracy}%</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </>
      )}

      {me && !meInList && (
        <p className="mt-3 rounded-xl border border-accent/30 bg-accent-soft px-3 py-2 text-xs text-ink">
          Your rank: <strong>#{me.rank}</strong> · {me.points} pts · {me.exact}/{me.settled} exact (
          {me.accuracy}%)
        </p>
      )}
      {isPreview && onViewAll && allEntries.length > entries.length && (
        <button
          type="button"
          onClick={onViewAll}
          className="mt-3 w-full rounded-lg border border-line-strong bg-surface-2 py-1.5 text-xs font-bold text-accent hover:border-accent"
        >
          View all {allEntries.length} ranked fans
        </button>
      )}
    </section>
  );
}

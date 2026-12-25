import { useState } from 'react';
import type { LeaderboardScope } from '@/lib/api/predictions';
import { useAuth } from '@/lib/auth/useAuth';
import { useLeaderboard } from './usePredictions';

interface LeaderboardPanelProps {
  matchId?: string;
}

export function LeaderboardPanel({ matchId = 'demo' }: LeaderboardPanelProps) {
  // Default frontend view is Current Match; backend API default remains scope=all.
  const [scope, setScope] = useState<LeaderboardScope>('cycle');
  const { user } = useAuth();
  const query = useLeaderboard(matchId, scope, 50);

  const entries = query.data?.leaderboard ?? [];
  const me = query.data?.me ?? null;
  const meInList = me !== null && entries.some((e) => e.userId === me.userId);

  return (
    <section
      aria-labelledby="leaderboard-title"
      className="rounded-xl border border-line bg-surface p-4"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 id="leaderboard-title" className="text-lg font-semibold">
          Leaderboard
        </h2>
        <div role="tablist" aria-label="Leaderboard scope" className="flex gap-1">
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
              className={`min-h-8 rounded-lg border px-2.5 text-xs font-bold transition ${
                scope === value
                  ? 'border-predict bg-predict text-predict-ink'
                  : 'border-line bg-surface-2 text-ink-2 hover:text-ink'
              }`}
            >
              {label}
            </button>
          ))}
        </div>
      </div>

      {query.isLoading && <p className="mt-3 text-sm text-muted">Loading rankings…</p>}

      {query.isError && (
        <div role="alert" className="mt-3 flex items-center justify-between gap-2 text-sm text-bad">
          <span>Could not load leaderboard.</span>
          <button type="button" onClick={() => void query.refetch()} className="underline">
            Retry
          </button>
        </div>
      )}

      {!query.isLoading && !query.isError && entries.length === 0 && (
        <p className="mt-3 text-sm text-muted">
          No settled predictions {scope === 'cycle' ? 'in this match yet' : 'yet'}. Predict the next
          over to appear on the leaderboard.
        </p>
      )}

      {!query.isLoading && !query.isError && entries.length > 0 && (
        <div className="mt-3 overflow-x-auto">
          <table className="w-full text-left text-sm tabular-nums">
            <caption className="sr-only">
              {scope === 'cycle' ? 'Current match rankings' : 'All-time rankings'}
            </caption>
            <thead className="border-b border-line text-xs text-muted">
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
                    className={isMe ? 'bg-predict/12 font-semibold' : undefined}
                  >
                    <td className="py-2 pr-2">
                      <span
                        className={`inline-grid h-6 w-6 place-items-center rounded text-xs font-bold ${
                          entry.rank === 1
                            ? 'bg-predict/25 text-predict'
                            : entry.rank === 2
                              ? 'bg-ink/15 text-ink'
                              : entry.rank === 3
                                ? 'bg-[#d97706]/25 text-[#f59e0b]'
                                : 'text-ink-2'
                        }`}
                      >
                        {entry.rank}
                      </span>
                    </td>
                    <td className="max-w-36 truncate py-1.5 pr-2" title={entry.name}>
                      {entry.name}
                      {isMe ? ' (You)' : ''}
                    </td>
                    <td className="py-1.5 pr-2 text-right font-semibold">{entry.points}</td>
                    <td className="py-1.5 pr-2 text-right">
                      {entry.exact}/{entry.settled}
                    </td>
                    <td className="py-1.5 text-right">{entry.accuracy}%</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      {me && !meInList && (
        <p className="mt-3 rounded-md border border-accent/40 bg-bg px-3 py-2 text-xs">
          Your rank: <strong>#{me.rank}</strong> · {me.points} pts · {me.exact}/{me.settled} exact (
          {me.accuracy}%)
        </p>
      )}
    </section>
  );
}

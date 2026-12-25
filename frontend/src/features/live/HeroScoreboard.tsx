import { TeamCrest, getTeamPalette } from '@/components/TeamCrest';
import type { LiveView } from '@/lib/live/liveState';
import type { Connection } from '@/lib/live/useLiveMatch';

const CONN_META: Record<Connection, { text: string; dot: string; tone: string; pulse: boolean }> = {
  connecting: { text: 'Connecting', dot: 'bg-muted', tone: 'text-ink-2', pulse: false },
  live: { text: 'Live', dot: 'bg-accent', tone: 'text-accent', pulse: true },
  reconnecting: { text: 'Reconnecting', dot: 'bg-warn', tone: 'text-warn', pulse: true },
  stale: { text: 'Catching up', dot: 'bg-warn', tone: 'text-warn', pulse: true },
  offline: { text: 'Offline', dot: 'bg-bad', tone: 'text-bad', pulse: false },
};

function situationLine(view: LiveView): string {
  if (view.result) return view.result;
  if (view.target !== null && view.runsRequired !== undefined && view.runsRequired !== null) {
    const balls = view.ballsRemaining ?? Math.max(0, 120 - (view.legalBalls ?? 0));
    if (view.runsRequired <= 0) return `${view.battingTeam.name} have reached the target.`;
    return `${view.battingTeam.name} need ${view.runsRequired} run${view.runsRequired === 1 ? '' : 's'} from ${balls} ball${balls === 1 ? '' : 's'}.`;
  }
  if (view.innings === 1 && (view.legalBalls ?? 0) === 0 && view.runs === 0) {
    return `${view.battingTeam.name} are ready to open the innings.`;
  }
  return `${view.battingTeam.name} are batting first.`;
}

export interface HeroScoreboardProps {
  view: LiveView | null;
  connection: Connection;
  error: string | null;
}

/** Broadcast-inspired hero scoreboard + factual match situation strip. */
export function HeroScoreboard({ view, connection, error }: HeroScoreboardProps) {
  const conn = CONN_META[connection];
  const battingPalette = view ? getTeamPalette(view.battingTeam.id) : null;
  const opponentTeam = view
    ? (view.teams.find((t) => t.id !== view.battingTeam.id) ?? view.bowlingTeam ?? null)
    : null;
  const prevInn = view?.previousInnings ?? null;
  const chasePct =
    view && view.target && view.target > 0
      ? Math.min(100, Math.round((view.runs / view.target) * 100))
      : null;

  return (
    <section
      aria-labelledby="live-title"
      className="relative overflow-hidden rounded-xl border border-line bg-surface"
    >
      {/* Subtle cricket-seam decorative arc — never interferes with text legibility */}
      <svg
        viewBox="0 0 400 220"
        fill="none"
        aria-hidden="true"
        className="pointer-events-none absolute -top-8 -right-12 h-56 w-80 opacity-30"
      >
        <circle
          cx="260"
          cy="110"
          r="130"
          stroke={battingPalette?.accent ?? '#39E5AA'}
          strokeWidth="1"
          strokeOpacity="0.35"
        />
        <circle cx="260" cy="110" r="98" stroke="#324866" strokeWidth="1" strokeDasharray="4 6" />
      </svg>

      {/* Top meta bar */}
      <div className="relative flex flex-wrap items-center justify-between gap-2 border-b border-line/80 bg-surface-2/50 px-4 py-2 text-[11px]">
        <div className="flex flex-wrap items-center gap-2 font-semibold tracking-wider text-ink-2 uppercase">
          <h1 id="live-title" className="text-[11px] font-bold tracking-wider uppercase">
            T20 · {view ? (view.innings === 1 ? 'First Innings' : 'Second Innings') : 'Live Match'}
          </h1>
          {view && (
            <>
              <span aria-hidden="true" className="text-line-strong">
                ·
              </span>
              <span className="text-muted">Match #{view.cycle}</span>
            </>
          )}
          <span className="hidden rounded border border-line bg-bg/60 px-1.5 py-0.5 text-[10px] font-medium tracking-wide text-muted sm:inline">
            Simulated
          </span>
        </div>

        <p
          role="status"
          className={`inline-flex items-center gap-1.5 font-bold tracking-wider uppercase ${conn.tone}`}
        >
          <span
            aria-hidden="true"
            className={`h-2 w-2 rounded-full ${conn.dot} ${conn.pulse ? 'kb-live-dot' : ''}`}
          />
          {conn.text}
        </p>
      </div>

      {/* Body */}
      <div className="relative px-4 py-4 sm:px-6 sm:py-5">
        {!view && !error && (
          <div className="py-6">
            <div className="h-8 w-44 animate-pulse rounded bg-surface-2" />
            <div className="mt-3 h-12 w-56 animate-pulse rounded bg-surface-2" />
            <p className="mt-3 text-xs text-muted">Loading live match centre…</p>
          </div>
        )}

        {!view && error && (
          <div role="alert" className="py-6">
            <p className="text-base font-semibold text-wicket">{error}</p>
            <p className="mt-1 text-xs text-ink-2">
              Attempting to reconnect to the match stream automatically…
            </p>
          </div>
        )}

        {view && (
          <>
            <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
              {/* Primary batting team + big score */}
              <div className="flex items-center gap-3 sm:gap-4">
                <TeamCrest teamId={view.battingTeam.id} code={view.battingTeam.code} size={46} />
                <div className="min-w-0">
                  <div className="flex items-center gap-2">
                    <span className="truncate text-sm font-bold text-ink sm:text-base">
                      {view.battingTeam.name}
                    </span>
                    <span
                      className="h-1.5 w-1.5 shrink-0 rounded-full"
                      style={{ backgroundColor: battingPalette?.accent ?? '#39E5AA' }}
                      aria-hidden="true"
                    />
                  </div>
                  <div
                    key={`${view.cycle}-${view.runs}-${view.wickets}-${view.overs}`}
                    className="kb-score-tick mt-0.5 flex flex-wrap items-baseline gap-x-2.5 gap-y-0.5"
                  >
                    <p
                      aria-label="Score"
                      className="font-display text-4xl font-bold leading-none tracking-tight text-ink tabular-nums sm:text-5xl"
                    >
                      <span className="sr-only">{view.battingTeam.code} </span>
                      {view.runs}/{view.wickets}
                    </p>
                    <span className="text-sm font-medium text-ink-2 tabular-nums sm:text-base">
                      ({view.overs} ov)
                    </span>
                  </div>
                </div>
              </div>

              {/* Opponent / first innings summary */}
              {opponentTeam && (
                <div className="flex items-center gap-3 border-t border-line/60 pt-3 sm:flex-row-reverse sm:border-t-0 sm:pt-0 sm:text-right">
                  <TeamCrest teamId={opponentTeam.id} code={opponentTeam.code} size={36} />
                  <div className="min-w-0">
                    <p className="truncate text-xs font-semibold text-ink-2 sm:text-sm">
                      {opponentTeam.name}
                    </p>
                    {prevInn ? (
                      <p className="font-display text-2xl font-semibold leading-tight text-ink-2 tabular-nums">
                        {prevInn.runs}/{prevInn.wickets}{' '}
                        <span className="font-sans text-xs font-normal text-muted">
                          ({prevInn.overs} ov)
                        </span>
                      </p>
                    ) : (
                      <p className="text-xs text-muted">Yet to bat</p>
                    )}
                  </div>
                </div>
              )}
            </div>

            {/* Key live metrics strip */}
            <dl className="mt-4 grid grid-cols-2 gap-x-4 gap-y-2 border-t border-line/80 pt-3 text-xs tabular-nums sm:flex sm:flex-wrap sm:items-center sm:gap-x-6">
              <div className="flex items-baseline gap-1.5">
                <dt className="font-semibold tracking-wider text-muted uppercase">CRR</dt>
                <dd className="text-sm font-bold text-ink">{view.runRate?.toFixed(2) ?? '–'}</dd>
              </div>
              {view.target !== null && (
                <>
                  <div className="flex items-baseline gap-1.5">
                    <dt className="font-semibold tracking-wider text-muted uppercase">Target</dt>
                    <dd className="text-sm font-bold text-ink">{view.target}</dd>
                  </div>
                  <div className="flex items-baseline gap-1.5">
                    <dt className="font-semibold tracking-wider text-muted uppercase">RRR</dt>
                    <dd className="text-sm font-bold text-predict">
                      {view.requiredRunRate?.toFixed(2) ?? '–'}
                    </dd>
                  </div>
                </>
              )}
              {view.partnership && (
                <div className="flex items-baseline gap-1.5">
                  <dt className="font-semibold tracking-wider text-muted uppercase">P&apos;ship</dt>
                  <dd className="text-sm font-bold text-ink">
                    {view.partnership.runs}{' '}
                    <span className="text-xs font-normal text-muted">
                      ({view.partnership.balls})
                    </span>
                  </dd>
                </div>
              )}
              <div className="flex items-baseline gap-1.5 sm:ml-auto">
                <dt className="font-semibold tracking-wider text-muted uppercase">Ball</dt>
                <dd className="text-xs font-medium text-ink-2">
                  #<span data-testid="latest-seq">{view.lastApplied}</span>
                </dd>
              </div>
            </dl>
          </>
        )}
      </div>

      {/* Match situation strip + subtle chase progress bar */}
      {view && (
        <div className="relative border-t border-line bg-surface-2/70 px-4 py-2.5 sm:px-6">
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs sm:text-sm">
            <p className={`font-semibold ${view.result ? 'text-accent' : 'text-ink'}`}>
              {situationLine(view)}
            </p>
            {connection === 'offline' && (
              <span className="text-[11px] font-medium text-warn">Showing last received score</span>
            )}
          </div>
          {chasePct !== null && !view.result && (
            <div
              className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-bg"
              role="progressbar"
              aria-valuenow={chasePct}
              aria-valuemin={0}
              aria-valuemax={100}
              aria-label="Chase progress toward target"
            >
              <div
                className="h-full rounded-full bg-accent transition-[width] duration-300"
                style={{ width: `${chasePct}%` }}
              />
            </div>
          )}
        </div>
      )}
    </section>
  );
}

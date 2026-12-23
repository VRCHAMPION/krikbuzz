import { useLiveMatch, type Connection } from '@/lib/live/useLiveMatch';
import type { LiveView } from '@/lib/live/liveState';

const LABEL: Record<Connection, { text: string; className: string }> = {
  connecting: { text: 'Connecting…', className: 'text-muted' },
  live: { text: 'Live', className: 'text-ok' },
  reconnecting: { text: 'Reconnecting…', className: 'text-warn' },
  stale: { text: 'Connection stalled, reconnecting…', className: 'text-warn' },
  offline: { text: 'Offline', className: 'text-bad' },
};

export interface LiveMatchViewProps {
  view: LiveView | null;
  connection: Connection;
  error: string | null;
}

/** Presentational live scoreboard fed by a shared `useLiveMatch` connection. */
export function LiveMatchView({ view, connection, error }: LiveMatchViewProps) {
  const label = LABEL[connection];

  return (
    <section
      aria-labelledby="live-title"
      className="mt-8 rounded-lg border border-line bg-surface p-4"
    >
      <div className="flex items-center justify-between gap-3">
        <h2 id="live-title" className="text-lg font-semibold">
          Live match
        </h2>
        <p role="status" className={`text-sm font-semibold ${label.className}`}>
          {label.text}
        </p>
      </div>

      {!view && !error && <p className="mt-3 text-muted">Loading the match…</p>}
      {!view && error && (
        <p role="alert" className="mt-3 text-bad">
          {error} Retrying…
        </p>
      )}

      {view && (
        <div className="mt-3 space-y-3">
          <p className="text-sm text-muted">
            {view.teams.map((t) => t.name).join(' v ')} · match {view.cycle}
          </p>
          <p className="text-3xl font-bold tabular-nums" aria-label="Score">
            {view.battingTeam.code} {view.runs}/{view.wickets}
            <span className="ml-2 text-base font-normal text-muted">({view.overs} ov)</span>
          </p>
          <dl className="grid grid-cols-2 gap-2 text-sm">
            <div>
              <dt className="text-muted">Run rate</dt>
              <dd>{view.runRate ?? '–'}</dd>
            </div>
            <div>
              <dt className="text-muted">{view.target ? 'Target' : 'Innings'}</dt>
              <dd>{view.target ?? view.innings}</dd>
            </div>
            <div>
              <dt className="text-muted">Batting</dt>
              <dd>
                {view.striker
                  ? `${view.striker.name} ${view.striker.runs} (${view.striker.balls})*`
                  : '–'}
                {view.nonStriker && (
                  <>
                    <br />
                    {view.nonStriker.name} {view.nonStriker.runs} ({view.nonStriker.balls})
                  </>
                )}
              </dd>
            </div>
            <div>
              <dt className="text-muted">Bowling</dt>
              <dd>
                {view.bowler
                  ? `${view.bowler.name} ${view.bowler.wickets}-${view.bowler.runs} (${view.bowler.overs})`
                  : '–'}
              </dd>
            </div>
          </dl>
          {view.result && <p className="font-semibold">{view.result}</p>}
          <ol aria-label="Recent deliveries" className="flex flex-wrap gap-1.5">
            {view.recent.map((ball) => (
              <li
                key={ball.seq}
                title={`Delivery ${ball.label}`}
                className={`grid h-8 min-w-8 place-items-center rounded-full border px-1 text-xs font-semibold ${
                  ball.wicket
                    ? 'border-bad text-bad'
                    : ball.boundary
                      ? 'border-accent text-accent'
                      : 'border-line'
                }`}
              >
                {ball.text}
              </li>
            ))}
          </ol>
          <p className="text-xs text-muted">
            Latest delivery #<span data-testid="latest-seq">{view.lastApplied}</span>
          </p>
          {view.recent.length > 0 && (
            <div className="border-t border-line/70 pt-3">
              <h3 className="text-xs font-semibold tracking-wide text-muted uppercase">
                Ball-by-ball commentary
              </h3>
              <ul aria-label="Delivery commentary" className="mt-2 divide-y divide-line/50 text-sm">
                {view.recent
                  .slice(-6)
                  .reverse()
                  .map((ball) => (
                    <li
                      key={ball.seq}
                      data-commentary-seq={ball.seq}
                      className="flex min-h-10 items-start gap-2.5 py-2"
                    >
                      <span className="w-8 shrink-0 pt-0.5 text-xs font-semibold text-muted tabular-nums">
                        {ball.label}
                      </span>
                      <span
                        className={`grid h-6 min-w-7 shrink-0 place-items-center rounded border px-1 text-[11px] font-semibold ${
                          ball.wicket
                            ? 'border-bad text-bad'
                            : ball.boundary
                              ? 'border-accent text-accent'
                              : 'border-line text-ink'
                        }`}
                      >
                        {ball.text}
                      </span>
                      <p className="min-w-0 flex-1 break-words leading-snug">
                        {ball.commentaryStatus === 'ready' && ball.commentary ? (
                          <span className="text-ink">{ball.commentary}</span>
                        ) : ball.commentaryStatus === 'delayed' ? (
                          <span className="text-xs text-warn">Commentary temporarily delayed.</span>
                        ) : ball.commentaryStatus === 'unavailable' ? (
                          <span className="text-xs text-muted">
                            AI commentary unavailable for this delivery.
                          </span>
                        ) : (
                          <span className="text-xs text-muted">Commentary pending…</span>
                        )}
                      </p>
                    </li>
                  ))}
              </ul>
            </div>
          )}
        </div>
      )}
    </section>
  );
}

/** Standalone wrapper kept for isolated live-scoreboard tests. */
export function LiveMatchPanel() {
  const { view, connection, error } = useLiveMatch('demo');
  return <LiveMatchView view={view} connection={connection} error={error} />;
}

import { useState } from 'react';
import { IconChevron, IconChevronUp } from '@/components/Icons';
import { getTeamPalette } from '@/components/TeamCrest';
import type { LiveView } from '@/lib/live/liveState';

function initials(name: string): string {
  return name
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((p) => p[0]?.toUpperCase() ?? '')
    .join('');
}

function calcSR(runs: number, balls: number): string {
  return balls > 0 ? ((runs * 100) / balls).toFixed(1) : '–';
}

function calcEcon(runs: number, overs: string): string {
  const [ov = '0', b = '0'] = overs.split('.');
  const legal = Number(ov) * 6 + Number(b);
  return legal > 0 ? ((runs * 6) / legal).toFixed(2) : '–';
}

/**
 * Editorial current batters & bowler cards with tap-to-expand live statistics.
 * Uses only verified match figures (no fake headshots or career numbers).
 */
export function CurrentPlayers({ view }: { view: LiveView }) {
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const batPalette = getTeamPalette(view.battingTeam.id);
  const bowlPalette = getTeamPalette(view.bowlingTeam?.id ?? '');

  const batters = [
    view.striker ? { ...view.striker, onStrike: true } : null,
    view.nonStriker ? { ...view.nonStriker, onStrike: false } : null,
  ].filter((x): x is NonNullable<typeof x> => x !== null);

  const currCard = view.scorecard?.innings.find((i) => i.number === view.innings);
  const batMeta = new Map((currCard?.batting ?? []).map((r) => [r.id, r]));
  const bowlMeta = view.bowler
    ? (currCard?.bowling.find((r) => r.name === view.bowler?.name) ?? null)
    : null;

  return (
    <section aria-label="Current batters and bowler" className="ed-card overflow-hidden">
      <div className="grid divide-y divide-line lg:grid-cols-12 lg:divide-x lg:divide-y-0">
        {/* Batters */}
        <div className="lg:col-span-7">
          <div className="flex items-center justify-between border-b border-line bg-surface-2 px-4 py-2 text-[11px] font-bold tracking-wider text-muted uppercase">
            <span>At the crease</span>
            <div className="flex items-center gap-4 tabular-nums">
              <span className="w-7 text-right">R</span>
              <span className="w-6 text-right">B</span>
              <span className="hidden w-6 text-right sm:inline">4s</span>
              <span className="hidden w-6 text-right sm:inline">6s</span>
              <span className="w-11 text-right">SR</span>
              <span className="w-4" aria-hidden="true" />
            </div>
          </div>

          <div className="divide-y divide-line/70">
            {batters.length === 0 && (
              <p className="px-4 py-4 text-xs text-muted">No batters currently at the crease.</p>
            )}
            {batters.map((b) => {
              const extra = batMeta.get(b.id);
              const fours = extra?.fours ?? (b.balls === 0 ? 0 : null);
              const sixes = extra?.sixes ?? (b.balls === 0 ? 0 : null);
              const isOpen = expandedId === b.id;
              const boundaryPct =
                extra && b.runs > 0
                  ? `${Math.round(((extra.fours * 4 + extra.sixes * 6) / b.runs) * 100)}%`
                  : '–';

              return (
                <div key={b.id} className={b.onStrike ? 'bg-accent-soft/55' : undefined}>
                  <button
                    type="button"
                    aria-expanded={isOpen}
                    onClick={() => setExpandedId(isOpen ? null : b.id)}
                    className="flex w-full items-center justify-between gap-2 px-4 py-2.5 text-left transition hover:bg-surface-2/80"
                  >
                    <div className="flex min-w-0 items-center gap-2.5">
                      <span
                        className="grid h-8 w-8 shrink-0 place-items-center rounded-full text-[11px] font-extrabold text-white shadow-xs"
                        style={{ backgroundColor: batPalette.secondary }}
                        aria-hidden="true"
                      >
                        {initials(b.name)}
                      </span>
                      <div className="min-w-0">
                        <p className="flex items-center gap-1.5 truncate text-sm font-bold text-ink">
                          <span className="truncate">{b.name}</span>
                          {b.onStrike && (
                            <span
                              className="inline-block h-2 w-2 shrink-0 rounded-full bg-accent"
                              title="On strike"
                              aria-label="on strike"
                            />
                          )}
                        </p>
                        <p className="text-[11px] font-medium text-muted">
                          {b.onStrike ? 'On strike' : 'Non-striker'}
                        </p>
                      </div>
                    </div>

                    <div className="flex shrink-0 items-center gap-4 text-sm tabular-nums">
                      <span className="w-7 text-right font-display text-lg font-bold text-ink">
                        {b.runs}
                      </span>
                      <span className="w-6 text-right text-xs font-medium text-ink-2">
                        {b.balls}
                      </span>
                      <span className="hidden w-6 text-right text-xs text-ink-2 sm:inline">
                        {fours ?? '–'}
                      </span>
                      <span className="hidden w-6 text-right text-xs text-ink-2 sm:inline">
                        {sixes ?? '–'}
                      </span>
                      <span className="w-11 text-right text-xs font-semibold text-ink-2">
                        {calcSR(b.runs, b.balls)}
                      </span>
                      <span className="w-4 text-muted">
                        {isOpen ? <IconChevronUp /> : <IconChevron />}
                      </span>
                    </div>
                  </button>

                  {isOpen && (
                    <dl className="grid grid-cols-4 gap-2 border-t border-line/60 bg-surface-2 px-4 py-2.5 text-xs tabular-nums">
                      <div>
                        <dt className="text-[11px] text-muted">Fours</dt>
                        <dd className="font-bold text-four">{fours ?? '–'}</dd>
                      </div>
                      <div>
                        <dt className="text-[11px] text-muted">Sixes</dt>
                        <dd className="font-bold text-six">{sixes ?? '–'}</dd>
                      </div>
                      <div>
                        <dt className="text-[11px] text-muted">Boundary %</dt>
                        <dd className="font-bold text-ink">{boundaryPct}</dd>
                      </div>
                      <div>
                        <dt className="text-[11px] text-muted">Strike Rate</dt>
                        <dd className="font-bold text-ink">{calcSR(b.runs, b.balls)}</dd>
                      </div>
                    </dl>
                  )}
                </div>
              );
            })}
          </div>
        </div>

        {/* Bowler */}
        <div className="lg:col-span-5">
          <div className="flex items-center justify-between border-b border-line bg-surface-2 px-4 py-2 text-[11px] font-bold tracking-wider text-muted uppercase">
            <span>Bowling</span>
            <div className="flex items-center gap-3.5 tabular-nums">
              <span className="w-7 text-right">O</span>
              <span className="w-6 text-right">R</span>
              <span className="w-5 text-right">W</span>
              <span className="w-11 text-right">Econ</span>
              <span className="w-4" aria-hidden="true" />
            </div>
          </div>

          {view.bowler ? (
            (() => {
              const bw = view.bowler;
              const isOpen = expandedId === `bowler-${bw.name}`;
              return (
                <div>
                  <button
                    type="button"
                    aria-expanded={isOpen}
                    onClick={() => setExpandedId(isOpen ? null : `bowler-${bw.name}`)}
                    className="flex w-full items-center justify-between gap-2 px-4 py-2.5 text-left transition hover:bg-surface-2/80"
                  >
                    <div className="flex min-w-0 items-center gap-2.5">
                      <span
                        className="grid h-8 w-8 shrink-0 place-items-center rounded-full text-[11px] font-extrabold text-white shadow-xs"
                        style={{ backgroundColor: bowlPalette.secondary }}
                        aria-hidden="true"
                      >
                        {initials(bw.name)}
                      </span>
                      <div className="min-w-0">
                        <p className="truncate text-sm font-bold text-ink">{bw.name}</p>
                        <p className="text-[11px] font-medium text-muted">Current bowler</p>
                      </div>
                    </div>

                    <div className="flex shrink-0 items-center gap-3.5 text-sm tabular-nums">
                      <span className="w-7 text-right text-xs font-medium text-ink-2">
                        {bw.overs}
                      </span>
                      <span className="w-6 text-right text-xs font-medium text-ink-2">
                        {bw.runs}
                      </span>
                      <span className="w-5 text-right font-display text-lg font-bold text-ink">
                        {bw.wickets}
                      </span>
                      <span className="w-11 text-right text-xs font-semibold text-ink-2">
                        {calcEcon(bw.runs, bw.overs)}
                      </span>
                      <span className="w-4 text-muted">
                        {isOpen ? <IconChevronUp /> : <IconChevron />}
                      </span>
                    </div>
                  </button>

                  {isOpen && (
                    <dl className="grid grid-cols-3 gap-2 border-t border-line/60 bg-surface-2 px-4 py-2.5 text-xs tabular-nums">
                      <div>
                        <dt className="text-[11px] text-muted">Figures</dt>
                        <dd className="font-bold text-ink">
                          {bw.wickets}/{bw.runs} ({bw.overs})
                        </dd>
                      </div>
                      <div>
                        <dt className="text-[11px] text-muted">Maidens</dt>
                        <dd className="font-bold text-ink">{bowlMeta?.maidens ?? 0}</dd>
                      </div>
                      <div>
                        <dt className="text-[11px] text-muted">Economy</dt>
                        <dd className="font-bold text-ink">{calcEcon(bw.runs, bw.overs)}</dd>
                      </div>
                    </dl>
                  )}
                </div>
              );
            })()
          ) : (
            <p className="px-4 py-4 text-xs text-muted">Waiting for next bowler…</p>
          )}
        </div>
      </div>
    </section>
  );
}

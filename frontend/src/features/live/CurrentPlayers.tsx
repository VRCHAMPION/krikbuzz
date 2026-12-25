import type { LiveView } from '@/lib/live/liveState';

function calcSR(runs: number, balls: number): string {
  return balls > 0 ? ((runs * 100) / balls).toFixed(1) : '–';
}

function calcEcon(runs: number, overs: string): string {
  const [ov = '0', b = '0'] = overs.split('.');
  const legal = Number(ov) * 6 + Number(b);
  return legal > 0 ? ((runs * 6) / legal).toFixed(2) : '–';
}

/** Compact live crease table: striker, non-striker, and current bowler. */
export function CurrentPlayers({ view }: { view: LiveView }) {
  const batters = [
    view.striker ? { ...view.striker, onStrike: true } : null,
    view.nonStriker ? { ...view.nonStriker, onStrike: false } : null,
  ].filter((x): x is NonNullable<typeof x> => x !== null);

  // Pull richer live 4s/6s from scorecard when available for the current innings.
  const currCard = view.scorecard?.innings.find((i) => i.number === view.innings);
  const batMeta = new Map((currCard?.batting ?? []).map((r) => [r.id, r]));

  return (
    <section aria-label="Current batters and bowler" className="kb-card overflow-hidden">
      <div className="grid divide-y divide-line md:grid-cols-12 md:divide-x md:divide-y-0">
        {/* Batters */}
        <div className="overflow-x-auto md:col-span-7">
          <table className="w-full text-left text-xs tabular-nums sm:text-sm">
            <thead className="border-b border-line/80 bg-surface-2/60 text-[11px] font-semibold tracking-wider text-muted uppercase">
              <tr>
                <th scope="col" className="px-3 py-2 sm:px-4">
                  Batter
                </th>
                <th scope="col" className="px-2 py-2 text-right">
                  R
                </th>
                <th scope="col" className="px-2 py-2 text-right">
                  B
                </th>
                <th scope="col" className="hidden px-2 py-2 text-right sm:table-cell">
                  4s
                </th>
                <th scope="col" className="hidden px-2 py-2 text-right sm:table-cell">
                  6s
                </th>
                <th scope="col" className="px-3 py-2 text-right sm:px-4">
                  SR
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line/50">
              {batters.length === 0 && (
                <tr>
                  <td colSpan={6} className="px-4 py-3 text-xs text-muted">
                    No batters currently at the crease.
                  </td>
                </tr>
              )}
              {batters.map((b) => {
                const extra = batMeta.get(b.id);
                return (
                  <tr key={b.id} className={b.onStrike ? 'bg-accent/[0.06]' : undefined}>
                    <td className="max-w-44 truncate px-3 py-2.5 font-medium text-ink sm:px-4">
                      <span className="inline-flex items-center gap-1.5">
                        {b.onStrike && (
                          <span
                            className="h-1.5 w-1.5 shrink-0 rounded-full bg-accent"
                            aria-hidden="true"
                          />
                        )}
                        <span className="truncate">{b.name}</span>
                        {b.onStrike && <span className="text-accent">*</span>}
                      </span>
                    </td>
                    <td className="px-2 py-2.5 text-right font-bold text-ink">{b.runs}</td>
                    <td className="px-2 py-2.5 text-right text-ink-2">{b.balls}</td>
                    <td className="hidden px-2 py-2.5 text-right text-ink-2 sm:table-cell">
                      {extra?.fours ?? '–'}
                    </td>
                    <td className="hidden px-2 py-2.5 text-right text-ink-2 sm:table-cell">
                      {extra?.sixes ?? '–'}
                    </td>
                    <td className="px-3 py-2.5 text-right text-ink-2 sm:px-4">
                      {calcSR(b.runs, b.balls)}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>

        {/* Bowler */}
        <div className="overflow-x-auto md:col-span-5">
          <table className="w-full text-left text-xs tabular-nums sm:text-sm">
            <thead className="border-b border-line/80 bg-surface-2/60 text-[11px] font-semibold tracking-wider text-muted uppercase">
              <tr>
                <th scope="col" className="px-3 py-2 sm:px-4">
                  Bowler
                </th>
                <th scope="col" className="px-2 py-2 text-right">
                  O
                </th>
                <th scope="col" className="px-2 py-2 text-right">
                  R
                </th>
                <th scope="col" className="px-2 py-2 text-right">
                  W
                </th>
                <th scope="col" className="px-3 py-2 text-right sm:px-4">
                  Econ
                </th>
              </tr>
            </thead>
            <tbody>
              {view.bowler ? (
                <tr>
                  <td className="max-w-36 truncate px-3 py-2.5 font-medium text-ink sm:px-4">
                    {view.bowler.name}
                  </td>
                  <td className="px-2 py-2.5 text-right text-ink-2">{view.bowler.overs}</td>
                  <td className="px-2 py-2.5 text-right text-ink-2">{view.bowler.runs}</td>
                  <td className="px-2 py-2.5 text-right font-bold text-ink">
                    {view.bowler.wickets}
                  </td>
                  <td className="px-3 py-2.5 text-right text-ink-2 sm:px-4">
                    {calcEcon(view.bowler.runs, view.bowler.overs)}
                  </td>
                </tr>
              ) : (
                <tr>
                  <td colSpan={5} className="px-4 py-3 text-xs text-muted">
                    Waiting for next bowler…
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
    </section>
  );
}

import { useState } from 'react';
import { TeamCrest } from '@/components/TeamCrest';
import type { LiveView } from '@/lib/live/liveState';

/** Full semantic scorecard synchronized with live snapshot updates. */
export function FullScorecard({ view }: { view: LiveView | null }) {
  const inningsList = view?.scorecard?.innings ?? [];
  const [selectedInn, setSelectedInn] = useState<number | null>(null);

  if (!view || inningsList.length === 0) {
    return (
      <section aria-label="Full scorecard" className="kb-card p-6 text-center">
        <h2 className="text-base font-bold text-ink">Full Scorecard</h2>
        <p className="mt-2 text-sm text-muted">
          Scorecard details are loading from the latest match snapshot…
        </p>
      </section>
    );
  }

  const activeNo =
    selectedInn !== null && inningsList.some((i) => i.number === selectedInn)
      ? selectedInn
      : inningsList[inningsList.length - 1]!.number;
  const inn = inningsList.find((i) => i.number === activeNo) ?? inningsList[0]!;

  return (
    <section aria-labelledby="scorecard-title" className="space-y-4">
      <div className="kb-card overflow-hidden">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-line px-4 py-3">
          <div className="flex items-center gap-2.5">
            <TeamCrest teamId={inn.battingTeam.id} code={inn.battingTeam.code} size={28} />
            <div>
              <h2 id="scorecard-title" className="text-sm font-bold text-ink sm:text-base">
                {inn.battingTeam.name}{' '}
                <span className="ml-1 font-display text-lg tabular-nums">
                  {inn.runs}/{inn.wickets}
                </span>
                <span className="ml-1.5 text-xs font-normal text-muted tabular-nums">
                  ({inn.overs} ov)
                </span>
              </h2>
            </div>
          </div>

          {inningsList.length > 1 && (
            <div role="tablist" aria-label="Innings selector" className="flex gap-1">
              {inningsList.map((item) => {
                const active = item.number === inn.number;
                return (
                  <button
                    key={item.number}
                    type="button"
                    role="tab"
                    aria-selected={active}
                    onClick={() => setSelectedInn(item.number)}
                    className={`min-h-8 rounded-lg border px-2.5 text-xs font-semibold ${
                      active
                        ? 'border-accent bg-accent text-accent-ink'
                        : 'border-line bg-surface-2 text-ink-2 hover:text-ink'
                    }`}
                  >
                    {item.battingTeam.code} Inn {item.number}
                  </button>
                );
              })}
            </div>
          )}
        </div>

        {/* Batting table */}
        <div className="overflow-x-auto">
          <table className="w-full min-w-[460px] text-left text-xs tabular-nums sm:text-sm">
            <caption className="sr-only">{inn.battingTeam.name} batting scorecard</caption>
            <thead className="border-b border-line bg-surface-2/60 text-[11px] font-semibold tracking-wider text-muted uppercase">
              <tr>
                <th scope="col" className="px-4 py-2">
                  Batter
                </th>
                <th scope="col" className="px-2 py-2 text-right">
                  R
                </th>
                <th scope="col" className="px-2 py-2 text-right">
                  B
                </th>
                <th scope="col" className="px-2 py-2 text-right">
                  4s
                </th>
                <th scope="col" className="px-2 py-2 text-right">
                  6s
                </th>
                <th scope="col" className="px-4 py-2 text-right">
                  SR
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line/50">
              {inn.batting.length === 0 && (
                <tr>
                  <td colSpan={6} className="px-4 py-4 text-xs text-muted">
                    No batting entries yet.
                  </td>
                </tr>
              )}
              {inn.batting.map((b) => (
                <tr
                  key={b.id}
                  className={b.status === 'at_crease' ? 'bg-accent/[0.05]' : undefined}
                >
                  <td className="px-4 py-2.5">
                    <p className="font-medium text-ink">
                      {b.name}
                      {b.status === 'at_crease' && <span className="ml-0.5 text-accent">*</span>}
                    </p>
                    <p className="text-[11px] text-muted">
                      {b.dismissal ??
                        (b.status === 'at_crease' ? 'not out' : b.status.replace('_', ' '))}
                    </p>
                  </td>
                  <td className="px-2 py-2.5 text-right font-bold text-ink">{b.runs}</td>
                  <td className="px-2 py-2.5 text-right text-ink-2">{b.balls}</td>
                  <td className="px-2 py-2.5 text-right text-ink-2">{b.fours}</td>
                  <td className="px-2 py-2.5 text-right text-ink-2">{b.sixes}</td>
                  <td className="px-4 py-2.5 text-right text-ink-2">
                    {b.strikeRate !== null ? b.strikeRate.toFixed(1) : '–'}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        {/* Extras + Total */}
        <div className="space-y-1.5 border-t border-line bg-surface-2/40 px-4 py-3 text-xs tabular-nums">
          <div className="flex flex-wrap items-center justify-between gap-2 text-ink-2">
            <span>Extras</span>
            <span>
              <strong className="text-ink">{inn.extras.total}</strong> (w {inn.extras.wides}, nb{' '}
              {inn.extras.noBalls}, b {inn.extras.byes}, lb {inn.extras.legByes})
            </span>
          </div>
          <div className="flex flex-wrap items-center justify-between gap-2 font-semibold text-ink">
            <span>Total</span>
            <span>
              {inn.runs}/{inn.wickets} ({inn.overs} ov, RR {inn.runRate?.toFixed(2) ?? '–'})
            </span>
          </div>
        </div>

        {/* Yet to bat & Fall of wickets */}
        {inn.yetToBat.length > 0 && (
          <div className="border-t border-line px-4 py-3 text-xs">
            <p className="font-semibold tracking-wider text-muted uppercase">Yet to bat</p>
            <p className="mt-1 leading-relaxed text-ink-2">
              {inn.yetToBat.map((p) => p.name).join(', ')}
            </p>
          </div>
        )}

        {inn.fallOfWickets.length > 0 && (
          <div className="border-t border-line px-4 py-3 text-xs">
            <p className="font-semibold tracking-wider text-muted uppercase">Fall of wickets</p>
            <div className="mt-1.5 flex flex-wrap gap-2">
              {inn.fallOfWickets.map((f) => (
                <span
                  key={f.wicket}
                  className="rounded border border-line bg-surface-2 px-2 py-1 text-[11px] text-ink-2 tabular-nums"
                >
                  <strong className="text-ink">
                    {f.wicket}-{f.runs}
                  </strong>{' '}
                  ({f.batter}, {f.overs})
                </span>
              ))}
            </div>
          </div>
        )}
      </div>

      {/* Bowling table */}
      <div className="kb-card overflow-hidden">
        <div className="border-b border-line px-4 py-2.5">
          <h3 className="text-sm font-bold text-ink">{inn.bowlingTeam.name} Bowling</h3>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full min-w-[420px] text-left text-xs tabular-nums sm:text-sm">
            <caption className="sr-only">{inn.bowlingTeam.name} bowling scorecard</caption>
            <thead className="border-b border-line bg-surface-2/60 text-[11px] font-semibold tracking-wider text-muted uppercase">
              <tr>
                <th scope="col" className="px-4 py-2">
                  Bowler
                </th>
                <th scope="col" className="px-2 py-2 text-right">
                  O
                </th>
                <th scope="col" className="px-2 py-2 text-right">
                  M
                </th>
                <th scope="col" className="px-2 py-2 text-right">
                  R
                </th>
                <th scope="col" className="px-2 py-2 text-right">
                  W
                </th>
                <th scope="col" className="px-4 py-2 text-right">
                  Econ
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line/50">
              {inn.bowling.length === 0 && (
                <tr>
                  <td colSpan={6} className="px-4 py-4 text-xs text-muted">
                    No bowling entries yet.
                  </td>
                </tr>
              )}
              {inn.bowling.map((bw) => (
                <tr key={bw.id}>
                  <td className="px-4 py-2.5 font-medium text-ink">{bw.name}</td>
                  <td className="px-2 py-2.5 text-right text-ink-2">{bw.overs}</td>
                  <td className="px-2 py-2.5 text-right text-ink-2">{bw.maidens}</td>
                  <td className="px-2 py-2.5 text-right text-ink-2">{bw.runs}</td>
                  <td className="px-2 py-2.5 text-right font-bold text-ink">{bw.wickets}</td>
                  <td className="px-4 py-2.5 text-right text-ink-2">
                    {bw.economy !== null ? bw.economy.toFixed(2) : '–'}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </section>
  );
}

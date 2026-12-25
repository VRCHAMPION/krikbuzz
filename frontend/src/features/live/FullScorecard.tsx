import { useState } from 'react';
import { IconChevron, IconChevronUp } from '@/components/Icons';
import { TeamCrest } from '@/components/TeamCrest';
import type { LiveView } from '@/lib/live/liveState';

/**
 * Editorial full scorecard kept atomically synchronized with live deliveries.
 * Includes innings switcher, sticky player column, and mobile expandable stat rows.
 */
export function FullScorecard({ view }: { view: LiveView | null }) {
  const inningsList = view?.scorecard?.innings ?? [];
  const [selectedInn, setSelectedInn] = useState<number | null>(null);
  const [expandedRow, setExpandedRow] = useState<string | null>(null);

  if (!view || inningsList.length === 0) {
    return (
      <section aria-label="Full scorecard" className="ed-card p-6 text-center">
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
  const isCurrentInnings = inn.number === view.innings;
  const isLagging =
    isCurrentInnings && view.scorecardSeq !== undefined && view.scorecardSeq < view.lastApplied;

  return (
    <section aria-labelledby="scorecard-title" className="space-y-4">
      <div className="ed-card overflow-hidden">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-line px-4 py-3.5">
          <div className="flex items-center gap-3">
            <TeamCrest teamId={inn.battingTeam.id} code={inn.battingTeam.code} size={34} />
            <div>
              <h2 id="scorecard-title" className="text-sm font-bold text-ink sm:text-base">
                {inn.battingTeam.name}{' '}
                <span className="ml-1 font-display text-xl font-extrabold tabular-nums">
                  {inn.runs}/{inn.wickets}
                </span>
                <span className="ml-1.5 text-xs font-medium text-muted tabular-nums">
                  ({inn.overs} ov)
                </span>
              </h2>
              {isLagging && (
                <p role="status" className="text-[11px] font-semibold text-warn">
                  Syncing latest delivery…
                </p>
              )}
            </div>
          </div>

          {inningsList.length > 1 && (
            <div
              role="tablist"
              aria-label="Innings selector"
              className="inline-flex rounded-xl border border-line bg-surface-2 p-1"
            >
              {inningsList.map((item) => {
                const active = item.number === inn.number;
                return (
                  <button
                    key={item.number}
                    type="button"
                    role="tab"
                    aria-selected={active}
                    onClick={() => setSelectedInn(item.number)}
                    className={`min-h-8 rounded-lg px-3 text-xs font-bold transition ${
                      active ? 'bg-accent text-accent-ink shadow-xs' : 'text-ink-2 hover:text-ink'
                    }`}
                  >
                    {item.battingTeam.code} {item.runs}/{item.wickets}
                  </button>
                );
              })}
            </div>
          )}
        </div>

        {/* Batting table */}
        <div className="overflow-x-auto">
          <table className="w-full min-w-[300px] text-left text-xs tabular-nums sm:min-w-[500px] sm:text-sm">
            <caption className="sr-only">{inn.battingTeam.name} batting scorecard</caption>
            <thead className="border-b border-line bg-surface-2 text-[11px] font-bold tracking-wider text-muted uppercase">
              <tr>
                <th scope="col" className="sticky left-0 z-10 bg-surface-2 px-4 py-2.5">
                  Batter
                </th>
                <th scope="col" className="px-2 py-2.5 text-right">
                  R
                </th>
                <th scope="col" className="px-2 py-2.5 text-right">
                  B
                </th>
                <th scope="col" className="hidden px-2 py-2.5 text-right sm:table-cell">
                  4s
                </th>
                <th scope="col" className="hidden px-2 py-2.5 text-right sm:table-cell">
                  6s
                </th>
                <th scope="col" className="px-3 py-2.5 text-right sm:px-4">
                  SR
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line/70">
              {inn.batting.length === 0 && (
                <tr>
                  <td colSpan={6} className="px-4 py-4 text-xs text-muted">
                    No batting entries yet.
                  </td>
                </tr>
              )}
              {inn.batting.map((b) => {
                const rowKey = `bat-${inn.number}-${b.id}`;
                const isOpen = expandedRow === rowKey;
                const activeBatter = b.status === 'at_crease';
                return (
                  <tr key={b.id} className={activeBatter ? 'bg-accent-soft/45' : undefined}>
                    <td
                      className={`sticky left-0 z-10 px-4 py-2.5 ${
                        activeBatter ? 'bg-accent-soft/45' : 'bg-surface'
                      }`}
                    >
                      <button
                        type="button"
                        onClick={() => setExpandedRow(isOpen ? null : rowKey)}
                        aria-expanded={isOpen}
                        className="flex w-full items-start justify-between gap-2 text-left sm:pointer-events-none"
                      >
                        <span>
                          <span className="font-bold text-ink">
                            {b.name}
                            {activeBatter && <span className="ml-0.5 text-accent">*</span>}
                          </span>
                          <span className="block text-[11px] font-medium text-muted">
                            {b.dismissal ?? (activeBatter ? 'not out' : b.status.replace('_', ' '))}
                          </span>
                          {isOpen && (
                            <span className="mt-1 inline-flex gap-3 text-[11px] font-semibold text-ink-2 sm:hidden">
                              <span>4s: {b.fours}</span>
                              <span>6s: {b.sixes}</span>
                            </span>
                          )}
                        </span>
                        <span className="pt-0.5 text-muted sm:hidden">
                          {isOpen ? <IconChevronUp /> : <IconChevron />}
                        </span>
                      </button>
                    </td>
                    <td className="px-2 py-2.5 text-right font-bold text-ink">{b.runs}</td>
                    <td className="px-2 py-2.5 text-right text-ink-2">{b.balls}</td>
                    <td className="hidden px-2 py-2.5 text-right text-ink-2 sm:table-cell">
                      {b.fours}
                    </td>
                    <td className="hidden px-2 py-2.5 text-right text-ink-2 sm:table-cell">
                      {b.sixes}
                    </td>
                    <td className="px-3 py-2.5 text-right text-ink-2 sm:px-4">
                      {b.strikeRate !== null ? b.strikeRate.toFixed(1) : '–'}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>

        {/* Extras + Total */}
        <div className="space-y-1.5 border-t border-line bg-surface-2 px-4 py-3 text-xs tabular-nums">
          <div className="flex flex-wrap items-center justify-between gap-2 text-ink-2">
            <span className="font-medium">Extras</span>
            <span>
              <strong className="text-ink">{inn.extras.total}</strong> (w {inn.extras.wides}, nb{' '}
              {inn.extras.noBalls}, b {inn.extras.byes}, lb {inn.extras.legByes})
            </span>
          </div>
          <div className="flex flex-wrap items-center justify-between gap-2 text-sm font-bold text-ink">
            <span>Total</span>
            <span>
              {inn.runs}/{inn.wickets} ({inn.overs} ov, RR {inn.runRate?.toFixed(2) ?? '–'})
            </span>
          </div>
        </div>

        {inn.yetToBat.length > 0 && (
          <div className="border-t border-line px-4 py-3 text-xs">
            <p className="font-bold tracking-wider text-muted uppercase">Yet to bat</p>
            <p className="mt-1 leading-relaxed text-ink-2">
              {inn.yetToBat.map((p) => p.name).join(', ')}
            </p>
          </div>
        )}

        {inn.fallOfWickets.length > 0 && (
          <div className="border-t border-line px-4 py-3 text-xs">
            <p className="font-bold tracking-wider text-muted uppercase">Fall of wickets</p>
            <div className="mt-2 flex flex-wrap gap-2">
              {inn.fallOfWickets.map((f) => (
                <span
                  key={f.wicket}
                  className="rounded-lg border border-line bg-surface-2 px-2.5 py-1 text-[11px] text-ink-2 tabular-nums"
                >
                  <strong className="text-wicket">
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
      <div className="ed-card overflow-hidden">
        <div className="border-b border-line px-4 py-3">
          <h3 className="text-sm font-bold text-ink">{inn.bowlingTeam.name} Bowling</h3>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full min-w-[300px] text-left text-xs tabular-nums sm:min-w-[440px] sm:text-sm">
            <caption className="sr-only">{inn.bowlingTeam.name} bowling scorecard</caption>
            <thead className="border-b border-line bg-surface-2 text-[11px] font-bold tracking-wider text-muted uppercase">
              <tr>
                <th scope="col" className="sticky left-0 z-10 bg-surface-2 px-4 py-2.5">
                  Bowler
                </th>
                <th scope="col" className="px-2 py-2.5 text-right">
                  O
                </th>
                <th scope="col" className="hidden px-2 py-2.5 text-right sm:table-cell">
                  M
                </th>
                <th scope="col" className="px-2 py-2.5 text-right">
                  R
                </th>
                <th scope="col" className="px-2 py-2.5 text-right">
                  W
                </th>
                <th scope="col" className="px-3 py-2.5 text-right sm:px-4">
                  Econ
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line/70">
              {inn.bowling.length === 0 && (
                <tr>
                  <td colSpan={6} className="px-4 py-4 text-xs text-muted">
                    No bowling entries yet.
                  </td>
                </tr>
              )}
              {inn.bowling.map((bw) => {
                const rowKey = `bowl-${inn.number}-${bw.id}`;
                const isOpen = expandedRow === rowKey;
                return (
                  <tr key={bw.id}>
                    <td className="sticky left-0 z-10 bg-surface px-4 py-2.5 font-semibold text-ink">
                      <button
                        type="button"
                        onClick={() => setExpandedRow(isOpen ? null : rowKey)}
                        aria-expanded={isOpen}
                        className="flex w-full items-center justify-between gap-2 text-left sm:pointer-events-none"
                      >
                        <span>
                          {bw.name}
                          {isOpen && (
                            <span className="mt-0.5 block text-[11px] font-medium text-muted sm:hidden">
                              Maidens: {bw.maidens}
                            </span>
                          )}
                        </span>
                        <span className="text-muted sm:hidden">
                          {isOpen ? <IconChevronUp /> : <IconChevron />}
                        </span>
                      </button>
                    </td>
                    <td className="px-2 py-2.5 text-right text-ink-2">{bw.overs}</td>
                    <td className="hidden px-2 py-2.5 text-right text-ink-2 sm:table-cell">
                      {bw.maidens}
                    </td>
                    <td className="px-2 py-2.5 text-right text-ink-2">{bw.runs}</td>
                    <td className="px-2 py-2.5 text-right font-bold text-ink">{bw.wickets}</td>
                    <td className="px-3 py-2.5 text-right text-ink-2 sm:px-4">
                      {bw.economy !== null ? bw.economy.toFixed(2) : '–'}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </div>
    </section>
  );
}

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

/**
 * Authoritative current partnership card.
 * Displays partnership total, legal balls, and participating batters without inventing
 * individual partnership contributions that are not persisted across reloads.
 */
export function CurrentPartnershipCard({ view }: { view: LiveView }) {
  const p = view.partnership;
  if (!p) return null;

  const palette = getTeamPalette(view.battingTeam.id);
  const participants =
    p.batters && p.batters.length > 0
      ? p.batters
      : [view.striker, view.nonStriker]
          .filter((x): x is NonNullable<typeof x> => x !== null)
          .map((x) => ({ id: x.id, name: x.name }));
  const sharePct = view.runs > 0 ? Math.min(100, Math.round((p.runs / view.runs) * 100)) : 0;
  const runRate = p.balls > 0 ? ((p.runs * 6) / p.balls).toFixed(2) : null;

  return (
    <section aria-label="Current partnership" className="ed-card p-4">
      <div className="flex items-baseline justify-between gap-2">
        <h2 className="text-sm font-bold tracking-tight text-ink">Current partnership</h2>
        {runRate && (
          <span className="text-xs font-semibold text-muted tabular-nums">RR {runRate}</span>
        )}
      </div>

      <div className="mt-2 flex items-baseline gap-2 tabular-nums">
        <span className="font-display text-3xl font-extrabold leading-none text-ink">{p.runs}</span>
        <span className="text-xs font-semibold text-ink-2">
          run{p.runs === 1 ? '' : 's'} from {p.balls} legal ball{p.balls === 1 ? '' : 's'}
        </span>
      </div>

      {view.runs > 0 && (
        <div className="mt-2.5">
          <div className="mb-1 flex justify-between text-[11px] font-medium text-muted tabular-nums">
            <span>Share of innings total</span>
            <span>{sharePct}%</span>
          </div>
          <div className="h-1.5 w-full overflow-hidden rounded-full bg-surface-2">
            <div
              className="h-full rounded-full transition-[width] duration-300"
              style={{ width: `${sharePct}%`, backgroundColor: palette.primary }}
            />
          </div>
        </div>
      )}

      {participants.length > 0 && (
        <ul className="mt-3 flex flex-wrap gap-2">
          {participants.map((bat) => (
            <li
              key={bat.id}
              className="inline-flex min-w-0 items-center gap-2 rounded-lg bg-surface-2 px-2.5 py-1.5 text-xs font-semibold text-ink"
            >
              <span
                className="grid h-6 w-6 shrink-0 place-items-center rounded-full text-[10px] font-extrabold text-white"
                style={{ backgroundColor: palette.secondary }}
                aria-hidden="true"
              >
                {initials(bat.name)}
              </span>
              <span className="truncate">{bat.name}</span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

interface LeaderItem {
  category: string;
  names: string;
  teamId: string;
  teamCode: string;
  value: string;
  sub: string;
}

/**
 * Compact current-match leaders derived directly from the live scorecard (zero extra requests).
 * Handles ties cleanly by listing every tied player.
 */
export function MatchLeadersCard({ view }: { view: LiveView }) {
  const inningsList = view.scorecard?.innings ?? [];
  const allBat = inningsList.flatMap((inn) =>
    inn.batting.map((b) => ({ ...b, teamId: inn.battingTeam.id, teamCode: inn.battingTeam.code })),
  );
  const allBowl = inningsList.flatMap((inn) =>
    inn.bowling.map((bw) => ({
      ...bw,
      teamId: inn.bowlingTeam.id,
      teamCode: inn.bowlingTeam.code,
    })),
  );

  const leaders: LeaderItem[] = [];

  const maxRuns = Math.max(0, ...allBat.map((b) => b.runs));
  if (maxRuns > 0) {
    const tied = allBat.filter((b) => b.runs === maxRuns);
    leaders.push({
      category: 'Top scorer',
      names: tied.map((b) => b.name).join(', '),
      teamId: tied[0]!.teamId,
      teamCode: tied[0]!.teamCode,
      value: `${maxRuns}`,
      sub: tied.length > 1 ? 'tied' : `${tied[0]!.balls}b`,
    });
  }

  const maxWkts = Math.max(0, ...allBowl.map((bw) => bw.wickets));
  if (maxWkts > 0) {
    const best = allBowl.filter((bw) => bw.wickets === maxWkts);
    const minRuns = Math.min(...best.map((bw) => bw.runs));
    const tied = best.filter((bw) => bw.runs === minRuns);
    leaders.push({
      category: 'Top bowler',
      names: tied.map((bw) => bw.name).join(', '),
      teamId: tied[0]!.teamId,
      teamCode: tied[0]!.teamCode,
      value: `${maxWkts}/${minRuns}`,
      sub: tied.length > 1 ? 'tied' : `${tied[0]!.overs} ov`,
    });
  }

  const maxSixes = Math.max(0, ...allBat.map((b) => b.sixes));
  if (maxSixes > 0) {
    const tied = allBat.filter((b) => b.sixes === maxSixes);
    leaders.push({
      category: 'Most sixes',
      names: tied.map((b) => b.name).join(', '),
      teamId: tied[0]!.teamId,
      teamCode: tied[0]!.teamCode,
      value: `${maxSixes}`,
      sub: tied.length > 1 ? 'tied' : '6s',
    });
  }

  const maxFours = Math.max(0, ...allBat.map((b) => b.fours));
  if (maxFours > 0) {
    const tied = allBat.filter((b) => b.fours === maxFours);
    leaders.push({
      category: 'Most fours',
      names: tied.map((b) => b.name).join(', '),
      teamId: tied[0]!.teamId,
      teamCode: tied[0]!.teamCode,
      value: `${maxFours}`,
      sub: tied.length > 1 ? 'tied' : '4s',
    });
  }

  return (
    <section aria-label="Match leaders" className="ed-card p-4">
      <h2 className="text-sm font-bold tracking-tight text-ink">Match leaders</h2>

      {leaders.length === 0 ? (
        <p className="mt-2.5 text-xs text-muted">
          Leaders will appear once runs or wickets are recorded.
        </p>
      ) : (
        <ul className="mt-3 divide-y divide-line/70">
          {leaders.map((item) => {
            const p = getTeamPalette(item.teamId);
            return (
              <li key={item.category} className="flex items-center justify-between gap-2 py-2">
                <div className="flex min-w-0 items-center gap-2.5">
                  <span
                    className="grid h-7 w-7 shrink-0 place-items-center rounded-full text-[10px] font-extrabold text-white"
                    style={{ backgroundColor: p.secondary }}
                    aria-hidden="true"
                  >
                    {item.teamCode.slice(0, 2)}
                  </span>
                  <div className="min-w-0">
                    <p className="text-[11px] font-semibold text-muted">{item.category}</p>
                    <p className="truncate text-xs font-bold text-ink" title={item.names}>
                      {item.names}
                    </p>
                  </div>
                </div>
                <div className="shrink-0 text-right tabular-nums">
                  <p className="font-display text-xl font-extrabold leading-none text-ink">
                    {item.value}
                  </p>
                  <p className="text-[10px] font-medium text-muted">{item.sub}</p>
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}

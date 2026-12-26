import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Line,
  LineChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { getTeamPalette } from '@/components/TeamCrest';
import type { LiveView, ScorecardInnings } from '@/lib/live/liveState';

export interface ManhattanRow {
  over: string;
  overNo: number;
  runs: number;
  wickets: number;
  legalBalls: number;
  complete: boolean;
}

export interface WormRow {
  over: string;
  overNo: number;
  inn1?: number;
  inn2?: number;
  inn1Wkts?: number;
  inn2Wkts?: number;
}

export interface BreakdownPart {
  label: string;
  runs: number;
  color: string;
  detail: string;
}

export function buildManhattanData(inn: ScorecardInnings): ManhattanRow[] {
  return (inn.overByOver ?? []).map((o) => ({
    over: String(o.over),
    overNo: o.over,
    runs: o.runs,
    wickets: o.wickets,
    legalBalls: o.legalBalls,
    complete: o.complete,
  }));
}

export function buildWormData(inningsList: ScorecardInnings[]): WormRow[] {
  const inn1 = inningsList.find((i) => i.number === 1);
  const inn2 = inningsList.find((i) => i.number === 2);
  const map = new Map<number, WormRow>();

  let sum1 = 0;
  for (const o of inn1?.overByOver ?? []) {
    sum1 += o.runs;
    map.set(o.over, { over: String(o.over), overNo: o.over, inn1: sum1, inn1Wkts: o.wickets });
  }
  let sum2 = 0;
  for (const o of inn2?.overByOver ?? []) {
    sum2 += o.runs;
    const prev = map.get(o.over) ?? { over: String(o.over), overNo: o.over };
    map.set(o.over, { ...prev, inn2: sum2, inn2Wkts: o.wickets });
  }
  return Array.from(map.values()).sort((a, b) => a.overNo - b.overNo);
}

export function buildScoringBreakdown(inn: ScorecardInnings): BreakdownPart[] {
  const fours = inn.batting.reduce((acc, r) => acc + r.fours, 0);
  const sixes = inn.batting.reduce((acc, r) => acc + r.sixes, 0);
  const totalBatRuns = inn.batting.reduce((acc, r) => acc + r.runs, 0);
  const fourRuns = fours * 4;
  const sixRuns = sixes * 6;
  const runningRuns = Math.max(0, totalBatRuns - fourRuns - sixRuns);
  const extras = inn.extras.total;
  return [
    { label: 'Running (1s–3s)', runs: runningRuns, color: '#0B1736', detail: 'Off the bat' },
    { label: 'Fours', runs: fourRuns, color: '#1D5FE3', detail: `${fours} × 4` },
    { label: 'Sixes', runs: sixRuns, color: '#6D28D9', detail: `${sixes} × 6` },
    {
      label: 'Extras',
      runs: extras,
      color: '#D97706',
      detail: `wd ${inn.extras.wides}, nb ${inn.extras.noBalls}, b ${inn.extras.byes}, lb ${inn.extras.legByes}`,
    },
  ];
}

export function buildPhaseStats(inn: ScorecardInnings): Array<{
  label: string;
  range: string;
  runs: number;
  wickets: number;
  oversPlayed: number;
}> {
  const overs = inn.overByOver ?? [];
  const defs = [
    { label: 'Powerplay', range: 'Overs 1–6', min: 1, max: 6 },
    { label: 'Middle overs', range: 'Overs 7–15', min: 7, max: 15 },
    { label: 'Death overs', range: 'Overs 16–20', min: 16, max: 20 },
  ];
  return defs
    .map((d) => {
      const slice = overs.filter((o) => o.over >= d.min && o.over <= d.max && o.legalBalls > 0);
      return {
        label: d.label,
        range: d.range,
        runs: slice.reduce((s, o) => s + o.runs, 0),
        wickets: slice.reduce((s, o) => s + o.wickets, 0),
        oversPlayed: slice.length,
      };
    })
    .filter((p) => p.oversPlayed > 0);
}

/**
 * Interactive cricket analytics (lazy-loaded so Recharts never bloats the initial landing chunk).
 * Charts use exclusively authoritative over-by-over and scoring totals from the match state.
 */
export function MatchAnalytics({
  view,
  compact = false,
  showPhaseBreakdown = true,
  onRefresh,
}: {
  view: LiveView | null;
  compact?: boolean;
  showPhaseBreakdown?: boolean;
  onRefresh?: () => void;
}) {
  const inningsList = view?.scorecard?.innings ?? [];
  const activeInn =
    inningsList.find((i) => i.number === view?.innings) ??
    inningsList[inningsList.length - 1] ??
    null;
  const isLagging = Boolean(
    view && view.scorecardSeq !== undefined && view.scorecardSeq < view.lastApplied,
  );

  if (!view || !activeInn) {
    return (
      <section aria-label="Match analytics" className="ed-card p-6 text-center">
        <h2 className="text-base font-bold text-ink">Match Analytics</h2>
        <p className="mt-2 text-sm text-muted">
          Analytics will appear once deliveries are recorded in this match.
        </p>
      </section>
    );
  }

  const manhattan = buildManhattanData(activeInn);
  const worm = buildWormData(inningsList);
  const breakdown = buildScoringBreakdown(activeInn);
  const phases = buildPhaseStats(activeInn);
  const totalRuns = activeInn.runs;
  const boundaryRuns = breakdown
    .filter((b) => b.label === 'Fours' || b.label === 'Sixes')
    .reduce((acc, b) => acc + b.runs, 0);
  const boundaryPct = totalRuns > 0 ? Math.round((boundaryRuns / totalRuns) * 100) : 0;
  const runningPct =
    totalRuns > 0
      ? Math.round(
          ((breakdown.find((b) => b.label.startsWith('Running'))?.runs ?? 0) / totalRuns) * 100,
        )
      : 0;
  const target = view.target !== null && view.target > 0 ? view.target : null;

  const inn1 = inningsList.find((i) => i.number === 1);
  const inn2 = inningsList.find((i) => i.number === 2);
  const pActive = getTeamPalette(activeInn.battingTeam.id);
  const p1 = getTeamPalette(inn1?.battingTeam.id ?? 'mon');
  const p2 = getTeamPalette(inn2?.battingTeam.id ?? 'tha');

  const maxBar = Math.max(12, ...manhattan.map((m) => m.runs));
  const wormMaxY = Math.max(
    target ? target + 8 : 0,
    12,
    ...worm.map((w) => Math.max(w.inn1 ?? 0, w.inn2 ?? 0)),
  );

  return (
    <section aria-label="Match analytics" className="space-y-4">
      {isLagging && (
        <div
          role="status"
          className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-warn/35 bg-warn/10 px-3.5 py-2 text-xs text-ink"
        >
          <span className="font-medium tabular-nums">
            Charts show data through <strong>{activeInn.overs} ov</strong> ({activeInn.runs}/
            {activeInn.wickets}). Live score is {view.overs} ov ({view.runs}/{view.wickets}).
          </span>
          {onRefresh && (
            <button
              type="button"
              onClick={onRefresh}
              className="rounded-lg border border-warn/60 bg-surface px-2.5 py-1 text-[11px] font-bold text-ink hover:border-accent"
            >
              Refresh
            </button>
          )}
        </div>
      )}
      <div
        className={
          compact
            ? 'grid grid-cols-1 gap-4 xl:grid-cols-2'
            : 'grid grid-cols-1 gap-4 lg:grid-cols-2'
        }
      >
        {/* PRIORITY A: Runs per Over (Manhattan) */}
        <div className="ed-card p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="text-sm font-bold tracking-tight text-ink">Runs per over</h2>
              <p className="text-xs text-muted">
                {activeInn.battingTeam.name} · Inn {activeInn.number} (striped bar = over in
                progress)
              </p>
            </div>
            <span className="inline-flex items-center gap-1.5 text-[11px] font-semibold text-wicket">
              <span className="h-2 w-2 rounded-full bg-wicket" aria-hidden="true" />
              Wicket
            </span>
          </div>

          {manhattan.length === 0 ? (
            <p className="py-12 text-center text-xs text-muted">
              No overs recorded yet in this innings.
            </p>
          ) : (
            <div
              className="mt-3 h-52 w-full"
              role="img"
              aria-label={`Manhattan bar chart of runs per over for ${activeInn.battingTeam.name}`}
            >
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={manhattan} margin={{ top: 14, right: 6, left: -18, bottom: 0 }}>
                  <defs>
                    <pattern
                      id="kb-partial-stripe"
                      width="6"
                      height="6"
                      patternUnits="userSpaceOnUse"
                      patternTransform="rotate(45)"
                    >
                      <rect width="6" height="6" fill={pActive.primary} fillOpacity={0.35} />
                      <line
                        x1="0"
                        y1="0"
                        x2="0"
                        y2="6"
                        stroke={pActive.primary}
                        strokeWidth="2.5"
                      />
                    </pattern>
                  </defs>
                  <CartesianGrid strokeDasharray="3 3" stroke="var(--kb-line)" vertical={false} />
                  <XAxis
                    dataKey="over"
                    tick={{ fontSize: 11, fill: 'var(--kb-muted)' }}
                    axisLine={false}
                    tickLine={false}
                  />
                  <YAxis
                    domain={[0, maxBar]}
                    allowDecimals={false}
                    tick={{ fontSize: 11, fill: 'var(--kb-muted)' }}
                    axisLine={false}
                    tickLine={false}
                  />
                  <Tooltip
                    cursor={{ fill: 'var(--kb-surface-2)' }}
                    contentStyle={{
                      backgroundColor: 'var(--kb-surface)',
                      border: '1px solid var(--kb-line-strong)',
                      borderRadius: '0.75rem',
                      fontSize: '12px',
                      color: 'var(--kb-ink)',
                    }}
                    formatter={(val, _name, item) => {
                      const p = item.payload as ManhattanRow;
                      return [
                        `${String(val)} runs${p.wickets > 0 ? ` · ${p.wickets} wkt` : ''}${p.complete ? '' : ` (partial, ${p.legalBalls} legal ball${p.legalBalls === 1 ? '' : 's'})`}`,
                        `Over ${p.over}`,
                      ];
                    }}
                    labelFormatter={() => ''}
                  />
                  <Bar
                    dataKey="runs"
                    isAnimationActive={false}
                    radius={[6, 6, 0, 0]}
                    maxBarSize={28}
                    label={({ x, y, width, index }) => {
                      const row = manhattan[Number(index)];
                      if (!row || row.wickets === 0) return null;
                      const cx = Number(x) + Number(width) / 2;
                      const cy = Math.max(8, Number(y) - 6);
                      return (
                        <circle
                          cx={cx}
                          cy={cy}
                          r={4}
                          fill="#C81E36"
                          stroke="#FFFFFF"
                          strokeWidth={1.5}
                        />
                      );
                    }}
                  >
                    {manhattan.map((row) => (
                      <Cell
                        key={row.overNo}
                        fill={row.complete ? pActive.primary : 'url(#kb-partial-stripe)'}
                        fillOpacity={row.complete ? 0.94 : 1}
                        stroke={row.complete ? 'none' : pActive.primary}
                        strokeWidth={row.complete ? 0 : 1}
                      />
                    ))}
                  </Bar>
                </BarChart>
              </ResponsiveContainer>
            </div>
          )}
        </div>

        {/* PRIORITY B: Cumulative Scoring (Worm) */}
        <div className="ed-card p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="text-sm font-bold tracking-tight text-ink">Cumulative scoring</h2>
              <p className="text-xs text-muted">Runs progression across overs</p>
            </div>
            <div className="flex items-center gap-3 text-[11px] font-semibold">
              {inn1 && (
                <span className="inline-flex items-center gap-1.5 text-ink-2">
                  <span
                    className="h-2 w-2 rounded-full"
                    style={{ backgroundColor: p1.primary }}
                    aria-hidden="true"
                  />
                  {inn1.battingTeam.code}
                </span>
              )}
              {inn2 && (
                <span className="inline-flex items-center gap-1.5 text-ink-2">
                  <span
                    className="h-2 w-2 rounded-full"
                    style={{ backgroundColor: p2.primary }}
                    aria-hidden="true"
                  />
                  {inn2.battingTeam.code}
                </span>
              )}
            </div>
          </div>

          {worm.length === 0 ? (
            <p className="py-12 text-center text-xs text-muted">
              Cumulative progression starts after the first delivery.
            </p>
          ) : (
            <div
              className="mt-3 h-52 w-full"
              role="img"
              aria-label="Cumulative scoring worm chart comparing innings progression"
            >
              <ResponsiveContainer width="100%" height="100%">
                <LineChart data={worm} margin={{ top: 14, right: 8, left: -16, bottom: 0 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="var(--kb-line)" vertical={false} />
                  <XAxis
                    dataKey="over"
                    tick={{ fontSize: 11, fill: 'var(--kb-muted)' }}
                    axisLine={false}
                    tickLine={false}
                  />
                  <YAxis
                    domain={[0, wormMaxY]}
                    allowDecimals={false}
                    tick={{ fontSize: 11, fill: 'var(--kb-muted)' }}
                    axisLine={false}
                    tickLine={false}
                  />
                  {target !== null && (
                    <ReferenceLine
                      y={target}
                      stroke="#C8F53B"
                      strokeWidth={1.5}
                      strokeDasharray="5 4"
                      label={{
                        value: `Target ${target}`,
                        position: 'insideTopRight',
                        fill: 'var(--kb-ink-2)',
                        fontSize: 10,
                        fontWeight: 700,
                      }}
                    />
                  )}
                  <Tooltip
                    contentStyle={{
                      backgroundColor: 'var(--kb-surface)',
                      border: '1px solid var(--kb-line-strong)',
                      borderRadius: '0.75rem',
                      fontSize: '12px',
                      color: 'var(--kb-ink)',
                    }}
                    labelFormatter={(label) => `After over ${String(label)}`}
                  />
                  {inn1 && (
                    <Line
                      type="linear"
                      isAnimationActive={false}
                      dataKey="inn1"
                      name={`${inn1.battingTeam.code} (Inn 1)`}
                      stroke={p1.primary}
                      strokeWidth={2.5}
                      dot={(props) => {
                        const payload = props.payload as WormRow;
                        if (
                          payload.inn1 === null ||
                          payload.inn1 === undefined ||
                          !Number.isFinite(Number(props.cy))
                        ) {
                          return <g key={`i1-empty-${payload.overNo}`} />;
                        }
                        if (!payload.inn1Wkts) {
                          return (
                            <circle
                              key={`i1-${payload.overNo}`}
                              cx={props.cx}
                              cy={props.cy}
                              r={2}
                              fill={p1.primary}
                            />
                          );
                        }
                        return (
                          <circle
                            key={`i1w-${payload.overNo}`}
                            cx={props.cx}
                            cy={props.cy}
                            r={4.5}
                            fill="#C81E36"
                            stroke="#FFFFFF"
                            strokeWidth={1.5}
                          />
                        );
                      }}
                    />
                  )}
                  {inn2 && (
                    <Line
                      type="linear"
                      isAnimationActive={false}
                      dataKey="inn2"
                      name={`${inn2.battingTeam.code} (Inn 2)`}
                      stroke={p2.primary}
                      strokeWidth={2.5}
                      dot={(props) => {
                        const payload = props.payload as WormRow;
                        if (
                          payload.inn2 === null ||
                          payload.inn2 === undefined ||
                          !Number.isFinite(Number(props.cy))
                        ) {
                          return <g key={`i2-empty-${payload.overNo}`} />;
                        }
                        if (!payload.inn2Wkts) {
                          return (
                            <circle
                              key={`i2-${payload.overNo}`}
                              cx={props.cx}
                              cy={props.cy}
                              r={2}
                              fill={p2.primary}
                            />
                          );
                        }
                        return (
                          <circle
                            key={`i2w-${payload.overNo}`}
                            cx={props.cx}
                            cy={props.cy}
                            r={4.5}
                            fill="#C81E36"
                            stroke="#FFFFFF"
                            strokeWidth={1.5}
                          />
                        );
                      }}
                    />
                  )}
                </LineChart>
              </ResponsiveContainer>
            </div>
          )}
        </div>
      </div>

      {/* PRIORITY C: Exact Scoring Breakdown (sums to 100% of total runs) */}
      <div className="ed-card p-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-sm font-bold tracking-tight text-ink">
              Scoring breakdown · {activeInn.battingTeam.code}
            </h2>
            <p className="text-[11px] font-medium text-muted tabular-nums">
              {totalRuns > 0
                ? `${boundaryPct}% from boundaries · ${runningPct}% running between wickets`
                : 'Runs breakdown updates with each delivery'}
            </p>
          </div>
          <span className="text-xs font-semibold text-ink-2 tabular-nums">
            {totalRuns} total run{totalRuns === 1 ? '' : 's'}
          </span>
        </div>

        <div className="mt-3 flex h-3 w-full overflow-hidden rounded-full bg-surface-2">
          {totalRuns > 0 &&
            breakdown.map((part) => {
              if (part.runs <= 0) return null;
              return (
                <div
                  key={part.label}
                  title={`${part.label}: ${part.runs} runs (${part.detail})`}
                  style={{
                    width: `${(part.runs / totalRuns) * 100}%`,
                    backgroundColor: part.color,
                  }}
                />
              );
            })}
        </div>

        <dl className="mt-3 grid grid-cols-2 gap-3 text-xs tabular-nums sm:grid-cols-4">
          {breakdown.map((part) => (
            <div key={part.label} className="rounded-lg bg-surface-2 px-3 py-2">
              <dt className="flex items-center gap-1.5 font-medium text-muted">
                <span
                  className="h-2 w-2 shrink-0 rounded-full"
                  style={{ backgroundColor: part.color }}
                  aria-hidden="true"
                />
                {part.label}
              </dt>
              <dd className="mt-0.5 flex items-baseline justify-between gap-2">
                <span className="font-display text-lg font-bold text-ink">{part.runs}</span>
                <span className="truncate text-[11px] text-muted">{part.detail}</span>
              </dd>
            </div>
          ))}
        </dl>
      </div>

      {/* Phase breakdown (Powerplay / Middle / Death — real overByOver sums only) */}
      {showPhaseBreakdown && phases.length > 0 && (
        <div className="ed-card p-4">
          <h2 className="text-sm font-bold tracking-tight text-ink">
            Phase breakdown · {activeInn.battingTeam.code}
          </h2>
          <dl className="mt-3 grid grid-cols-1 gap-2.5 text-xs tabular-nums sm:grid-cols-3">
            {phases.map((ph) => (
              <div
                key={ph.label}
                className="rounded-lg border border-line bg-surface-2 px-3 py-2.5"
              >
                <dt className="flex items-baseline justify-between gap-2 font-semibold text-muted">
                  <span>{ph.label}</span>
                  <span className="text-[11px] font-normal">{ph.range}</span>
                </dt>
                <dd className="mt-1 flex items-baseline gap-2">
                  <span className="font-display text-2xl font-extrabold leading-none text-ink">
                    {ph.runs}/{ph.wickets}
                  </span>
                  <span className="text-[11px] text-muted">
                    ({ph.oversPlayed} ov{ph.oversPlayed === 1 ? '' : 's'})
                  </span>
                </dd>
              </div>
            ))}
          </dl>
        </div>
      )}
    </section>
  );
}

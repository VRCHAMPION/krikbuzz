/**
 * The live scoreboard as a pure function of deliveries.
 *
 * `LiveView` is built from a snapshot and then advanced one delivery at a time. A delivery is
 * applied only when its seq is exactly lastApplied + 1: older ones are duplicates (ignored,
 * so a repeated frame can never add runs twice) and newer ones mean a gap (the caller must
 * reconnect with `since = lastApplied` to have the server replay the missing deliveries).
 */

export interface TeamRef {
  id: string;
  code: string;
  name: string;
}

export interface Person {
  id: string;
  name: string;
}

export interface BatterFigures extends Person {
  runs: number;
  balls: number;
}

export interface PredictionWindow {
  innings: number;
  nextOpenOver: number | null;
}

export interface Ball {
  seq: number;
  cycle: number;
  innings: number;
  label: string;
  isLegal: boolean;
  battingTeam: TeamRef;
  bowler: Person;
  runsOffBat: number;
  extras: { type: string; runs: number };
  totalRuns: number;
  boundary: number | null;
  wicket: { kind: string; playerOut: Person; text: string | null } | null;
  scoreAfter: { runs: number; wickets: number; legalBalls: number; overs: string };
  crease: { striker: BatterFigures | null; nonStriker: BatterFigures | null };
  bowlerFigures: { id: string; legalBalls: number; runs: number; wickets: number };
  target: number | null;
  inningsEnd: string | null;
  result: { text: string | null } | null;
  predictionWindow?: PredictionWindow;
  timestamp: string;
}

export interface RecentBall {
  seq: number;
  label: string;
  text: string;
  wicket: boolean;
  boundary: boolean;
}

export interface RecentItem {
  seq: number;
  label: string;
  extraType: string;
  totalRuns: number;
  runsOffBat: number;
  boundary: number | null;
  wicket: boolean;
}

export interface Snapshot {
  matchId: string;
  simulated: boolean;
  status: string;
  cycle: { no: number; teams: TeamRef[] };
  latestSeq: number;
  scoreboard: {
    innings: number;
    battingTeam: TeamRef;
    runs: number;
    wickets: number;
    overs: string;
    legalBalls: number;
    runRate: number | null;
    target: number | null;
    striker: BatterFigures | null;
    nonStriker: BatterFigures | null;
    bowler: (Person & { overs: string; runs: number; wickets: number }) | null;
  };
  recent: RecentItem[];
  predictionWindow?: PredictionWindow;
  result: { text: string | null } | null;
}

export interface BowlerView {
  name: string;
  overs: string;
  runs: number;
  wickets: number;
}

export interface LiveView {
  cycle: number;
  teams: TeamRef[];
  innings: number;
  battingTeam: TeamRef;
  runs: number;
  wickets: number;
  overs: string;
  runRate: number | null;
  target: number | null;
  striker: BatterFigures | null;
  nonStriker: BatterFigures | null;
  bowler: BowlerView | null;
  recent: RecentBall[];
  lastApplied: number;
  result: string | null;
  predictionWindow: PredictionWindow | null;
  /** The cycle changed under us: team names may be wrong until a fresh snapshot arrives. */
  needsSnapshot: boolean;
}

export const RECENT_LIMIT = 12;

export function deliveryText(item: {
  extraType: string;
  totalRuns: number;
  runsOffBat: number;
  boundary: number | null;
  wicket: boolean;
}): string {
  if (item.wicket) return 'W';
  if (item.extraType === 'wide') return item.totalRuns > 1 ? `${item.totalRuns}wd` : 'Wd';
  if (item.extraType === 'no_ball') return item.runsOffBat > 0 ? `${item.runsOffBat}nb` : 'Nb';
  if (item.boundary) return String(item.boundary);
  if (item.extraType === 'bye') return `${item.totalRuns}b`;
  if (item.extraType === 'leg_bye') return `${item.totalRuns}lb`;
  return item.totalRuns === 0 ? '•' : String(item.totalRuns);
}

export function rate(runs: number, legalBalls: number): number | null {
  return legalBalls > 0 ? Math.round((runs * 6 * 100) / legalBalls) / 100 : null;
}

export function viewFromSnapshot(s: Snapshot): LiveView {
  const b = s.scoreboard;
  return {
    cycle: s.cycle.no,
    teams: s.cycle.teams,
    innings: b.innings,
    battingTeam: b.battingTeam,
    runs: b.runs,
    wickets: b.wickets,
    overs: b.overs,
    runRate: b.runRate,
    target: b.target,
    striker: b.striker,
    nonStriker: b.nonStriker,
    bowler: b.bowler && {
      name: b.bowler.name,
      overs: b.bowler.overs,
      runs: b.bowler.runs,
      wickets: b.bowler.wickets,
    },
    recent: s.recent.slice(-RECENT_LIMIT).map((r) => ({
      seq: r.seq,
      label: r.label,
      text: deliveryText(r),
      wicket: r.wicket,
      boundary: r.boundary !== null,
    })),
    lastApplied: s.latestSeq,
    result: s.result?.text ?? null,
    predictionWindow: s.predictionWindow ?? null,
    needsSnapshot: false,
  };
}

export type SnapshotOutcome = 'accepted' | 'duplicate' | 'stale';

/**
 * Monotonic snapshot acceptance ordered by `(cycle, latestSeq)`.
 *
 * - Older cycles never overwrite a newer cycle (even if a delayed HTTP response arrives during
 *   WebSocket recovery).
 * - Within the same cycle, older sequences are rejected and equal sequences are treated as
 *   duplicates unless the view still needs authoritative metadata (`needsSnapshot`).
 * - A newer cycle at the same or higher sequence (for example an administrator-triggered match
 *   reset that does not emit a delivery) is accepted.
 * - `force` bypasses monotonicity only when the server explicitly reports `sinceAhead` or a
 *   far-behind cross-cycle resync is required.
 */
export function mergeSnapshot(
  current: LiveView | null,
  snapshot: Snapshot,
  { force = false }: { force?: boolean } = {},
): { view: LiveView; outcome: SnapshotOutcome } {
  if (!current || force) {
    return { view: viewFromSnapshot(snapshot), outcome: 'accepted' };
  }
  if (snapshot.cycle.no < current.cycle) {
    return { view: current, outcome: 'stale' };
  }
  if (snapshot.cycle.no > current.cycle) {
    if (snapshot.latestSeq < current.lastApplied) {
      return { view: current, outcome: 'stale' };
    }
    return { view: viewFromSnapshot(snapshot), outcome: 'accepted' };
  }
  if (snapshot.latestSeq < current.lastApplied) {
    return { view: current, outcome: 'stale' };
  }
  if (snapshot.latestSeq === current.lastApplied) {
    if (current.needsSnapshot) {
      return { view: viewFromSnapshot(snapshot), outcome: 'accepted' };
    }
    return { view: current, outcome: 'duplicate' };
  }
  return { view: viewFromSnapshot(snapshot), outcome: 'accepted' };
}

export type ApplyOutcome = 'applied' | 'duplicate' | 'gap';

export function applyBall(view: LiveView, ball: Ball): { view: LiveView; outcome: ApplyOutcome } {
  if (ball.seq <= view.lastApplied) return { view, outcome: 'duplicate' };
  if (ball.seq > view.lastApplied + 1) return { view, outcome: 'gap' };
  const item: RecentBall = {
    seq: ball.seq,
    label: ball.label,
    text: deliveryText({
      extraType: ball.extras.type,
      totalRuns: ball.totalRuns,
      runsOffBat: ball.runsOffBat,
      boundary: ball.boundary,
      wicket: ball.wicket !== null,
    }),
    wicket: ball.wicket !== null,
    boundary: ball.boundary !== null,
  };
  const cycleChanged = ball.cycle !== view.cycle;
  const next: LiveView = {
    ...view,
    cycle: ball.cycle,
    innings: ball.innings,
    battingTeam: ball.battingTeam,
    runs: ball.scoreAfter.runs,
    wickets: ball.scoreAfter.wickets,
    overs: ball.scoreAfter.overs,
    runRate: rate(ball.scoreAfter.runs, ball.scoreAfter.legalBalls),
    target: ball.target,
    striker: ball.crease.striker,
    nonStriker: ball.crease.nonStriker,
    bowler: {
      name: ball.bowler.name,
      overs: `${Math.floor(ball.bowlerFigures.legalBalls / 6)}.${ball.bowlerFigures.legalBalls % 6}`,
      runs: ball.bowlerFigures.runs,
      wickets: ball.bowlerFigures.wickets,
    },
    recent: [...(cycleChanged ? [] : view.recent), item].slice(-RECENT_LIMIT),
    lastApplied: ball.seq,
    result: ball.result?.text ?? null,
    predictionWindow: ball.predictionWindow ?? view.predictionWindow,
    needsSnapshot: view.needsSnapshot || cycleChanged,
  };
  return { view: next, outcome: 'applied' };
}

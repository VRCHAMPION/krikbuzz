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

export type CommentaryStatus = 'pending' | 'in_progress' | 'delayed' | 'ready' | 'unavailable';

export interface CommentaryUpdate {
  cycle: number;
  ballSeq: number;
  status: CommentaryStatus;
  commentary?: string | null;
}

export interface Ball {
  seq: number;
  cycle: number;
  innings: number;
  label: string;
  isLegal: boolean;
  battingTeam: TeamRef;
  batter?: Person;
  nonStriker?: Person;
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
  commentary?: string | null;
  commentaryStatus?: CommentaryStatus;
  timestamp: string;
}

export interface ScorecardBatterRow {
  id: string;
  name: string;
  status: string;
  dismissal: string | null;
  runs: number;
  balls: number;
  fours: number;
  sixes: number;
  strikeRate: number | null;
}

export interface ScorecardBowlerRow {
  id: string;
  name: string;
  overs: string;
  maidens: number;
  runs: number;
  wickets: number;
  economy: number | null;
}

export interface ScorecardInnings {
  number: number;
  battingTeam: TeamRef;
  bowlingTeam: TeamRef;
  runs: number;
  wickets: number;
  overs: string;
  legalBalls: number;
  runRate: number | null;
  target: number | null;
  ended: string | null;
  batting: ScorecardBatterRow[];
  yetToBat: Person[];
  extras: { wides: number; noBalls: number; byes: number; legByes: number; total: number };
  fallOfWickets: Array<{ wicket: number; runs: number; overs: string; batter: string }>;
  bowling: ScorecardBowlerRow[];
}

export interface MatchScorecard {
  innings: ScorecardInnings[];
}

export interface RecentBall {
  seq: number;
  label: string;
  innings?: number;
  text: string;
  extraType?: string;
  totalRuns?: number;
  boundaryKind?: number | null;
  wicket: boolean;
  boundary: boolean;
  wicketText?: string | null;
  bowlerName?: string;
  batterName?: string;
  scoreAfterText?: string;
  commentary: string | null;
  commentaryStatus: CommentaryStatus;
}

export interface RecentItem {
  seq: number;
  label: string;
  innings?: number;
  extraType: string;
  totalRuns: number;
  runsOffBat: number;
  boundary: number | null;
  wicket: boolean;
  commentary?: string | null;
  commentaryStatus?: CommentaryStatus;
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
    bowlingTeam?: TeamRef;
    runs: number;
    wickets: number;
    overs: string;
    legalBalls: number;
    ballsRemaining?: number;
    runRate: number | null;
    target: number | null;
    runsRequired?: number | null;
    requiredRunRate?: number | null;
    striker: BatterFigures | null;
    nonStriker: BatterFigures | null;
    bowler: (Person & { overs: string; runs: number; wickets: number }) | null;
    partnership?: { runs: number; balls: number } | null;
    previousInnings?: { runs: number; wickets: number; overs: string; team: TeamRef } | null;
  };
  scorecard?: MatchScorecard;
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
  simulated?: boolean;
  status?: string;
  teams: TeamRef[];
  innings: number;
  battingTeam: TeamRef;
  bowlingTeam?: TeamRef;
  runs: number;
  wickets: number;
  overs: string;
  legalBalls?: number;
  ballsRemaining?: number;
  runRate: number | null;
  target: number | null;
  runsRequired?: number | null;
  requiredRunRate?: number | null;
  striker: BatterFigures | null;
  nonStriker: BatterFigures | null;
  bowler: BowlerView | null;
  partnership?: { runs: number; balls: number } | null;
  previousInnings?: { runs: number; wickets: number; overs: string; team: TeamRef } | null;
  scorecard?: MatchScorecard;
  scorecardSeq?: number;
  recent: RecentBall[];
  /** Bounded buffer for commentary updates arriving before their corresponding `ball` frame. */
  pendingCommentary?: Record<number, CommentaryUpdate>;
  lastApplied: number;
  result: string | null;
  predictionWindow: PredictionWindow | null;
  /** The cycle changed under us: team names may be wrong until a fresh snapshot arrives. */
  needsSnapshot: boolean;
}

export const RECENT_LIMIT = 12;
export const MAX_COMMENTARY_BUFFER = 64;

const COMMENTARY_RANK: Record<CommentaryStatus, number> = {
  pending: 0,
  in_progress: 1,
  delayed: 2,
  unavailable: 3,
  ready: 4,
};

function mergeCommentaryFields(
  prevStatus: CommentaryStatus,
  prevText: string | null,
  nextStatus: CommentaryStatus,
  nextText: string | null | undefined,
): { status: CommentaryStatus; text: string | null } {
  // Never let a stale pending/delayed/unavailable payload overwrite a completed ready line.
  if (COMMENTARY_RANK[nextStatus] < COMMENTARY_RANK[prevStatus]) {
    return { status: prevStatus, text: prevText };
  }
  if (nextStatus === 'ready') {
    return { status: 'ready', text: nextText ?? prevText };
  }
  return { status: nextStatus, text: prevText };
}

function pruneBuffer(
  buffer: Record<number, CommentaryUpdate>,
  minSeqExclusive: number,
): Record<number, CommentaryUpdate> | undefined {
  const entries = Object.entries(buffer)
    .map(([k, v]) => [Number(k), v] as const)
    .filter(([k]) => k > minSeqExclusive)
    .sort((a, b) => a[0] - b[0]);
  const kept = entries.slice(-MAX_COMMENTARY_BUFFER);
  if (kept.length === 0) return undefined;
  return Object.fromEntries(kept);
}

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
    simulated: s.simulated,
    status: s.status,
    teams: s.cycle.teams,
    innings: b.innings,
    battingTeam: b.battingTeam,
    bowlingTeam: b.bowlingTeam,
    runs: b.runs,
    wickets: b.wickets,
    overs: b.overs,
    legalBalls: b.legalBalls,
    ballsRemaining: b.ballsRemaining,
    runRate: b.runRate,
    target: b.target,
    runsRequired: b.runsRequired,
    requiredRunRate: b.requiredRunRate,
    striker: b.striker,
    nonStriker: b.nonStriker,
    bowler: b.bowler && {
      name: b.bowler.name,
      overs: b.bowler.overs,
      runs: b.bowler.runs,
      wickets: b.bowler.wickets,
    },
    partnership: b.partnership,
    previousInnings: b.previousInnings,
    scorecard: s.scorecard,
    scorecardSeq: s.latestSeq,
    recent: s.recent.slice(-RECENT_LIMIT).map((r) => ({
      seq: r.seq,
      label: r.label,
      innings: r.innings,
      text: deliveryText(r),
      extraType: r.extraType,
      totalRuns: r.totalRuns,
      boundaryKind: r.boundary,
      wicket: r.wicket,
      boundary: r.boundary !== null,
      commentary: r.commentary ?? null,
      commentaryStatus: r.commentaryStatus ?? 'pending',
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
    // Keep live hero score strictly monotonic, but allow a newer scorecard snapshot to catch up
    // when a WebSocket ball arrived while the HTTP snapshot was in flight.
    if (snapshot.scorecard && snapshot.latestSeq > (current.scorecardSeq ?? -1)) {
      return {
        view: {
          ...current,
          bowlingTeam: snapshot.scoreboard.bowlingTeam ?? current.bowlingTeam,
          previousInnings: snapshot.scoreboard.previousInnings ?? current.previousInnings,
          scorecard: snapshot.scorecard,
          scorecardSeq: snapshot.latestSeq,
        },
        outcome: 'stale',
      };
    }
    return { view: current, outcome: 'stale' };
  }
  if (snapshot.latestSeq === current.lastApplied) {
    if (current.needsSnapshot) {
      return { view: viewFromSnapshot(snapshot), outcome: 'accepted' };
    }
    if (snapshot.scorecard && snapshot.scorecard !== current.scorecard) {
      return {
        view: {
          ...current,
          bowlingTeam: snapshot.scoreboard.bowlingTeam ?? current.bowlingTeam,
          partnership: snapshot.scoreboard.partnership ?? current.partnership,
          previousInnings: snapshot.scoreboard.previousInnings ?? current.previousInnings,
          scorecard: snapshot.scorecard,
          scorecardSeq: snapshot.latestSeq,
        },
        outcome: 'duplicate',
      };
    }
    return { view: current, outcome: 'duplicate' };
  }
  const incoming = viewFromSnapshot(snapshot);
  if (snapshot.cycle.no === current.cycle) {
    // Preserve any already-ready commentary received live that a slightly older snapshot lacks.
    const prevBySeq = new Map(current.recent.map((r) => [r.seq, r]));
    incoming.recent = incoming.recent.map((item) => {
      const prev = prevBySeq.get(item.seq);
      if (!prev) return item;
      const merged = mergeCommentaryFields(
        prev.commentaryStatus,
        prev.commentary,
        item.commentaryStatus,
        item.commentary,
      );
      return { ...item, commentaryStatus: merged.status, commentary: merged.text };
    });
  }
  return { view: incoming, outcome: 'accepted' };
}

export function applyCommentaryUpdate(view: LiveView, update: CommentaryUpdate): LiveView {
  if (update.cycle !== view.cycle) return view;
  const idx = view.recent.findIndex((r) => r.seq === update.ballSeq);
  if (idx !== -1) {
    const existing = view.recent[idx]!;
    const merged = mergeCommentaryFields(
      existing.commentaryStatus,
      existing.commentary,
      update.status,
      update.commentary,
    );
    if (merged.status === existing.commentaryStatus && merged.text === existing.commentary) {
      return view;
    }
    const nextRecent = view.recent.slice();
    nextRecent[idx] = {
      ...existing,
      commentaryStatus: merged.status,
      commentary: merged.text,
    };
    return { ...view, recent: nextRecent };
  }
  // If the ball hasn't arrived yet, buffer briefly (bounded) so commentary attaches immediately.
  if (update.ballSeq > view.lastApplied) {
    const prevBuf = view.pendingCommentary ?? {};
    const existing = prevBuf[update.ballSeq];
    if (existing) {
      const merged = mergeCommentaryFields(
        existing.status,
        existing.commentary ?? null,
        update.status,
        update.commentary,
      );
      if (merged.status === existing.status && merged.text === (existing.commentary ?? null)) {
        return view;
      }
      const nextBuf = pruneBuffer(
        {
          ...prevBuf,
          [update.ballSeq]: { ...update, status: merged.status, commentary: merged.text },
        },
        view.lastApplied,
      );
      return { ...view, pendingCommentary: nextBuf };
    }
    const nextBuf = pruneBuffer({ ...prevBuf, [update.ballSeq]: update }, view.lastApplied);
    return { ...view, pendingCommentary: nextBuf };
  }
  return view;
}

export type ApplyOutcome = 'applied' | 'duplicate' | 'gap';

export function applyBall(view: LiveView, ball: Ball): { view: LiveView; outcome: ApplyOutcome } {
  if (ball.seq <= view.lastApplied) return { view, outcome: 'duplicate' };
  if (ball.seq > view.lastApplied + 1) return { view, outcome: 'gap' };
  const buffered = view.pendingCommentary?.[ball.seq];
  const baseStatus: CommentaryStatus = ball.commentaryStatus ?? 'pending';
  const baseText: string | null = ball.commentary ?? null;
  const merged =
    buffered && buffered.cycle === ball.cycle
      ? mergeCommentaryFields(baseStatus, baseText, buffered.status, buffered.commentary)
      : { status: baseStatus, text: baseText };
  const item: RecentBall = {
    seq: ball.seq,
    label: ball.label,
    innings: ball.innings,
    text: deliveryText({
      extraType: ball.extras.type,
      totalRuns: ball.totalRuns,
      runsOffBat: ball.runsOffBat,
      boundary: ball.boundary,
      wicket: ball.wicket !== null,
    }),
    extraType: ball.extras.type,
    totalRuns: ball.totalRuns,
    boundaryKind: ball.boundary,
    wicket: ball.wicket !== null,
    boundary: ball.boundary !== null,
    wicketText: ball.wicket?.text ?? null,
    bowlerName: ball.bowler.name,
    batterName: ball.batter?.name ?? ball.crease.striker?.name,
    scoreAfterText: `${ball.scoreAfter.runs}/${ball.scoreAfter.wickets}`,
    commentary: merged.text,
    commentaryStatus: merged.status,
  };
  const cycleChanged = ball.cycle !== view.cycle;
  const nextBuffer = view.pendingCommentary
    ? pruneBuffer(view.pendingCommentary, ball.seq)
    : undefined;
  const legalBalls = ball.scoreAfter.legalBalls;
  const ballsRemaining = Math.max(0, 120 - legalBalls);
  const runsRequired =
    ball.target !== null ? Math.max(0, ball.target - ball.scoreAfter.runs) : null;
  const requiredRunRate =
    runsRequired !== null && ballsRemaining > 0 ? rate(runsRequired, ballsRemaining) : null;
  const inningsChanged = cycleChanged || ball.innings !== view.innings;
  const prevPartnership = inningsChanged ? null : view.partnership;
  const partnership =
    ball.wicket !== null
      ? { runs: 0, balls: 0 }
      : prevPartnership
        ? {
            runs: prevPartnership.runs + ball.totalRuns,
            balls: prevPartnership.balls + (ball.isLegal ? 1 : 0),
          }
        : view.partnership;
  let scorecard = cycleChanged ? undefined : view.scorecard;
  if (scorecard && ball.batter) {
    const innIdx = scorecard.innings.findIndex((i) => i.number === ball.innings);
    if (innIdx !== -1) {
      const targetInn = scorecard.innings[innIdx]!;
      const batIdx = targetInn.batting.findIndex((r) => r.id === ball.batter!.id);
      if (batIdx !== -1) {
        const prevRow = targetInn.batting[batIdx]!;
        const facedBall = ball.extras.type !== 'wide';
        const nextBalls = prevRow.balls + (facedBall ? 1 : 0);
        const nextRuns = prevRow.runs + ball.runsOffBat;
        const nextFours = prevRow.fours + (ball.boundary === 4 && ball.runsOffBat === 4 ? 1 : 0);
        const nextSixes = prevRow.sixes + (ball.boundary === 6 && ball.runsOffBat === 6 ? 1 : 0);
        const nextBatting = targetInn.batting.slice();
        nextBatting[batIdx] = {
          ...prevRow,
          runs: nextRuns,
          balls: nextBalls,
          fours: nextFours,
          sixes: nextSixes,
          strikeRate: nextBalls > 0 ? Math.round((nextRuns * 10000) / nextBalls) / 100 : null,
        };
        const nextInnings = scorecard.innings.slice();
        nextInnings[innIdx] = { ...targetInn, batting: nextBatting };
        scorecard = { innings: nextInnings };
      }
    }
  }
  const next: LiveView = {
    ...view,
    cycle: ball.cycle,
    innings: ball.innings,
    battingTeam: ball.battingTeam,
    runs: ball.scoreAfter.runs,
    wickets: ball.scoreAfter.wickets,
    overs: ball.scoreAfter.overs,
    legalBalls,
    ballsRemaining,
    runRate: rate(ball.scoreAfter.runs, legalBalls),
    target: ball.target,
    runsRequired,
    requiredRunRate,
    striker: ball.crease.striker,
    nonStriker: ball.crease.nonStriker,
    bowler: {
      name: ball.bowler.name,
      overs: `${Math.floor(ball.bowlerFigures.legalBalls / 6)}.${ball.bowlerFigures.legalBalls % 6}`,
      runs: ball.bowlerFigures.runs,
      wickets: ball.bowlerFigures.wickets,
    },
    partnership,
    scorecard,
    recent: [...(cycleChanged ? [] : view.recent), item].slice(-RECENT_LIMIT),
    pendingCommentary: cycleChanged ? undefined : nextBuffer,
    lastApplied: ball.seq,
    result: ball.result?.text ?? null,
    predictionWindow: ball.predictionWindow ?? view.predictionWindow,
    needsSnapshot: view.needsSnapshot || cycleChanged,
  };
  return { view: next, outcome: 'applied' };
}

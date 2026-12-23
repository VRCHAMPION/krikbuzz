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

export interface RecentBall {
  seq: number;
  label: string;
  text: string;
  wicket: boolean;
  boundary: boolean;
  commentary: string | null;
  commentaryStatus: CommentaryStatus;
}

export interface RecentItem {
  seq: number;
  label: string;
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
    return { view: current, outcome: 'stale' };
  }
  if (snapshot.latestSeq === current.lastApplied) {
    if (current.needsSnapshot) {
      return { view: viewFromSnapshot(snapshot), outcome: 'accepted' };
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
    text: deliveryText({
      extraType: ball.extras.type,
      totalRuns: ball.totalRuns,
      runsOffBat: ball.runsOffBat,
      boundary: ball.boundary,
      wicket: ball.wicket !== null,
    }),
    wicket: ball.wicket !== null,
    boundary: ball.boundary !== null,
    commentary: merged.text,
    commentaryStatus: merged.status,
  };
  const cycleChanged = ball.cycle !== view.cycle;
  const nextBuffer = view.pendingCommentary
    ? pruneBuffer(view.pendingCommentary, ball.seq)
    : undefined;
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
    pendingCommentary: cycleChanged ? undefined : nextBuffer,
    lastApplied: ball.seq,
    result: ball.result?.text ?? null,
    predictionWindow: ball.predictionWindow ?? view.predictionWindow,
    needsSnapshot: view.needsSnapshot || cycleChanged,
  };
  return { view: next, outcome: 'applied' };
}

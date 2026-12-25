/**
 * Pure, deterministic "While you were away" catch-up summary derived strictly from
 * contiguous WebSocket-replayed deliveries between disconnect and `replay_complete`.
 * Zero external AI calls, bounded memory, never subtracts across innings or match cycles.
 */

import type { Ball } from './liveState';

export const MAX_REPLAY_BUFFER = 200;
export const MIN_DELIVERIES_FOR_SUMMARY = 3;

export interface CatchUpBaseline {
  cycle: number;
  innings: number;
  seq: number;
  runs: number;
  wickets: number;
  overs: string;
  battingTeamCode: string;
}

export interface CatchUpInningsBlock {
  innings: number;
  teamCode: string;
  deliveries: number;
  legalBalls: number;
  runs: number;
  wickets: number;
  fours: number;
  sixes: number;
  scoreFrom: string | null;
  scoreTo: string;
  completedOvers: number;
}

export interface CatchUpSummary {
  id: string;
  fromSeq: number;
  toSeq: number;
  cycleChanged: boolean;
  newCycleNo: number | null;
  totalDeliveries: number;
  truncatedOlderEvents: number;
  inningsBlocks: CatchUpInningsBlock[];
  highlights: string[];
  resultText: string | null;
  missedSeqs: number[];
}

function surname(name: string): string {
  const parts = name.trim().split(/\s+/);
  return parts[parts.length - 1] ?? name;
}

export function buildCatchUpSummary(
  baseline: CatchUpBaseline,
  replayedBalls: Ball[],
  overflowCount = 0,
): CatchUpSummary | null {
  // Deduplicate and enforce strictly newer sequence order.
  const seen = new Set<number>();
  const unique = replayedBalls
    .filter((b) => {
      if (b.seq <= baseline.seq || seen.has(b.seq)) return false;
      seen.add(b.seq);
      return true;
    })
    .sort((a, b) => a.seq - b.seq);

  const totalDeliveries = unique.length + overflowCount;
  if (totalDeliveries === 0) return null;

  const hasCycleChange = unique.some((b) => b.cycle !== baseline.cycle);
  const latestCycle = hasCycleChange ? unique[unique.length - 1]!.cycle : baseline.cycle;
  const scoped = hasCycleChange ? unique.filter((b) => b.cycle === latestCycle) : unique;

  const hasInningsChange = !hasCycleChange && scoped.some((b) => b.innings !== baseline.innings);
  const hasSignificant =
    hasCycleChange ||
    hasInningsChange ||
    unique.some((b) => b.wicket !== null || b.boundary !== null || b.result?.text);

  if (totalDeliveries < MIN_DELIVERIES_FOR_SUMMARY && !hasSignificant) {
    return null;
  }

  // Group strictly by innings within the latest cycle so scores are never mixed or subtracted.
  const byInnings = new Map<number, Ball[]>();
  for (const b of scoped) {
    const arr = byInnings.get(b.innings) ?? [];
    arr.push(b);
    byInnings.set(b.innings, arr);
  }

  const inningsBlocks: CatchUpInningsBlock[] = [];
  for (const [innNo, balls] of Array.from(byInnings.entries()).sort((a, b) => a[0] - b[0])) {
    const last = balls[balls.length - 1]!;
    const runs = balls.reduce((s, b) => s + b.totalRuns, 0);
    const legalBalls = balls.reduce((s, b) => s + (b.isLegal ? 1 : 0), 0);
    const wickets = balls.reduce((s, b) => s + (b.wicket ? 1 : 0), 0);
    const fours = balls.reduce((s, b) => s + (b.boundary === 4 && b.runsOffBat === 4 ? 1 : 0), 0);
    const sixes = balls.reduce((s, b) => s + (b.boundary === 6 && b.runsOffBat === 6 ? 1 : 0), 0);
    const completedOvers = balls.filter(
      (b) => b.isLegal && b.scoreAfter.legalBalls % 6 === 0,
    ).length;

    const scoreFrom =
      !hasCycleChange && innNo === baseline.innings
        ? `${baseline.runs}/${baseline.wickets}`
        : innNo === baseline.innings
          ? null
          : '0/0';
    inningsBlocks.push({
      innings: innNo,
      teamCode: last.battingTeam.code,
      deliveries: balls.length,
      legalBalls,
      runs,
      wickets,
      fours,
      sixes,
      scoreFrom,
      scoreTo: `${last.scoreAfter.runs}/${last.scoreAfter.wickets}`,
      completedOvers,
    });
  }

  const highlights: string[] = [];
  if (hasCycleChange) {
    highlights.push(`New simulated match started (Match ${latestCycle}).`);
  }
  if (hasInningsChange) {
    const inn2 = byInnings.get(2);
    if (inn2 && inn2[0]) {
      highlights.push(`Innings change — ${inn2[0].battingTeam.name} began their chase.`);
    } else {
      highlights.push('An innings transition occurred while you were away.');
    }
  }

  // Verified wickets (up to 3 concise highlights)
  const wicketsList = scoped.filter((b) => b.wicket !== null);
  for (const w of wicketsList.slice(0, 3)) {
    const out = w.wicket!.playerOut;
    highlights.push(`${surname(out.name)} dismissed (${w.label}).`);
  }
  if (wicketsList.length > 3) {
    highlights.push(`${wicketsList.length - 3} more wicket(s) fell.`);
  }

  // Verified sixes / fours count by batter (top highlight)
  const sixesByBatter = new Map<string, number>();
  const foursByBatter = new Map<string, number>();
  for (const b of scoped) {
    const batterName = b.batter?.name;
    if (!batterName) continue;
    if (b.boundary === 6 && b.runsOffBat === 6) {
      sixesByBatter.set(batterName, (sixesByBatter.get(batterName) ?? 0) + 1);
    } else if (b.boundary === 4 && b.runsOffBat === 4) {
      foursByBatter.set(batterName, (foursByBatter.get(batterName) ?? 0) + 1);
    }
  }
  const topSix = Array.from(sixesByBatter.entries()).sort((a, b) => b[1] - a[1])[0];
  if (topSix) {
    highlights.push(`${surname(topSix[0])} hit ${topSix[1]} six${topSix[1] === 1 ? '' : 'es'}.`);
  }
  const topFour = Array.from(foursByBatter.entries()).sort((a, b) => b[1] - a[1])[0];
  if (topFour && highlights.length < 4) {
    highlights.push(`${surname(topFour[0])} hit ${topFour[1]} four${topFour[1] === 1 ? '' : 's'}.`);
  }

  const resultBall = [...scoped].reverse().find((b) => b.result?.text);
  const resultText = resultBall?.result?.text ?? null;
  if (resultText) {
    highlights.push(resultText);
  }

  const toSeq = unique[unique.length - 1]!.seq;
  return {
    id: `${baseline.seq}:${toSeq}:${latestCycle}`,
    fromSeq: baseline.seq,
    toSeq,
    cycleChanged: hasCycleChange,
    newCycleNo: hasCycleChange ? latestCycle : null,
    totalDeliveries,
    truncatedOlderEvents: overflowCount,
    inningsBlocks,
    highlights: highlights.slice(0, 5),
    resultText,
    missedSeqs: unique.map((b) => b.seq),
  };
}

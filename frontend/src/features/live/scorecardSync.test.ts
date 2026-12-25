import { describe, expect, it } from 'vitest';
import {
  applyBall,
  mergeSnapshot,
  viewFromSnapshot,
  type Ball,
  type Snapshot,
  type TeamRef,
} from '@/lib/live/liveState';
import {
  buildManhattanData,
  buildScoringBreakdown,
  buildWormData,
} from '@/features/live/MatchAnalytics';
import { groupBallsByOver } from '@/features/live/DeliveryTimeline';

const MON: TeamRef = { id: 'mon', code: 'MON', name: 'Indus Monsoons' };
const THA: TeamRef = { id: 'tha', code: 'THA', name: 'Thames Royals' };

function makeInitialSnapshot(seq = 0): Snapshot {
  return {
    matchId: 'demo',
    simulated: true,
    status: 'live',
    cycle: { no: 1, teams: [MON, THA] },
    latestSeq: seq,
    scoreboard: {
      innings: 1,
      battingTeam: MON,
      bowlingTeam: THA,
      runs: 0,
      wickets: 0,
      overs: '0.0',
      legalBalls: 0,
      ballsRemaining: 120,
      runRate: null,
      target: null,
      striker: { id: 'mon-1', name: 'Aarav Khanna', runs: 0, balls: 0 },
      nonStriker: { id: 'mon-2', name: 'Vihaan Deshmukh', runs: 0, balls: 0 },
      bowler: { id: 'tha-1', name: 'Sam Wetherby', overs: '0.0', runs: 0, wickets: 0 },
      partnership: { runs: 0, balls: 0 },
      previousInnings: null,
    },
    scorecard: {
      innings: [
        {
          number: 1,
          battingTeam: MON,
          bowlingTeam: THA,
          runs: 0,
          wickets: 0,
          overs: '0.0',
          legalBalls: 0,
          runRate: null,
          target: null,
          ended: null,
          batting: [
            {
              id: 'mon-1',
              name: 'Aarav Khanna',
              status: 'at_crease',
              dismissal: null,
              runs: 0,
              balls: 0,
              fours: 0,
              sixes: 0,
              strikeRate: null,
            },
            {
              id: 'mon-2',
              name: 'Vihaan Deshmukh',
              status: 'at_crease',
              dismissal: null,
              runs: 0,
              balls: 0,
              fours: 0,
              sixes: 0,
              strikeRate: null,
            },
          ],
          yetToBat: [
            { id: 'mon-3', name: 'Kabir Malhotra' },
            { id: 'mon-4', name: 'Dev Iyengar' },
          ],
          extras: { wides: 0, noBalls: 0, byes: 0, legByes: 0, total: 0 },
          fallOfWickets: [],
          bowling: [
            {
              id: 'tha-1',
              name: 'Sam Wetherby',
              overs: '0.0',
              maidens: 0,
              runs: 0,
              wickets: 0,
              economy: null,
            },
          ],
          overByOver: [],
        },
      ],
    },
    recent: [],
    predictionWindow: { innings: 1, nextOpenOver: 1 },
    result: null,
  };
}

describe('Phase 10B scorecard synchronization and analytics', () => {
  it('keeps hero scoreboard and scorecard innings card strictly synchronized across 35 consecutive deliveries with extras, boundaries, wickets, and over transitions', () => {
    const startSnap = makeInitialSnapshot(0);
    let view = viewFromSnapshot(startSnap);

    // Deterministic simulation tracking authoritative cricket ground truth
    let runs = 0;
    let wickets = 0;
    let legalBalls = 0;
    let wides = 0;
    let noBalls = 0;
    let byes = 0;
    let legByes = 0;
    const batterStats = new Map([
      ['mon-1', { id: 'mon-1', name: 'Aarav Khanna', runs: 0, balls: 0 }],
      ['mon-2', { id: 'mon-2', name: 'Vihaan Deshmukh', runs: 0, balls: 0 }],
      ['mon-3', { id: 'mon-3', name: 'Kabir Malhotra', runs: 0, balls: 0 }],
      ['mon-4', { id: 'mon-4', name: 'Dev Iyengar', runs: 0, balls: 0 }],
    ]);
    let strikerId = 'mon-1';
    let nonStrikerId = 'mon-2';
    let nextBatterIdx = 3;
    const bowlerStats = new Map([
      ['tha-1', { id: 'tha-1', name: 'Sam Wetherby', legalBalls: 0, runs: 0, wickets: 0 }],
      ['tha-2', { id: 'tha-2', name: 'Charlie Radcliffe', legalBalls: 0, runs: 0, wickets: 0 }],
    ]);

    const events: Array<{
      batRuns: number;
      extraType: 'none' | 'wide' | 'no_ball' | 'bye' | 'leg_bye';
      extraRuns: number;
      boundary: number | null;
      wicket?: { kind: string; text: string; credited: boolean };
    }> = [
      // Over 1 (contains dot, wide, four, no-ball+six, single, bye, wicket)
      { batRuns: 0, extraType: 'none', extraRuns: 0, boundary: null },
      { batRuns: 0, extraType: 'wide', extraRuns: 1, boundary: null },
      { batRuns: 4, extraType: 'none', extraRuns: 0, boundary: 4 },
      { batRuns: 6, extraType: 'no_ball', extraRuns: 1, boundary: 6 },
      { batRuns: 1, extraType: 'none', extraRuns: 0, boundary: null },
      { batRuns: 0, extraType: 'bye', extraRuns: 2, boundary: null },
      {
        batRuns: 0,
        extraType: 'none',
        extraRuns: 0,
        boundary: null,
        wicket: { kind: 'bowled', text: 'b Sam Wetherby', credited: true },
      },
      { batRuns: 2, extraType: 'none', extraRuns: 0, boundary: null },
      // Over 2–5: mix of dots, singles, doubles, fours, sixes, leg-bye, run out
      ...Array.from({ length: 27 }, (_, i) => {
        if (i === 5)
          return { batRuns: 0, extraType: 'leg_bye' as const, extraRuns: 1, boundary: null };
        if (i === 9)
          return {
            batRuns: 0,
            extraType: 'none' as const,
            extraRuns: 0,
            boundary: null,
            wicket: { kind: 'run_out', text: 'run out (Radcliffe)', credited: false },
          };
        if (i % 7 === 0)
          return { batRuns: 4, extraType: 'none' as const, extraRuns: 0, boundary: 4 };
        if (i % 11 === 0)
          return { batRuns: 6, extraType: 'none' as const, extraRuns: 0, boundary: 6 };
        if (i % 3 === 0)
          return { batRuns: 1, extraType: 'none' as const, extraRuns: 0, boundary: null };
        if (i % 4 === 0)
          return { batRuns: 2, extraType: 'none' as const, extraRuns: 0, boundary: null };
        if (i === 14)
          return { batRuns: 0, extraType: 'wide' as const, extraRuns: 2, boundary: null };
        return { batRuns: 0, extraType: 'none' as const, extraRuns: 0, boundary: null };
      }),
    ];

    expect(events).toHaveLength(35);

    events.forEach((ev, idx) => {
      const seq = idx + 1;
      const isLegal = ev.extraType !== 'wide' && ev.extraType !== 'no_ball';
      const overNo = Math.floor(legalBalls / 6) + 1;
      const bowlerId = overNo % 2 === 1 ? 'tha-1' : 'tha-2';
      const batter = batterStats.get(strikerId)!;
      const nonStriker = batterStats.get(nonStrikerId)!;
      const bowler = bowlerStats.get(bowlerId)!;

      const totalRuns = ev.batRuns + ev.extraRuns;
      const legalInOverBefore = legalBalls % 6;
      const label = `${overNo - 1}.${legalInOverBefore + 1}${ev.extraType === 'wide' ? ' Wd' : ev.extraType === 'no_ball' ? ' Nb' : ''}`;

      runs += totalRuns;
      if (ev.extraType === 'wide') wides += ev.extraRuns;
      if (ev.extraType === 'no_ball') noBalls += ev.extraRuns;
      if (ev.extraType === 'bye') byes += ev.extraRuns;
      if (ev.extraType === 'leg_bye') legByes += ev.extraRuns;

      batter.runs += ev.batRuns;
      if (ev.extraType !== 'wide') batter.balls += 1;

      bowler.runs +=
        ev.batRuns + (ev.extraType === 'wide' || ev.extraType === 'no_ball' ? ev.extraRuns : 0);
      if (isLegal) {
        legalBalls += 1;
        bowler.legalBalls += 1;
      }

      let wicketPayload: Ball['wicket'] = null;
      if (ev.wicket) {
        wickets += 1;
        if (ev.wicket.credited) bowler.wickets += 1;
        wicketPayload = {
          kind: ev.wicket.kind,
          playerOut: { id: batter.id, name: batter.name },
          text: ev.wicket.text,
        };
        strikerId = `mon-${nextBatterIdx++}`;
      } else if (ev.batRuns % 2 === 1) {
        [strikerId, nonStrikerId] = [nonStrikerId, strikerId];
      }

      const overs = `${Math.floor(legalBalls / 6)}.${legalBalls % 6}`;
      const legalBallsInOver = legalBalls % 6 === 0 && isLegal ? 6 : legalBalls % 6;

      const ball: Ball = {
        seq,
        cycle: 1,
        innings: 1,
        over: overNo,
        legalBallsInOver,
        label,
        isLegal,
        battingTeam: MON,
        batter: { id: batter.id, name: batter.name },
        nonStriker: { id: nonStriker.id, name: nonStriker.name },
        bowler: { id: bowler.id, name: bowler.name },
        runsOffBat: ev.batRuns,
        extras: { type: ev.extraType, runs: ev.extraRuns },
        totalRuns,
        boundary: ev.boundary,
        wicket: wicketPayload,
        scoreAfter: { runs, wickets, legalBalls, overs },
        crease: {
          striker: { ...batterStats.get(strikerId)! },
          nonStriker: { ...batterStats.get(nonStrikerId)! },
        },
        bowlerFigures: {
          id: bowler.id,
          legalBalls: bowler.legalBalls,
          runs: bowler.runs,
          wickets: bowler.wickets,
        },
        target: null,
        inningsEnd: null,
        result: null,
        timestamp: '2026-12-25T12:00:00.000Z',
      };

      const res = applyBall(view, ball);
      expect(res.outcome).toBe('applied');
      view = res.view;

      // CORE INVARIANT: Hero and current-innings scorecard share the exact same boundary.
      expect(view.scorecardSeq).toBe(view.lastApplied);
      const card = view.scorecard!.innings[0]!;
      expect(card.runs).toBe(view.runs);
      expect(card.wickets).toBe(view.wickets);
      expect(card.legalBalls).toBe(view.legalBalls);
      expect(card.overs).toBe(view.overs);
      expect(card.runRate).toBe(view.runRate);
      expect(card.extras).toEqual({
        wides,
        noBalls,
        byes,
        legByes,
        total: wides + noBalls + byes + legByes,
      });
      const sumBatRuns = card.batting.reduce((s, r) => s + r.runs, 0);
      expect(sumBatRuns + card.extras.total).toBe(card.runs);
      expect(card.fallOfWickets).toHaveLength(wickets);
      const sumOverRuns = (card.overByOver ?? []).reduce((s, o) => s + o.runs, 0);
      expect(sumOverRuns).toBe(card.runs);
      const sumOverWkts = (card.overByOver ?? []).reduce((s, o) => s + o.wickets, 0);
      expect(sumOverWkts).toBe(wickets);
    });

    // Late stale HTTP snapshot must NOT roll hero OR scorecard backwards
    const staleRes = mergeSnapshot(view, startSnap);
    expect(staleRes.outcome).toBe('stale');
    expect(staleRes.view.lastApplied).toBe(35);
    expect(staleRes.view.scorecardSeq).toBe(35);
    expect(staleRes.view.scorecard!.innings[0]!.runs).toBe(runs);

    // Analytics projections match authoritative scorecard totals
    const card = view.scorecard!.innings[0]!;
    const manhattan = buildManhattanData(card);
    expect(manhattan.reduce((s, r) => s + r.runs, 0)).toBe(runs);
    const worm = buildWormData(view.scorecard!.innings);
    expect(worm[worm.length - 1]!.inn1).toBe(runs);
    const breakdown = buildScoringBreakdown(card);
    expect(breakdown.reduce((s, p) => s + p.runs, 0)).toBe(runs);

    // Over grouping never treats wides/no-balls as legal balls
    const groups = groupBallsByOver(view.recent);
    expect(groups.length).toBeGreaterThanOrEqual(2);
    for (const g of groups) {
      expect(g.legalCount).toBeLessThanOrEqual(6);
    }
  });

  it('marks scorecard as lagging (not silently conflicting) when innings 2 begins before snapshot arrives', () => {
    const view = viewFromSnapshot(makeInitialSnapshot(20));
    const inn2Ball: Ball = {
      seq: 21,
      cycle: 1,
      innings: 2,
      over: 1,
      legalBallsInOver: 1,
      label: '0.1',
      isLegal: true,
      battingTeam: THA,
      batter: { id: 'tha-b1', name: 'Oliver Ashcroft' },
      nonStriker: { id: 'tha-b2', name: 'Harry Whitlock' },
      bowler: { id: 'mon-b1', name: 'Yash Rathore' },
      runsOffBat: 4,
      extras: { type: 'none', runs: 0 },
      totalRuns: 4,
      boundary: 4,
      wicket: null,
      scoreAfter: { runs: 4, wickets: 0, legalBalls: 1, overs: '0.1' },
      crease: {
        striker: { id: 'tha-b1', name: 'Oliver Ashcroft', runs: 4, balls: 1 },
        nonStriker: { id: 'tha-b2', name: 'Harry Whitlock', runs: 0, balls: 0 },
      },
      bowlerFigures: { id: 'mon-b1', legalBalls: 1, runs: 4, wickets: 0 },
      target: 145,
      inningsEnd: null,
      result: null,
      timestamp: '2026-12-25T12:10:00.000Z',
    };
    const res = applyBall(view, inn2Ball);
    expect(res.outcome).toBe('applied');
    expect(res.view.innings).toBe(2);
    expect(res.view.scorecardSeq).toBe(20);
    expect(res.view.lastApplied).toBe(21);
    expect(res.view.needsSnapshot).toBe(true);
  });
});

import { describe, expect, it } from 'vitest';
import { buildCatchUpSummary } from '@/lib/live/catchUp';
import type { Ball, RecentBall, TeamRef } from '@/lib/live/liveState';
import { computeInningsPhase } from './HeroScoreboard';
import { groupBallsByOver } from './DeliveryTimeline';
import { matchesCommentaryFilter } from './CommentaryFeed';
import { buildPhaseStats } from './MatchAnalytics';

const MON: TeamRef = { id: 'mon', code: 'MON', name: 'Indus Monsoons' };
const THA: TeamRef = { id: 'tha', code: 'THA', name: 'Thames Royals' };

function makeBall(overrides: Partial<Ball>): Ball {
  return {
    seq: 11,
    cycle: 1,
    innings: 1,
    over: 2,
    legalBallsInOver: 5,
    label: '1.5',
    isLegal: true,
    battingTeam: MON,
    batter: { id: 'mon-1', name: 'Dev Iyengar' },
    nonStriker: { id: 'mon-2', name: 'Kabir Malhotra' },
    bowler: { id: 'tha-1', name: 'Sam Wetherby' },
    runsOffBat: 1,
    extras: { type: 'none', runs: 0 },
    totalRuns: 1,
    boundary: null,
    wicket: null,
    scoreAfter: { runs: 15, wickets: 0, legalBalls: 11, overs: '1.5' },
    crease: {
      striker: { id: 'mon-1', name: 'Dev Iyengar', runs: 10, balls: 6 },
      nonStriker: { id: 'mon-2', name: 'Kabir Malhotra', runs: 5, balls: 5 },
    },
    bowlerFigures: { id: 'tha-1', legalBalls: 5, runs: 8, wickets: 0 },
    target: null,
    inningsEnd: null,
    result: null,
    timestamp: '2026-12-25T12:00:00.000Z',
    ...overrides,
  };
}

describe('Phase 10C core refinements', () => {
  it('separates cricket phase progress from total innings progress using exact integer legal balls', () => {
    expect(computeInningsPhase(0)).toMatchObject({
      label: 'Powerplay',
      phaseBalls: 0,
      phaseTotal: 36,
      inningsPct: 0,
      overOfTwenty: 1,
    });
    expect(computeInningsPhase(29)).toMatchObject({
      label: 'Powerplay',
      phaseBalls: 29,
      phaseTotal: 36,
      inningsPct: 24,
      overOfTwenty: 5,
    });
    expect(computeInningsPhase(36)).toMatchObject({
      label: 'Middle overs',
      phaseBalls: 0,
      phaseTotal: 54,
      inningsPct: 30,
      overOfTwenty: 7,
    });
    expect(computeInningsPhase(90)).toMatchObject({
      label: 'Death overs',
      phaseBalls: 0,
      phaseTotal: 30,
      inningsPct: 75,
      overOfTwenty: 16,
    });
    expect(computeInningsPhase(119)).toMatchObject({
      label: 'Death overs',
      phaseBalls: 29,
      phaseTotal: 30,
      inningsPct: 99,
      overOfTwenty: 20,
    });
    expect(computeInningsPhase(120)).toMatchObject({
      label: 'Innings complete',
      inningsPct: 100,
      overOfTwenty: 20,
    });
  });

  it('builds a deduplicated While-you-were-away summary and ignores insignificant gaps', () => {
    const base = {
      cycle: 1,
      innings: 1,
      seq: 20,
      runs: 40,
      wickets: 1,
      overs: '5.0',
      battingTeamCode: 'MON',
    };

    // 2 ordinary dots -> suppressed
    expect(
      buildCatchUpSummary(base, [
        makeBall({
          seq: 21,
          totalRuns: 0,
          runsOffBat: 0,
          scoreAfter: { runs: 40, wickets: 1, legalBalls: 31, overs: '5.1' },
        }),
        makeBall({
          seq: 22,
          totalRuns: 0,
          runsOffBat: 0,
          scoreAfter: { runs: 40, wickets: 1, legalBalls: 32, overs: '5.2' },
        }),
      ]),
    ).toBeNull();

    // 3 balls including wicket, six, and duplicate seq 22
    const summary = buildCatchUpSummary(base, [
      makeBall({
        seq: 21,
        totalRuns: 6,
        runsOffBat: 6,
        boundary: 6,
        scoreAfter: { runs: 46, wickets: 1, legalBalls: 31, overs: '5.1' },
      }),
      makeBall({
        seq: 22,
        totalRuns: 1,
        runsOffBat: 1,
        scoreAfter: { runs: 47, wickets: 1, legalBalls: 32, overs: '5.2' },
      }),
      makeBall({
        seq: 22,
        totalRuns: 1,
        runsOffBat: 1,
        scoreAfter: { runs: 47, wickets: 1, legalBalls: 32, overs: '5.2' },
      }), // duplicate!
      makeBall({
        seq: 23,
        totalRuns: 0,
        runsOffBat: 0,
        wicket: {
          kind: 'bowled',
          playerOut: { id: 'mon-2', name: 'Kabir Malhotra' },
          text: 'b Wetherby',
        },
        scoreAfter: { runs: 47, wickets: 2, legalBalls: 33, overs: '5.3' },
      }),
    ]);

    expect(summary).not.toBeNull();
    expect(summary!.totalDeliveries).toBe(3);
    expect(summary!.inningsBlocks[0]).toMatchObject({
      teamCode: 'MON',
      runs: 7,
      wickets: 1,
      sixes: 1,
      scoreFrom: '40/1',
      scoreTo: '47/2',
    });
    expect(summary!.highlights.some((h) => h.includes('Malhotra dismissed'))).toBe(true);
    expect(summary!.highlights.some((h) => h.includes('Iyengar hit 1 six'))).toBe(true);
  });

  it('separates innings transitions and never subtracts across match cycles', () => {
    const base = {
      cycle: 1,
      innings: 1,
      seq: 120,
      runs: 155,
      wickets: 7,
      overs: '19.5',
      battingTeamCode: 'MON',
    };
    const innTransition = buildCatchUpSummary(base, [
      makeBall({
        seq: 121,
        innings: 1,
        totalRuns: 2,
        runsOffBat: 2,
        inningsEnd: 'overs_complete',
        scoreAfter: { runs: 157, wickets: 7, legalBalls: 120, overs: '20.0' },
      }),
      makeBall({
        seq: 122,
        innings: 2,
        battingTeam: THA,
        totalRuns: 4,
        runsOffBat: 4,
        boundary: 4,
        target: 158,
        scoreAfter: { runs: 4, wickets: 0, legalBalls: 1, overs: '0.1' },
      }),
    ]);
    expect(innTransition!.inningsBlocks).toHaveLength(2);
    expect(innTransition!.inningsBlocks[1]!.scoreFrom).toBe('0/0');
    expect(innTransition!.highlights.some((h) => h.includes('Thames Royals'))).toBe(true);

    const cycleChange = buildCatchUpSummary(base, [
      makeBall({
        seq: 121,
        cycle: 2,
        innings: 1,
        battingTeam: THA,
        totalRuns: 1,
        runsOffBat: 1,
        scoreAfter: { runs: 1, wickets: 0, legalBalls: 1, overs: '0.1' },
      }),
    ]);
    expect(cycleChange!.cycleChanged).toBe(true);
    expect(cycleChange!.newCycleNo).toBe(2);
    expect(cycleChange!.inningsBlocks[0]!.scoreFrom).toBeNull();
    expect(cycleChange!.highlights.some((h) => h.includes('Match 2'))).toBe(true);
  });

  it('uses authoritative overByOver totals instead of partial recent-window sums', () => {
    const partialRecent: RecentBall[] = [
      {
        seq: 23,
        label: '3.5',
        over: 4,
        innings: 1,
        text: '•',
        totalRuns: 0,
        wicket: false,
        boundary: false,
        commentary: null,
        commentaryStatus: 'pending',
      },
      {
        seq: 24,
        label: '3.6',
        over: 4,
        innings: 1,
        text: '2',
        totalRuns: 2,
        wicket: false,
        boundary: false,
        commentary: null,
        commentaryStatus: 'pending',
      },
    ];
    const groups = groupBallsByOver(
      partialRecent,
      [{ over: 4, runs: 14, wickets: 1, legalBalls: 6, complete: true }],
      1,
    );
    expect(groups[0]!.runs).toBe(14);
    expect(groups[0]!.wickets).toBe(1);
    expect(groups[0]!.isAuthoritativeTotal).toBe(true);
    expect(groups[0]!.complete).toBe(true);
  });

  it('filters commentary accurately across all event categories', () => {
    const dot: RecentBall = {
      seq: 1,
      label: '0.1',
      text: '•',
      extraType: 'none',
      wicket: false,
      boundary: false,
      commentary: null,
      commentaryStatus: 'ready',
    };
    const four: RecentBall = {
      seq: 2,
      label: '0.2',
      text: '4',
      extraType: 'none',
      boundaryKind: 4,
      wicket: false,
      boundary: true,
      commentary: null,
      commentaryStatus: 'ready',
    };
    const six: RecentBall = {
      seq: 3,
      label: '0.3',
      text: '6',
      extraType: 'none',
      boundaryKind: 6,
      wicket: false,
      boundary: true,
      commentary: null,
      commentaryStatus: 'ready',
    };
    const wkt: RecentBall = {
      seq: 4,
      label: '0.4',
      text: 'W',
      extraType: 'none',
      wicket: true,
      boundary: false,
      commentary: null,
      commentaryStatus: 'ready',
    };
    const wide: RecentBall = {
      seq: 5,
      label: '0.5 Wd',
      text: 'Wd',
      extraType: 'wide',
      wicket: false,
      boundary: false,
      commentary: null,
      commentaryStatus: 'ready',
    };

    expect(matchesCommentaryFilter(dot, 'all')).toBe(true);
    expect(matchesCommentaryFilter(four, 'fours')).toBe(true);
    expect(matchesCommentaryFilter(six, 'fours')).toBe(false);
    expect(matchesCommentaryFilter(six, 'sixes')).toBe(true);
    expect(matchesCommentaryFilter(wkt, 'wickets')).toBe(true);
    expect(matchesCommentaryFilter(wide, 'extras')).toBe(true);
    expect(matchesCommentaryFilter(dot, 'extras')).toBe(false);
  });

  it('computes phase statistics strictly from authoritative overByOver rows', () => {
    const phases = buildPhaseStats({
      number: 1,
      battingTeam: MON,
      bowlingTeam: THA,
      runs: 92,
      wickets: 4,
      overs: '10.0',
      legalBalls: 60,
      runRate: 9.2,
      target: null,
      ended: null,
      batting: [],
      yetToBat: [],
      extras: { wides: 0, noBalls: 0, byes: 0, legByes: 0, total: 0 },
      fallOfWickets: [],
      bowling: [],
      overByOver: [
        { over: 1, runs: 8, wickets: 0, legalBalls: 6, complete: true },
        { over: 2, runs: 10, wickets: 1, legalBalls: 6, complete: true },
        { over: 3, runs: 6, wickets: 0, legalBalls: 6, complete: true },
        { over: 4, runs: 12, wickets: 0, legalBalls: 6, complete: true },
        { over: 5, runs: 7, wickets: 1, legalBalls: 6, complete: true },
        { over: 6, runs: 11, wickets: 0, legalBalls: 6, complete: true },
        { over: 7, runs: 9, wickets: 1, legalBalls: 6, complete: true },
        { over: 8, runs: 10, wickets: 0, legalBalls: 6, complete: true },
        { over: 9, runs: 8, wickets: 1, legalBalls: 6, complete: true },
        { over: 10, runs: 11, wickets: 0, legalBalls: 6, complete: true },
      ],
    });
    expect(phases).toEqual([
      { label: 'Powerplay', range: 'Overs 1–6', runs: 54, wickets: 2, oversPlayed: 6 },
      { label: 'Middle overs', range: 'Overs 7–15', runs: 38, wickets: 2, oversPlayed: 4 },
    ]);
  });
});

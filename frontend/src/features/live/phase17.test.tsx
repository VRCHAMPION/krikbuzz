import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  ChaseAndPhasesCard,
  MatchRecapCard,
  useMatchIntelligence,
} from '@/features/intelligence/MatchIntelligencePanel';
import {
  formatFactualCommentary,
  resolveCommentaryDisplay,
} from '@/features/live/factualCommentary';
import { HeroScoreboard } from '@/features/live/HeroScoreboard';
import { MatchAnalytics } from '@/features/live/MatchAnalytics';
import { PredictionPanel } from '@/features/predictions/PredictionPanel';
import type { MatchIntelligenceResponse } from '@/lib/api/intelligence';
import { AuthContext, type AuthContextValue } from '@/lib/auth/AuthContext';
import type { RecentBall } from '@/lib/live/liveState';
import { applyBall, viewFromSnapshot } from '@/lib/live/liveState';
import { ball as makeLiveBall, snapshot } from '@/test/liveFixtures';

const AUTH_FAN: AuthContextValue = {
  status: 'authenticated',
  user: { id: 'u1', email: 'fan@example.com', name: 'Priya', role: 'fan' },
  token: 'tok',
  signup: vi.fn(),
  login: vi.fn(),
  logout: vi.fn(),
};

function makeBall(overrides: Partial<RecentBall>): RecentBall {
  return {
    seq: 10,
    label: '1.4',
    text: '•',
    wicket: false,
    boundary: false,
    commentary: null,
    commentaryStatus: 'pending',
    bowlerName: 'Mpho Sithole',
    batterName: 'Henry Fothergill',
    scoreAfterText: '47/3',
    ...overrides,
  };
}

function renderPredictionPanel(connection: 'offline' | 'reconnecting' | 'stale' | 'live') {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const view = viewFromSnapshot(snapshot());
  return render(
    <QueryClientProvider client={qc}>
      <AuthContext.Provider value={AUTH_FAN}>
        <PredictionPanel
          matchId="demo"
          view={view}
          connection={connection}
          onRefreshSnapshot={vi.fn()}
          notice={null}
          onDismissNotice={vi.fn()}
        />
      </AuthContext.Provider>
    </QueryClientProvider>,
  );
}

describe('Phase 17 hardening regressions', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it('generates immediate factual commentary across all delivery outcomes without inventing details', () => {
    expect(formatFactualCommentary(makeBall({ text: '•', totalRuns: 0 }))).toBe(
      'Dot ball from Sithole to Fothergill. Score 47/3.',
    );
    expect(formatFactualCommentary(makeBall({ text: '1', totalRuns: 1, runsOffBat: 1 }))).toBe(
      'Fothergill takes a single off Sithole. Score 47/3.',
    );
    expect(
      formatFactualCommentary(
        makeBall({ text: '4', totalRuns: 4, runsOffBat: 4, boundary: true, boundaryKind: 4 }),
      ),
    ).toBe('FOUR! Fothergill adds 4 runs off Sithole. Score 47/3.');
    expect(
      formatFactualCommentary(
        makeBall({ text: '6', totalRuns: 6, runsOffBat: 6, boundary: true, boundaryKind: 6 }),
      ),
    ).toBe('SIX! Fothergill adds 6 runs off Sithole. Score 47/3.');
    expect(
      formatFactualCommentary(
        makeBall({
          text: 'W',
          wicket: true,
          wicketKind: 'bowled',
          playerOutName: 'Jack Thorncombe',
        }),
      ),
    ).toBe('WICKET! Thorncombe is bowled by Sithole. Score 47/3.');
    expect(
      formatFactualCommentary(
        makeBall({
          text: 'W',
          wicket: true,
          wicketKind: 'run_out',
          playerOutName: 'Oliver Ashcroft',
          totalRuns: 1,
        }),
      ),
    ).toBe('WICKET! Ashcroft is run out. 1 run taken on the ball. Score 47/3.');
    expect(
      formatFactualCommentary(makeBall({ text: '2wd', extraType: 'wide', totalRuns: 2 })),
    ).toBe('Wide from Sithole; 2 runs added. Score 47/3.');
    expect(
      formatFactualCommentary(
        makeBall({
          text: '4nb',
          extraType: 'no_ball',
          totalRuns: 5,
          runsOffBat: 4,
          boundaryKind: 4,
        }),
      ),
    ).toBe('NO-BALL + FOUR! Fothergill hits four off a no-ball. Score 47/3.');
    expect(
      formatFactualCommentary(makeBall({ text: '2lb', extraType: 'leg_bye', totalRuns: 2 })),
    ).toBe('2 leg-byes. Score 47/3.');
    expect(
      formatFactualCommentary(
        makeBall({ text: '1b', extraType: 'bye', totalRuns: 1, inningsEnd: 'all_out' }),
      ),
    ).toBe('1 bye. Score 47/3. Innings complete.');

    const pending = resolveCommentaryDisplay(makeBall({ commentaryStatus: 'pending' }));
    expect(pending.origin).toBe('facts');
    expect(pending.note).toBe('Live facts');

    const failed = resolveCommentaryDisplay(makeBall({ commentaryStatus: 'unavailable' }));
    expect(failed.origin).toBe('facts');
    expect(failed.note).toBe('Match data');

    const ready = resolveCommentaryDisplay(
      makeBall({ commentaryStatus: 'ready', commentary: 'AI-phrased verified line.' }),
    );
    expect(ready.origin).toBe('server');
    expect(ready.note).toBeNull();
    expect(ready.text).toBe('AI-phrased verified line.');
  });

  it('blocks predictions in offline, reconnecting, and stale states without advertising an open over', () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        new Response(JSON.stringify({ predictions: [], stats: null }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        }),
      ),
    );
    for (const conn of ['offline', 'reconnecting', 'stale'] as const) {
      const { unmount } = renderPredictionPanel(conn);
      expect(screen.queryByRole('button', { name: 'Submit prediction' })).not.toBeInTheDocument();
      expect(screen.queryByRole('radio')).not.toBeInTheDocument();
      expect(screen.queryByText(/Locks when over/i)).not.toBeInTheDocument();
      expect(
        screen.getByText(/live connection is required to confirm whether an over is open/i),
      ).toBeInTheDocument();
      unmount();
    }
  });

  it('renders sleek compact contextual scoreboard on secondary desktop tabs', () => {
    const view = viewFromSnapshot(snapshot());
    render(
      <HeroScoreboard
        view={view}
        connection="live"
        error={null}
        compact
        latestEvent={{ cycle: 1, seq: 15, kind: 'six', title: 'Six!', detail: 'Aarav Khanna' }}
      />,
    );
    expect(screen.getByLabelText('Score')).toBeInTheDocument();
    expect(screen.getByText('Six!')).toBeInTheDocument();
    expect(screen.queryByText('Yet to bat')).not.toBeInTheDocument();
  });

  it('shows honest chart freshness cutoff and refresh button when scorecard lags live score', async () => {
    const user = userEvent.setup();
    const onRefresh = vi.fn();
    const view = {
      ...viewFromSnapshot(snapshot()),
      runs: 51,
      wickets: 3,
      overs: '5.4',
      lastApplied: 34,
      scorecardSeq: 33,
      scorecard: {
        innings: [
          {
            number: 1,
            battingTeam: { id: 'mon', code: 'MON', name: 'Indus Monsoons' },
            bowlingTeam: { id: 'cap', code: 'CAP', name: 'Cape Strikers' },
            runs: 50,
            wickets: 3,
            overs: '5.3',
            legalBalls: 33,
            runRate: 9.09,
            target: null,
            ended: null,
            batting: [],
            yetToBat: [],
            extras: { wides: 0, noBalls: 0, byes: 0, legByes: 0, total: 0 },
            fallOfWickets: [],
            bowling: [],
            overByOver: [{ over: 6, runs: 5, wickets: 0, legalBalls: 3, complete: false }],
          },
        ],
      },
    };
    render(<MatchAnalytics view={view} showPhaseBreakdown={false} onRefresh={onRefresh} />);
    expect(screen.getByText(/Charts show data through/i)).toBeInTheDocument();
    expect(screen.getByText(/5\.3 ov/)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Refresh' }));
    expect(onRefresh).toHaveBeenCalledTimes(1);
  });

  it('prioritizes authoritative result wording on completed matches and strips repeated headline prefix', async () => {
    const done: MatchIntelligenceResponse = {
      matchId: 'demo',
      cycle: 1,
      cycleStatus: 'completed',
      innings: 2,
      asOfSeq: 240,
      language: 'en',
      recap: {
        matchId: 'demo',
        cycle: 1,
        summaryType: 'match',
        innings: 0,
        status: 'ready',
        sourceSeq: 240,
        headline: 'Indus Monsoons won by 7 runs',
        summary: 'Indus Monsoons won by 7 runs. Dev Iyengar scored 43 off 31 balls.',
        highlights: [],
        source: 'ai',
        language: 'en',
        resultText: 'Indus Monsoons won by 7 runs',
      },
      chase: {
        status: 'all_out',
        battingTeam: 'Thames Royals',
        target: 122,
        runs: 114,
        wickets: 10,
        runsRemaining: 8,
        ballsRemaining: 1,
        wicketsRemaining: 0,
        overs: '19.5',
        currentRunRate: 5.75,
        requiredRunRate: null,
        runsPerBall: null,
        lastTwoOversRuns: null,
        lastTwoOversRate: null,
        rateDelta: null,
        crrProjectedScore: null,
        projectedNote: null,
        observation: 'Thames Royals were bowled out for 114, falling 8 short of 122.',
      },
      phases: [],
      playerInsights: {
        topBatter: null,
        topBowler: null,
        mostEconomicalBowler: null,
        mostBoundaries: null,
      },
      bestPartnership: null,
      highlights: [],
      turningPoints: [],
      previousCompleted: null,
      recentCompleted: [],
    };
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(JSON.stringify(done), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
    );

    function Harness() {
      const intel = useMatchIntelligence('demo', viewFromSnapshot(snapshot()), null);
      return (
        <>
          <MatchRecapCard intel={intel} hideBackLink />
          <ChaseAndPhasesCard data={done} />
        </>
      );
    }

    render(<Harness />);
    expect(await screen.findByText(/Dev Iyengar scored 43 off 31 balls\./)).toBeInTheDocument();
    // Headline winner sentence stripped from summary body (appears once in recap card).
    expect(screen.getAllByText('Indus Monsoons won by 7 runs')).toHaveLength(1);
    expect(screen.getByText(/Indus Monsoons won by 7 runs\. Target was 122/)).toBeInTheDocument();
    expect(screen.queryByText(/falling 8 short/i)).not.toBeInTheDocument();
  });

  it('restarts partnership count from the first delivery when innings changes', () => {
    const endOfFirst = {
      ...viewFromSnapshot(snapshot()),
      innings: 1,
      partnership: { runs: 0, balls: 0, batters: [] },
    };
    const b1 = makeLiveBall(11, {
      innings: 2,
      label: '0.1',
      isLegal: true,
      runsOffBat: 0,
      totalRuns: 0,
      scoreAfter: { runs: 0, wickets: 0, legalBalls: 1, overs: '0.1' },
      crease: {
        striker: { id: 'cap-01', name: 'Sipho Ntuli', runs: 0, balls: 1 },
        nonStriker: { id: 'cap-02', name: 'Ruan Delport', runs: 0, balls: 0 },
      },
      target: 118,
    });
    const after1 = applyBall(endOfFirst, b1).view;
    expect(after1.partnership?.runs).toBe(0);
    expect(after1.partnership?.balls).toBe(1);
    expect(after1.partnership?.batters?.map((p) => p.id)).toEqual(['cap-01', 'cap-02']);

    const b2 = makeLiveBall(12, {
      innings: 2,
      label: '0.2',
      isLegal: true,
      runsOffBat: 1,
      totalRuns: 1,
      scoreAfter: { runs: 1, wickets: 0, legalBalls: 2, overs: '0.2' },
      crease: {
        striker: { id: 'cap-02', name: 'Ruan Delport', runs: 0, balls: 0 },
        nonStriker: { id: 'cap-01', name: 'Sipho Ntuli', runs: 1, balls: 2 },
      },
      target: 118,
    });
    const after2 = applyBall(after1, b2).view;
    expect(after2.partnership?.runs).toBe(1);
    expect(after2.partnership?.balls).toBe(2);
  });
});

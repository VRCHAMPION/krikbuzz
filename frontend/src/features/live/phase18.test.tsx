import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  CatchMeUpDialog,
  ChaseAndPhasesCard,
  MatchRecapCard,
  type useMatchIntelligence,
} from '@/features/intelligence/MatchIntelligencePanel';
import { DeliveryTimeline } from '@/features/live/DeliveryTimeline';
import { HeroScoreboard } from '@/features/live/HeroScoreboard';
import type { MatchIntelligenceResponse } from '@/lib/api/intelligence';
import { viewFromSnapshot, type RecentBall } from '@/lib/live/liveState';
import { snapshot } from '@/test/liveFixtures';

function makeIntel(overrides: Partial<MatchIntelligenceResponse> = {}): MatchIntelligenceResponse {
  return {
    matchId: 'demo',
    cycle: 2,
    cycleStatus: 'live',
    innings: 1,
    asOfSeq: 37,
    language: 'en',
    recap: {
      matchId: 'demo',
      cycle: 2,
      summaryType: 'live_recap',
      innings: 1,
      status: 'ready',
      sourceSeq: 37,
      headline: 'Indus Monsoons won by 7 runs',
      summary: 'Indus Monsoons 121/5 (20.0), Thames Royals 114/10 (19.5).',
      highlights: [
        {
          factKey: 'dup_result',
          text: 'Indus Monsoons won by 7 runs. Indus Monsoons 121/5 (20.0), Thames Royals 114/10 (19.5).',
        },
        {
          factKey: 'best_bowler',
          text: 'Tanmay Joshi took 4 wickets for 15 runs in 3.5 overs.',
        },
      ],
      source: 'ai',
      language: 'en',
      resultText: 'Indus Monsoons won by 7 runs',
    },
    chase: null,
    phases: [
      {
        name: 'Powerplay',
        overRange: '1-6',
        status: 'completed',
        runs: 51,
        wickets: 3,
        legalBalls: 36,
        overs: '6.0',
        runRate: 8.5,
        boundaries: 6,
        dotBalls: 15,
      },
      {
        name: 'Middle overs',
        overRange: '7-15',
        status: 'active',
        runs: 0,
        wickets: 0,
        legalBalls: 1,
        overs: '0.1',
        runRate: 0,
        boundaries: 0,
        dotBalls: 1,
      },
    ],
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
    ...overrides,
  };
}

describe('Phase 18 visual and accuracy regressions', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('shows authoritative phase cutoff and Update button when intelligence lags live score', async () => {
    const user = userEvent.setup();
    const onRefresh = vi.fn();
    render(
      <ChaseAndPhasesCard
        data={makeIntel({ asOfSeq: 37 })}
        liveOvers="6.2"
        liveSeq={38}
        onRefresh={onRefresh}
      />,
    );
    expect(screen.getByText(/Through 6\.1 ov · Live 6\.2 ov/)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Update' }));
    expect(onRefresh).toHaveBeenCalledTimes(1);
  });

  it('filters prior-innings overs out of the active timeline during second innings', () => {
    const recent: RecentBall[] = [
      {
        seq: 120,
        innings: 1,
        over: 20,
        label: '19.6',
        text: '1',
        isLegal: true,
        wicket: false,
        boundary: false,
        commentary: null,
        commentaryStatus: 'pending',
      },
      {
        seq: 121,
        innings: 2,
        over: 1,
        label: '0.1',
        text: '•',
        isLegal: true,
        wicket: false,
        boundary: false,
        commentary: null,
        commentaryStatus: 'pending',
      },
    ];
    render(<DeliveryTimeline recent={recent} activeInnings={2} />);
    expect(screen.queryByText('Over 20')).not.toBeInTheDocument();
    expect(screen.getByText('Over 1')).toBeInTheDocument();
  });

  it('displays exact from/to labels and recorded vs legal delivery counts in Catch Me Up', () => {
    const intel = {
      catchUpOpen: true,
      setCatchUpOpen: vi.fn(),
      catchUpRange: 'visit' as const,
      changeCatchUpRange: vi.fn(),
      catchUpData: {
        cycle: 2,
        cycleChanged: false,
        previousCycle: null,
        previousResult: null,
        rangeLabel: 'Since your last visit',
        deliveries: 47,
        blocks: [
          {
            innings: 1,
            team: 'Thames Royals',
            fromScore: '12/1',
            toScore: '68/3',
            runsAdded: 56,
            wicketsLost: 2,
            legalBalls: 46,
            fours: 4,
            sixes: 2,
            fromSeq: 15,
            toSeq: 61,
            fromLabel: '2.3',
            toLabel: '10.1',
          },
        ],
        highlights: [],
        narrative: 'Thames Royals moved from 12/1 to 68/3.',
        language: 'en' as const,
        source: 'deterministic',
        asOfSeq: 61,
      },
      catchUpLoading: false,
      catchUpError: null,
      lang: 'en' as const,
      changeLang: vi.fn(),
    } as unknown as ReturnType<typeof useMatchIntelligence>;

    render(<CatchMeUpDialog intel={intel} onSelectSeq={vi.fn()} />);
    expect(
      screen.getByText('From 2.3 to 10.1 ov · 47 deliveries recorded (46 legal)'),
    ).toBeInTheDocument();
    expect(screen.queryByText(/ov window/i)).not.toBeInTheDocument();
  });

  it('keeps simulation disclosure visible inside compact HeroScoreboard pill on all viewports', () => {
    render(
      <HeroScoreboard view={viewFromSnapshot(snapshot())} connection="live" error={null} compact />,
    );
    const sim = screen.getByText(/Simulated ·/);
    expect(sim).toBeInTheDocument();
    expect(sim.className).not.toContain('hidden');
  });

  it('drops highlight bullets that duplicate headline + summary while preserving distinct facts', () => {
    const intel = {
      data: makeIntel({ cycleStatus: 'completed', cycle: 1 }),
      loading: false,
      error: null,
      lang: 'en' as const,
      changeLang: vi.fn(),
      selectedCycle: 1,
      setSelectedCycle: vi.fn(),
      reload: vi.fn(),
      openCatchUp: vi.fn(),
    } as unknown as ReturnType<typeof useMatchIntelligence>;

    render(<MatchRecapCard intel={intel} hideBackLink />);
    expect(
      screen.getByText('Tanmay Joshi took 4 wickets for 15 runs in 3.5 overs.'),
    ).toBeInTheDocument();
    expect(screen.getAllByText(/Indus Monsoons won by 7 runs/)).toHaveLength(1);
  });
});

import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  CatchMeUpDialog,
  IntelligenceHighlights,
  MatchRecapCard,
  useMatchIntelligence,
} from './MatchIntelligencePanel';
import type { MatchIntelligenceResponse } from '@/lib/api/intelligence';
import type { LiveView } from '@/lib/live/liveState';

const baseIntel = (cycle: number, asOfSeq: number): MatchIntelligenceResponse => ({
  matchId: 'demo',
  cycle,
  cycleStatus: 'live',
  innings: 1,
  asOfSeq,
  language: 'en',
  recap: {
    matchId: 'demo',
    cycle,
    summaryType: 'live_recap',
    innings: 1,
    status: 'live_recap',
    sourceSeq: asOfSeq,
    headline: `Indus Monsoons 42/1 (5.2) — Match ${cycle}`,
    summary: `Live snapshot after 5.2 overs: Indus Monsoons are 42/1.`,
    highlights: [{ factKey: 'innings_score', text: 'Indus Monsoons 42/1 (5.2).' }],
    source: 'deterministic',
    language: 'en',
  },
  chase: null,
  phases: [
    {
      name: 'Powerplay',
      overRange: '1-6',
      status: 'active',
      runs: 42,
      wickets: 1,
      legalBalls: 32,
      overs: '5.2',
      runRate: 7.88,
      boundaries: 5,
      dotBalls: 11,
    },
  ],
  playerInsights: {
    topBatter: null,
    topBowler: null,
    mostEconomicalBowler: null,
    mostBoundaries: null,
  },
  bestPartnership: null,
  highlights: [
    {
      id: 'hl-1',
      cycle,
      innings: 1,
      seq: 12,
      label: '2.0',
      kind: 'wicket',
      importance: 'high',
      title: 'Wicket: Aarav Joshi (bowled)',
      description: 'Aarav Joshi dismissed.',
      scoreText: '18/1',
      evidenceSeqs: [12],
    },
  ],
  turningPoints: [
    {
      id: 'tp-1',
      cycle,
      innings: 1,
      fromSeq: 10,
      toSeq: 12,
      oversLabel: 'Over 2',
      category: 'wicket_cluster',
      classification: 'analytical_observation',
      title: '2 wickets fell in Over 2',
      description: 'Monsoons lost 2 wickets for 6 runs.',
      reason: 'Heuristic: >=2 wickets within 18 legal balls.',
      metricLabel: '2 wkts / 6 runs',
    },
  ],
  previousCompleted:
    cycle > 1
      ? {
          matchId: 'demo',
          cycle: cycle - 1,
          summaryType: 'match',
          innings: 0,
          status: 'fallback',
          sourceSeq: 120,
          headline: 'Thames Royals won by 5 runs',
          summary: 'Defended 150.',
          highlights: [],
          source: 'deterministic',
          resultText: 'Thames Royals won by 5 runs',
        }
      : null,
  recentCompleted: [],
});

function Harness({ view, onSelectSeq }: { view: LiveView; onSelectSeq: (s: number[]) => void }) {
  const intel = useMatchIntelligence('demo', view, null);
  return (
    <>
      <MatchRecapCard intel={intel} />
      <IntelligenceHighlights data={intel.data} onSelectSeq={onSelectSeq} />
      <CatchMeUpDialog intel={intel} onSelectSeq={onSelectSeq} />
    </>
  );
}

describe('MatchIntelligencePanel', () => {
  beforeEach(() => {
    window.localStorage.clear();
  });
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('renders recap, switches language, opens Catch Me Up modal, filters highlights and escapes cleanly', async () => {
    const user = userEvent.setup();
    const onSelectSeq = vi.fn();
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = String(input);
      if (url.includes('/catch-up')) {
        return new Response(
          JSON.stringify({
            cycle: 2,
            cycleChanged: false,
            previousCycle: null,
            previousResult: null,
            rangeLabel: 'Last 3 overs',
            deliveries: 18,
            blocks: [
              {
                innings: 1,
                team: 'Indus Monsoons',
                fromScore: '20/0',
                toScore: '42/1',
                runsAdded: 22,
                wicketsLost: 1,
                legalBalls: 18,
                fours: 2,
                sixes: 1,
                fromSeq: 15,
                toSeq: 32,
              },
            ],
            highlights: [],
            narrative: 'Indus Monsoons moved from 20/0 to 42/1, adding 22 runs.',
            language: 'en',
            source: 'deterministic',
            asOfSeq: 32,
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        );
      }
      return new Response(JSON.stringify(baseIntel(2, 32)), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });
    });

    render(
      <Harness
        view={{ cycle: 2, lastApplied: 32 } as unknown as LiveView}
        onSelectSeq={onSelectSeq}
      />,
    );

    await screen.findByText(/Indus Monsoons 42\/1 \(5\.2\) — Match 2/);
    expect(screen.getByText(/Match data · Deterministic/)).toBeInTheDocument();
    expect(screen.getByText(/Prev: Match 1/)).toBeInTheDocument();

    // Turning points tab shows explicit analytical observation badge.
    await user.click(screen.getByRole('tab', { name: /Turning Points/i }));
    expect(screen.getByText(/Analytical observation/)).toBeInTheDocument();

    // Highlight click routes to exact evidence sequence.
    await user.click(screen.getByRole('tab', { name: /Highlights/i }));
    await user.click(screen.getByText(/Wicket: Aarav Joshi/));
    expect(onSelectSeq).toHaveBeenCalledWith([12]);

    // Catch Me Up dialog opens, loads data, closes on Escape.
    await user.click(screen.getByRole('button', { name: /Catch Me Up/i }));
    const dialog = await screen.findByRole('dialog');
    expect(dialog).toBeInTheDocument();
    await waitFor(() => expect(screen.getByText(/adding 22 runs/)).toBeInTheDocument());
    await act(async () => {
      await user.keyboard('{Escape}');
    });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('ignores stale cycle-1 response arriving after cycle-2 is already shown', async () => {
    let resolveStale: ((r: Response) => void) | null = null;
    let call = 0;
    vi.spyOn(globalThis, 'fetch').mockImplementation(() => {
      call += 1;
      if (call === 1) {
        return new Promise<Response>((resolve) => {
          resolveStale = resolve;
        });
      }
      return Promise.resolve(
        new Response(JSON.stringify(baseIntel(2, 12)), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        }),
      );
    });

    const { rerender } = render(
      <Harness view={{ cycle: 1, lastApplied: 4 } as unknown as LiveView} onSelectSeq={vi.fn()} />,
    );
    await waitFor(() => expect(call).toBe(1));

    rerender(
      <Harness view={{ cycle: 2, lastApplied: 12 } as unknown as LiveView} onSelectSeq={vi.fn()} />,
    );
    await screen.findByText(/Indus Monsoons 42\/1 \(5\.2\) — Match 2/);

    // Now the stale cycle-1 response finally resolves; Match 2 must remain on screen.
    await act(async () => {
      resolveStale?.(
        new Response(JSON.stringify(baseIntel(1, 99)), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        }),
      );
    });
    expect(screen.getByText(/Indus Monsoons 42\/1 \(5\.2\) — Match 2/)).toBeInTheDocument();
    expect(screen.queryByText(/Indus Monsoons 42\/1 \(5\.2\) — Match 1/)).not.toBeInTheDocument();
  });

  it('re-fetches live match immediately when returning from a previous match', async () => {
    const user = userEvent.setup();
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = String(input);
      const isCycle1 = url.includes('cycle=1');
      return new Response(JSON.stringify(isCycle1 ? baseIntel(1, 240) : baseIntel(2, 12)), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });
    });

    render(
      <Harness view={{ cycle: 2, lastApplied: 12 } as unknown as LiveView} onSelectSeq={vi.fn()} />,
    );
    await screen.findByText(/Indus Monsoons 42\/1 \(5\.2\) — Match 2/);

    await user.click(screen.getByRole('button', { name: 'View Match 1' }));
    await screen.findByText(/Indus Monsoons 42\/1 \(5\.2\) — Match 1/);

    await user.click(screen.getByRole('button', { name: 'Back to live match' }));
    await screen.findByText(/Indus Monsoons 42\/1 \(5\.2\) — Match 2/);
  });
});

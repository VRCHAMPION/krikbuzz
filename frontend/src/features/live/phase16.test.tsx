import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { AppShell } from '@/app/AppShell';
import {
  HistoricalMatchView,
  MatchRecapCard,
  useMatchIntelligence,
} from '@/features/intelligence/MatchIntelligencePanel';
import { HeroScoreboard } from '@/features/live/HeroScoreboard';
import { NotificationSettingsDialog } from '@/features/notifications/NotificationSettingsDialog';
import { useNotifications } from '@/features/notifications/useNotifications';
import { AuthContext, type AuthContextValue } from '@/lib/auth/AuthContext';
import type { MatchIntelligenceResponse } from '@/lib/api/intelligence';
import { viewFromSnapshot } from '@/lib/live/liveState';
import { snapshot } from '@/test/liveFixtures';

const ANON_AUTH: AuthContextValue = {
  status: 'anonymous',
  user: null,
  token: null,
  signup: vi.fn(),
  login: vi.fn(),
  logout: vi.fn(),
};

function makeIntel(
  cycle: number,
  status: 'live' | 'completed' = 'live',
): MatchIntelligenceResponse {
  return {
    matchId: 'demo',
    cycle,
    cycleStatus: status,
    innings: 1,
    asOfSeq: 22,
    language: 'en',
    recap: {
      matchId: 'demo',
      cycle,
      summaryType: status === 'live' ? 'live_recap' : 'match',
      innings: 1,
      status: status === 'live' ? 'live_recap' : 'fallback',
      sourceSeq: 22,
      headline: `Indus Monsoons 32/1 (3.4)`,
      summary: `Live snapshot after 3.4 overs: Indus Monsoons are 32/1.`,
      highlights: [
        { factKey: 'innings_score', text: 'Indus Monsoons 32/1 (3.4).' },
        { factKey: 'top_batter', text: 'Aarav Khanna leads with 21 off 13 balls.' },
      ],
      source: 'deterministic',
      language: 'en',
    },
    chase: null,
    phases: [
      {
        name: 'Powerplay',
        overRange: '1-6',
        status: status === 'live' ? 'active' : 'completed',
        runs: 32,
        wickets: 1,
        legalBalls: 22,
        overs: '3.4',
        runRate: 8.73,
        boundaries: 4,
        dotBalls: 7,
      },
      {
        name: 'Middle overs',
        overRange: '7-15',
        status: 'future',
        runs: 0,
        wickets: 0,
        legalBalls: 0,
        overs: '0.0',
        runRate: null,
        boundaries: 0,
        dotBalls: 0,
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
  };
}

describe('Phase 16 product transformation regressions', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('shows non-blocking live event pill on HeroScoreboard without leaking offline copy when suppressed', () => {
    const view = viewFromSnapshot(snapshot());
    render(
      <HeroScoreboard
        view={view}
        connection="offline"
        error={null}
        showOfflineNote={false}
        latestEvent={{
          cycle: 1,
          seq: 15,
          kind: 'wicket',
          title: 'Wicket',
          detail: 'Aarav Khanna',
        }}
      />,
    );
    expect(screen.getByText('Wicket')).toBeInTheDocument();
    expect(screen.getByText(/Aarav Khanna/)).toBeInTheDocument();
    expect(screen.queryByText(/Showing last received score/i)).not.toBeInTheDocument();
  });

  it('deduplicates repeated score lines in MatchRecapCard and uses human freshness text', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(JSON.stringify(makeIntel(2, 'live')), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
    );

    function Harness() {
      const view = viewFromSnapshot({ ...snapshot(), latestSeq: 22 });
      const intel = useMatchIntelligence('demo', view, null);
      return <MatchRecapCard intel={intel} liveOvers="3.4" liveSeq={22} compact />;
    }

    render(<Harness />);
    expect(await screen.findByText('Aarav Khanna leads with 21 off 13 balls.')).toBeInTheDocument();
    // Redundant innings_score bullet mirroring the headline must be suppressed
    expect(screen.queryByText('Indus Monsoons 32/1 (3.4).')).not.toBeInTheDocument();
    // Human freshness label replaces raw "As of ball #N"
    expect(screen.getByText(/Through 3\.4 ov/)).toBeInTheDocument();
    expect(screen.queryByText(/As of ball #/i)).not.toBeInTheDocument();
  });

  it('isolates archived match summary view and provides Return to live Match control', async () => {
    const user = userEvent.setup();
    const onFetch = vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = String(input);
      const payload = url.includes('cycle=1') ? makeIntel(1, 'completed') : makeIntel(2, 'live');
      return new Response(JSON.stringify(payload), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });
    });

    function Harness() {
      const view = viewFromSnapshot({ ...snapshot(), latestSeq: 22 });
      const intel = useMatchIntelligence('demo', { ...view, cycle: 2 }, null);
      return (
        <div>
          <button type="button" onClick={() => intel.setSelectedCycle(1)}>
            Open Archive 1
          </button>
          <HistoricalMatchView intel={intel} liveCycle={2} />
        </div>
      );
    }

    render(<Harness />);
    await user.click(screen.getByRole('button', { name: 'Open Archive 1' }));
    expect(await screen.findByText(/Archived Match · Read-only/i)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /Return to live Match 2/i }));
    expect(screen.queryByText(/Archived Match · Read-only/i)).not.toBeInTheDocument();
    expect(onFetch).toHaveBeenCalled();
  });

  it('uses human wording for background notifications and confirms offline data removal', async () => {
    const user = userEvent.setup();
    const onClearOffline = vi.fn().mockResolvedValue(undefined);
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(JSON.stringify({ enabled: false, publicKey: null, defaults: {} }), {
        status: 200,
      }),
    );

    function Harness() {
      const ctrl = useNotifications({ matchId: 'demo', userId: null, token: null });
      return (
        <NotificationSettingsDialog
          open
          onClose={vi.fn()}
          controller={ctrl}
          onClearOffline={onClearOffline}
        />
      );
    }

    render(<Harness />);
    expect(
      screen.getByText('Background notifications are unavailable in this environment.'),
    ).toBeInTheDocument();
    expect(screen.queryByText(/push keys are not configured/i)).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /Remove saved offline match data/i }));
    expect(onClearOffline).not.toHaveBeenCalled();
    await user.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(onClearOffline).not.toHaveBeenCalled();

    await user.click(screen.getByRole('button', { name: /Remove saved offline match data/i }));
    await user.click(screen.getByRole('button', { name: 'Remove' }));
    expect(onClearOffline).toHaveBeenCalledTimes(1);
  });

  it('computes total innings overs (never phase-local overs) for recap freshness and deduplicates sentences', async () => {
    const mid = makeIntel(2, 'live');
    mid.asOfSeq = 60;
    mid.recap!.headline = 'Thames Royals 77/3 (10.0) – Innings 1 recap';
    mid.recap!.summary =
      'Thames Royals won the phase. Thames Royals won the phase. Ashcroft hit 49 off 31 balls.';
    mid.phases = [
      {
        name: 'Powerplay',
        overRange: '1-6',
        status: 'completed',
        runs: 46,
        wickets: 2,
        legalBalls: 36,
        overs: '6.0',
        runRate: 7.67,
        boundaries: 6,
        dotBalls: 14,
      },
      {
        name: 'Middle overs',
        overRange: '7-15',
        status: 'active',
        runs: 31,
        wickets: 1,
        legalBalls: 24,
        overs: '4.0',
        runRate: 7.75,
        boundaries: 2,
        dotBalls: 8,
      },
    ];
    mid.recap!.highlights = [
      { factKey: 'summary_echo', text: 'Ashcroft hit 49 off 31 balls.' },
      { factKey: 'top_bowler', text: 'Anele Zulu took 1 wicket for 9 runs.' },
    ];
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(JSON.stringify(mid), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
    );

    function Harness() {
      const view = viewFromSnapshot({ ...snapshot(), latestSeq: 61 });
      const intel = useMatchIntelligence('demo', view, null);
      return <MatchRecapCard intel={intel} liveOvers="10.1" liveSeq={61} compact />;
    }

    render(<Harness />);
    expect(await screen.findByText('Through 10.0 ov', { exact: false })).toBeInTheDocument();
    expect(screen.queryByText(/Through 4\.0 ov/)).not.toBeInTheDocument();
    // Duplicate sentence appears exactly once, and highlight echoing summary is suppressed.
    const summaryEl = screen.getByText(/Thames Royals won the phase/);
    expect(summaryEl.textContent?.match(/Thames Royals won the phase/g)?.length).toBe(1);
    expect(screen.getByText('Anele Zulu took 1 wicket for 9 runs.')).toBeInTheDocument();
  });

  it('renders AppShell header cleanly with Sign in and theme controls', () => {
    render(
      <MemoryRouter>
        <AuthContext.Provider value={ANON_AUTH}>
          <AppShell>
            <div>Match content</div>
          </AppShell>
        </AuthContext.Provider>
      </MemoryRouter>,
    );
    expect(screen.getByRole('banner')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Sign in' })).toBeInTheDocument();
    expect(screen.getByText('Match content')).toBeInTheDocument();
  });
});

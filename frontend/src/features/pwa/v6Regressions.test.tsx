import { StrictMode } from 'react';
import { act, render, renderHook, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import {
  formatNotificationPlayerName,
  useNotifications,
} from '@/features/notifications/useNotifications';
import { NotificationSettingsDialog } from '@/features/notifications/NotificationSettingsDialog';
import { DeliveryTimeline } from '@/features/live/DeliveryTimeline';
import { ChaseAndPhasesCard } from '@/features/intelligence/MatchIntelligencePanel';
import { useServiceWorkerUpdate } from '@/features/pwa/usePwa';
import {
  clearOfflineMatchData,
  isOfflineSavingDisabled,
  loadOfflineMatch,
  loadOfflineSummaries,
  saveOfflineMatch,
  saveOfflineSummaries,
  setOfflineSavingDisabled,
} from '@/lib/offline/offlineStore';
import type { Ball, LiveView } from '@/lib/live/liveState';
import type { MatchIntelligenceResponse } from '@/lib/api/intelligence';

function makeBall(overrides: Partial<Ball> = {}): Ball {
  return {
    seq: 101,
    cycle: 128,
    innings: 1,
    over: 5,
    ballInOver: 2,
    legalBallsInOver: 2,
    label: '4.2',
    isLegal: true,
    battingTeam: { id: 'out', code: 'OUT', name: 'Outback Falcons' },
    batter: { id: 'p1', name: 'Aarav Khanna' },
    nonStriker: { id: 'p2', name: 'Vihaan Deshmukh' },
    bowler: { id: 'b1', name: 'Sam Wetherby' },
    runsOffBat: 0,
    extras: { type: 'none', runs: 0 },
    totalRuns: 0,
    boundary: null,
    wicket: {
      kind: 'caught',
      playerOut: { id: 'p1', name: 'Aarav Khanna' },
      text: 'c Wetherby b Wetherby',
    },
    scoreAfter: { runs: 66, wickets: 3, legalBalls: 26, overs: '4.2' },
    crease: { striker: null, nonStriker: null },
    bowlerFigures: { id: 'b1', legalBalls: 14, runs: 18, wickets: 2 },
    target: null,
    inningsEnd: null,
    result: null,
    predictionWindow: undefined,
    timestamp: '2026-12-27T12:00:00Z',
    ...overrides,
  };
}

function makeView(): LiveView {
  return {
    cycle: 128,
    simulated: true,
    status: 'live',
    teams: [
      { id: 'out', code: 'OUT', name: 'Outback Falcons' },
      { id: 'tha', code: 'THA', name: 'Thames Royals' },
    ],
    innings: 1,
    battingTeam: { id: 'out', code: 'OUT', name: 'Outback Falcons' },
    bowlingTeam: { id: 'tha', code: 'THA', name: 'Thames Royals' },
    runs: 66,
    wickets: 3,
    overs: '4.2',
    legalBalls: 26,
    ballsRemaining: 94,
    runRate: 15.23,
    target: null,
    runsRequired: null,
    requiredRunRate: null,
    striker: null,
    nonStriker: null,
    bowler: null,
    partnership: null,
    previousInnings: null,
    scorecard: undefined,
    scorecardSeq: 0,
    recent: [],
    lastApplied: 101,
    result: null,
    predictionWindow: null,
    needsSnapshot: false,
    pendingCommentary: {},
  };
}

describe('V6 regression suite', () => {
  beforeEach(() => {
    window.localStorage.clear();
    window.sessionStorage.clear();
    vi.restoreAllMocks();
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(JSON.stringify({ enabled: false, publicKey: null, defaults: {} }), {
        status: 200,
      }),
    );
  });

  it('KB-005: extracts wicket player names safely and never renders [object Object]', () => {
    expect(formatNotificationPlayerName({ id: 'p1', name: 'Dev Iyengar' })).toBe('Dev Iyengar');
    expect(formatNotificationPlayerName('Ruan Delport')).toBe('Ruan Delport');
    expect(formatNotificationPlayerName(null)).toBe('Batter');
    expect(formatNotificationPlayerName(undefined)).toBe('Batter');
    expect(formatNotificationPlayerName('')).toBe('Batter');
    expect(formatNotificationPlayerName('[object Object]')).toBe('Batter');
    expect(formatNotificationPlayerName({ id: 'missing' })).toBe('Batter');
    expect(formatNotificationPlayerName("{'name': 'bad'}")).toBe('Batter');

    const { result } = renderHook(() =>
      useNotifications({ matchId: 'demo', userId: null, token: null }),
    );
    act(() => {
      void result.current.updateSettings({
        inAppEnabled: true,
        prefs: { ...result.current.settings.prefs, wickets: true, inningsEnd: true },
      });
    });

    const variants: Array<[unknown, string]> = [
      [{ id: 'p1', name: 'Aarav Khanna' }, 'Aarav Khanna'],
      [{ id: 'p2', name: 'Non Striker' }, 'Non Striker'],
      ['String Batter', 'String Batter'],
      [null, 'Batter'],
      ['[object Object]', 'Batter'],
    ];
    variants.forEach(([playerOut, expected], idx) => {
      act(() => {
        result.current.notifyLiveBall(
          makeBall({
            seq: 200 + idx,
            wicket: {
              kind: 'run_out',
              playerOut: playerOut as never,
              text: 'run out',
            },
          }),
          { battingTeamName: 'Outback Falcons', isReplay: false },
        );
      });
      const toast = result.current.toasts[0];
      expect(toast).toBeDefined();
      if (!toast) throw new Error('Expected toast to be emitted');
      expect(toast.title).toContain(expected);
      expect(toast.body).toContain(expected);
      expect(toast.title).not.toContain('[object Object]');
      expect(toast.body).not.toContain('[object Object]');
      expect(toast.body).not.toContain('undefined');
      expect(toast.body).not.toContain('null');
    });
  });

  it('KB-006: guards SW controllerchange reloads on first visit, supports updates, prevents loops, and cleans up', async () => {
    const reloadSpy = vi.fn();
    Object.defineProperty(window, 'location', {
      configurable: true,
      value: { ...window.location, reload: reloadSpy },
    });

    let listeners: Array<() => void> = [];
    let controller: object | null = null;
    const postMessage = vi.fn();
    const fakeReg = {
      installing: null,
      waiting: null as { postMessage: typeof postMessage } | null,
      addEventListener: vi.fn(),
    };
    const swMock = {
      get controller() {
        return controller;
      },
      register: vi.fn().mockResolvedValue(fakeReg),
      addEventListener: vi.fn((type: string, cb: () => void) => {
        if (type === 'controllerchange') listeners.push(cb);
      }),
      removeEventListener: vi.fn((type: string, cb: () => void) => {
        if (type === 'controllerchange') listeners = listeners.filter((fn) => fn !== cb);
      }),
    };
    Object.defineProperty(navigator, 'serviceWorker', { configurable: true, value: swMock });

    // 1. Fresh visit + initial clients.claim() MUST NOT reload (even under StrictMode).
    const first = renderHook(() => useServiceWorkerUpdate({ forceEnable: true }), {
      wrapper: StrictMode,
    });
    await act(async () => {
      await Promise.resolve();
    });
    controller = {}; // initial claim happens
    act(() => {
      listeners.forEach((fn) => fn());
    });
    expect(reloadSpy).not.toHaveBeenCalled();

    // 2. Waiting worker + user-approved update reloads once.
    fakeReg.waiting = { postMessage };
    first.unmount();
    expect(listeners).toHaveLength(0); // cleanup verified!

    // 3. Existing controller + repeated controllerchange reloads AT MOST once.
    window.sessionStorage.clear();
    controller = { scriptURL: '/sw.js' };
    const controlled = renderHook(() => useServiceWorkerUpdate({ forceEnable: true }));
    await act(async () => {
      await Promise.resolve();
    });
    expect(controlled.result.current.updateAvailable).toBe(true);
    act(() => {
      listeners.forEach((fn) => fn());
      listeners.forEach((fn) => fn());
    });
    expect(reloadSpy).toHaveBeenCalledTimes(1);

    // 4. Approved update posts SKIP_WAITING and reloads cleanly even after initial claim.
    controlled.unmount();
    window.sessionStorage.clear();
    controller = null;
    reloadSpy.mockClear();
    const freshApproved = renderHook(() => useServiceWorkerUpdate({ forceEnable: true }));
    await act(async () => {
      await Promise.resolve();
    });
    act(() => {
      freshApproved.result.current.applyUpdate();
    });
    expect(postMessage).toHaveBeenCalledWith({ type: 'SKIP_WAITING' });
    act(() => {
      listeners.forEach((fn) => fn());
      listeners.forEach((fn) => fn());
    });
    expect(reloadSpy).toHaveBeenCalledTimes(1);
    freshApproved.unmount();
    expect(listeners).toHaveLength(0);
  });

  it('KB-007: offline removal persists opt-out across saves and supports explicit resume', async () => {
    const view = makeView();
    setOfflineSavingDisabled('demo', false);
    expect(isOfflineSavingDisabled('demo')).toBe(false);

    // Removing while online sets opt-out flag and blocks automatic re-saving of match + summaries.
    setOfflineSavingDisabled('demo', true);
    await clearOfflineMatchData('demo');
    expect(isOfflineSavingDisabled('demo')).toBe(true);
    expect(await saveOfflineMatch('demo', view)).toBe(false);
    expect(
      await saveOfflineSummaries('demo', [
        { cycle: 128, headline: 'Test', summary: 'Test summary', source: 'deterministic' },
      ]),
    ).toBe(false);
    expect(await loadOfflineMatch('demo')).toBeNull();
    expect(await loadOfflineSummaries('demo')).toEqual([]);

    // Resume control appears when paused and calls handler cleanly.
    const user = userEvent.setup();
    const onResume = vi.fn();
    function Harness() {
      const ctrl = useNotifications({ matchId: 'demo', userId: null, token: null });
      return (
        <NotificationSettingsDialog
          open
          onClose={vi.fn()}
          controller={ctrl}
          onClearOffline={vi.fn().mockResolvedValue(undefined)}
          offlineSavingDisabled
          onResumeOffline={onResume}
        />
      );
    }
    render(<Harness />);
    expect(screen.getByText('Offline saving is paused for this match.')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Resume offline saving' }));
    expect(onResume).toHaveBeenCalledTimes(1);
  });

  it('KB-008 & KB-009: boundary chips include visible text in aria-label and Stats uses h2 headings', async () => {
    render(
      <DeliveryTimeline
        activeInnings={1}
        recent={[
          {
            seq: 1,
            label: '0.1',
            over: 1,
            innings: 1,
            text: '•',
            totalRuns: 0,
            isLegal: true,
            wicket: false,
            boundary: false,
            commentary: null,
            commentaryStatus: 'pending',
          },
          {
            seq: 2,
            label: '0.2',
            over: 1,
            innings: 1,
            text: '4',
            totalRuns: 4,
            isLegal: true,
            wicket: false,
            boundary: true,
            boundaryKind: 4,
            commentary: null,
            commentaryStatus: 'pending',
          },
          {
            seq: 3,
            label: '0.3',
            over: 1,
            innings: 1,
            text: '6',
            totalRuns: 6,
            isLegal: true,
            wicket: false,
            boundary: true,
            boundaryKind: 6,
            commentary: null,
            commentaryStatus: 'pending',
          },
        ]}
      />,
    );
    expect(screen.getByRole('button', { name: /Dot ball \(•\), ball 0\.1/i })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^4, ball 0\.2: Four$/i })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^6, ball 0\.3: Six$/i })).toBeInTheDocument();

    const sampleIntel: MatchIntelligenceResponse = {
      matchId: 'demo',
      cycle: 128,
      cycleStatus: 'live',
      innings: 2,
      asOfSeq: 50,
      language: 'en',
      recap: {
        matchId: 'demo',
        cycle: 128,
        summaryType: 'live_recap',
        innings: 2,
        status: 'live_recap',
        sourceSeq: 50,
        headline: 'Live recap',
        summary: 'Chasing 160.',
        highlights: [],
        source: 'deterministic',
      },
      chase: {
        status: 'in_progress',
        battingTeam: 'Outback Falcons',
        target: 160,
        runs: 50,
        wickets: 2,
        runsRemaining: 110,
        ballsRemaining: 84,
        wicketsRemaining: 8,
        overs: '6.0',
        currentRunRate: 8.33,
        requiredRunRate: 7.86,
        runsPerBall: 1.31,
        lastTwoOversRuns: 18,
        lastTwoOversRate: 9.0,
        rateDelta: -1.14,
        crrProjectedScore: 167,
        projectedNote: 'Projection assumes current run rate continues.',
        observation: '110 runs required from 84 balls.',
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
    render(<ChaseAndPhasesCard data={sampleIntel} liveOvers="6.0" liveSeq={50} />);
    expect(
      screen.getByRole('heading', { level: 2, name: 'Chase Intelligence' }),
    ).toBeInTheDocument();
    expect(screen.getByRole('heading', { level: 2, name: /Innings Phases/i })).toBeInTheDocument();
  });
});

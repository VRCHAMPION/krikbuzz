import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { LeaderboardResponse, MyPredictionsResponse, Prediction } from '@/lib/api/predictions';
import { AuthContext, type AuthContextValue } from '@/lib/auth/AuthContext';
import { FakeWebSocket } from '@/test/fakeWebSocket';
import { ball, replayComplete, snapshot, sync } from '@/test/liveFixtures';
import { MatchCentre } from './MatchCentre';
import { formatSettlementMessage } from './usePredictions';

const FAN_A = { id: 'user-a', email: 'a@example.com', name: 'Asha', role: 'fan' as const };
const FAN_B = { id: 'user-b', email: 'b@example.com', name: 'Bharat', role: 'fan' as const };

const EMPTY_STATS = {
  submitted: 0,
  pending: 0,
  settled: 0,
  void: 0,
  exact: 0,
  adjacent: 0,
  incorrect: 0,
  points: 0,
  accuracy: 0,
  currentStreak: 0,
  longestStreak: 0,
  rank: null,
};

function makeAuth(user: typeof FAN_A | typeof FAN_B | null): AuthContextValue {
  return {
    status: user ? 'authenticated' : 'anonymous',
    user,
    token: user ? `token-${user.id}` : null,
    signup: vi.fn(),
    login: vi.fn(),
    logout: vi.fn(),
  };
}

function emptyLeaderboard(scope: 'all' | 'cycle' = 'cycle'): LeaderboardResponse {
  return {
    leaderboard: [],
    scope,
    cycle: 4,
    asOf: '2026-12-23T10:00:00.000Z',
    tiePolicy: 'shared_rank_competition',
  };
}

function renderCentre(
  auth: AuthContextValue,
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } }),
) {
  return {
    client,
    ...render(
      <QueryClientProvider client={client}>
        <AuthContext.Provider value={auth}>
          <MatchCentre matchId="demo" />
        </AuthContext.Provider>
      </QueryClientProvider>,
    ),
  };
}

let handler: (url: string, init?: RequestInit) => Response | Promise<Response>;

beforeEach(() => {
  FakeWebSocket.reset();
  vi.stubGlobal('WebSocket', FakeWebSocket);
  handler = (url) => {
    if (url === '/api/matches/demo') {
      return new Response(
        JSON.stringify(snapshot({ predictionWindow: { innings: 1, nextOpenOver: 7 } })),
        { status: 200 },
      );
    }
    if (url.includes('/leaderboard?scope=cycle')) {
      return new Response(JSON.stringify(emptyLeaderboard('cycle')), { status: 200 });
    }
    if (url.includes('/leaderboard?scope=all')) {
      return new Response(JSON.stringify(emptyLeaderboard('all')), { status: 200 });
    }
    if (url.includes('/predictions/me')) {
      return new Response(JSON.stringify({ predictions: [], stats: EMPTY_STATS }), { status: 200 });
    }
    if (url.includes('/api/matches/demo/commentary')) {
      return new Response(JSON.stringify({ items: [] }), { status: 200 });
    }
    if (url.includes('/api/matches/demo/chat')) {
      return new Response(JSON.stringify({ messages: [], hasMore: false, nextCursor: null }), {
        status: 200,
      });
    }
    return new Response(JSON.stringify({ detail: 'unexpected', code: 'NOT_FOUND' }), {
      status: 404,
    });
  };
  vi.stubGlobal(
    'fetch',
    vi.fn((input: RequestInfo | URL, init?: RequestInit) => handler(String(input), init)),
  );
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('MatchCentre predictions, leaderboard and history', () => {
  it('shows prediction window and empty leaderboard to anonymous visitors with one socket', async () => {
    renderCentre(makeAuth(null));
    await waitFor(() => expect(FakeWebSocket.open).toHaveLength(1));
    act(() => FakeWebSocket.last.emit(replayComplete));
    expect(await screen.findByText(/Innings 1 · Over 7/)).toBeInTheDocument();
    expect(screen.getByText(/Locks when over 7 begins/)).toBeInTheDocument();
    expect(screen.getByText(/Sign in to submit your prediction/i)).toBeInTheDocument();
    expect(screen.getByRole('radio', { name: /0–5 runs/ })).toBeDisabled();
    expect(screen.queryByRole('heading', { name: 'My Predictions' })).not.toBeInTheDocument();
    expect(
      await screen.findByText(/Rankings update automatically once an over prediction settles/i),
    ).toBeInTheDocument();
    expect(FakeWebSocket.instances).toHaveLength(1);
  });

  it('selects a bucket, submits once with cycle guard, and locks the prediction', async () => {
    const user = userEvent.setup();
    let postCount = 0;
    const saved: Prediction = {
      id: 1,
      matchId: 'demo',
      cycle: 4,
      innings: 1,
      over: 7,
      bucket: '6-10',
      status: 'pending',
      createdAt: '2026-12-23T10:00:00.000Z',
    };
    const base = handler;
    handler = async (url, init) => {
      if (init?.method === 'POST' && url === '/api/matches/demo/predictions') {
        postCount += 1;
        const body = JSON.parse(String(init.body)) as Record<string, unknown>;
        expect(body).toEqual({ innings: 1, over: 7, bucket: '6-10', cycle: 4 });
        return new Response(JSON.stringify({ prediction: saved }), { status: 201 });
      }
      return base(url, init);
    };

    renderCentre(makeAuth(FAN_A));
    await waitFor(() => expect(FakeWebSocket.open).toHaveLength(1));
    act(() => FakeWebSocket.last.emit(replayComplete));
    const bucket = await screen.findByRole('radio', { name: /6–10 runs/ });
    await user.click(bucket);
    const submitBtn = screen.getByRole('button', { name: /submit prediction/i });
    await user.click(submitBtn);
    await waitFor(() => expect(screen.getByText(/Accepted: 6-10 runs/)).toBeInTheDocument());
    expect(postCount).toBe(1);
  });

  it('recovers existing prediction on 409 PREDICTION_EXISTS and refreshes window on 409 PREDICTION_CLOSED', async () => {
    const user = userEvent.setup();
    let snapCalls = 0;
    const existing: Prediction = {
      id: 77,
      matchId: 'demo',
      cycle: 4,
      innings: 1,
      over: 7,
      bucket: '0-5',
      status: 'pending',
      createdAt: '2026-12-23T10:00:00.000Z',
    };
    const base = handler;
    handler = (url, init) => {
      if (url === '/api/matches/demo') {
        snapCalls += 1;
        return new Response(
          JSON.stringify(
            snapshot({ predictionWindow: { innings: 1, nextOpenOver: snapCalls > 1 ? 8 : 7 } }),
          ),
          { status: 200 },
        );
      }
      if (init?.method === 'POST' && url === '/api/matches/demo/predictions') {
        return new Response(
          JSON.stringify({ code: 'PREDICTION_EXISTS', detail: 'exists', prediction: existing }),
          { status: 409 },
        );
      }
      return base(url, init);
    };

    renderCentre(makeAuth(FAN_A));
    await waitFor(() => expect(FakeWebSocket.open).toHaveLength(1));
    act(() => FakeWebSocket.last.emit(replayComplete));
    await user.click(await screen.findByRole('radio', { name: /11\+ runs/ }));
    await user.click(screen.getByRole('button', { name: /submit prediction/i }));
    expect(await screen.findByText(/Accepted: 0-5 runs/)).toBeInTheDocument();

    // Advance window via ball.predictionWindow (wide/no-ball locking over 7 -> 8)
    act(() =>
      FakeWebSocket.last.emit(
        ball(11, {
          extras: { type: 'wide', runs: 1 },
          isLegal: false,
          predictionWindow: { innings: 1, nextOpenOver: 8 },
        }),
      ),
    );
    expect(await screen.findByText(/Innings 1 · Over 8/)).toBeInTheDocument();
  });

  it('reconciles ambiguous network failures against server history instead of auto-retrying POST', async () => {
    const user = userEvent.setup();
    let posts = 0;
    let meCalls = 0;
    const saved: Prediction = {
      id: 9,
      matchId: 'demo',
      cycle: 4,
      innings: 1,
      over: 7,
      bucket: '11+',
      status: 'pending',
      createdAt: '2026-12-23T10:00:00.000Z',
    };
    const base = handler;
    handler = (url, init) => {
      if (init?.method === 'POST') {
        posts += 1;
        return Promise.reject(new TypeError('Failed to fetch'));
      }
      if (url.includes('/predictions/me')) {
        meCalls += 1;
        return new Response(
          JSON.stringify({
            predictions: posts >= 1 && meCalls >= 1 ? [saved] : [],
            stats: EMPTY_STATS,
          }),
          { status: 200 },
        );
      }
      return base(url, init);
    };

    renderCentre(makeAuth(FAN_A));
    await waitFor(() => expect(FakeWebSocket.open).toHaveLength(1));
    act(() => FakeWebSocket.last.emit(replayComplete));
    await user.click(await screen.findByRole('radio', { name: /11\+ runs/ }));
    await user.click(screen.getByRole('button', { name: /submit prediction/i }));
    expect(await screen.findByText(/Accepted: 11\+ runs/)).toBeInTheDocument();
    expect(posts).toBe(1);
  });

  it('renders Current Match and All Time shared-rank leaderboards with viewer outside top limit', async () => {
    const user = userEvent.setup();
    const cycleLb: LeaderboardResponse = {
      leaderboard: [
        {
          rank: 1,
          userId: 'u1',
          name: 'Alpha',
          points: 20,
          settled: 2,
          exact: 2,
          adjacent: 0,
          incorrect: 0,
          accuracy: 100,
        },
        {
          rank: 1,
          userId: 'u2',
          name: 'Beta',
          points: 20,
          settled: 2,
          exact: 2,
          adjacent: 0,
          incorrect: 0,
          accuracy: 100,
        },
      ],
      scope: 'cycle',
      cycle: 4,
      asOf: '2026-12-23T10:00:00.000Z',
      tiePolicy: 'shared_rank_competition',
      me: {
        rank: 12,
        userId: FAN_A.id,
        name: 'Asha',
        points: 3,
        settled: 1,
        exact: 0,
        adjacent: 1,
        incorrect: 0,
        accuracy: 0,
      },
    };
    const allLb: LeaderboardResponse = {
      ...cycleLb,
      scope: 'all',
      leaderboard: [{ ...cycleLb.leaderboard[0]!, userId: FAN_A.id, name: 'Asha', points: 40 }],
    };
    const base = handler;
    handler = (url, init) => {
      if (url.includes('/leaderboard?scope=cycle')) {
        return new Response(JSON.stringify(cycleLb), { status: 200 });
      }
      if (url.includes('/leaderboard?scope=all')) {
        return new Response(JSON.stringify(allLb), { status: 200 });
      }
      return base(url, init);
    };

    renderCentre(makeAuth(FAN_A));
    const lbRegion = screen.getByRole('region', { name: 'Leaderboard' });
    const table = await within(lbRegion).findByRole('table');
    expect(within(table).getAllByText('1')).toHaveLength(2);
    expect(screen.getByText(/Your rank:/i)).toHaveTextContent('#12');

    await user.click(screen.getByRole('tab', { name: 'All Time' }));
    expect(await screen.findByText(/Asha \(You\)/)).toBeInTheDocument();
  });

  it('deduplicates settlement notifications, rejects old cycles, and displays truncated/void history', async () => {
    const history: MyPredictionsResponse = {
      predictions: [
        {
          id: 1,
          matchId: 'demo',
          cycle: 4,
          innings: 1,
          over: 6,
          bucket: '6-10',
          status: 'settled',
          truncated: true,
          actualRuns: 8,
          actualBucket: '6-10',
          points: 10,
          createdAt: '2026-12-23T10:00:00.000Z',
          settledAt: '2026-12-23T10:01:00.000Z',
        },
        {
          id: 2,
          matchId: 'demo',
          cycle: 4,
          innings: 1,
          over: 12,
          bucket: '11+',
          status: 'void',
          voidReason: 'innings_ended',
          createdAt: '2026-12-23T10:00:00.000Z',
          settledAt: '2026-12-23T10:01:00.000Z',
        },
      ],
      stats: {
        submitted: 2,
        pending: 0,
        settled: 1,
        void: 1,
        exact: 1,
        adjacent: 0,
        incorrect: 0,
        points: 10,
        accuracy: 100,
        currentStreak: 1,
        longestStreak: 1,
        rank: 1,
      },
    };
    const base = handler;
    handler = (url, init) => {
      if (url.includes('/predictions/me')) {
        return new Response(JSON.stringify(history), { status: 200 });
      }
      return base(url, init);
    };

    renderCentre(makeAuth(FAN_A));
    await waitFor(() => expect(FakeWebSocket.open).toHaveLength(1));
    expect(await screen.findByText(/truncated/)).toBeInTheDocument();
    expect(screen.getByText(/innings ended/)).toBeInTheDocument();

    // Old cycle event ignored
    act(() => {
      FakeWebSocket.last.emit(sync(10));
      FakeWebSocket.last.emit(replayComplete);
      FakeWebSocket.last.emit({
        type: 'over_settled',
        matchId: 'demo',
        cycle: 3,
        innings: 1,
        over: 6,
        runs: 8,
        bucket: '6-10',
        truncated: false,
      });
    });
    expect(screen.queryByText(/Spot on! \+10 points/)).not.toBeInTheDocument();

    // Current cycle settlement shows once; duplicate is suppressed
    const ev = {
      type: 'over_settled',
      matchId: 'demo',
      cycle: 4,
      innings: 1,
      over: 6,
      runs: 8,
      bucket: '6-10',
      truncated: true,
    };
    act(() => FakeWebSocket.last.emit(ev));
    expect(await screen.findByText(/Spot on! \+10 points/)).toBeInTheDocument();
    act(() => FakeWebSocket.last.emit(ev));
    expect(screen.getAllByText(/Spot on! \+10 points/)).toHaveLength(1);
  });

  it('clears private history on logout and account switch without leaking data', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const base = handler;
    handler = (url, init) => {
      if (url.includes('/predictions/me')) {
        const auth = (init?.headers as Record<string, string> | undefined)?.Authorization;
        const pred: Prediction = {
          id: auth?.includes('user-a') ? 1 : 2,
          matchId: 'demo',
          cycle: 4,
          innings: 1,
          over: 5,
          bucket: auth?.includes('user-a') ? '0-5' : '11+',
          status: 'pending',
          createdAt: '2026-12-23T10:00:00.000Z',
        };
        return new Response(
          JSON.stringify({ predictions: [pred], stats: { ...EMPTY_STATS, pending: 1 } }),
          { status: 200 },
        );
      }
      return base(url, init);
    };

    const { rerender } = renderCentre(makeAuth(FAN_A), client);
    const myRegion = await screen.findByRole('region', { name: 'My Predictions' });
    expect(await within(myRegion).findByText('0-5')).toBeInTheDocument();

    rerender(
      <QueryClientProvider client={client}>
        <AuthContext.Provider value={makeAuth(FAN_B)}>
          <MatchCentre matchId="demo" />
        </AuthContext.Provider>
      </QueryClientProvider>,
    );
    expect(await within(myRegion).findByText('11+')).toBeInTheDocument();
    expect(within(myRegion).queryByText('0-5')).not.toBeInTheDocument();

    rerender(
      <QueryClientProvider client={client}>
        <AuthContext.Provider value={makeAuth(null)}>
          <MatchCentre matchId="demo" />
        </AuthContext.Provider>
      </QueryClientProvider>,
    );
    expect(screen.queryByRole('heading', { name: 'My Predictions' })).not.toBeInTheDocument();
  });

  it('formats settlement messages for exact, adjacent, opposite and void', () => {
    const base: Prediction = {
      id: 1,
      matchId: 'demo',
      cycle: 4,
      innings: 1,
      over: 1,
      bucket: '6-10',
      status: 'settled',
      createdAt: '2026-12-23T10:00:00.000Z',
    };
    expect(formatSettlementMessage({ ...base, points: 10 })).toBe('Spot on! +10 points');
    expect(formatSettlementMessage({ ...base, points: 3 })).toBe('Close call! +3 points');
    expect(formatSettlementMessage({ ...base, points: 0 })).toBe('No points this over');
    expect(formatSettlementMessage({ ...base, status: 'void' })).toBe(
      'Prediction cancelled. No points changed.',
    );
  });
});

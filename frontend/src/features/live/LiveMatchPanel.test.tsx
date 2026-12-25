import { act, render, screen, waitFor, within } from '@testing-library/react';
import { StrictMode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { applyBall, mergeSnapshot, viewFromSnapshot } from '@/lib/live/liveState';
import { STALE_AFTER_MS, backoffDelay } from '@/lib/live/useLiveMatch';
import { FakeWebSocket } from '@/test/fakeWebSocket';
import { ball, replayComplete, snapshot, sync } from '@/test/liveFixtures';
import { LiveMatchPanel } from './LiveMatchPanel';

type SnapshotReply = ReturnType<typeof snapshot> | 'unavailable';
let replies: SnapshotReply[];
let snapshotRequests: number;

function stubBackend() {
  vi.stubGlobal('WebSocket', FakeWebSocket);
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      if (String(input) !== '/api/matches/demo')
        throw new Error(`unexpected request ${String(input)}`);
      snapshotRequests += 1;
      const reply = replies.length > 1 ? replies.shift()! : replies[0]!;
      if (reply === 'unavailable') {
        return new Response(JSON.stringify({ detail: 'starting', code: 'SERVICE_UNAVAILABLE' }), {
          status: 503,
        });
      }
      return new Response(JSON.stringify(reply), { status: 200 });
    }),
  );
}

/** Render, then let the snapshot load and the socket be created. */
async function openLive(strict = false) {
  const ui = strict ? (
    <StrictMode>
      <LiveMatchPanel />
    </StrictMode>
  ) : (
    <LiveMatchPanel />
  );
  const view = render(ui);
  await waitFor(() => expect(FakeWebSocket.open).toHaveLength(1));
  return view;
}

const shown = () => Number(screen.getByTestId('latest-seq').textContent);
const send = (frame: object) => act(() => FakeWebSocket.last.emit(frame));

beforeEach(() => {
  FakeWebSocket.reset();
  replies = [snapshot()];
  snapshotRequests = 0;
  stubBackend();
  vi.spyOn(Math, 'random').mockReturnValue(0.5); // jitter factor 1.0: delays are exact
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe('LiveMatchPanel', () => {
  it('renders the snapshot with real team, score, batters, bowler and recent deliveries', async () => {
    await openLive();
    expect(screen.getAllByText('Indus Monsoons').length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText('Cape Strikers').length).toBeGreaterThanOrEqual(1);
    expect(screen.getByLabelText('Score')).toHaveTextContent('MON 50/1');
    expect(screen.getAllByText('(5.4 ov)').length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText('8.82')).toBeInTheDocument();
    expect(screen.getByText(/Arjun Rao/)).toBeInTheDocument();
    expect(screen.getByText(/Ruan Smit/)).toBeInTheDocument();
    const recent = within(screen.getByLabelText('Recent deliveries grouped by over'));
    expect(recent.getAllByRole('listitem').map((li) => li.textContent)).toEqual(['1', '4']);
    expect(shown()).toBe(10);
    expect(screen.getByRole('status')).toHaveTextContent('Connecting');
  });

  it('opens one socket that continues from the snapshot sequence', async () => {
    await openLive();
    expect(FakeWebSocket.instances).toHaveLength(1);
    const url = new URL(FakeWebSocket.last.url);
    expect(url.pathname).toBe('/ws');
    expect(url.searchParams.get('matchId')).toBe('demo');
    expect(FakeWebSocket.last.since).toBe(10);
    send(sync(10));
    send(replayComplete);
    expect(await screen.findByText('Live')).toBeInTheDocument();
  });

  it('applies live deliveries in order and updates the score', async () => {
    await openLive();
    send(sync());
    send(ball(11));
    send(ball(12, { totalRuns: 6, runsOffBat: 6, boundary: 6 }));
    expect(screen.getByLabelText('Score')).toHaveTextContent('MON 54/1');
    expect(shown()).toBe(12);
    const recent = within(screen.getByLabelText('Recent deliveries grouped by over'));
    expect(recent.getAllByRole('listitem').map((li) => li.textContent)).toEqual([
      '1',
      '4',
      '2',
      '6',
    ]);
  });

  it('ignores duplicate and already applied deliveries', async () => {
    await openLive();
    send(ball(11));
    send(ball(11));
    send(ball(11));
    send(ball(10)); // replayed after reconnecting
    send(ball(5));
    expect(screen.getByLabelText('Score')).toHaveTextContent('MON 52/1');
    expect(shown()).toBe(11);
    expect(
      within(screen.getByLabelText('Recent deliveries grouped by over')).getAllByRole('listitem'),
    ).toHaveLength(3);
  });

  it('shows a wicket and the innings result when they arrive', async () => {
    await openLive();
    send(
      ball(11, {
        wicket: { kind: 'bowled', playerOut: { id: 'mon-01', name: 'Arjun Rao' }, text: 'b Smit' },
        totalRuns: 0,
        runsOffBat: 0,
        scoreAfter: { runs: 50, wickets: 2, legalBalls: 35, overs: '5.5' },
        result: { text: 'Cape Strikers won by 5 wickets' },
      }),
    );
    expect(screen.getByLabelText('Score')).toHaveTextContent('MON 50/2');
    expect(screen.getAllByText('Cape Strikers won by 5 wickets').length).toBeGreaterThanOrEqual(1);
    expect(
      within(screen.getByLabelText('Recent deliveries grouped by over')).getByText('W'),
    ).toBeInTheDocument();
  });

  it('reconnects from the last applied sequence with bounded backoff', async () => {
    await openLive();
    vi.useFakeTimers(); // exact clock from here: the retry delays below are asserted to the millisecond
    send(ball(11));
    send(ball(12));
    act(() => FakeWebSocket.last.drop());
    expect(screen.getByText('Reconnecting')).toBeInTheDocument();
    expect(FakeWebSocket.open).toHaveLength(0); // nothing is opened before the delay

    await act(() => vi.advanceTimersByTimeAsync(499));
    expect(FakeWebSocket.open).toHaveLength(0);
    await act(() => vi.advanceTimersByTimeAsync(2));
    expect(FakeWebSocket.open).toHaveLength(1);
    expect(FakeWebSocket.last.since).toBe(12); // not the snapshot's 10

    // the second drop waits longer
    act(() => FakeWebSocket.last.drop());
    await act(() => vi.advanceTimersByTimeAsync(900));
    expect(FakeWebSocket.open).toHaveLength(0);
    await act(() => vi.advanceTimersByTimeAsync(150));
    expect(FakeWebSocket.open).toHaveLength(1);
    expect(FakeWebSocket.instances).toHaveLength(3);
  });

  it('asks the server to replay when a delivery is missing instead of showing wrong data', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    await openLive();
    send(ball(11));
    send(ball(13)); // 12 was lost
    expect(shown()).toBe(11);
    expect(FakeWebSocket.open).toHaveLength(0);
    await act(() => vi.advanceTimersByTimeAsync(600));
    expect(FakeWebSocket.last.since).toBe(11);
    send(ball(12));
    send(ball(13));
    expect(shown()).toBe(13);
  });

  it('detects a stalled connection and reconnects', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    await openLive();
    send(sync());
    FakeWebSocket.last.accept();
    await act(() => vi.advanceTimersByTimeAsync(STALE_AFTER_MS + 2500)); // silence, no heartbeats
    await act(() => vi.advanceTimersByTimeAsync(1000));
    expect(FakeWebSocket.instances.length).toBeGreaterThanOrEqual(2);
    expect(FakeWebSocket.open).toHaveLength(1);
  });

  it('reconnects when heartbeats show deliveries it never received', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    await openLive();
    send({ type: 'heartbeat', v: 1, latestSeq: 14 });
    send({ type: 'heartbeat', v: 1, latestSeq: 14 });
    await act(() => vi.advanceTimersByTimeAsync(600));
    expect(FakeWebSocket.instances).toHaveLength(2);
    expect(FakeWebSocket.last.since).toBe(10);
  });

  it('reloads the snapshot when a new match cycle starts', async () => {
    replies = [
      snapshot(),
      snapshot({
        cycle: {
          no: 5,
          teams: [
            { id: 'tha', code: 'THA', name: 'Thames Royals' },
            { id: 'cap', code: 'CAP', name: 'Cape Strikers' },
          ],
        },
        latestSeq: 10,
      }),
    ];
    await openLive();
    send({
      type: 'match_transition',
      v: 1,
      event: 'cycle_started',
      cycle: 5,
      innings: 1,
      ballSeq: null,
    });
    expect(await screen.findByText('Match 5')).toBeInTheDocument();
    expect(screen.getAllByText('Thames Royals').length).toBeGreaterThanOrEqual(1);
    expect(snapshotRequests).toBe(2);
  });

  it('handles a cycle change that arrives as a delivery', async () => {
    replies = [
      snapshot(),
      snapshot({
        cycle: {
          no: 5,
          teams: [
            { id: 'tha', code: 'THA', name: 'Thames Royals' },
            { id: 'cap', code: 'CAP', name: 'Cape Strikers' },
          ],
        },
        latestSeq: 11,
      }),
    ];
    await openLive();
    send(ball(11, { cycle: 5, scoreAfter: { runs: 1, wickets: 0, legalBalls: 1, overs: '0.1' } }));
    expect((await screen.findAllByText(/Thames Royals/)).length).toBeGreaterThanOrEqual(1);
    expect(shown()).toBe(11);
    expect(
      within(screen.getByLabelText('Recent deliveries grouped by over')).getAllByRole('listitem'),
    ).toHaveLength(2); // the old cycle's deliveries are gone
  });

  it('ignores a snapshot older than what was already applied', async () => {
    replies = [snapshot(), snapshot({ latestSeq: 10 })];
    await openLive();
    send(ball(11));
    send({ type: 'match_transition', v: 1, event: 'cycle_abandoned', cycle: 4 });
    await waitFor(() => expect(snapshotRequests).toBe(2));
    expect(shown()).toBe(11);
    expect(screen.getByLabelText('Score')).toHaveTextContent('MON 52/1');
  });

  it('resynchronises from a fresh snapshot when the server says the client is ahead', async () => {
    await openLive();
    send(sync(3, { sinceAhead: true }));
    await waitFor(() => expect(snapshotRequests).toBe(2));
    await waitFor(() => expect(FakeWebSocket.instances).toHaveLength(2));
    expect(FakeWebSocket.open).toHaveLength(1);
  });

  it('shows a failure state while the backend is unavailable and recovers', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    replies = ['unavailable', snapshot()];
    render(<LiveMatchPanel />);
    expect(await screen.findByRole('alert')).toHaveTextContent(/could not load the match/i);
    expect(screen.getByRole('status')).toHaveTextContent('Offline');
    expect(FakeWebSocket.instances).toHaveLength(0);
    await act(() => vi.advanceTimersByTimeAsync(600));
    await waitFor(() => expect(FakeWebSocket.open).toHaveLength(1));
    expect(await screen.findByLabelText('Score')).toBeInTheDocument();
  });

  it('never leaves more than one socket open, even under StrictMode, and cleans up on unmount', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const { unmount } = await openLive(true);
    expect(FakeWebSocket.open).toHaveLength(1);
    act(() => FakeWebSocket.last.drop());
    await act(() => vi.advanceTimersByTimeAsync(700));
    expect(FakeWebSocket.open).toHaveLength(1);
    unmount();
    expect(FakeWebSocket.open).toHaveLength(0);
    const created = FakeWebSocket.instances.length;
    await act(() => vi.advanceTimersByTimeAsync(60_000));
    expect(FakeWebSocket.instances).toHaveLength(created); // no timer revives a closed panel
  });

  it('ignores a delayed older-cycle snapshot arriving during WebSocket recovery', async () => {
    const delayed: Array<(response: Response) => void> = [];
    const tha = { id: 'tha', code: 'THA', name: 'Thames Royals' };
    const cap = { id: 'cap', code: 'CAP', name: 'Cape Strikers' };
    let calls = 0;
    vi.stubGlobal(
      'fetch',
      vi.fn(() => {
        calls += 1;
        if (calls === 1)
          return Promise.resolve(new Response(JSON.stringify(snapshot()), { status: 200 }));
        return new Promise<Response>((resolve) => {
          delayed.push(resolve);
        });
      }),
    );

    await openLive();
    // Trigger a snapshot request while still on cycle 4 (simulating an in-flight recovery read).
    send({ type: 'match_transition', v: 1, event: 'cycle_abandoned', cycle: 4 });
    await waitFor(() => expect(calls).toBe(2));

    // Before the HTTP response arrives, WebSocket advances to cycle 5 at seq 11.
    send(ball(11, { cycle: 5, scoreAfter: { runs: 1, wickets: 0, legalBalls: 1, overs: '0.1' } }));
    await waitFor(() => expect(calls).toBe(3));
    expect(shown()).toBe(11);

    // The delayed cycle-4 snapshot resolves after cycle 5 is live; it must be ignored.
    await act(async () => {
      delayed[0]!(new Response(JSON.stringify(snapshot({ latestSeq: 10 })), { status: 200 }));
      await Promise.resolve();
    });
    expect(shown()).toBe(11);
    expect(screen.getByText('Match 5')).toBeInTheDocument();

    // The cycle-5 snapshot then resolves and supplies authoritative team metadata.
    await act(async () => {
      delayed[1]!(
        new Response(
          JSON.stringify(snapshot({ cycle: { no: 5, teams: [tha, cap] }, latestSeq: 11 })),
          {
            status: 200,
          },
        ),
      );
      await Promise.resolve();
    });
    expect(await screen.findByText('Match 5')).toBeInTheDocument();
    expect(screen.getAllByText('Thames Royals').length).toBeGreaterThanOrEqual(1);
    expect(shown()).toBe(11);
  });

  it('accepts an admin-triggered new match cycle with no additional delivery', async () => {
    const tha = { id: 'tha', code: 'THA', name: 'Thames Royals' };
    const cap = { id: 'cap', code: 'CAP', name: 'Cape Strikers' };
    replies = [
      snapshot({ latestSeq: 10 }),
      snapshot({
        cycle: { no: 5, teams: [tha, cap] },
        latestSeq: 10,
        recent: [],
        scoreboard: {
          ...snapshot().scoreboard,
          innings: 1,
          battingTeam: tha,
          runs: 0,
          wickets: 0,
          overs: '0.0',
          legalBalls: 0,
          runRate: null,
          target: null,
        },
      }),
    ];
    await openLive();
    send({
      type: 'match_transition',
      v: 1,
      event: 'cycle_abandoned',
      cycle: 4,
      innings: null,
      ballSeq: 10,
      result: null,
    });
    expect(await screen.findByText('Match 5')).toBeInTheDocument();
    expect(screen.getByLabelText('Score')).toHaveTextContent('THA 0/0');
    expect(shown()).toBe(10);
  });

  it('keeps showing the last known score while reconnecting', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    await openLive();
    send(ball(11));
    act(() => FakeWebSocket.last.drop());
    expect(screen.getByLabelText('Score')).toHaveTextContent('MON 52/1');
  });
});

describe('live state', () => {
  it('applies only the next sequence number', () => {
    const view = viewFromSnapshot(snapshot());
    expect(applyBall(view, ball(12)).outcome).toBe('gap');
    expect(applyBall(view, ball(10)).outcome).toBe('duplicate');
    const applied = applyBall(view, ball(11));
    expect(applied.outcome).toBe('applied');
    expect(applied.view.runs).toBe(52);
    expect(applyBall(applied.view, ball(11)).view).toBe(applied.view); // untouched object
  });

  it('keeps at most twelve recent deliveries', () => {
    let view = viewFromSnapshot(snapshot());
    for (let seq = 11; seq < 40; seq += 1) view = applyBall(view, ball(seq)).view;
    expect(view.recent).toHaveLength(12);
    expect(view.recent[11]?.seq).toBe(39);
  });

  it('backs off exponentially, capped, with jitter', () => {
    expect(backoffDelay(0, 0.5)).toBe(500);
    expect(backoffDelay(1, 0.5)).toBe(1000);
    expect(backoffDelay(4, 0.5)).toBe(8000);
    expect(backoffDelay(10, 0.5)).toBe(10_000);
    expect(backoffDelay(10, 0)).toBe(5000);
    expect(backoffDelay(10, 1)).toBe(15_000);
    for (let attempt = 0; attempt < 30; attempt += 1) {
      expect(backoffDelay(attempt)).toBeLessThanOrEqual(15_000);
    }
  });
});

describe('mergeSnapshot', () => {
  const tha = { id: 'tha', code: 'THA', name: 'Thames Royals' };
  const cap = { id: 'cap', code: 'CAP', name: 'Cape Strikers' };

  it('rejects an older cycle arriving after a newer cycle', () => {
    const current = viewFromSnapshot(
      snapshot({ cycle: { no: 5, teams: [tha, cap] }, latestSeq: 12 }),
    );
    const stale = snapshot({ cycle: { no: 4, teams: snapshot().cycle.teams }, latestSeq: 15 });
    const result = mergeSnapshot(current, stale);
    expect(result.outcome).toBe('stale');
    expect(result.view).toBe(current);
  });

  it('rejects an older sequence within the same cycle', () => {
    const current = viewFromSnapshot(snapshot({ latestSeq: 12 }));
    const older = snapshot({ latestSeq: 11 });
    const result = mergeSnapshot(current, older);
    expect(result.outcome).toBe('stale');
    expect(result.view).toBe(current);
  });

  it('accepts a valid newer snapshot in the same cycle', () => {
    const current = viewFromSnapshot(snapshot({ latestSeq: 10 }));
    const newer = snapshot({
      latestSeq: 12,
      scoreboard: { ...snapshot().scoreboard, runs: 58 },
    });
    const result = mergeSnapshot(current, newer);
    expect(result.outcome).toBe('accepted');
    expect(result.view.lastApplied).toBe(12);
    expect(result.view.runs).toBe(58);
  });

  it('treats an identical cycle and sequence snapshot as a duplicate unless metadata is needed', () => {
    const current = viewFromSnapshot(snapshot({ latestSeq: 10 }));
    const dup = mergeSnapshot(current, snapshot({ latestSeq: 10 }));
    expect(dup.outcome).toBe('duplicate');
    expect(dup.view).toBe(current);

    const needsMeta = { ...current, needsSnapshot: true };
    const refreshed = mergeSnapshot(
      needsMeta,
      snapshot({ cycle: { no: 4, teams: [tha, cap] }, latestSeq: 10 }),
    );
    expect(refreshed.outcome).toBe('accepted');
    expect(refreshed.view.needsSnapshot).toBe(false);
    expect(refreshed.view.teams).toEqual([tha, cap]);
  });

  it('accepts a new match cycle at the same sequence and rejects a newer cycle with a lower sequence', () => {
    const current = viewFromSnapshot(snapshot({ latestSeq: 10 }));
    const nextCycleSameSeq = snapshot({
      cycle: { no: 5, teams: [tha, cap] },
      latestSeq: 10,
      recent: [],
    });
    const accepted = mergeSnapshot(current, nextCycleSameSeq);
    expect(accepted.outcome).toBe('accepted');
    expect(accepted.view.cycle).toBe(5);
    expect(accepted.view.lastApplied).toBe(10);
    expect(accepted.view.teams).toEqual([tha, cap]);

    const lowerSeq = mergeSnapshot(
      current,
      snapshot({ cycle: { no: 5, teams: [tha, cap] }, latestSeq: 9 }),
    );
    expect(lowerSeq.outcome).toBe('stale');
    expect(lowerSeq.view).toBe(current);
  });
});

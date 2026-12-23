import { useEffect, useRef, useState } from 'react';
import { apiGet } from '@/lib/api/client';
import { socketUrl } from '@/lib/config';
import { applyBall, viewFromSnapshot, type Ball, type LiveView, type Snapshot } from './liveState';

export type Connection = 'connecting' | 'live' | 'reconnecting' | 'stale' | 'offline';

export const STALE_AFTER_MS = 10_000;
const STABLE_AFTER_MS = 30_000;
const MAX_BACKOFF_MS = 10_000;
/** Heartbeats arrive every 5 s; two in a row that report newer deliveries than we hold mean a gap. */
const BEHIND_LIMIT = 2;

export function backoffDelay(attempt: number, random: number = Math.random()): number {
  return Math.min(MAX_BACKOFF_MS, 500 * 2 ** attempt) * (0.5 + random);
}

interface Frame {
  type: string;
  [key: string]: unknown;
}

export interface LiveMatch {
  view: LiveView | null;
  connection: Connection;
  error: string | null;
}

/**
 * Snapshot first, then one WebSocket that continues from the snapshot's latestSeq.
 *
 * Reconnection always asks for `since = lastApplied`, so the server replays exactly what was
 * missed. At most one socket exists at a time: the effect owns it and closes it on cleanup.
 */
export function useLiveMatch(matchId = 'demo'): LiveMatch {
  const [view, setView] = useState<LiveView | null>(null);
  const [connection, setConnection] = useState<Connection>('connecting');
  const [error, setError] = useState<string | null>(null);
  const viewRef = useRef<LiveView | null>(null);

  useEffect(() => {
    let disposed = false;
    let socket: WebSocket | null = null;
    let attempt = 0;
    let retryTimer: ReturnType<typeof setTimeout> | undefined;
    let stableTimer: ReturnType<typeof setTimeout> | undefined;
    let lastFrameAt = Date.now();
    let behind = 0;
    const abort = new AbortController();

    const publish = (next: LiveView) => {
      viewRef.current = next;
      setView(next);
    };

    async function loadSnapshot(): Promise<boolean> {
      try {
        const snapshot = await apiGet<Snapshot>(`/api/matches/${matchId}`, abort.signal);
        if (disposed) return false;
        const current = viewRef.current;
        // A snapshot older than what we already applied must not move the scoreboard back.
        if (
          !current ||
          snapshot.cycle.no !== current.cycle ||
          snapshot.latestSeq >= current.lastApplied
        ) {
          publish(viewFromSnapshot(snapshot));
        } else if (current.needsSnapshot) {
          publish({ ...current, teams: snapshot.cycle.teams, needsSnapshot: false });
        }
        setError(null);
        return true;
      } catch {
        if (!disposed) setError('Could not load the match.');
        return false;
      }
    }

    function scheduleRetry(action: () => void) {
      clearTimeout(retryTimer);
      const delay = backoffDelay(attempt++);
      retryTimer = setTimeout(action, delay);
    }

    function closeSocket() {
      const current = socket;
      socket = null;
      if (current) {
        current.onopen = current.onmessage = current.onclose = current.onerror = null;
        current.close();
      }
      clearTimeout(stableTimer);
    }

    function reconnect() {
      closeSocket();
      if (disposed) return;
      setConnection('reconnecting');
      scheduleRetry(connect);
    }

    function handle(frame: Frame) {
      lastFrameAt = Date.now();
      switch (frame.type) {
        case 'sync': {
          const current = viewRef.current;
          const cycleChanged =
            current !== null && frame.cycle !== null && frame.cycle !== current.cycle;
          const farBehind =
            current !== null && (frame.latestSeq as number) - current.lastApplied > 1000;
          if (frame.sinceAhead === true || (cycleChanged && farBehind)) void resync();
          return;
        }
        case 'ball': {
          const current = viewRef.current;
          if (!current) return;
          const result = applyBall(current, frame as unknown as Ball);
          if (result.outcome === 'gap') return reconnect();
          if (result.outcome === 'applied') {
            publish(result.view);
            if (result.view.needsSnapshot) void loadSnapshot();
          }
          return;
        }
        case 'replay_complete':
          setConnection('live');
          return;
        case 'heartbeat': {
          const current = viewRef.current;
          if (current && (frame.latestSeq as number) > current.lastApplied) behind += 1;
          else behind = 0;
          if (behind >= BEHIND_LIMIT) {
            behind = 0;
            reconnect();
          }
          return;
        }
        case 'match_transition':
          if (frame.event === 'cycle_started' || frame.event === 'cycle_abandoned')
            void loadSnapshot();
          return;
        default:
          return; // unknown frame types are ignored
      }
    }

    function connect() {
      if (disposed) return;
      const since = viewRef.current?.lastApplied ?? 0;
      lastFrameAt = Date.now();
      const ws = new WebSocket(socketUrl(`/ws?matchId=${matchId}&since=${since}`));
      socket = ws;
      ws.onopen = () => {
        clearTimeout(stableTimer);
        stableTimer = setTimeout(() => (attempt = 0), STABLE_AFTER_MS);
      };
      ws.onmessage = (event) => {
        try {
          handle(JSON.parse(String(event.data)) as Frame);
        } catch {
          /* a malformed frame is ignored; the next ball triggers gap recovery if needed */
        }
      };
      ws.onerror = () => ws.close();
      ws.onclose = () => {
        if (socket === ws) reconnect();
      };
    }

    async function resync() {
      closeSocket();
      if (await loadSnapshot()) connect();
      else if (!disposed) scheduleRetry(() => void start());
    }

    async function start() {
      if (disposed) return;
      if (await loadSnapshot()) connect();
      else if (!disposed) {
        setConnection('offline');
        scheduleRetry(() => void start());
      }
    }

    const staleTimer = setInterval(() => {
      if (socket && Date.now() - lastFrameAt > STALE_AFTER_MS) {
        setConnection('stale');
        reconnect();
      }
    }, 2000);
    const onOnline = () => {
      if (disposed) return;
      closeSocket();
      clearTimeout(retryTimer);
      attempt = 0;
      void start();
    };
    window.addEventListener('online', onOnline);
    void start();

    return () => {
      disposed = true;
      clearTimeout(retryTimer);
      clearInterval(staleTimer);
      window.removeEventListener('online', onOnline);
      abort.abort();
      closeSocket();
    };
  }, [matchId]);

  return { view, connection, error };
}

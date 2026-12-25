import { useEffect, useRef, useState } from 'react';
import type { ChatEvent } from '@/lib/api/chat';
import { apiGet } from '@/lib/api/client';
import { socketUrl } from '@/lib/config';
import {
  applyBall,
  applyCommentaryUpdate,
  mergeSnapshot,
  type Ball,
  type CommentaryUpdate,
  type LiveView,
  type Snapshot,
} from './liveState';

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

export interface OverSettledEvent {
  type: 'over_settled';
  matchId: string;
  cycle: number;
  innings: number;
  over: number;
  runs: number;
  bucket: string;
  truncated: boolean;
  ballSeq?: number;
}

export interface LeaderboardUpdatedEvent {
  type: 'leaderboard_updated';
  matchId: string;
  scope: string;
  cycle: number;
  asOf: string;
  ballSeq?: number;
}

export interface LiveEventListeners {
  onOverSettled?: (event: OverSettledEvent) => void;
  onLeaderboardUpdated?: (event: LeaderboardUpdatedEvent) => void;
  onChat?: (event: ChatEvent) => void;
  onReconnected?: () => void;
}

export interface LiveMatch {
  view: LiveView | null;
  connection: Connection;
  error: string | null;
  refreshSnapshot: () => void;
}

/**
 * Snapshot first, then one WebSocket that continues from the snapshot's latestSeq.
 *
 * Reconnection always asks for `since = lastApplied`, so the server replays exactly what was
 * missed. At most one socket exists at a time: the effect owns it and closes it on cleanup.
 */
export function useLiveMatch(matchId = 'demo', listeners?: LiveEventListeners): LiveMatch {
  const [view, setView] = useState<LiveView | null>(null);
  const [connection, setConnection] = useState<Connection>('connecting');
  const [error, setError] = useState<string | null>(null);
  const viewRef = useRef<LiveView | null>(null);
  const listenersRef = useRef<LiveEventListeners | undefined>(listeners);
  const refreshRef = useRef<() => void>(() => undefined);

  useEffect(() => {
    listenersRef.current = listeners;
  }, [listeners]);

  useEffect(() => {
    let disposed = false;
    let socket: WebSocket | null = null;
    let attempt = 0;
    let retryTimer: ReturnType<typeof setTimeout> | undefined;
    let stableTimer: ReturnType<typeof setTimeout> | undefined;
    let lastFrameAt = Date.now();
    let behind = 0;
    const abort = new AbortController();

    refreshRef.current = () => {
      void loadSnapshot();
    };
    const publish = (next: LiveView) => {
      viewRef.current = next;
      setView(next);
    };

    async function loadSnapshot({ force = false }: { force?: boolean } = {}): Promise<boolean> {
      try {
        const snapshot = await apiGet<Snapshot>(`/api/matches/${matchId}`, abort.signal);
        if (disposed) return false;
        const { view: next, outcome } = mergeSnapshot(viewRef.current, snapshot, { force });
        if (outcome === 'accepted' || next !== viewRef.current) publish(next);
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

    async function recoverPendingCommentary(): Promise<void> {
      const current = viewRef.current;
      if (!current || disposed) return;
      const pending = current.recent
        .filter((r) => r.commentaryStatus !== 'ready' && r.commentaryStatus !== 'unavailable')
        .map((r) => r.seq);
      if (pending.length === 0) return;
      try {
        const res = await apiGet<{ items: CommentaryUpdate[] }>(
          `/api/matches/${matchId}/commentary?seqs=${pending.join(',')}`,
          abort.signal,
        );
        if (disposed || !viewRef.current) return;
        let next = viewRef.current;
        for (const item of res.items) {
          next = applyCommentaryUpdate(next, item);
        }
        if (next !== viewRef.current) publish(next);
      } catch {
        /* commentary recovery is best effort and never blocks live scoring */
      }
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
          const b = frame as unknown as Ball;
          const result = applyBall(current, b);
          if (result.outcome === 'gap') return reconnect();
          if (result.outcome === 'applied') {
            publish(result.view);
            const overEnded = b.isLegal && b.scoreAfter.legalBalls % 6 === 0;
            if (
              result.view.needsSnapshot ||
              b.wicket !== null ||
              b.inningsEnd !== null ||
              overEnded
            ) {
              void loadSnapshot();
            }
          }
          return;
        }
        case 'commentary': {
          const current = viewRef.current;
          if (!current) return;
          const next = applyCommentaryUpdate(current, frame as unknown as CommentaryUpdate);
          if (next !== current) publish(next);
          return;
        }
        case 'replay_complete':
          setConnection('live');
          void recoverPendingCommentary();
          listenersRef.current?.onReconnected?.();
          return;
        case 'over_settled':
          listenersRef.current?.onOverSettled?.(frame as unknown as OverSettledEvent);
          return;
        case 'leaderboard_updated':
          listenersRef.current?.onLeaderboardUpdated?.(frame as unknown as LeaderboardUpdatedEvent);
          return;
        case 'chat':
          listenersRef.current?.onChat?.(frame as unknown as ChatEvent);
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
      if (await loadSnapshot({ force: true })) connect();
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
      refreshRef.current = () => undefined;
      clearTimeout(retryTimer);
      clearInterval(staleTimer);
      window.removeEventListener('online', onOnline);
      abort.abort();
      closeSocket();
    };
  }, [matchId]);

  const refreshSnapshot = () => refreshRef.current();
  return { view, connection, error, refreshSnapshot };
}

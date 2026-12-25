import { useCallback, useEffect, useRef, useState } from 'react';
import { fetchChatHistory, postChatMessage, type ChatMessage } from '@/lib/api/chat';
import { ApiError } from '@/lib/api/client';
import { useAuth } from '@/lib/auth/useAuth';
import { validateChatDraft } from './chatRules';
import { createChatState, hasCursorGap, mergeMessages, type ChatState } from './chatState';

const PAGE_LIMIT = 50;
const MAX_RECOVERY_PAGES = 10;

export interface ChatNotice {
  tone: 'info' | 'warn' | 'bad';
  text: string;
  code?: string;
}

interface Scoped<T> {
  owner: string;
  value: T;
}

export interface SubmitOutcome {
  ok: boolean;
  /** True when the caller should clear the submitted draft (only if unchanged). */
  clearDraft: boolean;
}

export interface FanChatController {
  state: ChatState;
  loadingInitial: boolean;
  historyError: string | null;
  loadingOlder: boolean;
  olderError: string | null;
  recovering: boolean;
  sending: boolean;
  notice: ChatNotice | null;
  cooldownSeconds: number;
  unreadCount: number;
  isNearBottom: boolean;
  setNearBottom: (near: boolean) => void;
  clearUnread: () => void;
  clearNotice: () => void;
  retryInitial: () => void;
  loadOlder: () => Promise<number>;
  submit: (rawText: string) => Promise<SubmitOutcome>;
  ingestLiveMessage: (msg: ChatMessage) => void;
  recoverAfterReconnect: () => Promise<void>;
}

/**
 * Manages approved chat history, gap-free WebSocket reconciliation, pagination,
 * rate-limit cooldowns, and moderation error handling for one match room.
 *
 * Ephemeral state (notices, cooldowns, sending flags) is scoped per signed-in user ID
 * so logging out or switching accounts can never leak another user's state.
 */
export function useFanChat(matchId: string): FanChatController {
  const { user, token, status: authStatus } = useAuth();
  const ownerKey =
    authStatus === 'authenticated' && user ? `${matchId}:${user.id}` : `${matchId}:anon`;

  const [chatState, setChatState] = useState<ChatState>(() => createChatState());
  const stateRef = useRef<ChatState>(chatState);
  const [loadingInitial, setLoadingInitial] = useState(true);
  const [historyError, setHistoryError] = useState<string | null>(null);
  const [loadingOlder, setLoadingOlder] = useState(false);
  const [olderError, setOlderError] = useState<string | null>(null);
  const [recovering, setRecovering] = useState(false);
  const [unreadCount, setUnreadCount] = useState(0);
  const [isNearBottom, setIsNearBottom] = useState(true);
  const nearBottomRef = useRef(true);

  const [sendingState, setSendingState] = useState<Scoped<boolean> | null>(null);
  const [noticeState, setNoticeState] = useState<Scoped<ChatNotice | null> | null>(null);
  const [cooldownState, setCooldownState] = useState<Scoped<number> | null>(null);
  const [nowMs, setNowMs] = useState(() => Date.now());

  const mountedRef = useRef(true);
  const matchGenRef = useRef(0);
  const recoveryGenRef = useRef(0);
  const olderInFlightRef = useRef(false);
  const sendInFlightRef = useRef(false);
  const recoveryTimerRef = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const recoveryAbortRef = useRef<AbortController | null>(null);
  const initialAbortRef = useRef<AbortController | null>(null);
  const olderAbortRef = useRef<AbortController | null>(null);
  const authRef = useRef({ userId: user?.id ?? null, token, authStatus, ownerKey });

  useEffect(() => {
    authRef.current = { userId: user?.id ?? null, token, authStatus, ownerKey };
  }, [user?.id, token, authStatus, ownerKey]);

  const sending = sendingState?.owner === ownerKey ? sendingState.value : false;
  const notice = noticeState?.owner === ownerKey ? noticeState.value : null;
  const cooldownUntilMs = cooldownState?.owner === ownerKey ? cooldownState.value : 0;
  const cooldownSeconds =
    cooldownUntilMs > nowMs ? Math.max(1, Math.ceil((cooldownUntilMs - nowMs) / 1000)) : 0;

  // Keep cooldown countdown accurate even when timers are throttled or tabs resume.
  useEffect(() => {
    if (cooldownUntilMs <= Date.now()) return;
    const tick = () => {
      if (mountedRef.current) setNowMs(Date.now());
    };
    const interval = setInterval(tick, 250);
    const onVisibility = () => {
      if (document.visibilityState === 'visible') tick();
    };
    document.addEventListener('visibilitychange', onVisibility);
    return () => {
      clearInterval(interval);
      document.removeEventListener('visibilitychange', onVisibility);
    };
  }, [cooldownUntilMs]);

  const commitState = useCallback((next: ChatState) => {
    stateRef.current = next;
    setChatState(next);
  }, []);

  const setNearBottom = useCallback((near: boolean) => {
    nearBottomRef.current = near;
    setIsNearBottom(near);
    if (near) setUnreadCount(0);
  }, []);

  const clearUnread = useCallback(() => setUnreadCount(0), []);
  const clearNotice = useCallback(() => setNoticeState(null), []);

  const loadInitialHistory = useCallback(async () => {
    initialAbortRef.current?.abort();
    const controller = new AbortController();
    initialAbortRef.current = controller;
    const gen = matchGenRef.current;

    setLoadingInitial(true);
    setHistoryError(null);
    try {
      const res = await fetchChatHistory(matchId, { limit: PAGE_LIMIT, signal: controller.signal });
      if (!mountedRef.current || gen !== matchGenRef.current || controller.signal.aborted) return;
      const merged = mergeMessages(stateRef.current, res.messages, {
        isInitial: true,
        hasMoreOlder: res.hasMore,
        authoritativeCursor: res.nextCursor,
      });
      commitState(merged.state);
      setLoadingInitial(false);
    } catch {
      if (!mountedRef.current || gen !== matchGenRef.current || controller.signal.aborted) return;
      setHistoryError('Could not load chat history.');
      setLoadingInitial(false);
    }
  }, [commitState, matchId]);

  // Reset room state when matchId changes, and clean up all timers/requests on unmount.
  useEffect(() => {
    mountedRef.current = true;
    matchGenRef.current += 1;
    recoveryGenRef.current += 1;
    const fresh = createChatState();
    stateRef.current = fresh;
    queueMicrotask(() => {
      if (!mountedRef.current) return;
      setChatState(fresh);
      setUnreadCount(0);
      setOlderError(null);
      void loadInitialHistory();
    });
    return () => {
      mountedRef.current = false;
      clearTimeout(recoveryTimerRef.current);
      initialAbortRef.current?.abort();
      recoveryAbortRef.current?.abort();
      olderAbortRef.current?.abort();
    };
  }, [loadInitialHistory, matchId]);

  const recoverAfterReconnect = useCallback(async () => {
    if (!stateRef.current.loadedInitial) {
      await loadInitialHistory();
      return;
    }
    recoveryAbortRef.current?.abort();
    const controller = new AbortController();
    recoveryAbortRef.current = controller;
    const matchGen = matchGenRef.current;
    const recGen = ++recoveryGenRef.current;

    setRecovering(true);
    try {
      let pages = 0;
      while (pages < MAX_RECOVERY_PAGES) {
        const afterCursor = stateRef.current.safeCursor;
        const res = await fetchChatHistory(matchId, {
          after: afterCursor,
          limit: PAGE_LIMIT,
          signal: controller.signal,
        });
        if (
          !mountedRef.current ||
          matchGen !== matchGenRef.current ||
          recGen !== recoveryGenRef.current ||
          controller.signal.aborted
        ) {
          return;
        }
        const merged = mergeMessages(stateRef.current, res.messages, {
          authoritativeCursor: res.nextCursor,
        });
        commitState(merged.state);
        if (!nearBottomRef.current && merged.addedAtEndCount > 0) {
          setUnreadCount((c) => c + merged.addedAtEndCount);
        }
        pages += 1;
        if (!res.hasMore || res.messages.length === 0) break;
      }
    } catch {
      // Transient recovery failure: keep existing messages intact; next reconnect/gap retries.
    } finally {
      if (mountedRef.current && recGen === recoveryGenRef.current) {
        setRecovering(false);
      }
    }
  }, [commitState, loadInitialHistory, matchId]);

  // Gentle cursor reconciliation recovers messages missed if Redis Pub/Sub drops while WS stays open.
  useEffect(() => {
    const sync = () => {
      if (
        mountedRef.current &&
        stateRef.current.loadedInitial &&
        document.visibilityState === 'visible'
      ) {
        void recoverAfterReconnect();
      }
    };
    const interval = setInterval(sync, 20_000);
    const onOnline = () => sync();
    const onVisibility = () => sync();
    window.addEventListener('online', onOnline);
    document.addEventListener('visibilitychange', onVisibility);
    return () => {
      clearInterval(interval);
      window.removeEventListener('online', onOnline);
      document.removeEventListener('visibilitychange', onVisibility);
    };
  }, [recoverAfterReconnect]);

  const scheduleGapRecovery = useCallback(() => {
    clearTimeout(recoveryTimerRef.current);
    recoveryTimerRef.current = setTimeout(() => {
      if (mountedRef.current && hasCursorGap(stateRef.current)) {
        void recoverAfterReconnect();
      }
    }, 120);
  }, [recoverAfterReconnect]);

  const ingestLiveMessage = useCallback(
    (msg: ChatMessage) => {
      if (!mountedRef.current || msg.matchId !== matchId) return;
      const merged = mergeMessages(stateRef.current, [msg]);
      commitState(merged.state);
      if (!nearBottomRef.current && merged.addedAtEndCount > 0) {
        setUnreadCount((c) => c + merged.addedAtEndCount);
      }
      if (hasCursorGap(merged.state)) {
        scheduleGapRecovery();
      }
    },
    [commitState, matchId, scheduleGapRecovery],
  );

  const loadOlder = useCallback(async (): Promise<number> => {
    const oldest = stateRef.current.messages[0];
    if (!oldest || !stateRef.current.hasMoreOlder || olderInFlightRef.current) return 0;

    olderAbortRef.current?.abort();
    const controller = new AbortController();
    olderAbortRef.current = controller;
    const matchGen = matchGenRef.current;
    olderInFlightRef.current = true;
    setLoadingOlder(true);
    setOlderError(null);
    try {
      const res = await fetchChatHistory(matchId, {
        before: String(oldest.id),
        limit: PAGE_LIMIT,
        signal: controller.signal,
      });
      if (!mountedRef.current || matchGen !== matchGenRef.current || controller.signal.aborted) {
        return 0;
      }
      const merged = mergeMessages(stateRef.current, res.messages, {
        isOlderPage: true,
        hasMoreOlder: res.hasMore,
      });
      commitState(merged.state);
      return merged.addedCount;
    } catch {
      if (mountedRef.current && matchGen === matchGenRef.current && !controller.signal.aborted) {
        setOlderError('Could not load earlier messages.');
      }
      return 0;
    } finally {
      if (matchGen === matchGenRef.current) {
        olderInFlightRef.current = false;
        if (mountedRef.current) setLoadingOlder(false);
      }
    }
  }, [commitState, matchId]);

  const submit = useCallback(
    async (rawText: string): Promise<SubmitOutcome> => {
      const currentAuth = authRef.current;
      const activeOwner = currentAuth.ownerKey;
      if (currentAuth.authStatus !== 'authenticated' || !currentAuth.token) {
        setNoticeState({
          owner: activeOwner,
          value: { tone: 'warn', code: 'AUTHENTICATION_REQUIRED', text: 'Sign in to post.' },
        });
        return { ok: false, clearDraft: false };
      }
      if (sendInFlightRef.current) {
        return { ok: false, clearDraft: false };
      }
      if (cooldownUntilMs > Date.now()) {
        const left = Math.max(1, Math.ceil((cooldownUntilMs - Date.now()) / 1000));
        setNoticeState({
          owner: activeOwner,
          value: {
            tone: 'warn',
            code: 'RATE_LIMITED',
            text: `You're sending messages too quickly. Try again in ${left}s.`,
          },
        });
        return { ok: false, clearDraft: false };
      }

      const validated = validateChatDraft(rawText);
      if (!validated.ok) {
        setNoticeState({
          owner: activeOwner,
          value: { tone: 'bad', code: validated.code, text: validated.message },
        });
        return { ok: false, clearDraft: false };
      }

      sendInFlightRef.current = true;
      setSendingState({ owner: activeOwner, value: true });
      setNoticeState({ owner: activeOwner, value: null });
      const submitMatchGen = matchGenRef.current;

      try {
        const res = await postChatMessage(matchId, validated.normalized, currentAuth.token);
        if (
          !mountedRef.current ||
          submitMatchGen !== matchGenRef.current ||
          authRef.current.ownerKey !== activeOwner
        ) {
          return { ok: true, clearDraft: false };
        }
        const merged = mergeMessages(stateRef.current, [res.message]);
        commitState(merged.state);
        if (hasCursorGap(merged.state)) scheduleGapRecovery();
        return { ok: true, clearDraft: true };
      } catch (err) {
        if (!mountedRef.current || authRef.current.ownerKey !== activeOwner) {
          return { ok: false, clearDraft: false };
        }
        if (!(err instanceof ApiError)) {
          setNoticeState({
            owner: activeOwner,
            value: {
              tone: 'bad',
              code: 'UNKNOWN_ERROR',
              text: 'Your message could not be confirmed. Check chat history before resending.',
            },
          });
          return { ok: false, clearDraft: false };
        }

        if (err.isNetworkError) {
          setNoticeState({
            owner: activeOwner,
            value: {
              tone: 'warn',
              code: 'NETWORK_ERROR',
              text: 'Connection lost while sending. Checking chat history to confirm whether it posted.',
            },
          });
          void recoverAfterReconnect();
          return { ok: false, clearDraft: false };
        }

        switch (err.status) {
          case 400:
            setNoticeState({
              owner: activeOwner,
              value: {
                tone: 'bad',
                code: err.code,
                text: err.message || 'Please check your message and try again.',
              },
            });
            return { ok: false, clearDraft: false };
          case 401:
            setNoticeState({
              owner: activeOwner,
              value: {
                tone: 'warn',
                code: err.code,
                text: 'Your session expired. Please sign in again to post.',
              },
            });
            return { ok: false, clearDraft: false };
          case 403:
            setNoticeState({
              owner: activeOwner,
              value: {
                tone: 'bad',
                code: err.code,
                text: 'Posting is not available for this account.',
              },
            });
            return { ok: false, clearDraft: false };
          case 404:
            setNoticeState({
              owner: activeOwner,
              value: {
                tone: 'bad',
                code: err.code,
                text: 'This match room is currently unavailable.',
              },
            });
            return { ok: false, clearDraft: false };
          case 413:
            setNoticeState({
              owner: activeOwner,
              value: {
                tone: 'bad',
                code: err.code,
                text: 'Message payload is too large. Please shorten it.',
              },
            });
            return { ok: false, clearDraft: false };
          case 422:
            setNoticeState({
              owner: activeOwner,
              value: {
                tone: 'warn',
                code: err.code,
                text: "Your message wasn't posted. Please keep the conversation respectful.",
              },
            });
            return { ok: false, clearDraft: false };
          case 429: {
            const wait = err.retryAfterSeconds ?? 10;
            const now = Date.now();
            setNowMs(now);
            setCooldownState({ owner: activeOwner, value: now + wait * 1000 });
            setNoticeState({
              owner: activeOwner,
              value: {
                tone: 'warn',
                code: 'RATE_LIMITED',
                text: `You're sending messages too quickly. Try again in ${wait}s.`,
              },
            });
            return { ok: false, clearDraft: false };
          }
          case 503: {
            const wait = err.retryAfterSeconds ?? 5;
            const now = Date.now();
            setNowMs(now);
            setCooldownState({ owner: activeOwner, value: now + wait * 1000 });
            setNoticeState({
              owner: activeOwner,
              value: {
                tone: 'warn',
                code: 'MODERATION_UNAVAILABLE',
                text: "Chat moderation is temporarily unavailable. Your message hasn't been posted.",
              },
            });
            return { ok: false, clearDraft: false };
          }
          default:
            setNoticeState({
              owner: activeOwner,
              value: {
                tone: 'bad',
                code: err.code,
                text: 'Could not send your message. Please try again.',
              },
            });
            return { ok: false, clearDraft: false };
        }
      } finally {
        sendInFlightRef.current = false;
        if (mountedRef.current) {
          setSendingState({ owner: activeOwner, value: false });
        }
      }
    },
    [commitState, cooldownUntilMs, matchId, recoverAfterReconnect, scheduleGapRecovery],
  );

  return {
    state: chatState,
    loadingInitial,
    historyError,
    loadingOlder,
    olderError,
    recovering,
    sending,
    notice,
    cooldownSeconds,
    unreadCount,
    isNearBottom,
    setNearBottom,
    clearUnread,
    clearNotice,
    retryInitial: () => {
      void loadInitialHistory();
    },
    loadOlder,
    submit,
    ingestLiveMessage,
    recoverAfterReconnect,
  };
}

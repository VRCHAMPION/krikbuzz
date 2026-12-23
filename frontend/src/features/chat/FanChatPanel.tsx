import {
  memo,
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  type MutableRefObject,
} from 'react';
import type { ChatMessage } from '@/lib/api/chat';
import { useAuth } from '@/lib/auth/useAuth';
import type { Connection } from '@/lib/live/useLiveMatch';
import { ChatComposer } from './ChatComposer';
import { ChatMessageItem } from './ChatMessageItem';
import { useFanChat } from './useFanChat';

const BOTTOM_THRESHOLD_PX = 48;

const CONNECTION_LABELS: Record<Connection, { text: string; dot: string }> = {
  connecting: { text: 'Connecting', dot: 'bg-muted' },
  live: { text: 'Live', dot: 'bg-ok' },
  reconnecting: { text: 'Reconnecting', dot: 'bg-warn' },
  stale: { text: 'Syncing', dot: 'bg-warn' },
  offline: { text: 'Offline', dot: 'bg-bad' },
};

export interface FanChatBridge {
  onMessage: (msg: ChatMessage) => void;
  onReconnect: () => void;
}

interface FanChatPanelProps {
  matchId?: string;
  connection: Connection;
  /** Shared ref bridge so incoming WS chat frames never re-render the scoreboard. */
  bridgeRef: MutableRefObject<FanChatBridge | null>;
}

export const FanChatPanel = memo(function FanChatPanel({
  matchId = 'demo',
  connection,
  bridgeRef,
}: FanChatPanelProps) {
  const { user, status: authStatus } = useAuth();
  const isAuthenticated = authStatus === 'authenticated';
  const ownerKey = isAuthenticated && user ? `${matchId}:${user.id}` : `${matchId}:anon`;

  const chat = useFanChat(matchId);
  const scrollerRef = useRef<HTMLDivElement>(null);
  const prependAnchorRef = useRef<{ scrollHeight: number; scrollTop: number } | null>(null);
  const hasScrolledInitialRef = useRef(false);

  const { ingestLiveMessage, recoverAfterReconnect } = chat;

  // Attach live WS callbacks to the bridge ref without triggering MatchCentre re-renders.
  useEffect(() => {
    bridgeRef.current = {
      onMessage: ingestLiveMessage,
      onReconnect: () => {
        void recoverAfterReconnect();
      },
    };
    return () => {
      bridgeRef.current = null;
    };
  }, [bridgeRef, ingestLiveMessage, recoverAfterReconnect]);

  // Keep scroll pinned to bottom when new approved messages arrive and user is near bottom.
  useLayoutEffect(() => {
    const el = scrollerRef.current;
    if (!el) return;

    if (prependAnchorRef.current) {
      const { scrollHeight, scrollTop } = prependAnchorRef.current;
      el.scrollTop = scrollTop + (el.scrollHeight - scrollHeight);
      prependAnchorRef.current = null;
      return;
    }

    if (chat.state.messages.length > 0 && (!hasScrolledInitialRef.current || chat.isNearBottom)) {
      el.scrollTop = el.scrollHeight;
      hasScrolledInitialRef.current = true;
    }
  }, [chat.state.messages, chat.isNearBottom]);

  const handleScroll = useCallback(() => {
    const el = scrollerRef.current;
    if (!el) return;
    const distance = el.scrollHeight - el.scrollTop - el.clientHeight;
    chat.setNearBottom(distance <= BOTTOM_THRESHOLD_PX);
  }, [chat]);

  const jumpToLatest = useCallback(() => {
    const el = scrollerRef.current;
    if (!el) return;
    el.scrollTop = el.scrollHeight;
    chat.setNearBottom(true);
    chat.clearUnread();
  }, [chat]);

  const handleLoadOlder = useCallback(async () => {
    const el = scrollerRef.current;
    if (el) {
      prependAnchorRef.current = { scrollHeight: el.scrollHeight, scrollTop: el.scrollTop };
    }
    await chat.loadOlder();
  }, [chat]);

  const badge = CONNECTION_LABELS[connection];
  const { messages, hasMoreOlder } = chat.state;

  return (
    <section
      aria-labelledby="fan-chat-title"
      className="mt-6 flex min-w-0 flex-col overflow-hidden rounded-lg border border-line bg-surface"
    >
      <header className="flex items-center justify-between gap-2 border-b border-line px-3 py-2.5">
        <h2 id="fan-chat-title" className="text-base font-semibold tracking-tight text-ink">
          Fan Chat
        </h2>
        <div className="flex items-center gap-2 text-xs text-muted">
          {chat.recovering && <span aria-live="polite">Syncing…</span>}
          <span className="inline-flex items-center gap-1.5" role="status">
            <span aria-hidden="true" className={`h-2 w-2 rounded-full ${badge.dot}`} />
            {badge.text}
          </span>
        </div>
      </header>

      <div className="relative flex min-h-0 flex-col">
        <div
          ref={scrollerRef}
          onScroll={handleScroll}
          role="log"
          aria-live="off"
          aria-label="Approved fan chat messages"
          className="h-80 overflow-y-auto overscroll-contain sm:h-96"
        >
          {!chat.loadingInitial && !chat.historyError && messages.length > 0 && (
            <div className="border-b border-line/50 px-3 py-2 text-center">
              {hasMoreOlder ? (
                <button
                  type="button"
                  disabled={chat.loadingOlder}
                  onClick={() => void handleLoadOlder()}
                  className="text-xs font-medium text-accent underline disabled:opacity-50"
                >
                  {chat.loadingOlder ? 'Loading earlier messages…' : 'Load older messages'}
                </button>
              ) : (
                <span className="text-[11px] text-muted">Beginning of chat history</span>
              )}
              {chat.olderError && (
                <p role="alert" className="mt-1 text-[11px] text-bad">
                  {chat.olderError}{' '}
                  <button
                    type="button"
                    onClick={() => void handleLoadOlder()}
                    className="underline"
                  >
                    Retry
                  </button>
                </p>
              )}
            </div>
          )}

          {chat.loadingInitial && (
            <p className="px-3 py-8 text-center text-sm text-muted">Loading chat…</p>
          )}

          {!chat.loadingInitial && chat.historyError && (
            <div role="alert" className="px-3 py-8 text-center text-sm">
              <p className="text-bad">{chat.historyError}</p>
              <button
                type="button"
                onClick={chat.retryInitial}
                className="mt-2 min-h-9 rounded-md border border-line px-3 text-xs font-semibold text-ink hover:border-accent/60"
              >
                Retry
              </button>
            </div>
          )}

          {!chat.loadingInitial && !chat.historyError && messages.length === 0 && (
            <div className="px-4 py-12 text-center">
              <p className="text-sm font-semibold text-ink">Start the conversation</p>
              <p className="mt-1 text-xs text-muted">Share your thoughts on the match.</p>
            </div>
          )}

          {!chat.historyError && messages.length > 0 && (
            <ul className="pb-2">
              {messages.map((msg, idx) => {
                const prev = idx > 0 ? messages[idx - 1] : undefined;
                const grouped = prev !== undefined && prev.user.id === msg.user.id;
                return (
                  <ChatMessageItem
                    key={msg.id}
                    message={msg}
                    isOwn={user?.id === msg.user.id}
                    grouped={grouped}
                  />
                );
              })}
            </ul>
          )}
        </div>

        {chat.unreadCount > 0 && !chat.isNearBottom && (
          <button
            type="button"
            onClick={jumpToLatest}
            className="absolute right-3 bottom-2 rounded-full border border-accent/70 bg-surface px-3 py-1.5 text-xs font-semibold text-accent shadow-md"
          >
            {chat.unreadCount} new {chat.unreadCount === 1 ? 'message' : 'messages'} ↓
          </button>
        )}
      </div>

      <ChatComposer
        ownerKey={ownerKey}
        isAuthenticated={isAuthenticated}
        sending={chat.sending}
        cooldownSeconds={chat.cooldownSeconds}
        notice={chat.notice}
        onDismissNotice={chat.clearNotice}
        onSubmit={chat.submit}
      />
    </section>
  );
});

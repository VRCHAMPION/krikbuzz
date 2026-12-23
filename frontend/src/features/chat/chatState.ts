import type { ChatMessage } from '@/lib/api/chat';

/** Upper bound on approved messages kept in memory for long-running match sessions. */
export const MAX_RETAINED_MESSAGES = 300;

export interface ChatState {
  /** Approved messages only, deduplicated by string `id`, sorted ascending by approval `cursor`. */
  messages: ChatMessage[];
  /** Highest contiguous confirmed approval cursor (never jumps over missing cursors). */
  safeCursor: number;
  /** Highest approval cursor observed from any source (used to detect gaps). */
  highestObservedCursor: number;
  /** Whether older messages exist on the server before `messages[0]`. */
  hasMoreOlder: boolean;
  /** True once the initial history fetch has succeeded at least once. */
  loadedInitial: boolean;
}

export function createChatState(): ChatState {
  return {
    messages: [],
    safeCursor: 0,
    highestObservedCursor: 0,
    hasMoreOlder: false,
    loadedInitial: false,
  };
}

export function hasCursorGap(state: ChatState): boolean {
  return state.loadedInitial && state.highestObservedCursor > state.safeCursor;
}

function isValidChatMessage(msg: ChatMessage): boolean {
  return (
    typeof msg.id === 'string' &&
    msg.id.length > 0 &&
    typeof msg.cursor === 'number' &&
    Number.isFinite(msg.cursor) &&
    msg.cursor >= 1
  );
}

/**
 * Advances `safeCursor` strictly through contiguous cursors present in `presentCursors`.
 * If `safeCursor` is 100 and only `103` arrived, `safeCursor` stays at `100`.
 */
function advanceContiguous(from: number, presentCursors: ReadonlySet<number>): number {
  let cursor = from;
  while (presentCursors.has(cursor + 1)) {
    cursor += 1;
  }
  return cursor;
}

export interface MergeOptions {
  /** True for the initial `/chat?limit=50` fetch (establishes the baseline watermark). */
  isInitial?: boolean;
  /** True when prepending an older history page (`before=<id>`). */
  isOlderPage?: boolean;
  /** Server-reported `hasMore` for initial or older-page requests. */
  hasMoreOlder?: boolean;
  /** Authoritative cursor ceiling confirmed by a contiguous `after=` recovery response. */
  authoritativeCursor?: number | null;
  /** Maximum retained messages (defaults to MAX_RETAINED_MESSAGES). */
  maxRetained?: number;
}

export interface MergeResult {
  state: ChatState;
  /** Number of brand-new messages (not previously present by `id`). */
  addedCount: number;
  /** Number of newly arrived messages whose cursor is higher than previous max cursor. */
  addedAtEndCount: number;
}

/**
 * Deterministically merges approved messages from POST, WebSocket, initial history,
 * reconnect catch-up, and older pagination.
 *
 * - Deduplicates strictly by string `id` (never by text or timestamp).
 * - Orders strictly ascending by `cursor` (never by DB `id` or client clock).
 * - Keeps `safeCursor` independent from `highestObservedCursor` so a live WS event
 *   at cursor 103 while `safeCursor` is 100 will NOT skip cursors 101 and 102.
 */
export function mergeMessages(
  prev: ChatState,
  incoming: readonly ChatMessage[],
  options: MergeOptions = {},
): MergeResult {
  const {
    isInitial = false,
    isOlderPage = false,
    hasMoreOlder,
    authoritativeCursor = null,
    maxRetained = MAX_RETAINED_MESSAGES,
  } = options;

  const byId = new Map<string, ChatMessage>();
  for (const m of prev.messages) {
    byId.set(String(m.id), m);
  }
  const lastPrev = prev.messages[prev.messages.length - 1];
  const prevMaxCursor = lastPrev ? lastPrev.cursor : 0;

  let addedCount = 0;
  let addedAtEndCount = 0;
  let highestObserved = prev.highestObservedCursor;

  for (const raw of incoming) {
    const msg: ChatMessage = { ...raw, id: String(raw.id) };
    if (!isValidChatMessage(msg)) continue;
    if (msg.cursor > highestObserved) {
      highestObserved = msg.cursor;
    }
    const existing = byId.get(msg.id);
    if (!existing) {
      byId.set(msg.id, msg);
      addedCount += 1;
      if (!isInitial && !isOlderPage && msg.cursor > prevMaxCursor) {
        addedAtEndCount += 1;
      }
    }
  }

  let sorted = Array.from(byId.values()).sort((a, b) => a.cursor - b.cursor);
  if (sorted.length > maxRetained) {
    // Keep the newest messages during long live sessions; when loading older pages,
    // trim only if well beyond the cap so the user's loaded window stays intact.
    sorted = isOlderPage ? sorted.slice(0, maxRetained) : sorted.slice(-maxRetained);
  }

  const presentCursors = new Set<number>();
  for (const m of sorted) presentCursors.add(m.cursor);

  let safeCursor = prev.safeCursor;
  if (isInitial) {
    const baseline =
      authoritativeCursor !== null
        ? authoritativeCursor
        : incoming.length > 0
          ? Math.max(...incoming.filter(isValidChatMessage).map((m) => m.cursor), 0)
          : 0;
    safeCursor = Math.max(safeCursor, baseline);
  } else if (authoritativeCursor !== null && authoritativeCursor > safeCursor) {
    safeCursor = authoritativeCursor;
  }

  // Only advance past contiguous cursors once baseline is loaded.
  if (isInitial || prev.loadedInitial) {
    safeCursor = advanceContiguous(safeCursor, presentCursors);
  }

  const nextHasMoreOlder = hasMoreOlder !== undefined ? hasMoreOlder : prev.hasMoreOlder;

  const nextState: ChatState = {
    messages: sorted,
    safeCursor,
    highestObservedCursor: Math.max(highestObserved, safeCursor),
    hasMoreOlder: nextHasMoreOlder,
    loadedInitial: prev.loadedInitial || isInitial,
  };

  return { state: nextState, addedCount, addedAtEndCount };
}

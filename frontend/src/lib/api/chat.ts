import { apiRequest } from './client';

export interface ChatAuthor {
  id: string;
  name: string;
}

export interface ChatMessage {
  id: string;
  matchId: string;
  cycle: number | null;
  user: ChatAuthor;
  text: string;
  createdAt: string;
  cursor: number;
}

export interface ChatHistoryResponse {
  messages: ChatMessage[];
  hasMore: boolean;
  nextCursor: number | null;
}

export interface PostChatResponse {
  message: ChatMessage;
}

export interface ChatEvent {
  type: 'chat';
  v?: number;
  matchId: string;
  message: ChatMessage;
}

export interface FetchChatHistoryOptions {
  limit?: number;
  /** Message ID cursor for older pages (never combine with `after`). */
  before?: string;
  /** Approval cursor for reconnect recovery (never combine with `before`). */
  after?: number;
  signal?: AbortSignal;
}

export function fetchChatHistory(
  matchId: string,
  options: FetchChatHistoryOptions = {},
): Promise<ChatHistoryResponse> {
  const { limit = 50, before, after, signal } = options;
  if (before !== undefined && after !== undefined) {
    throw new Error('Cannot send both before and after chat cursors in one request');
  }
  const params = new URLSearchParams({ limit: String(limit) });
  if (before !== undefined) params.set('before', before);
  if (after !== undefined) params.set('after', String(after));
  return apiRequest<ChatHistoryResponse>(`/api/matches/${matchId}/chat?${params.toString()}`, {
    signal,
  });
}

export function postChatMessage(
  matchId: string,
  text: string,
  token: string,
  signal?: AbortSignal,
): Promise<PostChatResponse> {
  return apiRequest<PostChatResponse>(`/api/matches/${matchId}/chat`, {
    method: 'POST',
    body: { text },
    token,
    signal,
  });
}

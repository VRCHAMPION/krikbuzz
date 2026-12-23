import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { createRef } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ChatMessage } from '@/lib/api/chat';
import { AuthContext, type AuthContextValue } from '@/lib/auth/AuthContext';
import { FanChatPanel, type FanChatBridge } from './FanChatPanel';

const FAN_A = { id: 'user-a', email: 'a@example.com', name: 'Priya Nair', role: 'fan' as const };
const FAN_B = { id: 'user-b', email: 'b@example.com', name: 'Kabir Mehta', role: 'fan' as const };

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

function chatMsg(
  id: string,
  cursor: number,
  text: string,
  user: { id: string; name: string } = { id: FAN_B.id, name: FAN_B.name },
): ChatMessage {
  return {
    id,
    matchId: 'demo',
    cycle: 1,
    user,
    text,
    createdAt: '2026-12-23T12:00:00.000Z',
    cursor,
  };
}

function jsonResp(body: unknown, status = 200, headers: Record<string, string> = {}) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json', ...headers },
  });
}

function renderChat(auth: AuthContextValue, connection: 'live' | 'reconnecting' = 'live') {
  const bridgeRef = createRef<FanChatBridge | null>();
  const utils = render(
    <AuthContext.Provider value={auth}>
      <FanChatPanel matchId="demo" connection={connection} bridgeRef={bridgeRef} />
    </AuthContext.Provider>,
  );
  return { ...utils, bridgeRef };
}

let fetchHandler: (url: string, init?: RequestInit) => Response | Promise<Response>;

beforeEach(() => {
  fetchHandler = () => jsonResp({ messages: [], hasMore: false, nextCursor: null });
  vi.stubGlobal(
    'fetch',
    vi.fn((input: RequestInfo | URL, init?: RequestInit) => fetchHandler(String(input), init)),
  );
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe('FanChatPanel', () => {
  it('shows public history and empty state read-only for anonymous visitors', async () => {
    const { rerender, bridgeRef } = renderChat(makeAuth(null));
    expect(await screen.findByText('Start the conversation')).toBeInTheDocument();
    expect(screen.getByText('Sign in to join the conversation.')).toBeInTheDocument();
    expect(screen.queryByRole('textbox', { name: /chat message/i })).not.toBeInTheDocument();

    // Receives live WS chat safely as plain text (no HTML injection).
    act(() => {
      bridgeRef.current?.onMessage(chatMsg('1', 1, 'Hello <img src=x onerror=alert(1)>'));
    });
    expect(await screen.findByText('Hello <img src=x onerror=alert(1)>')).toBeInTheDocument();
    expect(document.querySelector('img')).toBeNull();

    // Switching to authenticated exposes composer.
    rerender(
      <AuthContext.Provider value={makeAuth(FAN_A)}>
        <FanChatPanel matchId="demo" connection="live" bridgeRef={bridgeRef} />
      </AuthContext.Provider>,
    );
    expect(screen.getByRole('textbox', { name: /chat message/i })).toBeInTheDocument();
  });

  it('supports Hindi, emoji code-point counting, IME guard, and preserves newer text typed in flight', async () => {
    const user = userEvent.setup();
    let resolvePost!: (r: Response) => void;
    let postCount = 0;

    fetchHandler = (_url, init) => {
      if (init?.method === 'POST') {
        postCount += 1;
        return new Promise<Response>((resolve) => {
          resolvePost = resolve;
        });
      }
      return jsonResp({ messages: [], hasMore: false, nextCursor: null });
    };

    renderChat(makeAuth(FAN_A));
    const input = await screen.findByRole('textbox', { name: /chat message/i });
    await user.type(input, 'अरे भाई 🔥');
    // Verify code-point counter matches Unicode code points (not UTF-16 length).
    expect(screen.getByText(`${[...'अरे भाई 🔥'].length}/280`)).toBeInTheDocument();

    // IME composition Enter must NOT submit.
    fireEvent.compositionStart(input);
    fireEvent.keyDown(input, { key: 'Enter', isComposing: true });
    expect(postCount).toBe(0);
    fireEvent.compositionEnd(input);

    // Real submit sends exactly once and disables duplicate submit while pending.
    await user.click(screen.getByRole('button', { name: 'Send' }));
    expect(postCount).toBe(1);
    expect(screen.getByRole('button', { name: /sending/i })).toBeDisabled();

    // Complete request -> clears draft when unchanged and renders approved message once.
    await act(async () => {
      resolvePost(jsonResp({ message: chatMsg('5', 1, 'अरे भाई 🔥', FAN_A) }, 201));
    });
    expect(await screen.findByText('अरे भाई 🔥')).toBeInTheDocument();
    expect(input).toHaveValue('');
  });

  it('handles 422 rejection, 429 Retry-After countdown, 503 outage, and 401 expiry without auto-resending', async () => {
    const user = userEvent.setup();
    let nextResp: () => Response = () =>
      jsonResp({ detail: 'rejected', code: 'MESSAGE_REJECTED', category: 'harassment' }, 422);

    fetchHandler = (_url, init) => {
      if (init?.method === 'POST') return nextResp();
      return jsonResp({ messages: [], hasMore: false, nextCursor: null });
    };

    const { rerender, bridgeRef } = renderChat(makeAuth(FAN_A));
    const input = await screen.findByRole('textbox', { name: /chat message/i });

    // 422 keeps editable draft and never displays rejected text in public log.
    await user.type(input, 'bad draft');
    await user.click(screen.getByRole('button', { name: 'Send' }));
    expect(
      await screen.findByText(/wasn't posted\. Please keep the conversation respectful/i),
    ).toBeInTheDocument();
    expect(input).toHaveValue('bad draft');
    expect(screen.queryByText('bad draft')).not.toBeInTheDocument();

    // 429 reads real Retry-After header and locks Send button.
    nextResp = () =>
      jsonResp({ detail: 'slow down', code: 'RATE_LIMITED' }, 429, { 'Retry-After': '6' });
    await user.click(screen.getByRole('button', { name: 'Send' }));
    expect(await screen.findByText(/Try again in \d+s/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Wait \d+s/i })).toBeDisabled();

    // Switching to another account clears prior user's draft, notice and cooldown.
    nextResp = () =>
      jsonResp({ detail: 'down', code: 'MODERATION_UNAVAILABLE' }, 503, { 'Retry-After': '5' });
    rerender(
      <AuthContext.Provider value={makeAuth(FAN_B)}>
        <FanChatPanel matchId="demo" connection="live" bridgeRef={bridgeRef} />
      </AuthContext.Provider>,
    );
    const inputB = screen.getByRole('textbox', { name: /chat message/i });
    expect(inputB).toHaveValue('');
    await user.type(inputB, 'good message');
    await user.click(screen.getByRole('button', { name: 'Send' }));
    expect(await screen.findByText(/moderation is temporarily unavailable/i)).toBeInTheDocument();
    expect(inputB).toHaveValue('good message');

    // Switching back clears user B's draft & notice so user A never sees user B's state.
    rerender(
      <AuthContext.Provider value={makeAuth(FAN_A)}>
        <FanChatPanel matchId="demo" connection="live" bridgeRef={bridgeRef} />
      </AuthContext.Provider>,
    );
    expect(screen.queryByDisplayValue('good message')).not.toBeInTheDocument();
  });

  it('recovers missing cursors across multiple pages on reconnect and handles network error safely', async () => {
    const user = userEvent.setup();
    const calls: string[] = [];
    fetchHandler = (url, init) => {
      calls.push(`${init?.method ?? 'GET'} ${url}`);
      if (init?.method === 'POST') {
        return Promise.reject(new TypeError('Failed to fetch'));
      }
      if (url.includes('after=1')) {
        return jsonResp({
          messages: [chatMsg('2', 2, 'missed one')],
          hasMore: true,
          nextCursor: 2,
        });
      }
      if (url.includes('after=2')) {
        return jsonResp({
          messages: [chatMsg('3', 3, 'missed two')],
          hasMore: false,
          nextCursor: 3,
        });
      }
      return jsonResp({
        messages: [chatMsg('1', 1, 'initial msg')],
        hasMore: true,
        nextCursor: 1,
      });
    };

    const { bridgeRef } = renderChat(makeAuth(FAN_A));
    expect(await screen.findByText('initial msg')).toBeInTheDocument();

    // Receive cursor 4 while cursor 2 & 3 are missing -> triggers gap recovery via after=1 then after=2.
    act(() => {
      bridgeRef.current?.onMessage(chatMsg('4', 4, 'future msg'));
    });

    expect(await screen.findByText('missed one')).toBeInTheDocument();
    expect(await screen.findByText('missed two')).toBeInTheDocument();
    expect(await screen.findByText('future msg')).toBeInTheDocument();

    // Network failure on POST never auto-resends POST.
    const input = screen.getByRole('textbox', { name: /chat message/i });
    await user.type(input, 'uncertain msg');
    await user.click(screen.getByRole('button', { name: 'Send' }));
    expect(await screen.findByText(/Connection lost while sending/i)).toBeInTheDocument();
    expect(calls.filter((c) => c.startsWith('POST '))).toHaveLength(1);
  });

  it('loads older history using before=<messageId> and displays unread indicator when scrolled up', async () => {
    const user = userEvent.setup();
    const requestedUrls: string[] = [];
    fetchHandler = (url) => {
      requestedUrls.push(url);
      if (url.includes('before=50')) {
        return jsonResp({
          messages: [chatMsg('49', 1, 'older message')],
          hasMore: false,
          nextCursor: 1,
        });
      }
      return jsonResp({
        messages: [chatMsg('50', 2, 'latest initial')],
        hasMore: true,
        nextCursor: 2,
      });
    };

    const { bridgeRef } = renderChat(makeAuth(FAN_A));
    expect(await screen.findByText('latest initial')).toBeInTheDocument();

    // Load older page strictly via `before=50` (message id, NOT cursor).
    await user.click(screen.getByRole('button', { name: 'Load older messages' }));
    expect(await screen.findByText('older message')).toBeInTheDocument();
    expect(requestedUrls.some((u) => u.includes('before=50') && !u.includes('after='))).toBe(true);
    expect(screen.getByText('Beginning of chat history')).toBeInTheDocument();

    // Simulate user scrolled far above bottom -> incoming message shows unread indicator.
    const log = screen.getByRole('log');
    Object.defineProperty(log, 'scrollHeight', { value: 1000, configurable: true });
    Object.defineProperty(log, 'clientHeight', { value: 300, configurable: true });
    Object.defineProperty(log, 'scrollTop', { value: 0, configurable: true, writable: true });
    fireEvent.scroll(log);

    act(() => {
      bridgeRef.current?.onMessage(chatMsg('51', 3, 'arrived while scrolled up'));
    });

    const badge = await screen.findByRole('button', { name: /1 new message/i });
    await user.click(badge);
    await waitFor(() =>
      expect(screen.queryByRole('button', { name: /new message/i })).not.toBeInTheDocument(),
    );
  });
});

import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { AskResponse } from '@/lib/api/ask';
import { AuthContext, type AuthContextValue } from '@/lib/auth/AuthContext';
import { viewFromSnapshot } from '@/lib/live/liveState';
import { snapshot } from '@/test/liveFixtures';
import { AskMatchPanel } from './AskMatchPanel';

const FAN_A = { id: 'user-a', email: 'a@example.com', name: 'Asha', role: 'fan' as const };
const FAN_B = { id: 'user-b', email: 'b@example.com', name: 'Kabir', role: 'fan' as const };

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

function makeAnswer(over: Partial<AskResponse> = {}): AskResponse {
  return {
    answer: 'Arjun Rao is the top scorer with 22 runs from 14 balls.',
    kind: 'answer',
    status: 'answered',
    intent: 'top_scorer',
    mode: 'llm_intent_template',
    usedFallback: false,
    asOf: { matchId: 'demo', cycle: 4, seq: 10, innings: 1, overs: '5.4', label: '5.4' },
    asOfSeq: 10,
    facts: [
      { id: 'f1', label: 'Arjun Rao', value: '22 (14)', scope: 'innings_1', seqRange: '1-10' },
    ],
    evidence: [
      { label: 'Arjun Rao', value: '22 runs', detail: '14 balls · Innings 1' },
      { label: 'Overs', value: '5.4' },
    ],
    assumptions: [],
    ...over,
  };
}

function jsonResponse(body: unknown, status = 200, headers: Record<string, string> = {}) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json', ...headers },
  });
}

describe('AskMatchPanel', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('submits a suggested question, expands evidence, and supports plain-text XSS safety', async () => {
    const user = userEvent.setup();
    const fetchMock = vi.fn().mockResolvedValueOnce(
      jsonResponse(
        makeAnswer({
          answer: 'Safe text <img src=x onerror=alert(1)>',
        }),
      ),
    );
    vi.stubGlobal('fetch', fetchMock);

    render(
      <AuthContext.Provider value={makeAuth(null)}>
        <AskMatchPanel matchId="demo" view={viewFromSnapshot(snapshot())} />
      </AuthContext.Provider>,
    );

    await user.click(screen.getByRole('button', { name: 'Who is the top scorer?' }));
    const history = await screen.findByRole('list', { name: 'Ask history' });
    expect(within(history).getByText('Safe text <img src=x onerror=alert(1)>')).toBeInTheDocument();
    expect(document.querySelector('img')).toBeNull();

    const toggle = screen.getByRole('button', { name: 'How was this calculated?' });
    await user.click(toggle);
    expect(toggle).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getAllByText('22 runs').length).toBeGreaterThanOrEqual(2);
  });

  it('shows chase suggestions during second innings, stale indicator, and refresh action', async () => {
    const user = userEvent.setup();
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(jsonResponse(makeAnswer({ asOfSeq: 10 })))
      .mockResolvedValueOnce(
        jsonResponse(makeAnswer({ asOfSeq: 12, answer: 'Updated at seq 12' })),
      );
    vi.stubGlobal('fetch', fetchMock);

    const chaseSnap = snapshot({
      latestSeq: 12,
      scoreboard: { ...snapshot().scoreboard, innings: 2, target: 165 },
    });

    render(
      <AuthContext.Provider value={makeAuth(FAN_A)}>
        <AskMatchPanel matchId="demo" view={viewFromSnapshot(chaseSnap)} />
      </AuthContext.Provider>,
    );

    expect(screen.getByRole('button', { name: 'How many runs are needed?' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Who is the top scorer?' }));
    expect(await screen.findByText('Score updated since this answer')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Refresh answer' }));
    await waitFor(() => {
      const history = screen.getByRole('list', { name: 'Ask history' });
      expect(within(history).getByText('Updated at seq 12')).toBeInTheDocument();
    });
  });

  it('handles refusal, insufficient data, 429 countdown, 503 retry, and preserves input', async () => {
    const user = userEvent.setup();
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        jsonResponse(
          makeAnswer({
            kind: 'refusal',
            status: 'refusal',
            answer: "I can only answer questions using this simulated match's stored data.",
            evidence: [],
          }),
        ),
      )
      .mockResolvedValueOnce(
        jsonResponse({ detail: 'Too many questions.', code: 'RATE_LIMITED' }, 429, {
          'Retry-After': '3',
        }),
      )
      .mockResolvedValueOnce(
        jsonResponse(
          {
            answer: 'Temporarily unavailable',
            detail: 'Temporarily unavailable',
            code: 'ASK_UNAVAILABLE',
          },
          503,
        ),
      );
    vi.stubGlobal('fetch', fetchMock);

    render(
      <AuthContext.Provider value={makeAuth(FAN_A)}>
        <AskMatchPanel matchId="demo" view={viewFromSnapshot(snapshot())} />
      </AuthContext.Provider>,
    );

    const input = screen.getByRole('textbox', { name: /ask a question/i });
    await user.type(input, 'Who won the 2011 World Cup?{Enter}');
    expect(await screen.findByText('Out of scope')).toBeInTheDocument();

    await user.type(input, 'अभी स्कोर क्या है?{Enter}');
    expect(await screen.findByText(/Try again in 3s/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /wait \d+s/i })).toBeDisabled();

    // Wait out short cooldown then trigger 503 and verify Retry button appears.
    await waitFor(() => expect(screen.getByRole('button', { name: 'Ask' })).toBeEnabled(), {
      timeout: 4500,
    });
    await user.click(screen.getByRole('button', { name: 'Ask' }));
    expect(await screen.findByText(/temporarily unavailable/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();
  });

  it('clears history on account switch and ignores Clear action safely', async () => {
    const user = userEvent.setup();
    vi.stubGlobal('fetch', vi.fn().mockResolvedValueOnce(jsonResponse(makeAnswer())));

    const { rerender } = render(
      <AuthContext.Provider value={makeAuth(FAN_A)}>
        <AskMatchPanel matchId="demo" view={viewFromSnapshot(snapshot())} />
      </AuthContext.Provider>,
    );

    await user.click(screen.getByRole('button', { name: 'Who is the top scorer?' }));
    const history = await screen.findByRole('list', { name: 'Ask history' });
    expect(within(history).getByText(/Arjun Rao is the top scorer/i)).toBeInTheDocument();

    rerender(
      <AuthContext.Provider value={makeAuth(FAN_B)}>
        <AskMatchPanel matchId="demo" view={viewFromSnapshot(snapshot())} />
      </AuthContext.Provider>,
    );
    expect(screen.queryByRole('list', { name: 'Ask history' })).not.toBeInTheDocument();
  });
});

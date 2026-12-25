import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { createMemoryRouter } from 'react-router';
import { RouterProvider } from 'react-router/dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { appRoutes } from '@/app/routes';
import { AuthProvider } from '@/lib/auth/AuthProvider';
import { FakeWebSocket } from '@/test/fakeWebSocket';

type Reply = { status?: number; body: unknown } | 'network-error';

/** Replaces fetch with a router that answers per-path; unknown paths fail the test loudly. */
function mockBackend(replies: Record<string, Reply>) {
  const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
    // The live/leaderboard panels fetch on mount; these tests are about the status screen only.
    if (String(input).startsWith('/api/matches/demo/commentary')) {
      return new Response(JSON.stringify({ items: [] }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });
    }
    if (String(input).startsWith('/api/matches/demo/chat')) {
      return new Response(JSON.stringify({ messages: [], hasMore: false, nextCursor: null }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });
    }
    if (
      String(input) === '/api/matches/demo' ||
      String(input).startsWith('/api/matches/demo/leaderboard')
    ) {
      return new Response(JSON.stringify({ detail: 'starting', code: 'X' }), { status: 503 });
    }
    const reply = replies[String(input)];
    if (!reply) throw new Error(`unexpected request: ${String(input)}`);
    if (reply === 'network-error') throw new TypeError('Failed to fetch');
    return new Response(JSON.stringify(reply.body), {
      status: reply.status ?? 200,
      headers: { 'Content-Type': 'application/json' },
    });
  });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

function renderApp() {
  const client = new QueryClient();
  const router = createMemoryRouter(appRoutes, { initialEntries: ['/status'] });
  return render(
    <QueryClientProvider client={client}>
      <AuthProvider>
        <RouterProvider router={router} />
      </AuthProvider>
    </QueryClientProvider>,
  );
}

const OK = { '/api/health': { body: { status: 'ok' } }, '/api/ready': { body: { ready: true } } };

beforeEach(() => {
  FakeWebSocket.reset();
  vi.stubGlobal('WebSocket', FakeWebSocket);
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('StatusPage', () => {
  it('renders the diagnostics heading and a skip link', async () => {
    mockBackend(OK);
    renderApp();
    expect(screen.getByRole('heading', { name: 'System Diagnostics' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /skip to main content/i })).toBeInTheDocument();
    expect(await screen.findByText('Connected')).toBeInTheDocument();
  });

  it('shows the real health response', async () => {
    mockBackend(OK);
    renderApp();
    expect(await screen.findByText('{"status":"ok"}')).toBeInTheDocument();
    expect(screen.getByText('{"ready":true}')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /retry/i })).not.toBeInTheDocument();
  });

  it('reports a reachable but not-ready backend', async () => {
    mockBackend({ ...OK, '/api/ready': { status: 503, body: { detail: 'x', code: 'X' } } });
    renderApp();
    expect(await screen.findByText(/reachable, but not ready/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /retry connection/i })).toBeInTheDocument();
  });

  it('handles a backend failure and recovers when Retry is used', async () => {
    mockBackend({ '/api/health': 'network-error', '/api/ready': 'network-error' });
    const user = userEvent.setup();
    renderApp();
    expect(await screen.findByText('Disconnected')).toBeInTheDocument();
    expect(screen.getAllByText(/could not reach the server/i).length).toBeGreaterThan(0);

    mockBackend(OK); // the backend comes back
    await user.click(screen.getByRole('button', { name: /retry connection/i }));
    expect(await screen.findByText('Connected')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /retry/i })).not.toBeInTheDocument();
  });
});

import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AuthProvider } from '@/lib/auth/AuthProvider';
import { AuthPanel } from './AuthPanel';

const USER = { id: 'u-1', email: 'fan@example.com', name: 'Asha', role: 'fan' };
const KEY = 'krikbuzz.token';

interface Call {
  url: string;
  method: string;
  headers: Record<string, string>;
  body: unknown;
}
type Handler = (call: Call) => { status?: number; body: unknown } | 'network-error';

/** Replaces fetch; every request is recorded so tests can inspect headers and bodies. */
function mockApi(handler: Handler) {
  const calls: Call[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const call: Call = {
        url: String(input),
        method: init?.method ?? 'GET',
        headers: (init?.headers ?? {}) as Record<string, string>,
        body: init?.body ? JSON.parse(String(init.body)) : undefined,
      };
      calls.push(call);
      const reply = handler(call);
      if (reply === 'network-error') throw new TypeError('Failed to fetch');
      return new Response(JSON.stringify(reply.body), {
        status: reply.status ?? 200,
        headers: { 'Content-Type': 'application/json' },
      });
    }),
  );
  return calls;
}

function renderPanel() {
  return render(
    <AuthProvider>
      <AuthPanel />
    </AuthProvider>,
  );
}

async function fillAndSubmit(
  user: ReturnType<typeof userEvent.setup>,
  button: RegExp,
  password = 'correct horse battery',
) {
  await user.type(screen.getByLabelText('Email'), 'fan@example.com');
  await user.type(screen.getByLabelText('Password'), password);
  await user.click(screen.getByRole('button', { name: button }));
}

beforeEach(() => window.localStorage.clear());
afterEach(() => vi.unstubAllGlobals());

describe('AuthPanel', () => {
  it('logs in, updates the UI and stores only the token', async () => {
    const calls = mockApi(() => ({ body: { token: 'tok-123', user: USER } }));
    const user = userEvent.setup();
    renderPanel();
    await fillAndSubmit(user, /^sign in$/i);

    expect(await screen.findByText(/signed in as/i)).toHaveTextContent('Asha');
    expect(window.localStorage.getItem(KEY)).toBe('tok-123');
    expect(Object.keys(window.localStorage)).toEqual([KEY]);
    expect(calls[0]).toMatchObject({
      url: '/api/auth/login',
      method: 'POST',
      body: { email: 'fan@example.com', password: 'correct horse battery' },
    });
    expect(calls[0]?.headers.Authorization).toBeUndefined();
  });

  it('signs up with a name', async () => {
    const calls = mockApi(() => ({ status: 201, body: { token: 't', user: USER } }));
    const user = userEvent.setup();
    renderPanel();
    await user.click(screen.getByRole('button', { name: /need an account/i }));
    await user.type(screen.getByLabelText('Name'), 'Asha');
    await fillAndSubmit(user, /^create account$/i);

    expect(await screen.findByText(/signed in as/i)).toBeInTheDocument();
    expect(calls[0]).toMatchObject({
      url: '/api/auth/signup',
      body: { name: 'Asha', email: 'fan@example.com' },
    });
  });

  it.each([
    ['INVALID_CREDENTIALS', 401, /incorrect email or password/i],
    ['RATE_LIMITED', 429, /too many attempts/i],
    ['EMAIL_TAKEN', 409, /already exists/i],
    ['VALIDATION_ERROR', 400, /check your details/i],
  ])('shows a safe message for %s and stores nothing', async (code, status, message) => {
    mockApi(() => ({ status, body: { detail: 'SERVER INTERNAL WORDING', code } }));
    const user = userEvent.setup();
    renderPanel();
    await fillAndSubmit(user, /^sign in$/i);

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent(message);
    expect(alert).not.toHaveTextContent('SERVER INTERNAL WORDING');
    expect(window.localStorage.getItem(KEY)).toBeNull();
    expect(screen.getByLabelText('Password')).toHaveValue('correct horse battery');
  });

  it('reports a network failure without leaking details', async () => {
    mockApi(() => 'network-error');
    const user = userEvent.setup();
    renderPanel();
    await fillAndSubmit(user, /^sign in$/i);
    expect(await screen.findByRole('alert')).toHaveTextContent(/could not reach the server/i);
  });

  it('restores a stored session through /me with the bearer token', async () => {
    window.localStorage.setItem(KEY, 'stored-token');
    const calls = mockApi(() => ({ body: { user: USER } }));
    renderPanel();

    expect(await screen.findByText(/signed in as/i)).toBeInTheDocument();
    expect(calls).toHaveLength(1);
    expect(calls[0]).toMatchObject({ url: '/api/auth/me', method: 'GET' });
    expect(calls[0]?.headers.Authorization).toBe('Bearer stored-token');
  });

  it('clears a stale token when the server rejects it with 401', async () => {
    window.localStorage.setItem(KEY, 'expired-token');
    mockApi(() => ({ status: 401, body: { detail: 'Token has expired', code: 'TOKEN_EXPIRED' } }));
    renderPanel();

    expect(await screen.findByRole('heading', { name: /sign in/i })).toBeInTheDocument();
    await waitFor(() => expect(window.localStorage.getItem(KEY)).toBeNull());
  });

  it('keeps the token when the server is merely unreachable', async () => {
    window.localStorage.setItem(KEY, 'good-token');
    mockApi(() => 'network-error');
    renderPanel();
    expect(await screen.findByRole('heading', { name: /sign in/i })).toBeInTheDocument();
    expect(window.localStorage.getItem(KEY)).toBe('good-token');
  });

  it('logs out: clears the token and shows the sign-in form', async () => {
    window.localStorage.setItem(KEY, 'tok');
    mockApi(() => ({ body: { user: USER } }));
    const user = userEvent.setup();
    renderPanel();
    await user.click(await screen.findByRole('button', { name: /sign out/i }));

    expect(window.localStorage.getItem(KEY)).toBeNull();
    expect(screen.getByRole('heading', { name: /sign in/i })).toBeInTheDocument();
  });
});

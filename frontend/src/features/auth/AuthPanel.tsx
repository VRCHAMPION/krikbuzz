import { useState, type FormEvent } from 'react';
import { ApiError } from '@/lib/api/client';
import { useAuth } from '@/lib/auth/useAuth';

type Mode = 'login' | 'signup';

/** Messages shown to people. Server wording is never echoed for credential failures. */
export function authErrorMessage(error: unknown): string {
  if (!(error instanceof ApiError)) return 'Something went wrong. Please try again.';
  switch (error.code) {
    case 'EMAIL_TAKEN':
      return 'An account with this email already exists. Try signing in.';
    case 'INVALID_CREDENTIALS':
      return 'Incorrect email or password.';
    case 'ACCOUNT_DISABLED':
      return 'This account is disabled.';
    case 'RATE_LIMITED':
      return 'Too many attempts. Please wait a few minutes and try again.';
    case 'VALIDATION_ERROR':
      return 'Please check your details: use a valid email and a password of 8 to 128 characters.';
    case 'NETWORK_ERROR':
      return 'Could not reach the server.';
    case 'SERVICE_BUSY':
    case 'SERVICE_UNAVAILABLE':
      return 'The server is busy. Please try again shortly.';
    default:
      return 'Something went wrong. Please try again.';
  }
}

/** Minimal development controls for the auth foundation; the real account UI comes later. */
export function AuthPanel() {
  const { status, user, logout, login, signup } = useAuth();
  const [mode, setMode] = useState<Mode>('login');
  const [email, setEmail] = useState('');
  const [name, setName] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      if (mode === 'signup') await signup({ email, password, name });
      else await login({ email, password });
      setPassword('');
    } catch (caught) {
      setError(authErrorMessage(caught));
    } finally {
      setBusy(false);
    }
  }

  if (status === 'loading') {
    return <p className="mt-8 text-muted">Restoring session…</p>;
  }

  if (status === 'authenticated' && user) {
    return (
      <section
        id="auth-panel"
        aria-labelledby="account-title"
        className="mt-8 rounded-lg border border-line bg-surface p-4"
      >
        <h2 id="account-title" className="text-lg font-semibold">
          Account
        </h2>
        <p className="mt-2 text-sm" role="status">
          Signed in as <strong>{user.name}</strong> ({user.email}), role: {user.role}
        </p>
        <button
          type="button"
          onClick={logout}
          className="mt-4 min-h-11 rounded-md border border-line px-4 font-semibold"
        >
          Sign out
        </button>
      </section>
    );
  }

  const field = 'mt-1 min-h-11 w-full rounded-md border border-line bg-bg px-3';
  return (
    <section
      id="auth-panel"
      aria-labelledby="account-title"
      className="mt-8 rounded-lg border border-line bg-surface p-4"
    >
      <h2 id="account-title" className="text-lg font-semibold">
        {mode === 'login' ? 'Sign in' : 'Create account'}
      </h2>
      <form onSubmit={(event) => void submit(event)} className="mt-3 space-y-3" noValidate>
        {mode === 'signup' && (
          <label className="block text-sm">
            Name
            <input
              className={field}
              value={name}
              onChange={(e) => setName(e.target.value)}
              autoComplete="name"
              maxLength={50}
              required
            />
          </label>
        )}
        <label className="block text-sm">
          Email
          <input
            className={field}
            type="email"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            autoComplete="email"
            required
          />
        </label>
        <label className="block text-sm">
          Password
          <input
            className={field}
            type="password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            autoComplete={mode === 'login' ? 'current-password' : 'new-password'}
            required
          />
        </label>
        {error && (
          <p role="alert" className="text-sm text-bad">
            {error}
          </p>
        )}
        <div className="flex gap-3">
          <button
            type="submit"
            disabled={busy}
            className="min-h-11 rounded-md bg-accent px-4 font-semibold text-[#1a1200] disabled:opacity-60"
          >
            {busy ? 'Please wait…' : mode === 'login' ? 'Sign in' : 'Create account'}
          </button>
          <button
            type="button"
            onClick={() => {
              setMode(mode === 'login' ? 'signup' : 'login');
              setError(null);
            }}
            className="min-h-11 rounded-md border border-line px-4"
          >
            {mode === 'login' ? 'Need an account?' : 'Have an account?'}
          </button>
        </div>
      </form>
    </section>
  );
}

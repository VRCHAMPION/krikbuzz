import { useEffect, useId, useRef, useState, type FormEvent } from 'react';
import { IconClose, IconEye } from '@/components/Icons';
import { useAuth } from '@/lib/auth/useAuth';
import { authErrorMessage } from './AuthPanel';

export type AuthModalMode = 'login' | 'signup';

interface AuthModalProps {
  open: boolean;
  initialMode?: AuthModalMode;
  onClose: () => void;
}

/** Accessible Sign In / Create Account modal dialog with Escape dismissal and focus return. */
export function AuthModal({ open, initialMode = 'login', onClose }: AuthModalProps) {
  const { login, signup } = useAuth();
  const [mode, setMode] = useState<AuthModalMode>(initialMode);
  const [name, setName] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const titleId = useId();
  const firstInputRef = useRef<HTMLInputElement>(null);
  const dialogRef = useRef<HTMLDivElement>(null);
  const previousFocusRef = useRef<HTMLElement | null>(null);

  useEffect(() => {
    if (!open) return;
    previousFocusRef.current = document.activeElement as HTMLElement | null;
    const focusTimer = window.setTimeout(() => firstInputRef.current?.focus(), 0);

    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        onClose();
        return;
      }
      if (e.key === 'Tab' && dialogRef.current) {
        const focusable = Array.from(
          dialogRef.current.querySelectorAll<HTMLElement>(
            'button:not([disabled]), input:not([disabled]), [tabindex]:not([tabindex="-1"])',
          ),
        );
        if (focusable.length === 0) return;
        const first = focusable[0]!;
        const last = focusable[focusable.length - 1]!;
        if (e.shiftKey && document.activeElement === first) {
          e.preventDefault();
          last.focus();
        } else if (!e.shiftKey && document.activeElement === last) {
          e.preventDefault();
          first.focus();
        }
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => {
      window.clearTimeout(focusTimer);
      window.removeEventListener('keydown', onKeyDown);
      previousFocusRef.current?.focus();
    };
  }, [open, onClose]);

  if (!open) return null;

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    const trimmedEmail = email.trim();
    if (!trimmedEmail || !password) {
      setError('Please enter your email and password.');
      return;
    }
    if (mode === 'signup' && !name.trim()) {
      setError('Please enter your display name.');
      return;
    }
    setBusy(true);
    try {
      if (mode === 'signup') {
        await signup({ email: trimmedEmail, password, name: name.trim() });
      } else {
        await login({ email: trimmedEmail, password });
      }
      setPassword('');
      onClose();
    } catch (caught) {
      setError(authErrorMessage(caught));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="fixed inset-0 z-50 flex items-end justify-center p-0 sm:items-center sm:p-4">
      <button
        type="button"
        tabIndex={-1}
        aria-label="Close sign in dialog"
        onClick={onClose}
        className="absolute inset-0 bg-[#040911]/75 backdrop-blur-[2px]"
      />
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        className="relative w-full max-w-md rounded-t-2xl border border-line-strong bg-surface p-5 shadow-2xl sm:rounded-xl sm:p-6"
      >
        <div className="flex items-start justify-between gap-3">
          <div>
            <h2 id={titleId} className="text-xl font-bold tracking-tight text-ink">
              {mode === 'login' ? 'Sign in to Krikbuzz Live' : 'Create your fan account'}
            </h2>
            <p className="mt-1 text-xs text-ink-2">
              {mode === 'login'
                ? 'Unlock over predictions and live fan chat.'
                : 'Pick a display name shown in chat and leaderboards.'}
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close sign in dialog"
            className="grid h-9 w-9 place-items-center rounded-lg border border-line text-ink-2 hover:bg-surface-2 hover:text-ink"
          >
            <IconClose />
          </button>
        </div>

        <form onSubmit={(e) => void handleSubmit(e)} className="mt-5 space-y-3.5" noValidate>
          {mode === 'signup' && (
            <label className="block text-xs font-medium text-ink-2">
              Display name
              <input
                ref={firstInputRef}
                type="text"
                value={name}
                onChange={(e) => setName(e.target.value)}
                autoComplete="name"
                maxLength={50}
                placeholder="e.g. Priya Nair"
                className="mt-1.5 min-h-11 w-full rounded-lg border border-line-strong bg-bg px-3 text-sm text-ink placeholder:text-muted"
                required
              />
            </label>
          )}

          <label className="block text-xs font-medium text-ink-2">
            Email
            <input
              ref={mode === 'login' ? firstInputRef : undefined}
              type="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              autoComplete="email"
              placeholder="you@example.com"
              className="mt-1.5 min-h-11 w-full rounded-lg border border-line-strong bg-bg px-3 text-sm text-ink placeholder:text-muted"
              required
            />
          </label>

          <label className="block text-xs font-medium text-ink-2">
            Password
            <div className="relative mt-1.5">
              <input
                type={showPassword ? 'text' : 'password'}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                autoComplete={mode === 'login' ? 'current-password' : 'new-password'}
                placeholder={mode === 'signup' ? '8–128 characters' : 'Enter password'}
                className="min-h-11 w-full rounded-lg border border-line-strong bg-bg py-2 pr-11 pl-3 text-sm text-ink placeholder:text-muted"
                required
              />
              <button
                type="button"
                onClick={() => setShowPassword((v) => !v)}
                aria-label={showPassword ? 'Hide password' : 'Show password'}
                className="absolute inset-y-0 right-0 grid w-11 place-items-center text-muted hover:text-ink"
              >
                <IconEye off={showPassword} />
              </button>
            </div>
          </label>

          {error && (
            <p
              role="alert"
              className="rounded-lg border border-bad/40 bg-bad/10 px-3 py-2 text-xs text-bad"
            >
              {error}
            </p>
          )}

          <button
            type="submit"
            disabled={busy}
            className="min-h-11 w-full rounded-lg bg-accent px-4 text-sm font-bold text-accent-ink transition hover:brightness-105 disabled:opacity-60"
          >
            {busy ? 'Please wait…' : mode === 'login' ? 'Sign in' : 'Create account'}
          </button>
        </form>

        <div className="mt-4 flex items-center justify-center border-t border-line pt-4 text-xs text-ink-2">
          <button
            type="button"
            onClick={() => {
              setMode((m) => (m === 'login' ? 'signup' : 'login'));
              setError(null);
            }}
            className="font-semibold text-accent hover:underline"
          >
            {mode === 'login' ? 'Need an account? Sign up' : 'Already have an account? Sign in'}
          </button>
        </div>
      </div>
    </div>
  );
}

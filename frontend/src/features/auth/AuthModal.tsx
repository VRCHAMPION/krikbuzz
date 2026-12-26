import { useEffect, useId, useRef, useState, type FormEvent } from 'react';
import { BrandMark } from '@/components/BrandMark';
import { IconChat, IconClose, IconEye, IconPredict, IconTrophy } from '@/components/Icons';
import { useAuth } from '@/lib/auth/useAuth';
import { authErrorMessage } from './AuthPanel';

export type AuthModalMode = 'login' | 'signup';

interface AuthModalProps {
  open: boolean;
  initialMode?: AuthModalMode;
  onClose: () => void;
}

/** Accessible Sign In / Create Account dialog with mobile bottom sheet presentation. */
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
        className="absolute inset-0 bg-[#070E1F]/65 backdrop-blur-[3px]"
      />
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        className="relative max-h-[92dvh] w-full max-w-md overflow-y-auto rounded-t-3xl border border-line-strong bg-surface shadow-2xl sm:rounded-2xl"
      >
        {/* Brand banner header */}
        <div className="flex items-start justify-between gap-3 bg-hero px-5 pt-5 pb-4 text-white sm:px-6">
          <div className="flex items-center gap-3">
            <BrandMark size={40} className="shrink-0" />
            <div>
              <h2 id={titleId} className="font-display text-2xl font-extrabold tracking-tight">
                {mode === 'login' ? 'Welcome back' : 'Join Krikbuzz Live'}
              </h2>
              <p className="text-xs text-hero-muted">
                {mode === 'login'
                  ? 'Sign in to predict overs and chat live.'
                  : 'Create your free fan profile in seconds.'}
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close sign in dialog"
            className="grid h-9 w-9 shrink-0 place-items-center rounded-lg border border-white/15 text-hero-muted transition hover:bg-white/10 hover:text-white"
          >
            <IconClose />
          </button>
        </div>

        {/* Concise participation benefits */}
        <div className="grid grid-cols-3 gap-2 border-b border-line bg-surface-2 px-5 py-2.5 text-[11px] font-semibold text-ink-2 sm:px-6">
          <span className="inline-flex items-center justify-center gap-1">
            <IconPredict className="h-3.5 w-3.5 text-predict" />
            Predictions
          </span>
          <span className="inline-flex items-center justify-center gap-1">
            <IconTrophy className="h-3.5 w-3.5 text-accent" />
            Rankings
          </span>
          <span className="inline-flex items-center justify-center gap-1">
            <IconChat className="h-3.5 w-3.5 text-ok" />
            Live chat
          </span>
        </div>

        <form onSubmit={(e) => void handleSubmit(e)} className="space-y-3.5 p-5 sm:p-6" noValidate>
          {mode === 'signup' && (
            <label className="block text-xs font-semibold text-ink-2">
              Display name
              <input
                ref={firstInputRef}
                type="text"
                value={name}
                onChange={(e) => setName(e.target.value)}
                autoComplete="name"
                maxLength={50}
                placeholder="e.g. Priya Nair"
                className="mt-1.5 min-h-11 w-full rounded-xl border border-line-strong bg-bg px-3.5 text-sm text-ink placeholder:text-muted focus:border-accent"
                required
              />
            </label>
          )}

          <label className="block text-xs font-semibold text-ink-2">
            Email
            <input
              ref={mode === 'login' ? firstInputRef : undefined}
              type="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              autoComplete="email"
              placeholder="you@example.com"
              className="mt-1.5 min-h-11 w-full rounded-xl border border-line-strong bg-bg px-3.5 text-sm text-ink placeholder:text-muted focus:border-accent"
              required
            />
          </label>

          <label className="block text-xs font-semibold text-ink-2">
            Password
            <div className="relative mt-1.5">
              <input
                type={showPassword ? 'text' : 'password'}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                autoComplete={mode === 'login' ? 'current-password' : 'new-password'}
                placeholder={mode === 'signup' ? '8–128 characters' : 'Enter password'}
                className="min-h-11 w-full rounded-xl border border-line-strong bg-bg py-2 pr-11 pl-3.5 text-sm text-ink placeholder:text-muted focus:border-accent"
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
              className="rounded-xl border border-bad/40 bg-bad/10 px-3 py-2 text-xs font-medium text-bad"
            >
              {error}
            </p>
          )}

          <button
            type="submit"
            disabled={busy}
            className="min-h-11 w-full rounded-xl bg-accent px-4 text-sm font-bold text-accent-ink shadow-sm transition hover:brightness-105 disabled:opacity-60"
          >
            {busy ? 'Please wait…' : mode === 'login' ? 'Sign in' : 'Create account'}
          </button>

          <div className="flex items-center justify-center border-t border-line pt-3.5 text-xs text-ink-2">
            <button
              type="button"
              onClick={() => {
                setMode((m) => (m === 'login' ? 'signup' : 'login'));
                setError(null);
              }}
              className="font-bold text-accent hover:underline"
            >
              {mode === 'login' ? 'Need an account? Sign up' : 'Already have an account? Sign in'}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}

import { useCallback, useEffect, useRef, useState } from 'react';
import { Link, Outlet } from 'react-router';
import { BrandWordmark } from '@/components/BrandMark';
import { IconUser } from '@/components/Icons';
import { AuthModal, type AuthModalMode } from '@/features/auth/AuthModal';
import { AuthModalContext } from '@/features/auth/AuthModalContext';
import { useAuth } from '@/lib/auth/useAuth';

function userInitials(name: string): string {
  const parts = name.trim().split(/\s+/);
  const first = parts[0]?.[0] ?? '';
  const second = parts.length > 1 ? (parts[parts.length - 1]?.[0] ?? '') : '';
  return (first + second).toUpperCase() || 'F';
}

export function AppShell() {
  const { status, user, logout } = useAuth();
  const [authOpen, setAuthOpen] = useState(false);
  const [authMode, setAuthMode] = useState<AuthModalMode>('login');
  const [menuOpen, setMenuOpen] = useState(false);
  const menuRef = useRef<HTMLDivElement>(null);

  const openAuthModal = useCallback((mode: AuthModalMode = 'login') => {
    setAuthMode(mode);
    setAuthOpen(true);
    setMenuOpen(false);
  }, []);

  useEffect(() => {
    if (!menuOpen) return;
    const onDown = (e: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) {
        setMenuOpen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setMenuOpen(false);
    };
    window.addEventListener('mousedown', onDown);
    window.addEventListener('keydown', onKey);
    return () => {
      window.removeEventListener('mousedown', onDown);
      window.removeEventListener('keydown', onKey);
    };
  }, [menuOpen]);

  return (
    <AuthModalContext.Provider value={{ openAuthModal }}>
      <a href="#main" className="skip-link">
        Skip to main content
      </a>

      <header className="sticky top-0 z-40 border-b border-line bg-bg/92 backdrop-blur-md">
        <div className="mx-auto flex h-13 max-w-[1380px] items-center justify-between gap-3 px-3 sm:h-14 sm:px-5 lg:px-6">
          <Link to="/" className="shrink-0 rounded-md focus-visible:outline-offset-4">
            <BrandWordmark />
          </Link>

          <div className="flex items-center gap-2 sm:gap-3">
            <span className="hidden rounded border border-line bg-surface px-2 py-0.5 text-[10px] font-semibold tracking-wider text-ink-2 uppercase sm:inline-flex">
              T20 Simulated Live
            </span>

            {status === 'authenticated' && user ? (
              <div ref={menuRef} className="relative">
                <button
                  type="button"
                  onClick={() => setMenuOpen((o) => !o)}
                  aria-expanded={menuOpen}
                  aria-haspopup="menu"
                  className="inline-flex min-h-9 items-center gap-2 rounded-lg border border-line-strong bg-surface px-2.5 text-xs font-semibold text-ink hover:bg-surface-2"
                >
                  <span className="grid h-6 w-6 place-items-center rounded-md bg-accent/18 text-[11px] font-bold text-accent">
                    {userInitials(user.name)}
                  </span>
                  <span className="hidden max-w-28 truncate sm:inline">{user.name}</span>
                </button>
                {menuOpen && (
                  <div
                    role="menu"
                    className="absolute right-0 mt-2 w-52 rounded-xl border border-line-strong bg-elevated p-2 shadow-xl"
                  >
                    <div className="border-b border-line px-2.5 py-2">
                      <p className="truncate text-sm font-semibold text-ink">{user.name}</p>
                      <p className="text-[11px] text-ink-2 capitalize">{user.role} account</p>
                    </div>
                    <Link
                      to="/status"
                      role="menuitem"
                      onClick={() => setMenuOpen(false)}
                      className="mt-1 block rounded-lg px-2.5 py-2 text-xs font-medium text-ink-2 hover:bg-surface hover:text-ink"
                    >
                      System diagnostics
                    </Link>
                    <button
                      type="button"
                      role="menuitem"
                      onClick={() => {
                        setMenuOpen(false);
                        logout();
                      }}
                      className="w-full rounded-lg px-2.5 py-2 text-left text-xs font-semibold text-wicket hover:bg-wicket/10"
                    >
                      Sign out
                    </button>
                  </div>
                )}
              </div>
            ) : (
              <button
                type="button"
                onClick={() => openAuthModal('login')}
                className="inline-flex min-h-9 items-center gap-1.5 rounded-lg bg-accent px-3 text-xs font-bold text-accent-ink transition hover:brightness-105"
              >
                <IconUser className="h-3.5 w-3.5" />
                <span>Sign in</span>
              </button>
            )}
          </div>
        </div>
      </header>

      <main id="main" tabIndex={-1} className="min-h-[calc(100dvh-3.5rem)]">
        <Outlet />
      </main>

      <AuthModal
        key={authOpen ? authMode : 'closed'}
        open={authOpen}
        initialMode={authMode}
        onClose={() => setAuthOpen(false)}
      />
    </AuthModalContext.Provider>
  );
}

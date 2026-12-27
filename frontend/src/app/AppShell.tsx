import {
  Suspense,
  lazy,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import { Download } from 'lucide-react';
import { Link, Outlet } from 'react-router';
import { BrandWordmark } from '@/components/BrandMark';
import { IconChevron, IconMoon, IconSun, IconUser } from '@/components/Icons';
import { useTheme } from '@/components/useTheme';
import type { AuthModalMode } from '@/features/auth/AuthModal';
import { AuthModalContext } from '@/features/auth/AuthModalContext';
import { UpdateBanner } from '@/features/pwa/UpdateBanner';
import { useInstallPrompt, useServiceWorkerUpdate } from '@/features/pwa/usePwa';
import { useAuth } from '@/lib/auth/useAuth';
import { HeaderActionsContext } from './HeaderActionsContext';

const AuthModal = lazy(() =>
  import('@/features/auth/AuthModal').then((m) => ({ default: m.AuthModal })),
);
const InstallAppDialog = lazy(() =>
  import('@/features/pwa/PwaControls').then((m) => ({ default: m.InstallAppDialog })),
);

function userInitials(name: string): string {
  return name
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((part) => part[0]?.toUpperCase() ?? '')
    .join('');
}

export function AppShell({ children }: { children?: ReactNode }) {
  const { status, user, logout } = useAuth();
  const { theme, toggleTheme } = useTheme();
  const [modalOpen, setModalOpen] = useState(false);
  const [modalMode, setModalMode] = useState<AuthModalMode>('login');
  const [menuOpen, setMenuOpen] = useState(false);
  const [installOpen, setInstallOpen] = useState(false);
  const [headerActions, setHeaderActions] = useState<ReactNode>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const install = useInstallPrompt();
  const swUpdate = useServiceWorkerUpdate();

  const headerCtx = useMemo(
    () => ({ actions: headerActions, setActions: setHeaderActions }),
    [headerActions],
  );

  const openAuthModal = useCallback((mode: AuthModalMode = 'login') => {
    setModalMode(mode);
    setModalOpen(true);
    setMenuOpen(false);
  }, []);

  useEffect(() => {
    if (!menuOpen) return;
    const onDocClick = (e: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) {
        setMenuOpen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setMenuOpen(false);
    };
    document.addEventListener('mousedown', onDocClick);
    window.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onDocClick);
      window.removeEventListener('keydown', onKey);
    };
  }, [menuOpen]);

  return (
    <AuthModalContext.Provider value={{ openAuthModal }}>
      <HeaderActionsContext.Provider value={headerCtx}>
        <div className="min-h-dvh bg-bg text-ink">
          <a
            href="#main"
            className="sr-only focus:not-sr-only focus:fixed focus:top-2 focus:left-2 focus:z-50 focus:rounded-lg focus:bg-accent focus:px-3 focus:py-2 focus:text-sm focus:font-bold focus:text-accent-ink"
          >
            Skip to main content
          </a>

          <header className="sticky top-0 z-40 border-b border-line bg-surface/94 backdrop-blur-md">
            <div className="mx-auto flex h-14 max-w-[1380px] items-center justify-between gap-1.5 px-2.5 sm:gap-3 sm:px-5 lg:px-6">
              <Link
                to="/"
                className="inline-flex min-h-10 shrink-0 items-center rounded-lg focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus"
                aria-label="Krikbuzz Live"
              >
                <BrandWordmark tone={theme === 'dark' ? 'dark' : 'light'} />
              </Link>

              <div className="flex shrink-0 items-center gap-1 sm:gap-2">
                {headerActions}

                {!install.installed && (
                  <button
                    type="button"
                    onClick={() => setInstallOpen(true)}
                    aria-label="Install app"
                    title="Install Krikbuzz Live"
                    className="hidden min-[380px]:inline-flex h-8 w-8 items-center justify-center gap-1.5 rounded-lg border border-line bg-surface-2 text-xs font-bold text-ink-2 transition hover:border-line-strong hover:text-ink sm:h-9 sm:w-auto sm:px-2.5"
                  >
                    <Download className="h-3.5 w-3.5" aria-hidden="true" />
                    <span className="hidden md:inline">Install</span>
                  </button>
                )}

                <button
                  type="button"
                  onClick={toggleTheme}
                  aria-label={theme === 'dark' ? 'Switch to light theme' : 'Switch to dark theme'}
                  title={theme === 'dark' ? 'Light mode' : 'Dark mode'}
                  className="grid h-8 w-8 place-items-center rounded-lg border border-line bg-surface-2 text-ink-2 transition hover:border-line-strong hover:text-ink sm:h-9 sm:w-9"
                >
                  {theme === 'dark' ? <IconSun /> : <IconMoon />}
                </button>

                {status === 'authenticated' && user ? (
                  <div ref={menuRef} className="relative">
                    <button
                      type="button"
                      aria-label={`Account menu for ${user.name}`}
                      aria-haspopup="menu"
                      aria-expanded={menuOpen}
                      onClick={() => setMenuOpen((o) => !o)}
                      className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-line-strong bg-surface px-1.5 text-xs font-bold text-ink transition hover:bg-surface-2 sm:h-9 sm:gap-2 sm:px-2.5"
                    >
                      <span
                        className="grid h-6 w-6 place-items-center rounded-full bg-hero text-[10px] font-extrabold text-lime"
                        aria-hidden="true"
                      >
                        {userInitials(user.name) || <IconUser className="h-3.5 w-3.5" />}
                      </span>
                      <span className="hidden max-w-28 truncate sm:inline">{user.name}</span>
                      <IconChevron className="hidden text-muted sm:block" />
                    </button>

                    {menuOpen && (
                      <div
                        role="menu"
                        className="kb-sheet-in absolute right-0 mt-2 w-52 overflow-hidden rounded-xl border border-line-strong bg-surface py-1 shadow-xl"
                      >
                        <div className="border-b border-line px-3 py-2">
                          <p className="truncate text-sm font-bold text-ink">{user.name}</p>
                          <p className="text-[11px] font-semibold tracking-wider text-muted uppercase">
                            {user.role} account
                          </p>
                        </div>
                        {!install.installed && (
                          <button
                            type="button"
                            role="menuitem"
                            onClick={() => {
                              setMenuOpen(false);
                              setInstallOpen(true);
                            }}
                            className="block w-full px-3 py-2 text-left text-xs font-medium text-ink-2 hover:bg-surface-2 hover:text-ink min-[380px]:hidden"
                          >
                            Install app
                          </button>
                        )}
                        <Link
                          to="/status"
                          role="menuitem"
                          onClick={() => setMenuOpen(false)}
                          className="block px-3 py-2 text-xs font-medium text-ink-2 hover:bg-surface-2 hover:text-ink"
                        >
                          Diagnostics
                        </Link>
                        <button
                          type="button"
                          role="menuitem"
                          onClick={() => {
                            setMenuOpen(false);
                            logout();
                          }}
                          className="block w-full px-3 py-2 text-left text-xs font-semibold text-wicket hover:bg-surface-2"
                        >
                          Sign out
                        </button>
                      </div>
                    )}
                  </div>
                ) : (
                  <button
                    type="button"
                    aria-label="Sign in"
                    onClick={() => openAuthModal('login')}
                    className="inline-flex h-8 w-8 items-center justify-center gap-1.5 rounded-lg bg-accent text-xs font-bold text-accent-ink transition hover:brightness-105 min-[420px]:w-auto min-[420px]:px-3 sm:h-9 sm:px-3.5"
                  >
                    <IconUser className="h-3.5 w-3.5" />
                    <span className="hidden min-[420px]:inline">Sign in</span>
                  </button>
                )}
              </div>
            </div>
          </header>

          <main id="main" className="min-w-0">
            {children ?? <Outlet />}
          </main>

          {modalOpen && (
            <Suspense fallback={null}>
              <AuthModal
                key={modalMode}
                open={modalOpen}
                initialMode={modalMode}
                onClose={() => setModalOpen(false)}
              />
            </Suspense>
          )}
          {installOpen && (
            <Suspense fallback={null}>
              <InstallAppDialog
                open={installOpen}
                onClose={() => setInstallOpen(false)}
                install={install}
              />
            </Suspense>
          )}
          <UpdateBanner
            open={swUpdate.updateAvailable}
            onReload={swUpdate.applyUpdate}
            onDismiss={swUpdate.dismissUpdate}
          />
        </div>
      </HeaderActionsContext.Provider>
    </AuthModalContext.Provider>
  );
}

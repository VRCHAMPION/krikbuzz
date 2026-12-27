import { useCallback, useEffect, useRef, useState } from 'react';

const DISMISS_KEY = 'krikbuzz:pwaInstallDismissedAt';
const SW_RELOAD_GUARD_KEY = 'krikbuzz:swReloadedAt';
const SW_RELOAD_GUARD_MS = 10_000;
const DISMISS_TTL_MS = 7 * 24 * 60 * 60 * 1000;

interface BeforeInstallPromptEvent extends Event {
  readonly platforms: string[];
  prompt: () => Promise<void>;
  userChoice: Promise<{ outcome: 'accepted' | 'dismissed'; platform: string }>;
}

function isStandaloneMode(): boolean {
  try {
    if (window.matchMedia?.('(display-mode: standalone)').matches) return true;
    const nav = navigator as Navigator & { standalone?: boolean };
    return nav.standalone === true;
  } catch {
    return false;
  }
}

function isIosSafari(): boolean {
  try {
    const ua = navigator.userAgent || '';
    const ios = /iPad|iPhone|iPod/.test(ua);
    const webkit = /WebKit/.test(ua) && !/CriOS|FxiOS|OPiOS|EdgiOS/.test(ua);
    return ios && webkit;
  } catch {
    return false;
  }
}

function wasRecentlyDismissed(): boolean {
  try {
    const raw = window.localStorage.getItem(DISMISS_KEY);
    if (!raw) return false;
    const ts = Number(raw);
    return Number.isFinite(ts) && Date.now() - ts < DISMISS_TTL_MS;
  } catch {
    return false;
  }
}

/**
 * Registers `/sw.js` safely (no-op on unsupported browsers or non-production dev servers unless
 * overridden) and exposes waiting-worker updates without ever causing reload loops.
 */
export function useServiceWorkerUpdate(options?: { forceEnable?: boolean }) {
  const [registration, setRegistration] = useState<ServiceWorkerRegistration | null>(null);
  const [updateAvailable, setUpdateAvailable] = useState(false);
  const hadControllerRef = useRef<boolean | null>(null);
  const updateApprovedRef = useRef(false);

  useEffect(() => {
    if (typeof window === 'undefined' || !('serviceWorker' in navigator)) return;
    if (!import.meta.env.PROD && !options?.forceEnable) return;

    // Capture whether this page already had a controller BEFORE registering `/sw.js`.
    // Initial `clients.claim()` on a fresh visit must never force a reload.
    if (hadControllerRef.current === null) {
      hadControllerRef.current = Boolean(navigator.serviceWorker.controller);
    }

    let disposed = false;
    let reloading = false;
    const onControllerChange = () => {
      if (reloading) return;
      const approved = updateApprovedRef.current;
      if (!approved && !hadControllerRef.current) return;
      if (!approved) {
        try {
          const prevTs = Number(window.sessionStorage.getItem(SW_RELOAD_GUARD_KEY) ?? '0');
          if (Number.isFinite(prevTs) && prevTs > 0 && Date.now() - prevTs < SW_RELOAD_GUARD_MS) {
            return;
          }
          window.sessionStorage.setItem(SW_RELOAD_GUARD_KEY, String(Date.now()));
        } catch {
          /* ignore storage failures */
        }
      }
      reloading = true;
      updateApprovedRef.current = false;
      window.location.reload();
    };
    navigator.serviceWorker.addEventListener('controllerchange', onControllerChange);

    const watchInstalling = (reg: ServiceWorkerRegistration) => {
      if (reg.waiting && navigator.serviceWorker.controller) {
        if (!disposed) setUpdateAvailable(true);
      }
      reg.addEventListener('updatefound', () => {
        const sw = reg.installing;
        if (!sw) return;
        sw.addEventListener('statechange', () => {
          if (sw.state === 'installed' && navigator.serviceWorker.controller && !disposed) {
            setUpdateAvailable(true);
          }
        });
      });
    };

    navigator.serviceWorker
      .register('/sw.js', { scope: '/' })
      .then((reg) => {
        if (disposed) return;
        setRegistration(reg);
        watchInstalling(reg);
      })
      .catch(() => {
        /* graceful fallback when SW registration fails or is blocked */
      });

    return () => {
      disposed = true;
      navigator.serviceWorker.removeEventListener('controllerchange', onControllerChange);
    };
  }, [options?.forceEnable]);

  const applyUpdate = useCallback(() => {
    if (registration?.waiting) {
      updateApprovedRef.current = true;
      registration.waiting.postMessage({ type: 'SKIP_WAITING' });
    } else {
      window.location.reload();
    }
  }, [registration]);

  const dismissUpdate = useCallback(() => setUpdateAvailable(false), []);

  return { updateAvailable, applyUpdate, dismissUpdate };
}

export function useInstallPrompt() {
  const [deferred, setDeferred] = useState<BeforeInstallPromptEvent | null>(null);
  const [installed, setInstalled] = useState<boolean>(() =>
    typeof window !== 'undefined' ? isStandaloneMode() : false,
  );
  const [dismissed, setDismissed] = useState<boolean>(() =>
    typeof window !== 'undefined' ? wasRecentlyDismissed() : false,
  );
  const iosSafari = typeof window !== 'undefined' ? isIosSafari() : false;

  useEffect(() => {
    if (typeof window === 'undefined') return;
    const onPrompt = (e: Event) => {
      e.preventDefault();
      setDeferred(e as BeforeInstallPromptEvent);
    };
    const onInstalled = () => {
      setInstalled(true);
      setDeferred(null);
    };
    window.addEventListener('beforeinstallprompt', onPrompt);
    window.addEventListener('appinstalled', onInstalled);
    return () => {
      window.removeEventListener('beforeinstallprompt', onPrompt);
      window.removeEventListener('appinstalled', onInstalled);
    };
  }, []);

  const triggerInstall = useCallback(async (): Promise<'accepted' | 'dismissed' | 'manual'> => {
    if (!deferred) return 'manual';
    await deferred.prompt();
    const choice = await deferred.userChoice;
    setDeferred(null);
    if (choice.outcome === 'accepted') {
      setInstalled(true);
    } else {
      setDismissed(true);
      try {
        window.localStorage.setItem(DISMISS_KEY, String(Date.now()));
      } catch {
        /* ignore storage failures */
      }
    }
    return choice.outcome;
  }, [deferred]);

  const dismiss = useCallback(() => {
    setDismissed(true);
    try {
      window.localStorage.setItem(DISMISS_KEY, String(Date.now()));
    } catch {
      /* ignore storage failures */
    }
  }, []);

  return {
    canPrompt: deferred !== null && !installed,
    installed,
    dismissed,
    iosSafari,
    triggerInstall,
    dismiss,
  };
}

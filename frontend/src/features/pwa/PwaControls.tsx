import { useEffect, useRef } from 'react';
import { Download, RefreshCw, X } from 'lucide-react';
import type { useInstallPrompt } from './usePwa';

export function UpdateBanner({
  open,
  onReload,
  onDismiss,
}: {
  open: boolean;
  onReload: () => void;
  onDismiss: () => void;
}) {
  if (!open) return null;
  return (
    <div
      role="status"
      aria-live="polite"
      className="fixed right-3 bottom-20 left-3 z-50 mx-auto flex max-w-md items-center justify-between gap-3 rounded-xl border border-accent/50 bg-hero px-3.5 py-2.5 text-xs text-white shadow-xl lg:right-5 lg:bottom-5 lg:left-auto"
    >
      <div className="flex min-w-0 items-center gap-2">
        <RefreshCw className="h-4 w-4 shrink-0 text-lime" aria-hidden="true" />
        <span className="font-semibold">A new version of Krikbuzz is ready.</span>
      </div>
      <div className="flex shrink-0 items-center gap-1.5">
        <button
          type="button"
          onClick={onReload}
          className="rounded-lg bg-lime px-2.5 py-1 text-xs font-extrabold text-hero hover:brightness-95"
        >
          Reload
        </button>
        <button
          type="button"
          onClick={onDismiss}
          aria-label="Dismiss update notification"
          className="grid h-7 w-7 place-items-center rounded-lg text-hero-muted hover:text-white"
        >
          <X className="h-3.5 w-3.5" aria-hidden="true" />
        </button>
      </div>
    </div>
  );
}

export function InstallAppDialog({
  open,
  onClose,
  install,
}: {
  open: boolean;
  onClose: () => void;
  install: ReturnType<typeof useInstallPrompt>;
}) {
  const closeRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!open) return;
    closeRef.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  if (!open) return null;

  return (
    <div className="fixed inset-0 z-50 flex items-end justify-center p-0 sm:items-center sm:p-4">
      <button
        type="button"
        aria-label="Close install instructions"
        onClick={onClose}
        className="fixed inset-0 bg-black/50"
      />
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="install-app-title"
        className="relative z-10 w-full max-w-md rounded-t-2xl border border-line-strong bg-surface p-5 shadow-xl sm:rounded-2xl"
      >
        <div className="flex items-start justify-between gap-3">
          <div>
            <h2 id="install-app-title" className="text-base font-bold text-ink">
              Install Krikbuzz Live
            </h2>
            <p className="mt-0.5 text-xs text-muted">
              Open live scores like an app and view the last saved scorecard offline.
            </p>
          </div>
          <button
            ref={closeRef}
            type="button"
            onClick={onClose}
            aria-label="Close dialog"
            className="grid h-8 w-8 shrink-0 place-items-center rounded-lg border border-line text-ink-2 hover:text-ink"
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </button>
        </div>

        <div className="mt-4 space-y-3 text-xs leading-relaxed text-ink-2">
          {install.installed ? (
            <p className="rounded-xl border border-ok/40 bg-ok/10 p-3 font-semibold text-ok">
              Krikbuzz Live is already installed on this device.
            </p>
          ) : install.canPrompt ? (
            <>
              <p>
                Install Krikbuzz Live to your home screen or desktop for standalone viewing, fast
                app-shell loading, and offline access to the last saved public scorecard.
              </p>
              <button
                type="button"
                onClick={async () => {
                  const res = await install.triggerInstall();
                  if (res !== 'manual') onClose();
                }}
                className="inline-flex min-h-10 w-full items-center justify-center gap-2 rounded-xl bg-accent px-4 text-sm font-bold text-accent-ink hover:brightness-105"
              >
                <Download className="h-4 w-4" aria-hidden="true" />
                Install now
              </button>
            </>
          ) : install.iosSafari ? (
            <ol className="list-decimal space-y-1.5 rounded-xl border border-line bg-surface-2 p-3.5 pl-7">
              <li>
                Tap the <strong>Share</strong> icon in Safari’s toolbar.
              </li>
              <li>
                Scroll down and choose <strong>Add to Home Screen</strong>.
              </li>
              <li>
                Tap <strong>Add</strong> to launch Krikbuzz Live in standalone mode.
              </li>
            </ol>
          ) : (
            <div className="space-y-2 rounded-xl border border-line bg-surface-2 p-3.5">
              <p className="font-semibold text-ink">Manual installation</p>
              <p>
                In Chrome, Edge, or Chromium browsers, open the address bar install icon or browser
                menu and choose <strong>Install Krikbuzz Live</strong> /{' '}
                <strong>Add to Home screen</strong>.
              </p>
              <p className="text-[11px] text-muted">
                Note: Installation requires HTTPS (or localhost during local testing). Some desktop
                browsers such as Firefox do not offer native web-app installation prompts.
              </p>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

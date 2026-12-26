import { RefreshCw, X } from 'lucide-react';

/** Lightweight service-worker update banner kept separate from the lazy-loaded install dialog. */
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

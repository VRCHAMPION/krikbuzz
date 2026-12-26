import { X } from 'lucide-react';
import type { InAppToast } from './useNotifications';

/** Compact live wicket/event toast stack kept lightweight in the main bundle. */
export function NotificationToasts({
  toasts,
  onDismiss,
}: {
  toasts: InAppToast[];
  onDismiss: (id: string) => void;
}) {
  if (toasts.length === 0) return null;
  return (
    <div
      aria-live="polite"
      className="fixed top-16 right-3 z-50 flex w-[calc(100%-1.5rem)] max-w-sm flex-col gap-2 sm:right-5"
    >
      {toasts.map((t) => (
        <div
          key={t.id}
          role="status"
          className="flex items-start justify-between gap-2 rounded-xl border border-wicket/50 bg-hero px-3.5 py-2.5 text-xs text-white shadow-xl"
        >
          <div className="min-w-0">
            <p className="font-bold text-lime">{t.title}</p>
            <p className="mt-0.5 text-hero-muted">{t.body}</p>
          </div>
          <button
            type="button"
            onClick={() => onDismiss(t.id)}
            aria-label="Dismiss alert"
            className="grid h-6 w-6 shrink-0 place-items-center rounded text-hero-muted hover:text-white"
          >
            <X className="h-3.5 w-3.5" aria-hidden="true" />
          </button>
        </div>
      ))}
    </div>
  );
}

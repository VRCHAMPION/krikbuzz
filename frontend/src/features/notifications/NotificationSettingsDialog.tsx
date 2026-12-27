import { useEffect, useId, useRef, useState } from 'react';
import { Bell, BellOff, Trash2, X } from 'lucide-react';
import type { InAppToast, useNotifications } from './useNotifications';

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

function ToggleRow({
  label,
  desc,
  checked,
  disabled,
  onChange,
}: {
  label: string;
  desc: string;
  checked: boolean;
  disabled?: boolean;
  onChange: (next: boolean) => void;
}) {
  const id = useId();
  return (
    <div className="flex items-start justify-between gap-3 rounded-xl border border-line bg-surface-2 px-3 py-2.5 text-xs">
      <label htmlFor={id} className="min-w-0 cursor-pointer">
        <span className="block font-bold text-ink">{label}</span>
        <span className="block text-[11px] text-muted">{desc}</span>
      </label>
      <input
        id={id}
        type="checkbox"
        checked={checked}
        disabled={disabled}
        onChange={(e) => onChange(e.target.checked)}
        className="mt-0.5 h-4 w-4 shrink-0 accent-accent"
      />
    </div>
  );
}

export function NotificationSettingsDialog({
  open,
  onClose,
  controller,
  onClearOffline,
  offlineSavingDisabled = false,
  onResumeOffline,
}: {
  open: boolean;
  onClose: () => void;
  controller: ReturnType<typeof useNotifications>;
  onClearOffline: () => Promise<void>;
  offlineSavingDisabled?: boolean;
  onResumeOffline?: () => void;
}) {
  const closeBtnRef = useRef<HTMLButtonElement>(null);
  const [confirmClear, setConfirmClear] = useState(false);
  const {
    settings,
    permission,
    serverPushAvailable,
    pushSupported,
    busy,
    statusMsg,
    updateSettings,
    enableBrowserAlerts,
    toggleBackgroundPush,
  } = controller;

  useEffect(() => {
    if (!open) return;
    closeBtnRef.current?.focus();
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
        aria-label="Close notification settings"
        onClick={onClose}
        className="fixed inset-0 bg-black/55"
      />
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="notif-settings-title"
        className="relative z-10 max-h-[88vh] w-full max-w-md overflow-y-auto rounded-t-2xl border border-line-strong bg-surface p-4 shadow-xl sm:rounded-2xl sm:p-5"
      >
        <div className="flex items-start justify-between gap-3">
          <div className="flex items-center gap-2">
            {settings.prefs.quietMode ? (
              <BellOff className="h-4 w-4 text-muted" aria-hidden="true" />
            ) : (
              <Bell className="h-4 w-4 text-accent" aria-hidden="true" />
            )}
            <h2 id="notif-settings-title" className="text-base font-bold text-ink">
              Match Alerts &amp; Offline Data
            </h2>
          </div>
          <button
            ref={closeBtnRef}
            type="button"
            onClick={onClose}
            aria-label="Close notification settings dialog"
            className="grid h-8 w-8 shrink-0 place-items-center rounded-lg border border-line text-ink-2 hover:text-ink"
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </button>
        </div>

        <p className="mt-2 rounded-lg border border-warn/40 bg-warn/10 px-3 py-2 text-[11px] text-ink-2">
          Simulated T20 matches produce frequent wickets (roughly one every minute at live speed).
          All alerts start off by default.
        </p>

        <div className="mt-3 space-y-2">
          <ToggleRow
            label="In-app alerts"
            desc="Show concise wicket and match-event toasts while viewing Krikbuzz."
            checked={settings.inAppEnabled}
            onChange={(v) => void updateSettings({ inAppEnabled: v })}
          />

          <div className="rounded-xl border border-line bg-surface-2 p-3 text-xs">
            <div className="flex items-center justify-between gap-2">
              <div>
                <p className="font-bold text-ink">Browser alerts (active tab)</p>
                <p className="text-[11px] text-muted">
                  Permission: <strong className="capitalize text-ink-2">{permission}</strong>
                </p>
              </div>
              {settings.browserEnabled && permission === 'granted' ? (
                <button
                  type="button"
                  onClick={() => void updateSettings({ browserEnabled: false })}
                  className="rounded-lg border border-line-strong bg-surface px-2.5 py-1 font-bold text-ink hover:text-accent"
                >
                  Turn off
                </button>
              ) : (
                <button
                  type="button"
                  disabled={permission === 'unsupported' || permission === 'denied'}
                  onClick={() => void enableBrowserAlerts()}
                  className="rounded-lg bg-accent px-2.5 py-1 font-bold text-accent-ink disabled:cursor-not-allowed disabled:opacity-50"
                >
                  Enable
                </button>
              )}
            </div>
            {permission === 'denied' && (
              <p className="mt-1.5 text-[11px] text-bad">
                Alerts are blocked in your browser. Allow notifications in site settings to enable
                them.
              </p>
            )}
            {permission === 'unsupported' && (
              <p className="mt-1.5 text-[11px] text-muted">
                This browser does not support desktop/mobile Notification alerts.
              </p>
            )}
          </div>

          <div className="rounded-xl border border-line bg-surface-2 p-3 text-xs">
            <div className="flex items-center justify-between gap-2">
              <div>
                <p className="font-bold text-ink">Background Web Push</p>
                <p className="text-[11px] text-muted">
                  {serverPushAvailable
                    ? 'Receive alerts even when Krikbuzz is closed.'
                    : 'Background notifications are unavailable in this environment.'}
                </p>
              </div>
              <button
                type="button"
                disabled={
                  busy ||
                  (!settings.pushEnabled && (!serverPushAvailable || !pushSupported)) ||
                  permission === 'denied'
                }
                onClick={() => void toggleBackgroundPush(!settings.pushEnabled)}
                className={`rounded-lg px-2.5 py-1 font-bold disabled:cursor-not-allowed disabled:opacity-50 ${
                  settings.pushEnabled
                    ? 'border border-line-strong bg-surface text-ink'
                    : 'bg-accent text-accent-ink'
                }`}
              >
                {busy ? 'Saving…' : settings.pushEnabled ? 'Turn off' : 'Enable'}
              </button>
            </div>
            {!pushSupported && (
              <p className="mt-1.5 text-[11px] text-muted">
                Requires service worker + Push API (on iOS/iPadOS, add Krikbuzz to the Home Screen
                first).
              </p>
            )}
          </div>
        </div>

        <div className="mt-3 space-y-1.5 border-t border-line pt-3">
          <p className="text-[11px] font-bold tracking-wider text-muted uppercase">Event filters</p>
          <ToggleRow
            label="Wickets"
            desc="Dismissed batter, dismissal kind, and updated score."
            checked={settings.prefs.wickets}
            onChange={(v) => void updateSettings({ prefs: { ...settings.prefs, wickets: v } })}
          />
          <ToggleRow
            label="Player milestones"
            desc="Batter 50/100 and bowler 3-wicket/5-wicket spells."
            checked={settings.prefs.milestones}
            onChange={(v) => void updateSettings({ prefs: { ...settings.prefs, milestones: v } })}
          />
          <ToggleRow
            label="End of innings"
            desc="Summary score when innings 1 or 2 finishes."
            checked={settings.prefs.inningsEnd}
            onChange={(v) => void updateSettings({ prefs: { ...settings.prefs, inningsEnd: v } })}
          />
          <ToggleRow
            label="Match results"
            desc="Final outcome when a simulated match ends."
            checked={settings.prefs.matchResult}
            onChange={(v) => void updateSettings({ prefs: { ...settings.prefs, matchResult: v } })}
          />
          <ToggleRow
            label="New match alerts"
            desc="Notify when a new match cycle starts."
            checked={settings.prefs.newMatch}
            onChange={(v) => void updateSettings({ prefs: { ...settings.prefs, newMatch: v } })}
          />
          <ToggleRow
            label="Quiet mode"
            desc="Pause all notifications without deleting your settings."
            checked={settings.prefs.quietMode}
            onChange={(v) => void updateSettings({ prefs: { ...settings.prefs, quietMode: v } })}
          />
        </div>

        {statusMsg && (
          <p role="status" aria-live="polite" className="mt-2.5 text-xs font-semibold text-accent">
            {statusMsg}
          </p>
        )}

        <div className="mt-3 border-t border-line pt-3">
          {offlineSavingDisabled ? (
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-line-strong bg-surface-2 px-3 py-2 text-xs">
              <span className="font-semibold text-ink-2">
                Offline saving is paused for this match.
              </span>
              {onResumeOffline && (
                <button
                  type="button"
                  onClick={onResumeOffline}
                  className="rounded-lg bg-accent px-2.5 py-1 font-bold text-accent-ink hover:brightness-105"
                >
                  Resume offline saving
                </button>
              )}
            </div>
          ) : confirmClear ? (
            <div className="flex items-center justify-between gap-2 rounded-xl border border-bad/40 bg-bad/10 px-3 py-2 text-xs">
              <span className="font-semibold text-bad">Remove saved match data?</span>
              <div className="flex shrink-0 gap-1.5">
                <button
                  type="button"
                  onClick={() => setConfirmClear(false)}
                  className="rounded-lg border border-line-strong bg-surface px-2.5 py-1 font-semibold text-ink"
                >
                  Cancel
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setConfirmClear(false);
                    void onClearOffline();
                  }}
                  className="rounded-lg bg-bad px-2.5 py-1 font-bold text-white"
                >
                  Remove
                </button>
              </div>
            </div>
          ) : (
            <button
              type="button"
              onClick={() => setConfirmClear(true)}
              className="inline-flex min-h-9 w-full items-center justify-center gap-1.5 rounded-xl border border-line-strong bg-surface-2 px-3 text-xs font-bold text-ink-2 hover:border-bad/60 hover:text-bad"
            >
              <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
              Remove saved offline match data
            </button>
          )}
        </div>
      </div>
    </div>
  );
}

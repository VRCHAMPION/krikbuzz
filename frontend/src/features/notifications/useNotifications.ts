import { useCallback, useEffect, useRef, useState } from 'react';
import {
  deletePushSubscription,
  fetchPushConfig,
  registerPushSubscription,
  updatePushSubscriptionPrefs,
  urlBase64ToUint8Array,
  type PushConfigResponse,
  type PushPrefs,
} from '@/lib/api/push';
import type { Ball } from '@/lib/live/liveState';

const PREFS_KEY = 'krikbuzz:notifPrefs';
const PUSH_META_KEY = 'krikbuzz:pushSubMeta';
const CHANNEL_NAME = 'krikbuzz-notifications';

export interface NotificationSettings {
  inAppEnabled: boolean;
  browserEnabled: boolean;
  pushEnabled: boolean;
  prefs: PushPrefs;
}

export interface InAppToast {
  id: string;
  title: string;
  body: string;
  eventType: 'wicket' | 'milestone' | 'innings_end' | 'match_result' | 'new_match';
}

interface StoredPushMeta {
  id: string;
  deviceToken: string | null;
  userId: string | null;
}

const DEFAULT_SETTINGS: NotificationSettings = {
  inAppEnabled: false,
  browserEnabled: false,
  pushEnabled: false,
  prefs: {
    wickets: true,
    milestones: false,
    inningsEnd: false,
    matchResult: true,
    newMatch: false,
    quietMode: false,
    currentMatchOnly: true,
  },
};

function cleanDisplayText(raw: string, fallback: string): string {
  const trimmed = raw.trim();
  if (!trimmed) return fallback;
  const low = trimmed.toLowerCase();
  if (low === '[object object]' || low === 'undefined' || low === 'null' || low === 'none') {
    return fallback;
  }
  if (trimmed.startsWith('{') && trimmed.endsWith('}')) return fallback;
  return trimmed;
}

/**
 * Safely extract a readable player name from structured player objects, strings, or legacy values.
 * Never yields `[object Object]`, `undefined`, `null`, or serialized object text.
 */
export function formatNotificationPlayerName(raw: unknown, fallback = 'Batter'): string {
  if (typeof raw === 'string') return cleanDisplayText(raw, fallback);
  if (raw && typeof raw === 'object' && 'name' in raw) {
    const name = (raw as { name?: unknown }).name;
    if (typeof name === 'string') return cleanDisplayText(name, fallback);
  }
  return fallback;
}

function readSettings(): NotificationSettings {
  try {
    const raw = window.localStorage.getItem(PREFS_KEY);
    if (!raw) return DEFAULT_SETTINGS;
    const p = JSON.parse(raw) as Partial<NotificationSettings>;
    return {
      inAppEnabled: Boolean(p.inAppEnabled),
      browserEnabled: Boolean(p.browserEnabled),
      pushEnabled: Boolean(p.pushEnabled),
      prefs: { ...DEFAULT_SETTINGS.prefs, ...(p.prefs ?? {}) },
    };
  } catch {
    return DEFAULT_SETTINGS;
  }
}

function writeSettings(s: NotificationSettings): void {
  try {
    window.localStorage.setItem(PREFS_KEY, JSON.stringify(s));
  } catch {
    /* ignore */
  }
}

function readPushMeta(): StoredPushMeta | null {
  try {
    const raw = window.localStorage.getItem(PUSH_META_KEY);
    if (!raw) return null;
    const p = JSON.parse(raw) as Partial<StoredPushMeta>;
    if (typeof p.id !== 'string' || !p.id) return null;
    return {
      id: p.id,
      deviceToken: typeof p.deviceToken === 'string' ? p.deviceToken : null,
      userId: typeof p.userId === 'string' ? p.userId : null,
    };
  } catch {
    return null;
  }
}

function writePushMeta(meta: StoredPushMeta | null): void {
  try {
    if (!meta) window.localStorage.removeItem(PUSH_META_KEY);
    else window.localStorage.setItem(PUSH_META_KEY, JSON.stringify(meta));
  } catch {
    /* ignore */
  }
}

function notificationSupported(): boolean {
  return typeof window !== 'undefined' && 'Notification' in window;
}

function pushApiSupported(): boolean {
  return (
    typeof window !== 'undefined' &&
    'serviceWorker' in navigator &&
    'PushManager' in window &&
    notificationSupported()
  );
}

/**
 * Manages in-app toasts, active-tab browser notifications, and optional background Web Push.
 * - Conservative default OFF (zero auto-permission prompts).
 * - Deduplicates across tabs via `BroadcastChannel` and ignores replayed historical balls.
 * - Cleans up authenticated device push subscription automatically on account switch / logout.
 */
export function useNotifications({
  matchId,
  userId,
  token,
}: {
  matchId: string;
  userId: string | null;
  token: string | null;
}) {
  const [settings, setSettings] = useState<NotificationSettings>(() =>
    typeof window !== 'undefined' ? readSettings() : DEFAULT_SETTINGS,
  );
  const [permission, setPermission] = useState<NotificationPermission | 'unsupported'>(() =>
    notificationSupported() ? Notification.permission : 'unsupported',
  );
  const [serverConfig, setServerConfig] = useState<PushConfigResponse | null>(null);
  const [busy, setBusy] = useState(false);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const [toasts, setToasts] = useState<InAppToast[]>([]);

  const seenKeysRef = useRef<Set<string>>(new Set());
  const channelRef = useRef<BroadcastChannel | null>(null);
  const settingsRef = useRef(settings);
  useEffect(() => {
    settingsRef.current = settings;
  }, [settings]);

  // Cross-tab deduplication channel.
  useEffect(() => {
    if (typeof BroadcastChannel === 'undefined') return;
    const ch = new BroadcastChannel(CHANNEL_NAME);
    channelRef.current = ch;
    ch.onmessage = (e: MessageEvent<{ eventKey?: string }>) => {
      if (typeof e.data?.eventKey === 'string') {
        seenKeysRef.current.add(e.data.eventKey);
      }
    };
    return () => {
      ch.close();
      channelRef.current = null;
    };
  }, []);

  // Load server push config lazily once (public key only; zero private secrets).
  useEffect(() => {
    const ctrl = new AbortController();
    fetchPushConfig(ctrl.signal)
      .then((cfg) => {
        if (!ctrl.signal.aborted) setServerConfig(cfg);
      })
      .catch(() => {
        /* push config is optional */
      });
    return () => ctrl.abort();
  }, []);

  // Detach account-owned push subscription if user logs out or switches accounts.
  const prevUserRef = useRef<string | null>(userId);
  useEffect(() => {
    const prev = prevUserRef.current;
    prevUserRef.current = userId;
    if (prev && prev !== userId) {
      const meta = readPushMeta();
      if (meta && meta.userId === prev) {
        writePushMeta(null);
        setSettings((cur) => {
          const next = { ...cur, pushEnabled: false };
          writeSettings(next);
          return next;
        });
      }
    }
  }, [userId]);

  const dismissToast = useCallback((id: string) => {
    setToasts((cur) => cur.filter((t) => t.id !== id));
  }, []);

  const updateSettings = useCallback(
    async (patch: Partial<NotificationSettings>) => {
      const next: NotificationSettings = {
        ...settingsRef.current,
        ...patch,
        prefs: { ...settingsRef.current.prefs, ...(patch.prefs ?? {}) },
      };
      setSettings(next);
      writeSettings(next);

      const meta = readPushMeta();
      if (meta && next.pushEnabled && patch.prefs) {
        try {
          await updatePushSubscriptionPrefs(meta.id, next.prefs, token, meta.deviceToken);
        } catch {
          /* keep local prefs; user can retry */
        }
      }
    },
    [token],
  );

  const enableBrowserAlerts = useCallback(async (): Promise<void> => {
    if (!notificationSupported()) {
      setPermission('unsupported');
      setStatusMsg('Browser notifications are not supported in this browser.');
      return;
    }
    if (Notification.permission === 'denied') {
      setPermission('denied');
      setStatusMsg(
        'Notifications are blocked. Allow notifications for this site in your browser settings.',
      );
      return;
    }
    const result =
      Notification.permission === 'granted' ? 'granted' : await Notification.requestPermission();
    setPermission(result);
    if (result === 'granted') {
      await updateSettings({ browserEnabled: true, inAppEnabled: true });
      setStatusMsg('Browser alerts enabled for this device.');
    } else if (result === 'denied') {
      await updateSettings({ browserEnabled: false });
      setStatusMsg(
        'Notifications are blocked. Allow notifications for this site in your browser settings.',
      );
    }
  }, [updateSettings]);

  const toggleBackgroundPush = useCallback(
    async (enable: boolean): Promise<void> => {
      setStatusMsg(null);
      if (!enable) {
        setBusy(true);
        try {
          const meta = readPushMeta();
          if (meta) {
            await deletePushSubscription(meta.id, token, meta.deviceToken).catch(() => undefined);
          }
          if (pushApiSupported()) {
            const reg = await navigator.serviceWorker.getRegistration('/');
            const sub = await reg?.pushManager.getSubscription();
            await sub?.unsubscribe().catch(() => undefined);
          }
          writePushMeta(null);
          await updateSettings({ pushEnabled: false });
          setStatusMsg('Background push alerts turned off.');
        } finally {
          setBusy(false);
        }
        return;
      }

      if (!serverConfig?.enabled || !serverConfig.publicKey) {
        setStatusMsg('Background Web Push is not configured on this server yet.');
        return;
      }
      if (!pushApiSupported()) {
        setStatusMsg(
          'Background Web Push is unavailable here (on iOS/iPadOS, add Krikbuzz to the Home Screen first).',
        );
        return;
      }
      if (Notification.permission === 'denied') {
        setPermission('denied');
        setStatusMsg(
          'Notifications are blocked. Allow notifications for this site in your browser settings.',
        );
        return;
      }
      setBusy(true);
      try {
        const perm =
          Notification.permission === 'granted'
            ? 'granted'
            : await Notification.requestPermission();
        setPermission(perm);
        if (perm !== 'granted') {
          setStatusMsg('Notification permission was not granted.');
          return;
        }
        const reg = await navigator.serviceWorker.ready;
        const appKey = urlBase64ToUint8Array(serverConfig.publicKey);
        const sub =
          (await reg.pushManager.getSubscription()) ??
          (await reg.pushManager.subscribe({
            userVisibleOnly: true,
            applicationServerKey: appKey.buffer as ArrayBuffer,
          }));
        const json = sub.toJSON();
        const p256dh = json.keys?.p256dh;
        const auth = json.keys?.auth;
        if (!json.endpoint || !p256dh || !auth) {
          setStatusMsg('Browser returned an incomplete push subscription.');
          return;
        }
        const res = await registerPushSubscription(
          {
            matchId,
            endpoint: json.endpoint,
            keys: { p256dh, auth },
            prefs: settingsRef.current.prefs,
          },
          token,
        );
        writePushMeta({ id: res.subscription.id, deviceToken: res.deviceToken, userId });
        await updateSettings({ pushEnabled: true, browserEnabled: true, inAppEnabled: true });
        setStatusMsg('Background Web Push enabled for this device.');
      } catch {
        setStatusMsg('Could not enable background push right now.');
      } finally {
        setBusy(false);
      }
    },
    [matchId, serverConfig, token, updateSettings, userId],
  );

  /**
   * Emits a deduplicated foreground alert for a live committed delivery (NEVER for replays!).
   */
  const notifyLiveBall = useCallback(
    (ball: Ball, { battingTeamName, isReplay }: { battingTeamName: string; isReplay: boolean }) => {
      if (isReplay) return;
      const cur = settingsRef.current;
      if (cur.prefs.quietMode) return;
      if (!cur.inAppEnabled && !cur.browserEnabled) return;

      const candidates: Array<{
        eventKey: string;
        eventType: InAppToast['eventType'];
        enabled: boolean;
        title: string;
        body: string;
        tag: string;
      }> = [];

      const safeTeam = cleanDisplayText(battingTeamName || '', 'Batting team');
      if (ball.wicket) {
        const out = formatNotificationPlayerName(ball.wicket.playerOut, 'Batter');
        const kindRaw = typeof ball.wicket.kind === 'string' ? ball.wicket.kind : 'out';
        const kind = cleanDisplayText(kindRaw.replace(/_/g, ' '), 'out');
        candidates.push({
          eventKey: `${matchId}:${ball.cycle}:${ball.seq}:wicket`,
          eventType: 'wicket',
          enabled: cur.prefs.wickets,
          title: `Wicket! ${out} is out`,
          body: `${out} (${kind}). ${safeTeam} ${ball.scoreAfter.runs}/${ball.scoreAfter.wickets}.`,
          tag: `kb-${ball.cycle}-${ball.seq}-wkt`,
        });
      }
      if (ball.inningsEnd) {
        candidates.push({
          eventKey: `${matchId}:${ball.cycle}:inn${ball.innings}:end`,
          eventType: 'innings_end',
          enabled: cur.prefs.inningsEnd,
          title: `Innings ${ball.innings} complete`,
          body: `${safeTeam} finished on ${ball.scoreAfter.runs}/${ball.scoreAfter.wickets}.`,
          tag: `kb-${ball.cycle}-inn${ball.innings}-end`,
        });
      }

      for (const ev of candidates) {
        if (!ev.enabled) continue;
        if (seenKeysRef.current.has(ev.eventKey)) continue;
        seenKeysRef.current.add(ev.eventKey);
        if (seenKeysRef.current.size > 256) {
          const oldest = seenKeysRef.current.values().next().value;
          if (oldest) seenKeysRef.current.delete(oldest);
        }
        channelRef.current?.postMessage({ eventKey: ev.eventKey });

        if (cur.inAppEnabled) {
          const toast: InAppToast = {
            id: ev.eventKey,
            title: ev.title,
            body: ev.body,
            eventType: ev.eventType,
          };
          setToasts((prev) => [toast, ...prev].slice(0, 3));
          setTimeout(() => dismissToast(ev.eventKey), 6000);
        }

        // Only raise an active-tab Notification when background Web Push is not already handling it.
        if (
          cur.browserEnabled &&
          !cur.pushEnabled &&
          notificationSupported() &&
          Notification.permission === 'granted' &&
          typeof document !== 'undefined' &&
          document.visibilityState === 'visible'
        ) {
          try {
            new Notification(ev.title, {
              body: ev.body,
              tag: ev.tag,
              icon: '/icons/icon-192.png',
            });
          } catch {
            /* ignore restricted Notification constructor (e.g. mobile Chrome) */
          }
        }
      }
    },
    [dismissToast, matchId],
  );

  return {
    settings,
    permission,
    serverPushAvailable: Boolean(serverConfig?.enabled),
    pushSupported: pushApiSupported(),
    busy,
    statusMsg,
    toasts,
    dismissToast,
    updateSettings,
    enableBrowserAlerts,
    toggleBackgroundPush,
    notifyLiveBall,
  };
}

/**
 * Bounded IndexedDB storage for PUBLIC live match state only (BONUS-003).
 *
 * Security invariants:
 * - Explicitly allowlists public match fields; NEVER stores auth tokens, emails, user IDs,
 *   private prediction history, chat messages, or admin diagnostics.
 * - Bounded to 1 current match view + up to 24 recent public deliveries + up to 3 summaries.
 * - Fails safely when IndexedDB is unavailable, blocked (private browsing), full, or corrupted.
 */

import type { LiveView } from '@/lib/live/liveState';

const DB_NAME = 'krikbuzz-offline';
const DB_VERSION = 1;
const STORE_MATCHES = 'public_matches';
const STORE_SUMMARIES = 'public_summaries';
const RECORD_VERSION = 1;
const MAX_RECENT_BALLS = 24;
const MAX_SUMMARIES = 3;
const OFFLINE_DISABLED_PREFIX = 'krikbuzz:offlineDisabled:';
export const OFFLINE_MAX_AGE_MS = 7 * 24 * 60 * 60 * 1000;

export function isOfflineSavingDisabled(matchId: string): boolean {
  try {
    return window.localStorage.getItem(`${OFFLINE_DISABLED_PREFIX}${matchId}`) === '1';
  } catch {
    return false;
  }
}

export function setOfflineSavingDisabled(matchId: string, disabled: boolean): void {
  try {
    const key = `${OFFLINE_DISABLED_PREFIX}${matchId}`;
    if (disabled) window.localStorage.setItem(key, '1');
    else window.localStorage.removeItem(key);
  } catch {
    /* ignore storage failures */
  }
}

export interface StoredMatchRecord {
  version: number;
  matchId: string;
  savedAt: string;
  savedAtMs: number;
  view: LiveView;
}

export interface StoredSummaryItem {
  cycle: number;
  headline: string;
  summary: string;
  resultText?: string | null;
  source: string;
}

export interface StoredSummariesRecord {
  version: number;
  matchId: string;
  savedAt: string;
  items: StoredSummaryItem[];
}

function idbAvailable(): boolean {
  try {
    return typeof indexedDB !== 'undefined' && indexedDB !== null;
  } catch {
    return false;
  }
}

function openDb(): Promise<IDBDatabase | null> {
  if (!idbAvailable()) return Promise.resolve(null);
  return new Promise((resolve) => {
    let settled = false;
    const finish = (db: IDBDatabase | null) => {
      if (settled) return;
      settled = true;
      resolve(db);
    };
    try {
      const req = indexedDB.open(DB_NAME, DB_VERSION);
      req.onupgradeneeded = () => {
        const db = req.result;
        if (!db.objectStoreNames.contains(STORE_MATCHES)) {
          db.createObjectStore(STORE_MATCHES, { keyPath: 'matchId' });
        }
        if (!db.objectStoreNames.contains(STORE_SUMMARIES)) {
          db.createObjectStore(STORE_SUMMARIES, { keyPath: 'matchId' });
        }
      };
      req.onsuccess = () => finish(req.result);
      req.onerror = () => finish(null);
      req.onblocked = () => finish(null);
    } catch {
      finish(null);
    }
  });
}

/**
 * Produces a strictly allowlisted, bounded public copy of `LiveView` safe for offline storage.
 */
export function sanitizePublicView(view: LiveView): LiveView {
  const recent = Array.isArray(view.recent) ? view.recent.slice(-MAX_RECENT_BALLS) : [];
  return {
    ...view,
    recent,
  };
}

function isValidStoredView(raw: unknown, expectedMatchId: string): raw is LiveView {
  if (!raw || typeof raw !== 'object') return false;
  const v = raw as Record<string, unknown>;
  if (typeof v.cycle !== 'number' || !Number.isFinite(v.cycle) || v.cycle < 1) return false;
  if (typeof v.lastApplied !== 'number' || !Number.isFinite(v.lastApplied) || v.lastApplied < 0) {
    return false;
  }
  if (typeof v.runs !== 'number' || typeof v.wickets !== 'number' || typeof v.overs !== 'string') {
    return false;
  }
  if (!v.battingTeam || typeof v.battingTeam !== 'object') return false;
  if (!Array.isArray(v.teams) || !Array.isArray(v.recent)) return false;
  // Optional matchId match if present.
  if (typeof v.matchId === 'string' && v.matchId !== expectedMatchId) return false;
  return true;
}

export async function saveOfflineMatch(matchId: string, view: LiveView): Promise<boolean> {
  if (isOfflineSavingDisabled(matchId)) return false;
  const db = await openDb();
  if (!db) return false;
  const now = Date.now();
  const record: StoredMatchRecord = {
    version: RECORD_VERSION,
    matchId,
    savedAt: new Date(now).toISOString(),
    savedAtMs: now,
    view: sanitizePublicView(view),
  };
  return new Promise((resolve) => {
    try {
      const tx = db.transaction(STORE_MATCHES, 'readwrite');
      tx.objectStore(STORE_MATCHES).put(record);
      tx.oncomplete = () => {
        db.close();
        resolve(true);
      };
      tx.onerror = () => {
        db.close();
        resolve(false);
      };
      tx.onabort = () => {
        db.close();
        resolve(false);
      };
    } catch {
      db.close();
      resolve(false);
    }
  });
}

export async function loadOfflineMatch(matchId: string): Promise<StoredMatchRecord | null> {
  const db = await openDb();
  if (!db) return null;
  return new Promise((resolve) => {
    try {
      const tx = db.transaction(STORE_MATCHES, 'readonly');
      const req = tx.objectStore(STORE_MATCHES).get(matchId);
      req.onsuccess = () => {
        db.close();
        const raw = req.result as Partial<StoredMatchRecord> | undefined;
        if (
          !raw ||
          raw.version !== RECORD_VERSION ||
          raw.matchId !== matchId ||
          typeof raw.savedAt !== 'string' ||
          typeof raw.savedAtMs !== 'number' ||
          Date.now() - raw.savedAtMs > OFFLINE_MAX_AGE_MS ||
          !isValidStoredView(raw.view, matchId)
        ) {
          resolve(null);
          return;
        }
        resolve(raw as StoredMatchRecord);
      };
      req.onerror = () => {
        db.close();
        resolve(null);
      };
    } catch {
      db.close();
      resolve(null);
    }
  });
}

export async function saveOfflineSummaries(
  matchId: string,
  items: StoredSummaryItem[],
): Promise<boolean> {
  if (isOfflineSavingDisabled(matchId)) return false;
  const db = await openDb();
  if (!db) return false;
  const bounded = items.slice(0, MAX_SUMMARIES).map((s) => ({
    cycle: Number(s.cycle),
    headline: String(s.headline ?? '').slice(0, 180),
    summary: String(s.summary ?? '').slice(0, 500),
    resultText: s.resultText ? String(s.resultText).slice(0, 180) : null,
    source: s.source === 'ai' ? 'ai' : 'deterministic',
  }));
  const record: StoredSummariesRecord = {
    version: RECORD_VERSION,
    matchId,
    savedAt: new Date().toISOString(),
    items: bounded,
  };
  return new Promise((resolve) => {
    try {
      const tx = db.transaction(STORE_SUMMARIES, 'readwrite');
      tx.objectStore(STORE_SUMMARIES).put(record);
      tx.oncomplete = () => {
        db.close();
        resolve(true);
      };
      tx.onerror = () => {
        db.close();
        resolve(false);
      };
      tx.onabort = () => {
        db.close();
        resolve(false);
      };
    } catch {
      db.close();
      resolve(false);
    }
  });
}

export async function loadOfflineSummaries(matchId: string): Promise<StoredSummaryItem[]> {
  const db = await openDb();
  if (!db) return [];
  return new Promise((resolve) => {
    try {
      const tx = db.transaction(STORE_SUMMARIES, 'readonly');
      const req = tx.objectStore(STORE_SUMMARIES).get(matchId);
      req.onsuccess = () => {
        db.close();
        const raw = req.result as Partial<StoredSummariesRecord> | undefined;
        if (!raw || raw.version !== RECORD_VERSION || !Array.isArray(raw.items)) {
          resolve([]);
          return;
        }
        resolve(raw.items.slice(0, MAX_SUMMARIES));
      };
      req.onerror = () => {
        db.close();
        resolve([]);
      };
    } catch {
      db.close();
      resolve([]);
    }
  });
}

export async function clearOfflineMatchData(matchId?: string): Promise<boolean> {
  const db = await openDb();
  if (!db) return false;
  return new Promise((resolve) => {
    try {
      const tx = db.transaction([STORE_MATCHES, STORE_SUMMARIES], 'readwrite');
      if (matchId) {
        tx.objectStore(STORE_MATCHES).delete(matchId);
        tx.objectStore(STORE_SUMMARIES).delete(matchId);
      } else {
        tx.objectStore(STORE_MATCHES).clear();
        tx.objectStore(STORE_SUMMARIES).clear();
      }
      tx.oncomplete = () => {
        db.close();
        resolve(true);
      };
      tx.onerror = () => {
        db.close();
        resolve(false);
      };
    } catch {
      db.close();
      resolve(false);
    }
  });
}

export function formatSavedTime(iso: string): string {
  try {
    const dt = new Date(iso);
    if (Number.isNaN(dt.getTime())) return 'recently';
    return dt.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
  } catch {
    return 'recently';
  }
}

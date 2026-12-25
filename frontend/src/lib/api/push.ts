import { apiGet } from './client';

export interface PushPrefs {
  wickets: boolean;
  milestones: boolean;
  inningsEnd: boolean;
  matchResult: boolean;
  newMatch: boolean;
  quietMode: boolean;
  currentMatchOnly: boolean;
}

export interface PushConfigResponse {
  enabled: boolean;
  publicKey: string | null;
  defaults: PushPrefs;
}

export interface PushSubscriptionResponse {
  subscription: {
    id: string;
    matchId: string;
    prefs: PushPrefs;
    active: boolean;
    endpointRef: string;
  };
  deviceToken: string | null;
}

export async function fetchPushConfig(signal?: AbortSignal): Promise<PushConfigResponse> {
  return apiGet<PushConfigResponse>('/api/push/config', signal);
}

export async function registerPushSubscription(
  body: {
    matchId: string;
    endpoint: string;
    keys: { p256dh: string; auth: string };
    prefs: PushPrefs;
  },
  token: string | null,
): Promise<PushSubscriptionResponse> {
  const headers: Record<string, string> = { 'Content-Type': 'application/json' };
  if (token) headers.Authorization = `Bearer ${token}`;
  const res = await fetch('/api/push/subscriptions', {
    method: 'POST',
    headers,
    body: JSON.stringify(body),
  });
  if (!res.ok) throw new Error(`Push subscribe failed (${res.status})`);
  return (await res.json()) as PushSubscriptionResponse;
}

export async function updatePushSubscriptionPrefs(
  id: string,
  prefs: PushPrefs,
  token: string | null,
  deviceToken: string | null,
): Promise<void> {
  const headers: Record<string, string> = { 'Content-Type': 'application/json' };
  if (token) headers.Authorization = `Bearer ${token}`;
  if (deviceToken) headers['X-Push-Device-Token'] = deviceToken;
  const res = await fetch(`/api/push/subscriptions/${encodeURIComponent(id)}`, {
    method: 'PATCH',
    headers,
    body: JSON.stringify({ prefs }),
  });
  if (!res.ok) throw new Error(`Push prefs update failed (${res.status})`);
}

export async function deletePushSubscription(
  id: string,
  token: string | null,
  deviceToken: string | null,
): Promise<void> {
  const headers: Record<string, string> = {};
  if (token) headers.Authorization = `Bearer ${token}`;
  if (deviceToken) headers['X-Push-Device-Token'] = deviceToken;
  await fetch(`/api/push/subscriptions/${encodeURIComponent(id)}`, {
    method: 'DELETE',
    headers,
  });
}

export function urlBase64ToUint8Array(base64String: string): Uint8Array {
  const padding = '='.repeat((4 - (base64String.length % 4)) % 4);
  const base64 = (base64String + padding).replace(/-/g, '+').replace(/_/g, '/');
  const raw = window.atob(base64);
  const out = new Uint8Array(raw.length);
  for (let i = 0; i < raw.length; i += 1) out[i] = raw.charCodeAt(i);
  return out;
}

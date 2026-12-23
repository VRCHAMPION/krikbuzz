export const MAX_CHAT_CODE_POINTS = 280;

// Matches backend domain/chat/validation.py: disallow bidi overrides/isolates.
const BIDI_FORBIDDEN = new Set([
  '\u202a',
  '\u202b',
  '\u202c',
  '\u202d',
  '\u202e',
  '\u2066',
  '\u2067',
  '\u2068',
  '\u2069',
]);

/** Counts Unicode code points (matches Python `len(str)`), not UTF-16 code units. */
export function codePointLength(value: string): number {
  return [...value].length;
}

export function normalizeDraft(raw: string): string {
  return raw.normalize('NFC').trim();
}

export type DraftValidation =
  | { ok: true; normalized: string; length: number }
  | { ok: false; code: 'EMPTY_MESSAGE' | 'MESSAGE_TOO_LONG' | 'INVALID_MESSAGE'; message: string };

export function validateChatDraft(raw: string): DraftValidation {
  const normalized = normalizeDraft(raw);
  const length = codePointLength(normalized);
  if (length === 0) {
    return { ok: false, code: 'EMPTY_MESSAGE', message: 'Enter a message to post.' };
  }
  if (length > MAX_CHAT_CODE_POINTS) {
    return {
      ok: false,
      code: 'MESSAGE_TOO_LONG',
      message: `Messages must be ${MAX_CHAT_CODE_POINTS} characters or fewer.`,
    };
  }
  for (const ch of normalized) {
    const cp = ch.codePointAt(0) ?? 0;
    const isControl = cp <= 0x1f || (cp >= 0x7f && cp <= 0x9f);
    if (isControl || BIDI_FORBIDDEN.has(ch)) {
      return {
        ok: false,
        code: 'INVALID_MESSAGE',
        message: 'Line breaks and control characters are not allowed.',
      };
    }
  }
  return { ok: true, normalized, length };
}

export function initialsFor(name: string): string {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  const first = parts[0];
  if (!first) return '?';
  const last = parts[parts.length - 1] ?? first;
  if (parts.length === 1) return [...first].slice(0, 2).join('').toUpperCase();
  return `${[...first][0] ?? ''}${[...last][0] ?? ''}`.toUpperCase();
}

/** Accessible muted-saturated avatar backgrounds on dark surfaces (white text contrast >= 4.5). */
const AVATAR_PALETTE = [
  '#1d4ed8',
  '#0f766e',
  '#9333ea',
  '#b45309',
  '#be123c',
  '#0369a1',
  '#4d7c0f',
  '#6d28d9',
] as const;

export function avatarColorFor(userId: string): string {
  let hash = 0;
  for (let i = 0; i < userId.length; i += 1) {
    hash = (hash * 31 + userId.charCodeAt(i)) | 0;
  }
  return AVATAR_PALETTE[Math.abs(hash) % AVATAR_PALETTE.length] ?? AVATAR_PALETTE[0];
}

export function formatShortTime(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '';
  return date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
}

export function formatFullTimestamp(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleString();
}

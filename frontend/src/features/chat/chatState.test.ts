import { describe, expect, it } from 'vitest';
import type { ChatMessage } from '@/lib/api/chat';
import { avatarColorFor, codePointLength, initialsFor, validateChatDraft } from './chatRules';
import { MAX_RETAINED_MESSAGES, createChatState, hasCursorGap, mergeMessages } from './chatState';

function msg(
  id: string,
  cursor: number,
  text = `msg-${cursor}`,
  createdAt = '2026-12-23T12:00:00Z',
): ChatMessage {
  return {
    id,
    matchId: 'demo',
    cycle: 1,
    user: { id: 'u1', name: 'Priya' },
    text,
    createdAt,
    cursor,
  };
}

describe('chatRules', () => {
  it('counts Unicode code points rather than UTF-16 code units', () => {
    expect(codePointLength('🔥')).toBe(1);
    expect('🔥'.length).toBe(2);
    expect(codePointLength('🔥'.repeat(280))).toBe(280);
    expect(validateChatDraft('🔥'.repeat(280)).ok).toBe(true);
    const over = validateChatDraft('🔥'.repeat(281));
    expect(over.ok).toBe(false);
    if (!over.ok) expect(over.code).toBe('MESSAGE_TOO_LONG');
  });

  it('accepts Hindi, Hinglish, emojis, and NFC-normalizes decomposed text', () => {
    const res = validateChatDraft('  अरे भाई क्या छक्का! cafe\u0301 🏏  ');
    expect(res.ok).toBe(true);
    if (res.ok) {
      expect(res.normalized).toBe('अरे भाई क्या छक्का! café 🏏');
    }
  });

  it('rejects empty, whitespace-only, control chars, and bidi overrides', () => {
    expect(validateChatDraft('   ').ok).toBe(false);
    expect(validateChatDraft('hello\nworld').ok).toBe(false);
    expect(validateChatDraft('hello\u202eworld').ok).toBe(false);
    expect(validateChatDraft('hello\u2066world').ok).toBe(false);
  });

  it('computes deterministic initials and avatar colors', () => {
    expect(initialsFor('Priya Nair')).toBe('PN');
    expect(initialsFor('Asha')).toBe('AS');
    expect(initialsFor('  ')).toBe('?');
    expect(avatarColorFor('u1')).toBe(avatarColorFor('u1'));
  });
});

describe('chatState reconciliation', () => {
  it('deduplicates by string id and orders by approval cursor instead of id or timestamp', () => {
    let state = createChatState();
    // Message id "10" was approved AFTER "11" (slower moderation), so its cursor is 2.
    state = mergeMessages(
      state,
      [
        msg('11', 1, 'fast', '2026-12-23T12:00:02Z'),
        msg('10', 2, 'slow', '2026-12-23T12:00:01Z'),
        msg('11', 1, 'fast duplicate', '2026-12-23T12:00:02Z'),
      ],
      { isInitial: true, authoritativeCursor: 2 },
    ).state;

    expect(state.messages.map((m) => [m.id, m.cursor, m.text])).toEqual([
      ['11', 1, 'fast'],
      ['10', 2, 'slow'],
    ]);
    expect(state.safeCursor).toBe(2);
    expect(hasCursorGap(state)).toBe(false);
  });

  it('keeps safeCursor at 100 when cursor 103 arrives via WS until 101 and 102 are recovered', () => {
    let state = mergeMessages(createChatState(), [msg('100', 100)], {
      isInitial: true,
      authoritativeCursor: 100,
    }).state;
    expect(state.safeCursor).toBe(100);

    // Live frame jumps ahead: 101 and 102 are missing.
    state = mergeMessages(state, [msg('103', 103)]).state;
    expect(state.safeCursor).toBe(100);
    expect(state.highestObservedCursor).toBe(103);
    expect(hasCursorGap(state)).toBe(true);

    // Recover 101 and 102 from GET /chat?after=100.
    state = mergeMessages(state, [msg('101', 101), msg('102', 102)], {
      authoritativeCursor: 102,
    }).state;
    // Contiguous run now connects straight through 103!
    expect(state.safeCursor).toBe(103);
    expect(hasCursorGap(state)).toBe(false);
    expect(state.messages.map((m) => m.cursor)).toEqual([100, 101, 102, 103]);
  });

  it('merges POST and WebSocket arrival in either order with zero duplicates', () => {
    const base = mergeMessages(createChatState(), [msg('1', 1)], {
      isInitial: true,
      authoritativeCursor: 1,
    }).state;

    // WS first, POST second.
    const a1 = mergeMessages(base, [msg('2', 2, 'ws')]).state;
    const a2 = mergeMessages(a1, [msg('2', 2, 'post')]);
    expect(a2.addedCount).toBe(0);
    expect(a2.state.messages).toHaveLength(2);

    // POST first, WS second.
    const b1 = mergeMessages(base, [msg('3', 3, 'post')]).state;
    const b2 = mergeMessages(b1, [msg('3', 3, 'ws')]);
    expect(b2.addedCount).toBe(0);
    expect(b2.state.messages).toHaveLength(2);
  });

  it('bounds retained messages to MAX_RETAINED_MESSAGES during long sessions', () => {
    const batch = Array.from({ length: MAX_RETAINED_MESSAGES + 50 }, (_, i) =>
      msg(String(i + 1), i + 1),
    );
    const state = mergeMessages(createChatState(), batch, {
      isInitial: true,
      authoritativeCursor: batch.length,
    }).state;
    expect(state.messages).toHaveLength(MAX_RETAINED_MESSAGES);
    expect(state.messages[0]?.cursor).toBe(51);
    expect(state.messages[state.messages.length - 1]?.cursor).toBe(MAX_RETAINED_MESSAGES + 50);
  });
});

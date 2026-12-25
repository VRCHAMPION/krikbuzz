import { useRef, useState, type FormEvent, type KeyboardEvent } from 'react';
import { useAuthModal } from '@/features/auth/AuthModalContext';
import { MAX_CHAT_CODE_POINTS, codePointLength } from './chatRules';
import type { ChatNotice, SubmitOutcome } from './useFanChat';

interface ChatComposerProps {
  ownerKey: string;
  isAuthenticated: boolean;
  offline?: boolean;
  sending: boolean;
  cooldownSeconds: number;
  notice: ChatNotice | null;
  onDismissNotice: () => void;
  onSubmit: (text: string) => Promise<SubmitOutcome>;
}

export function ChatComposer({
  ownerKey,
  isAuthenticated,
  offline = false,
  sending,
  cooldownSeconds,
  notice,
  onDismissNotice,
  onSubmit,
}: ChatComposerProps) {
  // Draft is keyed by ownerKey so logout/account switch never leaks unsent text.
  const [draftState, setDraftState] = useState<{ owner: string; text: string }>({
    owner: ownerKey,
    text: '',
  });
  const { openAuthModal } = useAuthModal();
  const composingRef = useRef(false);
  const inputRef = useRef<HTMLInputElement>(null);

  const draft = draftState.owner === ownerKey ? draftState.text : '';
  const charCount = codePointLength(draft);
  const tooLong = charCount > MAX_CHAT_CODE_POINTS;
  const trimmedEmpty = draft.trim().length === 0;
  const rateLimited = cooldownSeconds > 0;
  const canSend =
    isAuthenticated && !offline && !sending && !rateLimited && !trimmedEmpty && !tooLong;

  async function handleSend() {
    if (!canSend) return;
    const submittedText = draft;
    const submittedOwner = ownerKey;
    const outcome = await onSubmit(submittedText);
    if (outcome.clearDraft) {
      // Only clear if the user hasn't typed newer text while the request was in flight.
      setDraftState((current) =>
        current.owner === submittedOwner && current.text === submittedText
          ? { owner: submittedOwner, text: '' }
          : current,
      );
    }
    inputRef.current?.focus();
  }

  function handleFormSubmit(event: FormEvent) {
    event.preventDefault();
    void handleSend();
  }

  function handleKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key === 'Enter' && !composingRef.current && !event.nativeEvent.isComposing) {
      event.preventDefault();
      void handleSend();
    }
  }

  function handleCompositionStart() {
    composingRef.current = true;
  }

  function handleCompositionEnd() {
    composingRef.current = false;
  }

  function focusSignIn() {
    const auth = document.getElementById('auth-panel');
    if (auth) {
      auth.scrollIntoView({ behavior: 'smooth', block: 'start' });
      const firstInput = auth.querySelector<HTMLElement>('input, button');
      firstInput?.focus({ preventScroll: true });
      return;
    }
    openAuthModal('login');
  }

  if (!isAuthenticated) {
    return (
      <div className="border-t border-line bg-surface px-4 py-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <p className="text-xs font-medium text-ink-2">Sign in to join the conversation.</p>
          <button
            type="button"
            onClick={focusSignIn}
            className="min-h-9 rounded-lg bg-accent px-3.5 text-xs font-bold text-accent-ink transition hover:brightness-105"
          >
            Sign in
          </button>
        </div>
      </div>
    );
  }

  const noticeClass =
    notice?.tone === 'bad'
      ? 'border-bad/40 bg-bad/10 text-bad'
      : notice?.tone === 'warn'
        ? 'border-warn/40 bg-warn/10 text-warn'
        : 'border-line bg-surface-2 text-ink-2';

  const statusText =
    notice?.code === 'RATE_LIMITED' && rateLimited
      ? `You're sending messages too quickly. Try again in ${cooldownSeconds}s.`
      : notice?.text;

  return (
    <div className="border-t border-line bg-surface p-3.5">
      {statusText && (
        <div
          role={notice?.tone === 'bad' ? 'alert' : 'status'}
          aria-live="polite"
          className={`mb-2 flex items-start justify-between gap-2 rounded-md border px-2.5 py-2 text-xs ${noticeClass}`}
        >
          <span>{statusText}</span>
          <button
            type="button"
            onClick={onDismissNotice}
            aria-label="Dismiss chat notice"
            className="shrink-0 underline"
          >
            Dismiss
          </button>
        </div>
      )}

      {offline && (
        <p role="status" className="mb-2 text-xs font-medium text-warn">
          Chat will be available when you’re back online. Your draft is kept here.
        </p>
      )}
      <form onSubmit={handleFormSubmit} className="flex items-center gap-2">
        <label htmlFor="fan-chat-input" className="sr-only">
          Chat message
        </label>
        <input
          ref={inputRef}
          id="fan-chat-input"
          type="text"
          value={draft}
          autoComplete="off"
          placeholder="Say something about the match…"
          disabled={sending}
          aria-invalid={tooLong}
          aria-describedby="fan-chat-counter"
          onCompositionStart={handleCompositionStart}
          onCompositionEnd={handleCompositionEnd}
          onKeyDown={handleKeyDown}
          onChange={(e) => {
            setDraftState({ owner: ownerKey, text: e.target.value });
            if (notice && notice.code !== 'RATE_LIMITED') onDismissNotice();
          }}
          className="min-h-10 min-w-0 flex-1 rounded-xl border border-line-strong bg-bg px-3.5 text-sm text-ink placeholder:text-muted focus:border-accent disabled:opacity-60"
        />
        <button
          type="submit"
          disabled={!canSend}
          className="min-h-10 shrink-0 rounded-xl bg-accent px-4 text-sm font-bold text-accent-ink transition hover:brightness-105 disabled:cursor-not-allowed disabled:opacity-45"
        >
          {sending ? 'Sending…' : rateLimited ? `Wait ${cooldownSeconds}s` : 'Send'}
        </button>
      </form>

      <div className="mt-1.5 flex items-center justify-between text-[11px] text-muted">
        <span>Be respectful · AI-moderated</span>
        <span
          id="fan-chat-counter"
          className={`tabular-nums ${tooLong ? 'font-semibold text-bad' : ''}`}
        >
          {charCount}/{MAX_CHAT_CODE_POINTS}
        </span>
      </div>
    </div>
  );
}

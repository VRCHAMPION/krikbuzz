import { memo } from 'react';
import type { ChatMessage } from '@/lib/api/chat';
import { avatarColorFor, formatFullTimestamp, formatShortTime, initialsFor } from './chatRules';

interface ChatMessageItemProps {
  message: ChatMessage;
  isOwn: boolean;
  /** True when the previous visible message came from the same author (tighter grouping). */
  grouped: boolean;
}

/** Renders a single approved chat message strictly as plain text (no HTML injection). */
export const ChatMessageItem = memo(function ChatMessageItem({
  message,
  isOwn,
  grouped,
}: ChatMessageItemProps) {
  const initials = initialsFor(message.user.name);
  const avatarBg = avatarColorFor(message.user.id);
  const shortTime = formatShortTime(message.createdAt);
  const fullTime = formatFullTimestamp(message.createdAt);

  return (
    <li
      data-message-id={message.id}
      className={`flex min-w-0 gap-2.5 px-3.5 ${grouped ? 'pt-0.5 pb-0.5' : 'pt-2.5 pb-0.5'}`}
    >
      <div className="w-8 shrink-0">
        {!grouped && (
          <span
            aria-hidden="true"
            style={{ backgroundColor: avatarBg }}
            className="flex h-8 w-8 items-center justify-center rounded-full text-[11px] font-extrabold text-white shadow-xs select-none"
          >
            {initials}
          </span>
        )}
      </div>

      <div className="min-w-0 flex-1">
        {!grouped && (
          <div className="mb-1 flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
            <span className="max-w-44 truncate text-xs font-bold text-ink">
              {message.user.name}
              {isOwn && <span className="ml-1 font-semibold text-accent">(You)</span>}
            </span>
            <time
              dateTime={message.createdAt}
              title={fullTime}
              aria-label={fullTime}
              className="text-[11px] text-muted tabular-nums"
            >
              {shortTime}
            </time>
          </div>
        )}
        <div
          className={`inline-block max-w-full rounded-2xl px-3.5 py-2 text-sm leading-snug break-words whitespace-pre-line ${
            isOwn
              ? 'rounded-tl-md bg-accent-soft text-ink border border-accent/20'
              : 'rounded-tl-md bg-surface text-ink border border-line'
          }`}
        >
          {message.text}
        </div>
      </div>
    </li>
  );
});

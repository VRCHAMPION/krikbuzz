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
      className={`flex min-w-0 gap-2.5 px-3 ${grouped ? 'pt-0.5 pb-1' : 'pt-2.5 pb-1'} ${
        isOwn ? 'bg-accent/5' : ''
      }`}
    >
      <div className="w-7 shrink-0">
        {!grouped && (
          <span
            aria-hidden="true"
            style={{ backgroundColor: avatarBg }}
            className="flex h-7 w-7 items-center justify-center rounded-full text-[11px] font-bold text-white select-none"
          >
            {initials}
          </span>
        )}
      </div>

      <div className="min-w-0 flex-1">
        {!grouped && (
          <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
            <span className="max-w-44 truncate text-xs font-semibold text-ink">
              {message.user.name}
              {isOwn && <span className="ml-1 font-normal text-accent">(You)</span>}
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
        <p className="mt-0.5 break-words whitespace-pre-line text-sm leading-snug text-ink/95">
          {message.text}
        </p>
      </div>
    </li>
  );
});

import type { ReactNode } from 'react';

export type ChipTone =
  'neutral' | 'accent' | 'live' | 'ok' | 'warn' | 'bad' | 'four' | 'six' | 'wicket';

const CHIP_TONES: Record<ChipTone, string> = {
  neutral: 'border-line bg-surface-2 text-ink-2',
  accent: 'border-accent/25 bg-accent-soft text-accent',
  live: 'border-lime/40 bg-lime/15 text-lime',
  ok: 'border-ok/30 bg-ok/10 text-ok',
  warn: 'border-warn/35 bg-warn/10 text-warn',
  bad: 'border-bad/35 bg-bad/10 text-bad',
  four: 'border-four/35 bg-four/10 text-four',
  six: 'border-six/35 bg-six/10 text-six',
  wicket: 'border-wicket/35 bg-wicket/10 text-wicket',
};

/** Compact semantic status badge reused across scoreboard, recaps, analytics, and lists. */
export function StatusChip({
  tone = 'neutral',
  className = '',
  children,
}: {
  tone?: ChipTone;
  className?: string;
  children: ReactNode;
}) {
  return (
    <span
      className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[10px] font-bold tracking-wide uppercase ${CHIP_TONES[tone]} ${className}`}
    >
      {children}
    </span>
  );
}

/** Consistent card header combining title, optional concise subtitle, and trailing action. */
export function SectionHeader({
  title,
  subtitle,
  action,
  titleId,
  className = '',
}: {
  title: string;
  subtitle?: string;
  action?: ReactNode;
  titleId?: string;
  className?: string;
}) {
  return (
    <div
      className={`flex flex-wrap items-center justify-between gap-2 border-b border-line bg-surface-2/85 px-4 py-2.5 ${className}`}
    >
      <div className="min-w-0">
        <h2 id={titleId} className="truncate text-sm font-bold tracking-tight text-ink">
          {title}
        </h2>
        {subtitle && <p className="text-[11px] font-medium text-muted">{subtitle}</p>}
      </div>
      {action && <div className="flex shrink-0 items-center gap-1.5">{action}</div>}
    </div>
  );
}

/** Dignified compact empty state that never leaves oversized dead vertical space. */
export function EmptyState({
  icon,
  title,
  body,
  action,
}: {
  icon?: ReactNode;
  title: string;
  body: string;
  action?: ReactNode;
}) {
  return (
    <div className="flex flex-col items-center px-4 py-6 text-center">
      {icon && <div className="mb-2">{icon}</div>}
      <p className="text-sm font-bold text-ink">{title}</p>
      <p className="mt-1 max-w-xs text-xs leading-relaxed text-muted">{body}</p>
      {action && <div className="mt-3">{action}</div>}
    </div>
  );
}

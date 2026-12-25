import { Radio, X } from 'lucide-react';
import type { CatchUpSummary } from '@/lib/live/catchUp';

/**
 * Dismissible "While you were away" reconnection catch-up banner.
 * Built deterministically from contiguous replayed WebSocket deliveries (zero AI calls).
 */
export function CatchUpBanner({
  summary,
  onDismiss,
  onViewMissed,
}: {
  summary: CatchUpSummary;
  onDismiss: () => void;
  onViewMissed?: () => void;
}) {
  return (
    <section
      aria-label="While you were away"
      role="status"
      aria-live="polite"
      className="kb-sheet-in ed-card overflow-hidden border-accent/35 bg-surface shadow-md"
    >
      <div className="flex items-start justify-between gap-3 border-b border-line bg-accent-soft/65 px-4 py-2.5">
        <div className="flex items-center gap-2">
          <span className="grid h-7 w-7 shrink-0 place-items-center rounded-lg bg-hero text-lime">
            <Radio className="h-3.5 w-3.5" aria-hidden="true" />
          </span>
          <div>
            <h2 className="text-sm font-bold tracking-tight text-ink">While you were away</h2>
            <p className="text-xs text-ink-2 tabular-nums">
              {summary.totalDeliveries} deliver{summary.totalDeliveries === 1 ? 'y' : 'ies'} caught
              up
              {summary.truncatedOlderEvents > 0
                ? ` (${summary.truncatedOlderEvents} older omitted)`
                : ''}
            </p>
          </div>
        </div>
        <button
          type="button"
          onClick={onDismiss}
          aria-label="Dismiss catch-up summary"
          className="grid h-8 w-8 shrink-0 place-items-center rounded-lg border border-line bg-surface text-ink-2 hover:text-ink"
        >
          <X className="h-4 w-4" aria-hidden="true" />
        </button>
      </div>

      <div className="space-y-2.5 px-4 py-3">
        {/* Per-innings blocks (never subtracts scores across unrelated innings or cycles) */}
        <div className="flex flex-wrap gap-2">
          {summary.inningsBlocks.map((block) => (
            <div
              key={`${block.innings}-${block.teamCode}`}
              className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-xl border border-line bg-surface-2 px-3 py-2 text-xs tabular-nums"
            >
              <span className="font-bold text-ink">
                {block.teamCode} Inn {block.innings}
              </span>
              {block.scoreFrom && (
                <span className="font-display text-base font-extrabold text-accent">
                  {block.scoreFrom} → {block.scoreTo}
                </span>
              )}
              {!block.scoreFrom && (
                <span className="font-display text-base font-extrabold text-accent">
                  {block.scoreTo}
                </span>
              )}
              <span className="text-ink-2">
                {block.runs} run{block.runs === 1 ? '' : 's'} · {block.wickets} wkt
              </span>
              {(block.fours > 0 || block.sixes > 0) && (
                <span className="text-muted">
                  {block.fours > 0 ? `${block.fours}×4 ` : ''}
                  {block.sixes > 0 ? `${block.sixes}×6` : ''}
                </span>
              )}
            </div>
          ))}
        </div>

        {summary.highlights.length > 0 && (
          <ul className="space-y-1 text-xs text-ink-2">
            {summary.highlights.map((h, i) => (
              <li key={i} className="flex items-start gap-2">
                <span
                  className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-accent"
                  aria-hidden="true"
                />
                <span>{h}</span>
              </li>
            ))}
          </ul>
        )}

        <div className="flex flex-wrap items-center gap-2 pt-0.5">
          {onViewMissed && summary.missedSeqs.length > 0 && (
            <button
              type="button"
              onClick={onViewMissed}
              className="rounded-lg bg-accent px-3 py-1.5 text-xs font-bold text-accent-ink transition hover:brightness-105"
            >
              View missed balls
            </button>
          )}
          <button
            type="button"
            onClick={onDismiss}
            className="rounded-lg border border-line-strong bg-surface px-3 py-1.5 text-xs font-semibold text-ink-2 hover:text-ink"
          >
            Dismiss
          </button>
        </div>
      </div>
    </section>
  );
}

import { useState } from 'react';
import type { RecentBall } from '@/lib/live/liveState';

export function tokenClass(ball: RecentBall): string {
  if (ball.wicket) return 'border-wicket bg-wicket/18 text-wicket';
  if (ball.boundaryKind === 6 || ball.text === '6') return 'border-six bg-six/18 text-six';
  if (ball.boundaryKind === 4 || ball.text === '4') return 'border-four bg-four/18 text-four';
  if (ball.extraType === 'wide' || ball.extraType === 'no_ball' || /wd|nb/i.test(ball.text)) {
    return 'border-predict/70 bg-predict/15 text-predict';
  }
  return 'border-line-strong bg-surface-2 text-ink';
}

function outcomeDescription(ball: RecentBall): string {
  if (ball.wicket) return `Wicket (${ball.text})`;
  if (ball.boundaryKind === 6 || ball.text === '6') return 'Six';
  if (ball.boundaryKind === 4 || ball.text === '4') return 'Four';
  if (ball.text === '•') return 'Dot ball';
  if (/wd/i.test(ball.text)) return `Wide (${ball.text})`;
  if (/nb/i.test(ball.text)) return `No-ball (${ball.text})`;
  return `${ball.text} run${ball.text === '1' ? '' : 's'}`;
}

/** Interactive recent-delivery timeline with clickable factual details and commentary. */
export function DeliveryTimeline({ recent }: { recent: RecentBall[] }) {
  const [selectedSeq, setSelectedSeq] = useState<number | null>(null);
  const selected = recent.find((b) => b.seq === selectedSeq) ?? null;

  return (
    <section aria-label="Recent delivery timeline" className="kb-card p-3.5 sm:p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-xs font-bold tracking-wider text-ink-2 uppercase">Recent deliveries</h2>
        <span className="text-[11px] text-muted">Tap a ball for details</span>
      </div>

      {recent.length === 0 ? (
        <p className="mt-2.5 text-xs text-muted">Waiting for the first delivery…</p>
      ) : (
        <ol aria-label="Recent deliveries" className="mt-3 flex flex-wrap items-center gap-2">
          {recent.map((ball) => {
            const isSelected = selectedSeq === ball.seq;
            return (
              <li key={ball.seq}>
                <button
                  type="button"
                  onClick={() => setSelectedSeq(isSelected ? null : ball.seq)}
                  aria-pressed={isSelected}
                  aria-label={`Ball ${ball.label}: ${outcomeDescription(ball)}`}
                  title={`Delivery ${ball.label}`}
                  className={`kb-ball-new grid h-9 min-w-9 place-items-center rounded-lg border px-1.5 text-xs font-bold tabular-nums transition ${tokenClass(ball)} ${
                    isSelected ? 'ring-2 ring-focus ring-offset-2 ring-offset-surface' : ''
                  }`}
                >
                  {ball.text}
                </button>
              </li>
            );
          })}
        </ol>
      )}

      {selected && (
        <div
          role="status"
          className="mt-3 rounded-lg border border-line-strong bg-surface-2 px-3 py-2.5 text-xs"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="font-semibold text-ink">
              Ball {selected.label} · {outcomeDescription(selected)}
              {selected.scoreAfterText ? ` · Score ${selected.scoreAfterText}` : ''}
            </p>
            <span className="text-[11px] text-muted">seq #{selected.seq}</span>
          </div>
          {selected.bowlerName && selected.batterName && (
            <p className="mt-0.5 text-ink-2">
              {selected.bowlerName} to {selected.batterName}
            </p>
          )}
          <p className="mt-1 text-ink">
            {selected.commentaryStatus === 'ready' && selected.commentary
              ? selected.commentary
              : selected.commentaryStatus === 'delayed'
                ? 'Commentary temporarily delayed.'
                : selected.commentaryStatus === 'unavailable'
                  ? 'AI commentary unavailable for this delivery.'
                  : 'Commentary pending…'}
          </p>
        </div>
      )}
    </section>
  );
}

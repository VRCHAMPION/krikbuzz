import type { RecentBall } from '@/lib/live/liveState';
import { tokenClass } from './DeliveryTimeline';

function overKeyOf(label: string): string {
  const parts = label.split('.');
  return parts[0] ?? '0';
}

/** Over-grouped ball-by-ball commentary feed with honest AI status labels. */
export function CommentaryFeed({ recent }: { recent: RecentBall[] }) {
  const ordered = recent.slice().reverse();

  // Group consecutively displayed balls by over label prefix (display over 1-based).
  const groups: Array<{ overLabel: string; balls: RecentBall[] }> = [];
  for (const ball of ordered) {
    const raw = overKeyOf(ball.label);
    const displayOver = String((Number(raw) || 0) + 1);
    const last = groups[groups.length - 1];
    if (last && last.overLabel === displayOver) {
      last.balls.push(ball);
    } else {
      groups.push({ overLabel: displayOver, balls: [ball] });
    }
  }

  return (
    <section aria-label="Ball-by-ball commentary" className="kb-card overflow-hidden">
      <div className="flex items-center justify-between gap-2 border-b border-line px-4 py-3">
        <h2 className="text-sm font-bold tracking-tight text-ink">Live Commentary</h2>
        <span className="text-[11px] font-medium text-muted">AI-grounded per ball</span>
      </div>

      {ordered.length === 0 ? (
        <p className="px-4 py-8 text-center text-xs text-muted">
          Commentary will appear once the first ball is bowled.
        </p>
      ) : (
        <div className="divide-y divide-line">
          {groups.map((group) => (
            <div key={group.overLabel}>
              <div className="flex items-center justify-between bg-surface-2/70 px-4 py-1.5 text-[11px] font-bold tracking-wider text-ink-2 uppercase">
                <span>Over {group.overLabel}</span>
                <span className="font-normal tracking-normal text-muted tabular-nums">
                  {group.balls.length} ball{group.balls.length === 1 ? '' : 's'} shown
                </span>
              </div>
              <ul aria-label="Delivery commentary" className="divide-y divide-line/50">
                {group.balls.map((item) => {
                  const isMajor = item.wicket || item.boundaryKind === 4 || item.boundaryKind === 6;
                  return (
                    <li
                      key={item.seq}
                      data-commentary-seq={item.seq}
                      className={`flex items-start gap-3 px-4 py-3 text-sm ${
                        item.wicket
                          ? 'bg-wicket/[0.05]'
                          : item.boundaryKind === 6
                            ? 'bg-six/[0.04]'
                            : item.boundaryKind === 4
                              ? 'bg-four/[0.04]'
                              : ''
                      }`}
                    >
                      <div className="flex w-10 shrink-0 flex-col items-center gap-1 pt-0.5">
                        <span className="text-[11px] font-semibold text-muted tabular-nums">
                          {item.label}
                        </span>
                        <span
                          className={`grid h-6 min-w-7 place-items-center rounded border px-1 text-[11px] font-bold tabular-nums ${tokenClass(item)}`}
                        >
                          {item.text}
                        </span>
                      </div>

                      <div className="min-w-0 flex-1">
                        {item.bowlerName && item.batterName && (
                          <p className="text-[11px] font-medium text-ink-2">
                            {item.bowlerName} to {item.batterName}
                            {item.scoreAfterText ? (
                              <span className="ml-1.5 text-muted tabular-nums">
                                · {item.scoreAfterText}
                              </span>
                            ) : null}
                          </p>
                        )}
                        <p
                          className={`mt-0.5 break-words leading-snug ${
                            isMajor ? 'font-medium text-ink' : 'text-ink/90'
                          }`}
                        >
                          {item.commentaryStatus === 'ready' && item.commentary ? (
                            item.commentary
                          ) : item.commentaryStatus === 'delayed' ? (
                            <span className="text-xs text-warn">
                              Commentary temporarily delayed.
                            </span>
                          ) : item.commentaryStatus === 'unavailable' ? (
                            <span className="text-xs text-muted">
                              AI commentary unavailable for this delivery.
                            </span>
                          ) : (
                            <span className="text-xs text-muted">Commentary pending…</span>
                          )}
                        </p>
                      </div>
                    </li>
                  );
                })}
              </ul>
            </div>
          ))}
        </div>
      )}
    </section>
  );
}

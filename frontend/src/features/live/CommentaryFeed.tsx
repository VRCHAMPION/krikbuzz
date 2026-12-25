import { useRef, useState } from 'react';
import { IconChevronUp } from '@/components/Icons';
import type { RecentBall } from '@/lib/live/liveState';
import { tokenClass } from './DeliveryTimeline';

function overNumberOf(ball: RecentBall): number {
  if (typeof ball.over === 'number' && ball.over >= 1) return ball.over;
  return (Number(ball.label.split('.')[0]) || 0) + 1;
}

/**
 * Editorial ball-by-ball commentary feed with over summary strips, distinct boundary/wicket
 * highlights, honest AI status badges, and a working "Back to live" jump control.
 */
export function CommentaryFeed({
  recent,
  compact = false,
}: {
  recent: RecentBall[];
  compact?: boolean;
}) {
  const ordered = recent.slice().reverse();
  const topRef = useRef<HTMLDivElement>(null);
  const scrollerRef = useRef<HTMLDivElement>(null);
  const [scrolledAway, setScrolledAway] = useState(false);

  const groups: Array<{
    overNo: number;
    balls: RecentBall[];
    runs: number;
    wickets: number;
    endScore?: string;
  }> = [];

  for (const ball of ordered) {
    const overNo = overNumberOf(ball);
    const last = groups[groups.length - 1];
    if (last && last.overNo === overNo) {
      last.balls.push(ball);
      last.runs += ball.totalRuns ?? 0;
      last.wickets += ball.wicket ? 1 : 0;
    } else {
      groups.push({
        overNo,
        balls: [ball],
        runs: ball.totalRuns ?? 0,
        wickets: ball.wicket ? 1 : 0,
        endScore: ball.scoreAfterText,
      });
    }
  }

  const backToLive = () => {
    if (scrollerRef.current) scrollerRef.current.scrollTo({ top: 0, behavior: 'smooth' });
    else topRef.current?.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    setScrolledAway(false);
  };

  return (
    <section aria-label="Ball-by-ball commentary" className="ed-card relative overflow-hidden">
      <div
        ref={topRef}
        className="flex items-center justify-between gap-2 border-b border-line px-4 py-3"
      >
        <div>
          <h2 className="text-sm font-bold tracking-tight text-ink">Live Commentary</h2>
          <p className="text-xs text-muted">Grounded in each committed delivery</p>
        </div>
        {scrolledAway && (
          <button
            type="button"
            onClick={backToLive}
            className="inline-flex items-center gap-1 rounded-full bg-accent px-3 py-1 text-xs font-bold text-accent-ink shadow-sm hover:brightness-105"
          >
            <IconChevronUp className="h-3.5 w-3.5" />
            Back to live
          </button>
        )}
      </div>

      {ordered.length === 0 ? (
        <p className="px-4 py-8 text-center text-sm text-muted">
          Commentary will appear once the first ball is bowled.
        </p>
      ) : (
        <div
          ref={scrollerRef}
          tabIndex={compact ? undefined : 0}
          role={compact ? undefined : 'region'}
          aria-label={compact ? undefined : 'Scrollable ball-by-ball commentary'}
          onScroll={(e) => setScrolledAway(e.currentTarget.scrollTop > 120)}
          className={
            compact
              ? ''
              : 'max-h-[680px] overflow-y-auto overscroll-contain focus-visible:outline-2 focus-visible:outline-focus'
          }
        >
          <div className="divide-y divide-line">
            {groups.map((group) => (
              <div key={group.overNo}>
                {/* Over summary separator */}
                <div className="flex flex-wrap items-center justify-between gap-2 bg-surface-2 px-4 py-2 text-xs">
                  <div className="flex items-center gap-2">
                    <span className="font-display text-sm font-extrabold tracking-wide text-ink uppercase">
                      Over {group.overNo}
                    </span>
                    <span className="text-ink-2 tabular-nums">
                      {group.runs} run{group.runs === 1 ? '' : 's'}
                      {group.wickets > 0
                        ? ` · ${group.wickets} wicket${group.wickets === 1 ? '' : 's'}`
                        : ''}
                    </span>
                  </div>
                  <div className="flex items-center gap-2">
                    <div className="hidden items-center gap-1 sm:flex" aria-hidden="true">
                      {group.balls
                        .slice()
                        .reverse()
                        .map((b) => (
                          <span
                            key={b.seq}
                            className={`grid h-5 min-w-5 place-items-center rounded-full border px-1 text-[9px] font-bold tabular-nums ${tokenClass(b)}`}
                          >
                            {b.text}
                          </span>
                        ))}
                    </div>
                    {group.endScore && (
                      <span className="font-bold text-ink tabular-nums">{group.endScore}</span>
                    )}
                  </div>
                </div>

                <ul aria-label="Delivery commentary" className="divide-y divide-line/60">
                  {group.balls.map((item) => {
                    const isSix = item.boundaryKind === 6 || item.text === '6';
                    const isFour = item.boundaryKind === 4 || item.text === '4';
                    const isWicket = item.wicket;

                    return (
                      <li
                        key={item.seq}
                        data-commentary-seq={item.seq}
                        className={`flex items-start gap-3 px-4 py-3 text-sm transition ${
                          isWicket
                            ? 'border-l-4 border-l-wicket bg-wicket/[0.06]'
                            : isSix
                              ? 'border-l-4 border-l-six bg-six/[0.05]'
                              : isFour
                                ? 'border-l-4 border-l-four bg-four/[0.05]'
                                : 'border-l-4 border-l-transparent'
                        }`}
                      >
                        <div className="flex w-10 shrink-0 flex-col items-center gap-1 pt-0.5">
                          <span className="text-[11px] font-semibold text-muted tabular-nums">
                            {item.label}
                          </span>
                          <span
                            className={`grid h-7 min-w-7 place-items-center rounded-full border px-1 text-[11px] font-extrabold tabular-nums ${tokenClass(item)}`}
                          >
                            {item.text}
                          </span>
                        </div>

                        <div className="min-w-0 flex-1">
                          <div className="flex flex-wrap items-center justify-between gap-1">
                            {item.bowlerName && item.batterName ? (
                              <p className="text-xs font-semibold text-ink-2">
                                {item.bowlerName} to {item.batterName}
                              </p>
                            ) : (
                              <span />
                            )}
                            {item.scoreAfterText && (
                              <span className="text-xs font-semibold text-muted tabular-nums">
                                {item.scoreAfterText}
                              </span>
                            )}
                          </div>

                          {(isWicket || isSix || isFour) && (
                            <p
                              className={`mt-0.5 text-[11px] font-extrabold tracking-wider uppercase ${
                                isWicket ? 'text-wicket' : isSix ? 'text-six' : 'text-four'
                              }`}
                            >
                              {isWicket
                                ? `Wicket${item.wicketText ? ` · ${item.wicketText}` : ''}`
                                : isSix
                                  ? 'Maximum · Six!'
                                  : 'Boundary · Four!'}
                            </p>
                          )}

                          <p
                            className={`mt-0.5 break-words leading-snug ${
                              isWicket || isSix || isFour ? 'font-medium text-ink' : 'text-ink-2'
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
        </div>
      )}
    </section>
  );
}

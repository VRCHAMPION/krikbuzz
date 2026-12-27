import { useEffect, useRef, useState } from 'react';
import { ChevronLeft } from 'lucide-react';
import { IconChevronRight } from '@/components/Icons';
import type { OverByOverPoint, RecentBall } from '@/lib/live/liveState';
import { resolveCommentaryDisplay } from './factualCommentary';

export function tokenClass(ball: RecentBall): string {
  if (ball.wicket) return 'border-wicket bg-wicket text-white';
  if (ball.boundaryKind === 6 || ball.text === '6') return 'border-six bg-six text-white';
  if (ball.boundaryKind === 4 || ball.text === '4') return 'border-four bg-four text-white';
  if (ball.extraType === 'wide' || ball.extraType === 'no_ball' || /wd|nb/i.test(ball.text)) {
    return 'border-predict/70 bg-predict-bg text-predict';
  }
  if (ball.extraType === 'bye' || ball.extraType === 'leg_bye') {
    return 'border-line-strong bg-surface-2 text-ink';
  }
  if (ball.text === '•') return 'border-line bg-surface-2 text-muted';
  return 'border-line-strong bg-surface text-ink';
}

function outcomeDescription(ball: RecentBall): string {
  if (ball.wicket) return ball.wicketText ? `Wicket (${ball.wicketText})` : 'Wicket';
  if (ball.boundaryKind === 6 || ball.text === '6') return 'Six';
  if (ball.boundaryKind === 4 || ball.text === '4') return 'Four';
  if (ball.text === '•') return 'Dot ball';
  if (/wd/i.test(ball.text)) return `Wide (${ball.text})`;
  if (/nb/i.test(ball.text)) return `No-ball (${ball.text})`;
  if (/lb/i.test(ball.text)) return `Leg-bye (${ball.text})`;
  if (/b$/i.test(ball.text)) return `Bye (${ball.text})`;
  return `${ball.text} run${ball.text === '1' ? '' : 's'}`;
}

export interface OverGroup {
  overNo: number;
  innings: number | undefined;
  balls: RecentBall[];
  runs: number;
  wickets: number;
  legalCount: number;
  /** True when the authoritative over total comes from overByOver (not a partial 12-ball window). */
  isAuthoritativeTotal: boolean;
  complete: boolean;
}

export function groupBallsByOver(
  recent: RecentBall[],
  overByOver?: OverByOverPoint[],
  activeInnings?: number,
): OverGroup[] {
  const groups: OverGroup[] = [];
  for (const ball of recent) {
    const overNo =
      typeof ball.over === 'number' && ball.over >= 1
        ? ball.over
        : (Number(ball.label.split('.')[0]) || 0) + 1;
    const isLegal = ball.isLegal ?? (ball.extraType !== 'wide' && ball.extraType !== 'no_ball');
    const last = groups[groups.length - 1];
    if (last && last.overNo === overNo && last.innings === ball.innings) {
      last.balls.push(ball);
      last.runs += ball.totalRuns ?? 0;
      last.wickets += ball.wicket ? 1 : 0;
      last.legalCount += isLegal ? 1 : 0;
    } else {
      groups.push({
        overNo,
        innings: ball.innings,
        balls: [ball],
        runs: ball.totalRuns ?? 0,
        wickets: ball.wicket ? 1 : 0,
        legalCount: isLegal ? 1 : 0,
        isAuthoritativeTotal: false,
        complete: false,
      });
    }
  }

  // Override partial recent-window sums with authoritative backend overByOver aggregates!
  if (overByOver && overByOver.length > 0) {
    const byOver = new Map(overByOver.map((o) => [o.over, o]));
    for (const g of groups) {
      const sameInnings =
        activeInnings === undefined || g.innings === undefined || g.innings === activeInnings;
      const auth = sameInnings ? byOver.get(g.overNo) : undefined;
      if (auth) {
        g.runs = auth.runs;
        g.wickets = auth.wickets;
        g.legalCount = auth.legalBalls;
        g.complete = auth.complete;
        g.isAuthoritativeTotal = true;
      }
    }
  } else {
    for (const g of groups) {
      g.complete = g.legalCount >= 6;
    }
  }

  return groups;
}

/**
 * Over-grouped delivery timeline that automatically keeps the newest live over visible on mobile
 * without hijacking scroll if the fan intentionally browses older deliveries.
 */
export function DeliveryTimeline({
  recent,
  overByOver,
  activeInnings,
}: {
  recent: RecentBall[];
  overByOver?: OverByOverPoint[];
  activeInnings?: number;
}) {
  const [selectedSeq, setSelectedSeq] = useState<number | null>(null);
  const [followingLive, setFollowingLive] = useState(true);
  const [canScrollLeft, setCanScrollLeft] = useState(false);
  const scrollerRef = useRef<HTMLDivElement>(null);
  const inningsRecent =
    activeInnings !== undefined && recent.some((b) => b.innings === activeInnings)
      ? recent.filter((b) => b.innings === activeInnings)
      : recent;
  const latestSeq = inningsRecent[inningsRecent.length - 1]?.seq ?? 0;

  const selected = inningsRecent.find((b) => b.seq === selectedSeq) ?? null;
  const groups = groupBallsByOver(inningsRecent, overByOver, activeInnings);

  const syncScrollFlags = (el: HTMLDivElement) => {
    const distanceFromRight = el.scrollWidth - el.scrollLeft - el.clientWidth;
    setFollowingLive(distanceFromRight <= 24);
    setCanScrollLeft(el.scrollLeft > 8);
  };

  // Pin horizontal scroll to the latest over whenever following live (initial load, new balls, reconnect).
  useEffect(() => {
    const el = scrollerRef.current;
    if (!el || !followingLive) return;
    el.scrollLeft = el.scrollWidth;
    setCanScrollLeft(el.scrollLeft > 8);
  }, [latestSeq, groups.length, followingLive]);

  const handleScroll = () => {
    const el = scrollerRef.current;
    if (!el) return;
    syncScrollFlags(el);
  };

  const scrollByAmount = (delta: number) => {
    const el = scrollerRef.current;
    if (!el) return;
    el.scrollBy({ left: delta, behavior: 'smooth' });
  };

  const jumpToLive = () => {
    const el = scrollerRef.current;
    setFollowingLive(true);
    if (el) {
      el.scrollTo({ left: el.scrollWidth, behavior: 'smooth' });
    }
  };

  return (
    <section aria-label="Recent delivery timeline" className="ed-card p-3.5 sm:p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <h2 className="text-sm font-bold tracking-tight text-ink">Over-by-over timeline</h2>
          {groups.length > 1 && (
            <div
              className="inline-flex items-center gap-0.5 sm:hidden"
              aria-hidden={!canScrollLeft && followingLive}
            >
              <button
                type="button"
                disabled={!canScrollLeft}
                onClick={() => scrollByAmount(-210)}
                aria-label="Scroll to earlier overs"
                className="grid h-6 w-6 place-items-center rounded-md border border-line bg-surface-2 text-ink-2 disabled:opacity-35"
              >
                <ChevronLeft className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
              <button
                type="button"
                disabled={followingLive}
                onClick={() => scrollByAmount(210)}
                aria-label="Scroll to later overs"
                className="grid h-6 w-6 place-items-center rounded-md border border-line bg-surface-2 text-ink-2 disabled:opacity-35"
              >
                <IconChevronRight className="h-3.5 w-3.5" />
              </button>
            </div>
          )}
        </div>
        {!followingLive ? (
          <button
            type="button"
            onClick={jumpToLive}
            className="inline-flex items-center gap-1 rounded-full bg-accent px-2.5 py-1 text-[11px] font-bold text-accent-ink transition hover:brightness-105"
          >
            Back to live
            <IconChevronRight className="h-3 w-3" />
          </button>
        ) : (
          <span className="text-xs text-muted">Tap any ball for details</span>
        )}
      </div>

      {recent.length === 0 ? (
        <p className="mt-3 text-xs text-muted">Waiting for the first delivery…</p>
      ) : (
        <div className="relative mt-3">
          {canScrollLeft && (
            <div
              aria-hidden="true"
              className="pointer-events-none absolute inset-y-0 left-0 z-10 w-6 bg-gradient-to-r from-surface to-transparent"
            />
          )}
          {!followingLive && (
            <div
              aria-hidden="true"
              className="pointer-events-none absolute inset-y-0 right-0 z-10 w-6 bg-gradient-to-l from-surface to-transparent"
            />
          )}
          <div
            ref={scrollerRef}
            onScroll={handleScroll}
            // Keyboard focusable scrollable container for WCAG 2.2 AA scrollable-region-focusable
            // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex
            tabIndex={0}
            role="region"
            aria-label="Recent deliveries grouped by over"
            className="no-scrollbar flex snap-x snap-mandatory gap-2.5 overflow-x-auto pb-1 focus-visible:outline-2 focus-visible:outline-focus"
          >
            {groups.map((group, groupIdx) => {
              const isLatestLive = groupIdx === groups.length - 1 && !group.complete;
              const isPartialOlder =
                groupIdx === 0 &&
                !group.complete &&
                !group.isAuthoritativeTotal &&
                groups.length > 1;

              return (
                <div
                  key={`${group.innings ?? 'x'}-${group.overNo}`}
                  className={`flex shrink-0 snap-end flex-col gap-2 rounded-xl border px-3 py-2.5 ${
                    isLatestLive ? 'border-accent/45 bg-accent-soft/45' : 'border-line bg-surface-2'
                  }`}
                >
                  <div className="flex items-center justify-between gap-3 text-[11px] font-bold tracking-wider uppercase">
                    <span className="text-ink">Over {group.overNo}</span>
                    <span className="font-semibold tracking-normal text-muted normal-case tabular-nums">
                      {isPartialOlder
                        ? `${group.balls.length} shown`
                        : `${group.runs} run${group.runs === 1 ? '' : 's'}${
                            group.wickets > 0 ? ` · ${group.wickets} wkt` : ''
                          }${isLatestLive ? ' · live' : ''}`}
                    </span>
                  </div>

                  <ol
                    aria-label={`Over ${group.overNo} deliveries`}
                    className="flex items-center gap-1.5"
                  >
                    {group.balls.map((ball) => {
                      const isSelected = selectedSeq === ball.seq;
                      const isExtra =
                        ball.extraType === 'wide' ||
                        ball.extraType === 'no_ball' ||
                        /wd|nb/i.test(ball.text);
                      return (
                        <li key={ball.seq}>
                          <button
                            type="button"
                            onClick={() => setSelectedSeq(isSelected ? null : ball.seq)}
                            aria-pressed={isSelected}
                            aria-label={
                              ball.text === '•'
                                ? `Dot ball (•), ball ${ball.label}`
                                : `${ball.text}, ball ${ball.label}: ${outcomeDescription(ball)}`
                            }
                            title={`Delivery ${ball.label}`}
                            className={`kb-ball-new grid h-8 place-items-center rounded-full border text-[11px] font-extrabold tabular-nums transition ${
                              isExtra ? 'min-w-9 px-1.5' : 'w-8'
                            } ${tokenClass(ball)} ${
                              isSelected
                                ? 'ring-2 ring-focus ring-offset-2 ring-offset-surface-2'
                                : 'hover:brightness-95'
                            }`}
                          >
                            {ball.text}
                          </button>
                        </li>
                      );
                    })}
                  </ol>
                </div>
              );
            })}
          </div>
        </div>
      )}

      {selected && (
        <div
          role="status"
          className="mt-3 rounded-xl border border-line-strong bg-surface-2 px-3.5 py-3 text-xs"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="font-bold text-ink">
              Ball {selected.label} · {outcomeDescription(selected)}
              {selected.scoreAfterText ? (
                <span className="ml-1.5 font-semibold text-ink-2 tabular-nums">
                  · Score {selected.scoreAfterText}
                </span>
              ) : null}
            </p>
            <button
              type="button"
              onClick={() => setSelectedSeq(null)}
              className="text-[11px] font-semibold text-accent hover:underline"
            >
              Close
            </button>
          </div>
          {selected.bowlerName && selected.batterName && (
            <p className="mt-0.5 text-ink-2">
              {selected.bowlerName} to {selected.batterName}
            </p>
          )}
          <p className="mt-1.5 text-sm leading-snug text-ink">
            {(() => {
              const resolved = resolveCommentaryDisplay(selected);
              return (
                <>
                  <span>{resolved.text}</span>
                  {resolved.note && (
                    <span className="ml-2 inline-block align-middle rounded border border-line bg-surface px-1.5 py-px text-[10px] font-semibold text-muted">
                      {resolved.note}
                    </span>
                  )}
                </>
              );
            })()}
          </p>
        </div>
      )}
    </section>
  );
}

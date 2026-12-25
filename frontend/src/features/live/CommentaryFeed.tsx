import { useRef, useState } from 'react';
import { ChevronRight } from 'lucide-react';
import { IconChevronUp } from '@/components/Icons';
import type { OverByOverPoint, RecentBall } from '@/lib/live/liveState';
import { tokenClass } from './DeliveryTimeline';

export type CommentaryFilter = 'all' | 'wickets' | 'fours' | 'sixes' | 'extras';

const FILTERS: ReadonlyArray<{ id: CommentaryFilter; label: string }> = [
  { id: 'all', label: 'All' },
  { id: 'wickets', label: 'Wickets' },
  { id: 'fours', label: 'Fours' },
  { id: 'sixes', label: 'Sixes' },
  { id: 'extras', label: 'Extras' },
];

function overNumberOf(ball: RecentBall): number {
  if (typeof ball.over === 'number' && ball.over >= 1) return ball.over;
  return (Number(ball.label.split('.')[0]) || 0) + 1;
}

export function matchesCommentaryFilter(ball: RecentBall, filter: CommentaryFilter): boolean {
  switch (filter) {
    case 'wickets':
      return ball.wicket;
    case 'fours':
      return ball.boundaryKind === 4 || ball.text === '4';
    case 'sixes':
      return ball.boundaryKind === 6 || ball.text === '6';
    case 'extras':
      return Boolean(ball.extraType && ball.extraType !== 'none');
    default:
      return true;
  }
}

/**
 * Editorial ball-by-ball commentary feed with working filters, over selector,
 * authoritative overByOver summaries, and a "Back to live" control.
 */
export function CommentaryFeed({
  recent,
  overByOver,
  activeInnings,
  compact = false,
  previewCount,
  onViewAll,
  highlightSeqs,
  onClearHighlight,
}: {
  recent: RecentBall[];
  overByOver?: OverByOverPoint[];
  activeInnings?: number;
  compact?: boolean;
  /** When set (e.g. Overview), limits displayed deliveries and hides filter chrome for a sleek preview. */
  previewCount?: number;
  onViewAll?: () => void;
  highlightSeqs?: number[];
  onClearHighlight?: () => void;
}) {
  const [filter, setFilter] = useState<CommentaryFilter>('all');
  const [selectedOver, setSelectedOver] = useState<string>('all');
  const topRef = useRef<HTMLDivElement>(null);
  const scrollerRef = useRef<HTMLDivElement>(null);
  const [scrolledAway, setScrolledAway] = useState(false);

  const isPreview = typeof previewCount === 'number' && previewCount > 0;
  const highlightSet =
    !isPreview && highlightSeqs && highlightSeqs.length > 0 ? new Set(highlightSeqs) : null;
  const orderedAll = isPreview
    ? recent.slice().reverse().slice(0, previewCount)
    : recent.slice().reverse();
  const availableOvers = Array.from(new Set(orderedAll.map((b) => overNumberOf(b)))).sort(
    (a, b) => b - a,
  );
  const activeOverFilter =
    selectedOver === 'all' || availableOvers.includes(Number(selectedOver)) ? selectedOver : 'all';

  const filtered = isPreview
    ? orderedAll
    : orderedAll.filter((ball) => {
        if (!matchesCommentaryFilter(ball, filter)) return false;
        if (activeOverFilter !== 'all' && overNumberOf(ball) !== Number(activeOverFilter))
          return false;
        if (highlightSet && !highlightSet.has(ball.seq)) return false;
        return true;
      });

  const authByOver = new Map((overByOver ?? []).map((o) => [o.over, o]));

  const groups: Array<{
    overNo: number;
    innings: number | undefined;
    balls: RecentBall[];
    runs: number;
    wickets: number;
    isAuthoritative: boolean;
    endScore?: string;
  }> = [];

  for (const ball of filtered) {
    const overNo = overNumberOf(ball);
    const last = groups[groups.length - 1];
    if (last && last.overNo === overNo && last.innings === ball.innings) {
      last.balls.push(ball);
      if (!last.isAuthoritative) {
        last.runs += ball.totalRuns ?? 0;
        last.wickets += ball.wicket ? 1 : 0;
      }
    } else {
      const sameInnings =
        activeInnings === undefined || ball.innings === undefined || ball.innings === activeInnings;
      const auth = sameInnings ? authByOver.get(overNo) : undefined;
      groups.push({
        overNo,
        innings: ball.innings,
        balls: [ball],
        runs: auth ? auth.runs : (ball.totalRuns ?? 0),
        wickets: auth ? auth.wickets : ball.wicket ? 1 : 0,
        isAuthoritative: Boolean(auth),
        endScore: ball.scoreAfterText,
      });
    }
  }

  const backToLive = () => {
    setFilter('all');
    setSelectedOver('all');
    onClearHighlight?.();
    if (scrollerRef.current) scrollerRef.current.scrollTo({ top: 0, behavior: 'smooth' });
    else topRef.current?.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    setScrolledAway(false);
  };

  const isFiltered = filter !== 'all' || activeOverFilter !== 'all' || highlightSet !== null;

  return (
    <section aria-label="Ball-by-ball commentary" className="ed-card relative overflow-hidden">
      <div ref={topRef} className="space-y-2.5 border-b border-line bg-surface-2/60 px-4 py-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-sm font-bold tracking-tight text-ink">
              {isPreview ? 'Latest Commentary' : 'Live Commentary'}
            </h2>
            <p className="text-[11px] font-medium text-muted">
              {isPreview ? `Last ${orderedAll.length} deliveries` : 'Ball-by-ball updates'}
            </p>
          </div>
          {isPreview && onViewAll ? (
            <button
              type="button"
              onClick={onViewAll}
              className="inline-flex items-center gap-0.5 rounded-lg border border-line-strong bg-surface px-2.5 py-1 text-xs font-bold text-accent transition hover:border-accent"
            >
              Full commentary
              <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          ) : (
            (scrolledAway || isFiltered) && (
              <button
                type="button"
                onClick={backToLive}
                className="inline-flex items-center gap-1 rounded-full bg-accent px-3 py-1 text-xs font-bold text-accent-ink shadow-sm hover:brightness-105"
              >
                <IconChevronUp className="h-3.5 w-3.5" />
                Back to live
              </button>
            )
          )}
        </div>

        {/* Filters + Over selector (hidden in Overview preview) */}
        {!isPreview && (
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div role="group" aria-label="Filter commentary" className="flex flex-wrap gap-1.5">
              {FILTERS.map((f) => {
                const active = filter === f.id;
                return (
                  <button
                    key={f.id}
                    type="button"
                    aria-pressed={active}
                    onClick={() => setFilter(f.id)}
                    className={`min-h-7 rounded-full border px-2.5 text-[11px] font-bold transition ${
                      active
                        ? 'border-accent bg-accent text-accent-ink'
                        : 'border-line bg-surface text-ink-2 hover:border-line-strong hover:text-ink'
                    }`}
                  >
                    {f.label}
                  </button>
                );
              })}
            </div>

            {availableOvers.length > 1 && (
              <label className="inline-flex items-center gap-1.5 text-[11px] font-semibold text-muted">
                <span>Over</span>
                <select
                  value={activeOverFilter}
                  onChange={(e) => setSelectedOver(e.target.value)}
                  aria-label="Filter commentary by over"
                  className="rounded-lg border border-line-strong bg-surface px-2 py-1 text-xs font-bold text-ink"
                >
                  <option value="all">Recent</option>
                  {availableOvers.map((ov) => (
                    <option key={ov} value={String(ov)}>
                      Over {ov}
                    </option>
                  ))}
                </select>
              </label>
            )}
          </div>
        )}

        {highlightSet && (
          <p className="rounded-lg bg-accent-soft px-2.5 py-1.5 text-xs font-medium text-accent">
            Showing missed deliveries recovered during reconnect.
          </p>
        )}
      </div>

      {orderedAll.length === 0 ? (
        <p className="px-4 py-8 text-center text-sm text-muted">
          Commentary will appear once the first ball is bowled.
        </p>
      ) : filtered.length === 0 ? (
        <div className="px-4 py-8 text-center text-xs text-muted">
          <p className="font-semibold text-ink">No matching events in the recent delivery window</p>
          <p className="mt-1">
            Only the latest {recent.length} deliveries are loaded here; earlier overs may contain
            this event.
          </p>
        </div>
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
              <div key={`${group.innings ?? 'x'}-${group.overNo}`}>
                <div className="flex flex-wrap items-center justify-between gap-2 bg-surface-2 px-4 py-2 text-xs">
                  <div className="flex items-center gap-2">
                    <span className="font-display text-sm font-extrabold tracking-wide text-ink uppercase">
                      Over {group.overNo}
                    </span>
                    <span className="text-ink-2 tabular-nums">
                      {isPreview || isFiltered || !group.isAuthoritative
                        ? `${group.balls.length} ball${group.balls.length === 1 ? '' : 's'} shown`
                        : `${group.runs} run${group.runs === 1 ? '' : 's'}${
                            group.wickets > 0
                              ? ` · ${group.wickets} wicket${group.wickets === 1 ? '' : 's'}`
                              : ''
                          }`}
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
          {isFiltered && (
            <p className="border-t border-line bg-surface-2 px-4 py-2 text-[11px] text-muted">
              Filtering within the latest {recent.length} deliveries loaded in the match centre.
            </p>
          )}
        </div>
      )}
    </section>
  );
}

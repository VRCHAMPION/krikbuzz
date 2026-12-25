import { useState } from 'react';
import type { RecentBall } from '@/lib/live/liveState';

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
}

export function groupBallsByOver(recent: RecentBall[]): OverGroup[] {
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
      });
    }
  }
  return groups;
}

/**
 * Over-grouped delivery timeline using circular outcome markers.
 * Illegal deliveries (wides/no-balls) sit cleanly in their over without consuming legal ball slots.
 */
export function DeliveryTimeline({ recent }: { recent: RecentBall[] }) {
  const [selectedSeq, setSelectedSeq] = useState<number | null>(null);
  const selected = recent.find((b) => b.seq === selectedSeq) ?? null;
  const groups = groupBallsByOver(recent);

  return (
    <section aria-label="Recent delivery timeline" className="ed-card p-3.5 sm:p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-sm font-bold tracking-tight text-ink">Over-by-over timeline</h2>
        <span className="text-xs text-muted">Tap any ball for details</span>
      </div>

      {recent.length === 0 ? (
        <p className="mt-3 text-xs text-muted">Waiting for the first delivery…</p>
      ) : (
        <div
          className="no-scrollbar mt-3 flex gap-2.5 overflow-x-auto pb-1"
          aria-label="Recent deliveries grouped by over"
        >
          {groups.map((group, groupIdx) => (
            <div
              key={`${group.innings ?? 'x'}-${group.overNo}`}
              className="flex shrink-0 flex-col gap-2 rounded-xl border border-line bg-surface-2 px-3 py-2.5"
            >
              <div className="flex items-center justify-between gap-3 text-[11px] font-bold tracking-wider uppercase">
                <span className="text-ink">Over {group.overNo}</span>
                <span className="font-semibold tracking-normal text-muted normal-case tabular-nums">
                  {group.runs} run{group.runs === 1 ? '' : 's'}
                  {group.wickets > 0 ? ` · ${group.wickets} wkt` : ''}
                  {groupIdx === groups.length - 1 && group.legalCount < 6 ? ' · live' : ''}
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
                        aria-label={`Ball ${ball.label}: ${outcomeDescription(ball)}`}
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
          ))}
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

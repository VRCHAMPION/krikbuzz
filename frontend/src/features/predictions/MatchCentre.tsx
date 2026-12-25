import { Suspense, lazy, useCallback, useEffect, useRef, useState } from 'react';
import {
  IconAsk,
  IconChat,
  IconCommentary,
  IconLive,
  IconOverview,
  IconPredict,
  IconScorecard,
  IconStats,
} from '@/components/Icons';
import { AskMatchPanel } from '@/features/ask/AskMatchPanel';
import { FanChatPanel, type FanChatBridge } from '@/features/chat/FanChatPanel';
import { CommentaryFeed } from '@/features/live/CommentaryFeed';
import { CurrentPlayers } from '@/features/live/CurrentPlayers';
import { DeliveryTimeline } from '@/features/live/DeliveryTimeline';
import { FullScorecard } from '@/features/live/FullScorecard';
import { HeroScoreboard } from '@/features/live/HeroScoreboard';
import type { ChatEvent } from '@/lib/api/chat';
import { useLiveMatch, type Connection } from '@/lib/live/useLiveMatch';
import { LeaderboardPanel } from './LeaderboardPanel';
import { PredictionHistoryPanel } from './PredictionHistoryPanel';
import { PredictionPanel } from './PredictionPanel';
import { useClearPrivatePredictionCache, useSettlementFeedback } from './usePredictions';

// Lazy-load Recharts analytics bundle so the initial landing payload stays lean.
const MatchAnalytics = lazy(() =>
  import('@/features/live/MatchAnalytics').then((m) => ({ default: m.MatchAnalytics })),
);

type DesktopTab = 'overview' | 'commentary' | 'scorecard' | 'stats' | 'predict' | 'chat' | 'ask';
type MobileTab = 'live' | 'scorecard' | 'predict' | 'chat' | 'ask';

const MINI_DOT: Record<Connection, string> = {
  connecting: 'bg-hero-muted',
  live: 'bg-lime kb-live-dot',
  reconnecting: 'bg-[#FBBF24] kb-live-dot',
  stale: 'bg-[#FBBF24] kb-live-dot',
  offline: 'bg-[#FF6B76]',
};

const DESKTOP_TABS: ReadonlyArray<{
  id: DesktopTab;
  label: string;
  renderIcon: () => React.ReactNode;
}> = [
  { id: 'overview', label: 'Overview', renderIcon: () => <IconOverview className="h-4 w-4" /> },
  {
    id: 'commentary',
    label: 'Commentary',
    renderIcon: () => <IconCommentary className="h-4 w-4" />,
  },
  { id: 'scorecard', label: 'Scorecard', renderIcon: () => <IconScorecard className="h-4 w-4" /> },
  { id: 'stats', label: 'Stats', renderIcon: () => <IconStats className="h-4 w-4" /> },
  { id: 'predict', label: 'Predictions', renderIcon: () => <IconPredict className="h-4 w-4" /> },
  { id: 'chat', label: 'Fan Chat', renderIcon: () => <IconChat className="h-4 w-4" /> },
  { id: 'ask', label: 'Ask the Match', renderIcon: () => <IconAsk className="h-4 w-4" /> },
];

const MOBILE_NAV: ReadonlyArray<{
  id: MobileTab;
  label: string;
  renderIcon: () => React.ReactNode;
}> = [
  { id: 'live', label: 'Live', renderIcon: () => <IconLive className="h-5 w-5" /> },
  { id: 'scorecard', label: 'Scorecard', renderIcon: () => <IconScorecard className="h-5 w-5" /> },
  { id: 'predict', label: 'Predict', renderIcon: () => <IconPredict className="h-5 w-5" /> },
  { id: 'chat', label: 'Chat', renderIcon: () => <IconChat className="h-5 w-5" /> },
  { id: 'ask', label: 'Ask', renderIcon: () => <IconAsk className="h-5 w-5" /> },
];

function AnalyticsFallback() {
  return <div className="ed-card p-6 text-center text-xs text-muted">Loading match analytics…</div>;
}

/**
 * Krikbuzz Live Match Centre — Modern Sports Editorial + Dark Broadcast Hero.
 * ONE shared live WebSocket powers scoreboard, players, over timeline, commentary, scorecard,
 * analytics charts, predictions, leaderboard, fan chat, and grounded Ask the Match.
 */
export function MatchCentre({ matchId = 'demo' }: { matchId?: string }) {
  useClearPrivatePredictionCache(matchId);
  const cycleRef = useRef<number | null>(null);
  const chatBridgeRef = useRef<FanChatBridge | null>(null);
  const heroWrapRef = useRef<HTMLDivElement>(null);
  const feedback = useSettlementFeedback(matchId, cycleRef);

  const [desktopTab, setDesktopTab] = useState<DesktopTab>('overview');
  const [mobileTab, setMobileTab] = useState<MobileTab>('live');
  const [showMiniBar, setShowMiniBar] = useState(false);

  const onOverSettled = useCallback(
    (event: Parameters<typeof feedback.handleOverSettled>[0]) => {
      void feedback.handleOverSettled(event);
    },
    [feedback],
  );

  const onChat = useCallback((event: ChatEvent) => {
    chatBridgeRef.current?.onMessage(event.message);
  }, []);

  const onReconnected = useCallback(() => {
    feedback.handleReconnected();
    chatBridgeRef.current?.onReconnect();
  }, [feedback]);

  const { view, connection, error, refreshSnapshot } = useLiveMatch(matchId, {
    onOverSettled,
    onLeaderboardUpdated: feedback.handleLeaderboardUpdated,
    onChat,
    onReconnected,
  });

  useEffect(() => {
    if (view) cycleRef.current = view.cycle;
  }, [view]);

  useEffect(() => {
    const el = heroWrapRef.current;
    if (!el || typeof IntersectionObserver === 'undefined') return;
    const obs = new IntersectionObserver(([entry]) => setShowMiniBar(!entry?.isIntersecting), {
      rootMargin: '-56px 0px 0px 0px',
      threshold: 0.05,
    });
    obs.observe(el);
    return () => obs.disconnect();
  }, []);

  const selectDesktopTab = (tab: DesktopTab) => {
    setDesktopTab(tab);
    if (tab === 'overview' || tab === 'commentary' || tab === 'stats') setMobileTab('live');
    else setMobileTab(tab);
    if (tab === 'scorecard' || tab === 'stats') refreshSnapshot();
  };

  const selectMobileTab = (tab: MobileTab) => {
    setMobileTab(tab);
    if (tab === 'live') setDesktopTab('overview');
    else setDesktopTab(tab);
    if (tab === 'scorecard') refreshSnapshot();
  };

  const goToPredict = () => {
    setDesktopTab('predict');
    setMobileTab('predict');
  };

  // Visibility helper: keeps ONE mounted instance of each stateful panel (Predictions, Leaderboard,
  // FanChat, Ask) so switching tabs never drops WebSocket updates, drafts, or query state.
  const visClass = (showMobile: boolean, showDesktop: boolean) =>
    showMobile ? (showDesktop ? 'block' : 'lg:hidden') : showDesktop ? 'hidden lg:block' : 'hidden';

  const isOverviewDesktop = desktopTab === 'overview';
  const isCommentaryDesktop = desktopTab === 'commentary';
  const isScorecardDesktop = desktopTab === 'scorecard';
  const isStatsDesktop = desktopTab === 'stats';
  const isPredictDesktop = desktopTab === 'predict';
  const isChatDesktop = desktopTab === 'chat';
  const isAskDesktop = desktopTab === 'ask';

  const mainColSpan =
    isOverviewDesktop || isPredictDesktop || isChatDesktop || isAskDesktop
      ? 'lg:col-span-8'
      : 'lg:col-span-12';

  const showSideColumn = isOverviewDesktop || isPredictDesktop || isChatDesktop || isAskDesktop;

  return (
    <div className="mx-auto max-w-[1380px] px-3 pt-3 pb-24 sm:px-5 sm:pt-4 lg:px-6 lg:pb-12">
      {/* Sticky mobile mini-scorebar revealed once hero scrolls away */}
      {showMiniBar && view && (
        <div
          aria-label="Live score summary"
          className="fixed inset-x-0 top-14 z-30 flex items-center justify-between bg-hero/96 px-4 py-2 text-xs text-white shadow-md backdrop-blur-md lg:hidden"
        >
          <span className="font-bold tabular-nums">
            {view.battingTeam.code}{' '}
            <span className="font-display text-lg font-extrabold">
              {view.runs}/{view.wickets}
            </span>{' '}
            <span className="font-normal text-hero-muted">({view.overs} ov)</span>
          </span>
          <span className="inline-flex items-center gap-1.5 font-bold tracking-wider text-hero-muted uppercase">
            <span className={`h-2 w-2 rounded-full ${MINI_DOT[connection]}`} aria-hidden="true" />
            {connection === 'live' ? 'Live' : connection}
          </span>
        </div>
      )}

      {/* Full-width Broadcast Hero Scoreboard */}
      <div ref={heroWrapRef}>
        <HeroScoreboard view={view} connection={connection} error={error} />
      </div>

      {/* Unified Desktop Primary Navigation Rail */}
      <nav aria-label="Match sections" className="mt-4 hidden border-b border-line lg:block">
        <div role="tablist" aria-label="Match view" className="flex items-center gap-1">
          {DESKTOP_TABS.map((t) => {
            const active = desktopTab === t.id;
            return (
              <button
                key={t.id}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => selectDesktopTab(t.id)}
                className={`relative inline-flex min-h-11 items-center gap-2 px-4 text-sm font-bold transition ${
                  active ? 'text-accent' : 'text-ink-2 hover:text-ink'
                }`}
              >
                {t.renderIcon()}
                <span>{t.label}</span>
                {active && (
                  <span
                    className="absolute inset-x-2 bottom-0 h-[3px] rounded-t-full bg-accent"
                    aria-hidden="true"
                  />
                )}
              </button>
            );
          })}
        </div>
      </nav>

      {/* Main Responsive Content Grid */}
      <div className="mt-4 grid grid-cols-1 gap-4 lg:mt-5 lg:grid-cols-12 lg:items-start lg:gap-5">
        {/* PRIMARY CONTENT (always visible; individual panels control responsive visibility) */}
        <div className={`min-w-0 space-y-4 ${mainColSpan}`}>
          {/* Current Players (Overview + Commentary + Mobile Live) */}
          <div className={visClass(mobileTab === 'live', isOverviewDesktop || isCommentaryDesktop)}>
            {view && <CurrentPlayers view={view} />}
          </div>

          {/* Over-by-over Delivery Timeline (Overview + Commentary + Mobile Live) */}
          <div className={visClass(mobileTab === 'live', isOverviewDesktop || isCommentaryDesktop)}>
            <DeliveryTimeline recent={view?.recent ?? []} />
          </div>

          {/* Commentary Feed (Overview compact + Commentary full + Mobile Live) */}
          <div className={visClass(mobileTab === 'live', isOverviewDesktop || isCommentaryDesktop)}>
            <CommentaryFeed recent={view?.recent ?? []} compact={isCommentaryDesktop} />
          </div>

          {/* Full Scorecard (Desktop Scorecard + Mobile Scorecard) */}
          <div className={visClass(mobileTab === 'scorecard', isScorecardDesktop)}>
            <FullScorecard view={view} />
          </div>

          {/* Interactive Cricket Analytics (single lazy-loaded instance: Desktop Stats, Overview, and Mobile Live) */}
          <div className={visClass(mobileTab === 'live', isStatsDesktop || isOverviewDesktop)}>
            <Suspense fallback={<AnalyticsFallback />}>
              <MatchAnalytics view={view} compact={isOverviewDesktop} />
            </Suspense>
          </div>

          {/* Dedicated wide views for Predictions / Fan Chat / Ask on desktop */}
          <div className={visClass(mobileTab === 'predict', isPredictDesktop)}>
            <PredictionPanel
              matchId={matchId}
              view={view}
              connection={connection}
              onRefreshSnapshot={refreshSnapshot}
              notice={feedback.notice}
              onDismissNotice={feedback.dismissNotice}
            />
          </div>

          <div className={visClass(mobileTab === 'predict', isPredictDesktop)}>
            <PredictionHistoryPanel matchId={matchId} />
          </div>

          {/* Fan Chat — single always-mounted instance */}
          <div className={visClass(mobileTab === 'chat', isChatDesktop)}>
            <FanChatPanel matchId={matchId} connection={connection} bridgeRef={chatBridgeRef} />
          </div>

          {/* Ask the Match — single always-mounted instance */}
          <div className={visClass(mobileTab === 'ask', isAskDesktop)}>
            <AskMatchPanel matchId={matchId} view={view} />
          </div>
        </div>

        {/* CONTEXTUAL RIGHT RAIL (adapts to selected desktop tab — zero empty sidebars!) */}
        {showSideColumn && (
          <aside aria-label="Match companion panels" className="min-w-0 space-y-4 lg:col-span-4">
            {/* Single shared PredictionPanel? Keep clean CTA on Overview so Predictions tab has wide primary view */}
            {isOverviewDesktop && (
              <div className="hidden space-y-3 lg:block">
                <div className="ed-card p-4">
                  <h2 className="text-sm font-bold tracking-tight text-ink">
                    Play &amp; discuss live
                  </h2>
                  <p className="mt-1 text-xs text-muted">
                    Predict upcoming overs, join moderated fan chat, or ask grounded questions about
                    this match.
                  </p>
                  <div className="mt-3 grid grid-cols-3 gap-2">
                    <button
                      type="button"
                      onClick={() => selectDesktopTab('predict')}
                      className="flex flex-col items-center gap-1 rounded-xl border border-line bg-surface-2 px-2 py-2.5 text-xs font-bold text-ink transition hover:border-accent hover:text-accent"
                    >
                      <IconPredict className="h-4 w-4 text-predict" />
                      Predict
                    </button>
                    <button
                      type="button"
                      onClick={() => selectDesktopTab('chat')}
                      className="flex flex-col items-center gap-1 rounded-xl border border-line bg-surface-2 px-2 py-2.5 text-xs font-bold text-ink transition hover:border-accent hover:text-accent"
                    >
                      <IconChat className="h-4 w-4 text-ok" />
                      Chat
                    </button>
                    <button
                      type="button"
                      onClick={() => selectDesktopTab('ask')}
                      className="flex flex-col items-center gap-1 rounded-xl border border-line bg-surface-2 px-2 py-2.5 text-xs font-bold text-ink transition hover:border-accent hover:text-accent"
                    >
                      <IconAsk className="h-4 w-4 text-accent" />
                      Ask
                    </button>
                  </div>
                </div>
              </div>
            )}

            {/* Single shared Leaderboard instance: shown on Desktop Overview, Desktop Predictions, and Mobile Predict */}
            <div
              className={visClass(mobileTab === 'predict', isOverviewDesktop || isPredictDesktop)}
            >
              <LeaderboardPanel matchId={matchId} onPredictClick={goToPredict} />
            </div>

            {/* Companion match pulse summary on Chat & Ask tabs (zero duplicate CurrentPlayers region) */}
            {(isChatDesktop || isAskDesktop) && view && (
              <div className="hidden space-y-4 lg:block">
                <div className="ed-card p-4">
                  <div className="flex items-center justify-between gap-2">
                    <h2 className="text-sm font-bold text-ink">Match pulse</h2>
                    <span className="text-xs font-bold text-accent tabular-nums">
                      {view.battingTeam.code} {view.runs}/{view.wickets} ({view.overs})
                    </span>
                  </div>
                  <dl className="mt-3 space-y-2 text-xs tabular-nums">
                    {view.striker && (
                      <div className="flex items-center justify-between rounded-lg bg-surface-2 px-3 py-2">
                        <dt className="truncate font-semibold text-ink">{view.striker.name} *</dt>
                        <dd className="shrink-0 font-bold text-ink">
                          {view.striker.runs} ({view.striker.balls})
                        </dd>
                      </div>
                    )}
                    {view.nonStriker && (
                      <div className="flex items-center justify-between rounded-lg bg-surface-2 px-3 py-2">
                        <dt className="truncate font-medium text-ink-2">{view.nonStriker.name}</dt>
                        <dd className="shrink-0 font-semibold text-ink-2">
                          {view.nonStriker.runs} ({view.nonStriker.balls})
                        </dd>
                      </div>
                    )}
                    {view.bowler && (
                      <div className="flex items-center justify-between rounded-lg border border-line px-3 py-2">
                        <dt className="truncate font-medium text-muted">{view.bowler.name}</dt>
                        <dd className="shrink-0 font-bold text-ink">
                          {view.bowler.wickets}/{view.bowler.runs} ({view.bowler.overs})
                        </dd>
                      </div>
                    )}
                  </dl>
                  <div className="mt-3 flex flex-wrap gap-2">
                    <button
                      type="button"
                      onClick={() => selectDesktopTab('scorecard')}
                      className="rounded-lg border border-line-strong bg-surface-2 px-3 py-1.5 text-xs font-bold text-ink hover:border-accent hover:text-accent"
                    >
                      View Scorecard
                    </button>
                    <button
                      type="button"
                      onClick={() => selectDesktopTab('stats')}
                      className="rounded-lg border border-line-strong bg-surface-2 px-3 py-1.5 text-xs font-bold text-ink hover:border-accent hover:text-accent"
                    >
                      Open Charts
                    </button>
                  </div>
                </div>
              </div>
            )}
          </aside>
        )}
      </div>

      {/* Floating Mobile Bottom Navigation (5 primary destinations, safe-area aware) */}
      <nav
        aria-label="Match centre navigation"
        className="pb-safe fixed inset-x-0 bottom-0 z-40 border-t border-line-strong bg-surface/96 shadow-[0_-6px_24px_-12px_rgba(11,23,54,0.18)] backdrop-blur-md lg:hidden"
      >
        <div className="mx-auto grid max-w-lg grid-cols-5">
          {MOBILE_NAV.map((item) => {
            const active = mobileTab === item.id;
            return (
              <button
                key={item.id}
                type="button"
                aria-current={active ? 'page' : undefined}
                onClick={() => selectMobileTab(item.id)}
                className={`relative flex min-h-14 flex-col items-center justify-center gap-0.5 px-1 text-[10px] font-bold transition ${
                  active ? 'text-accent' : 'text-ink-2 hover:text-ink'
                }`}
              >
                {active && (
                  <span
                    className="absolute top-0 h-[3px] w-8 rounded-b-full bg-accent"
                    aria-hidden="true"
                  />
                )}
                {item.renderIcon()}
                <span>{item.label}</span>
              </button>
            );
          })}
        </div>
      </nav>
    </div>
  );
}

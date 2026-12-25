import { Suspense, lazy, useCallback, useEffect, useRef, useState } from 'react';
import { Bell, Share2, WifiOff } from 'lucide-react';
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
import {
  CatchMeUpDialog,
  ChaseAndPhasesCard,
  IntelligenceHighlights,
  MatchRecapCard,
  useMatchIntelligence,
} from '@/features/intelligence/MatchIntelligencePanel';
import { CatchUpBanner } from '@/features/live/CatchUpBanner';
import { CommentaryFeed } from '@/features/live/CommentaryFeed';
import { CurrentPlayers } from '@/features/live/CurrentPlayers';
import { DeliveryTimeline } from '@/features/live/DeliveryTimeline';
import { FullScorecard } from '@/features/live/FullScorecard';
import { HeroScoreboard } from '@/features/live/HeroScoreboard';
import { CurrentPartnershipCard, MatchLeadersCard } from '@/features/live/MatchSidebarWidgets';
import {
  NotificationSettingsDialog,
  NotificationToasts,
} from '@/features/notifications/NotificationSettingsDialog';
import { useNotifications } from '@/features/notifications/useNotifications';
import { ShareScorecardDialog } from '@/features/share/ShareScorecardDialog';
import type { ChatEvent } from '@/lib/api/chat';
import type { InningsSummaryEvent } from '@/lib/api/intelligence';
import { useAuth } from '@/lib/auth/useAuth';
import type { Ball, LiveView } from '@/lib/live/liveState';
import { useLiveMatch, type Connection } from '@/lib/live/useLiveMatch';
import { clearOfflineMatchData, formatSavedTime } from '@/lib/offline/offlineStore';
import { LeaderboardPanel } from './LeaderboardPanel';
import { PredictionHistoryPanel } from './PredictionHistoryPanel';
import { PredictionPanel } from './PredictionPanel';
import { useClearPrivatePredictionCache, useSettlementFeedback } from './usePredictions';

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
 * ONE shared live WebSocket powers scoreboard, catch-up summary, players, timeline, commentary,
 * scorecard, analytics charts, predictions, leaderboard, fan chat, and grounded Ask the Match.
 */
export function MatchCentre({ matchId = 'demo' }: { matchId?: string }) {
  useClearPrivatePredictionCache(matchId);
  const { user, token } = useAuth();
  const cycleRef = useRef<number | null>(null);
  const chatBridgeRef = useRef<FanChatBridge | null>(null);
  const heroWrapRef = useRef<HTMLDivElement>(null);
  const feedback = useSettlementFeedback(matchId, cycleRef);
  const notifications = useNotifications({
    matchId,
    userId: user?.id ?? null,
    token,
  });

  const initialTab = (() => {
    if (typeof window === 'undefined') return 'overview' as DesktopTab;
    const t = new URLSearchParams(window.location.search).get('tab');
    if (t === 'scorecard' || t === 'ask' || t === 'predict' || t === 'chat' || t === 'stats') {
      return t;
    }
    return 'overview' as DesktopTab;
  })();

  const [desktopTab, setDesktopTab] = useState<DesktopTab>(initialTab);
  const [mobileTab, setMobileTab] = useState<MobileTab>(
    initialTab === 'scorecard' ||
      initialTab === 'ask' ||
      initialTab === 'predict' ||
      initialTab === 'chat'
      ? initialTab
      : 'live',
  );
  const [showMiniBar, setShowMiniBar] = useState(false);
  const [missedHighlight, setMissedHighlight] = useState<number[] | undefined>(undefined);
  const [summaryEvent, setSummaryEvent] = useState<InningsSummaryEvent | null>(null);
  const [notifOpen, setNotifOpen] = useState(false);
  const [shareOpen, setShareOpen] = useState(false);
  const [offlineClearedMsg, setOfflineClearedMsg] = useState<string | null>(null);

  const onOverSettled = useCallback(
    (event: Parameters<typeof feedback.handleOverSettled>[0]) => {
      void feedback.handleOverSettled(event);
    },
    [feedback],
  );

  const onChat = useCallback((event: ChatEvent) => {
    chatBridgeRef.current?.onMessage(event.message);
  }, []);

  const onInningsSummary = useCallback((event: InningsSummaryEvent) => {
    setSummaryEvent(event);
  }, []);

  const onReconnected = useCallback(() => {
    feedback.handleReconnected();
    chatBridgeRef.current?.onReconnect();
  }, [feedback]);

  const onLiveBall = useCallback(
    (ball: Ball, nextView: LiveView, isReplay: boolean) => {
      notifications.notifyLiveBall(ball, {
        battingTeamName: nextView.battingTeam.name,
        isReplay,
      });
    },
    [notifications],
  );

  const {
    view,
    connection,
    error,
    isOfflineSnapshot,
    offlineSavedAt,
    refreshSnapshot,
    catchUp,
    dismissCatchUp,
  } = useLiveMatch(matchId, {
    onOverSettled,
    onLeaderboardUpdated: feedback.handleLeaderboardUpdated,
    onChat,
    onInningsSummary,
    onLiveBall,
    onReconnected,
  });
  const intel = useMatchIntelligence(matchId, view, summaryEvent);

  const handleClearOffline = async () => {
    await clearOfflineMatchData(matchId);
    setOfflineClearedMsg('Saved offline match data removed.');
    setTimeout(() => setOfflineClearedMsg(null), 3000);
  };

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

  const viewMissedBalls = () => {
    if (catchUp) {
      setMissedHighlight(catchUp.missedSeqs);
      setDesktopTab('commentary');
      setMobileTab('live');
    }
  };

  const jumpToSeqs = (seqs: number[]) => {
    setMissedHighlight(seqs);
    setDesktopTab('commentary');
    setMobileTab('live');
  };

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
  const activeInnCard = view?.scorecard?.innings.find((i) => i.number === view.innings);
  const activeOverByOver = activeInnCard?.overByOver;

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
        <HeroScoreboard
          view={view}
          connection={isOfflineSnapshot ? 'offline' : connection}
          error={error}
        />
      </div>

      {/* Offline saved-score banner (BONUS-003.2) */}
      {(connection === 'offline' || isOfflineSnapshot) && (
        <div
          role="status"
          aria-live="polite"
          className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-warn/45 bg-warn/10 px-3.5 py-2.5 text-xs text-ink"
        >
          <div className="flex items-center gap-2 font-semibold">
            <WifiOff className="h-4 w-4 shrink-0 text-warn" aria-hidden="true" />
            <span>
              {view
                ? `Offline · last updated ${offlineSavedAt ? formatSavedTime(offlineSavedAt) : 'recently'} (ball ${view.lastApplied})`
                : "You're offline. No saved scorecard is available yet."}
            </span>
          </div>
          <button
            type="button"
            onClick={refreshSnapshot}
            className="rounded-lg border border-warn/60 bg-surface px-2.5 py-1 font-bold text-ink hover:border-accent"
          >
            Retry
          </button>
        </div>
      )}

      {/* Quick match utility actions: Alerts & Share */}
      <div className="mt-2.5 flex flex-wrap items-center justify-end gap-2">
        {offlineClearedMsg && (
          <span role="status" className="mr-auto text-xs font-semibold text-ok">
            {offlineClearedMsg}
          </span>
        )}
        <button
          type="button"
          onClick={() => setNotifOpen(true)}
          aria-label="Match alerts and offline settings"
          className="inline-flex min-h-8 items-center gap-1.5 rounded-lg border border-line-strong bg-surface px-2.5 text-xs font-bold text-ink-2 transition hover:border-accent hover:text-ink"
        >
          <Bell className="h-3.5 w-3.5" aria-hidden="true" />
          <span>Alerts</span>
        </button>
        <button
          type="button"
          disabled={!view}
          onClick={() => setShareOpen(true)}
          aria-label="Share scorecard"
          className="inline-flex min-h-8 items-center gap-1.5 rounded-lg border border-line-strong bg-surface px-2.5 text-xs font-bold text-ink-2 transition hover:border-accent hover:text-ink disabled:cursor-not-allowed disabled:opacity-45"
        >
          <Share2 className="h-3.5 w-3.5" aria-hidden="true" />
          <span>Share</span>
        </button>
      </div>

      {/* Deterministic "While you were away" reconnection catch-up banner */}
      {catchUp && (
        <div className="mt-3 sm:mt-4">
          <CatchUpBanner
            summary={catchUp}
            onDismiss={dismissCatchUp}
            onViewMissed={viewMissedBalls}
          />
        </div>
      )}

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
          {/* Match Recap & Catch Me Up */}
          <div className={visClass(mobileTab === 'live', isOverviewDesktop || isCommentaryDesktop)}>
            <MatchRecapCard intel={intel} />
          </div>

          {/* Current Players */}
          <div className={visClass(mobileTab === 'live', isOverviewDesktop || isCommentaryDesktop)}>
            {view && <CurrentPlayers view={view} />}
          </div>

          {/* Auto-following Over-by-over Delivery Timeline */}
          <div className={visClass(mobileTab === 'live', isOverviewDesktop || isCommentaryDesktop)}>
            <DeliveryTimeline
              recent={view?.recent ?? []}
              overByOver={activeOverByOver}
              activeInnings={view?.innings}
            />
          </div>

          {/* Filtered Commentary Feed */}
          <div className={visClass(mobileTab === 'live', isOverviewDesktop || isCommentaryDesktop)}>
            <CommentaryFeed
              recent={view?.recent ?? []}
              overByOver={activeOverByOver}
              activeInnings={view?.innings}
              compact={isCommentaryDesktop}
              highlightSeqs={missedHighlight}
              onClearHighlight={() => setMissedHighlight(undefined)}
            />
          </div>

          {/* Full Scorecard */}
          <div className={visClass(mobileTab === 'scorecard', isScorecardDesktop)}>
            <FullScorecard view={view} />
          </div>

          {/* Interactive Cricket Analytics (single lazy-loaded instance) */}
          <div className={visClass(mobileTab === 'live', isStatsDesktop || isOverviewDesktop)}>
            <ChaseAndPhasesCard data={intel.data} />
            <div className="mt-4">
              <IntelligenceHighlights data={intel.data} onSelectSeq={jumpToSeqs} />
            </div>
            <div className="mt-4">
              <Suspense fallback={<AnalyticsFallback />}>
                <MatchAnalytics view={view} compact={isOverviewDesktop} />
              </Suspense>
            </div>
          </div>

          {/* Predictions & History */}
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

          {/* Fan Chat — always mounted */}
          <div className={visClass(mobileTab === 'chat', isChatDesktop)}>
            <FanChatPanel matchId={matchId} connection={connection} bridgeRef={chatBridgeRef} />
          </div>

          {/* Ask the Match — always mounted */}
          <div className={visClass(mobileTab === 'ask', isAskDesktop)}>
            <AskMatchPanel matchId={matchId} view={view} offline={connection === 'offline'} />
          </div>
        </div>

        {/* CONTEXTUAL RIGHT RAIL — purposeful live match intelligence (no redundant nav card) */}
        {showSideColumn && (
          <aside aria-label="Match companion panels" className="min-w-0 space-y-4 lg:col-span-4">
            {/* Desktop Overview: compact next-over prompt + Partnership + Match Leaders */}
            {isOverviewDesktop && view && (
              <div className="hidden space-y-4 lg:block">
                {view.predictionWindow?.nextOpenOver !== null &&
                  view.predictionWindow?.nextOpenOver !== undefined && (
                    <div className="ed-card flex items-center justify-between gap-3 border-predict/35 bg-predict-bg/45 p-4">
                      <div>
                        <p className="text-[11px] font-bold tracking-wider text-predict uppercase">
                          Next over open
                        </p>
                        <p className="mt-0.5 text-sm font-bold text-ink">
                          Predict Over {view.predictionWindow.nextOpenOver} runs
                        </p>
                      </div>
                      <button
                        type="button"
                        onClick={goToPredict}
                        className="shrink-0 rounded-xl bg-accent px-3.5 py-2 text-xs font-bold text-accent-ink transition hover:brightness-105"
                      >
                        Predict
                      </button>
                    </div>
                  )}
                <CurrentPartnershipCard view={view} />
                <MatchLeadersCard view={view} />
              </div>
            )}

            {/* Single shared Leaderboard instance */}
            <div
              className={visClass(mobileTab === 'predict', isOverviewDesktop || isPredictDesktop)}
            >
              <LeaderboardPanel matchId={matchId} onPredictClick={goToPredict} />
            </div>

            {/* Companion match pulse summary on Chat & Ask tabs */}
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

      {/* Floating Mobile Bottom Navigation */}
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

      <CatchMeUpDialog intel={intel} onSelectSeq={jumpToSeqs} />
      <ShareScorecardDialog open={shareOpen} onClose={() => setShareOpen(false)} liveView={view} />
      <NotificationSettingsDialog
        open={notifOpen}
        onClose={() => setNotifOpen(false)}
        controller={notifications}
        onClearOffline={handleClearOffline}
      />
      <NotificationToasts toasts={notifications.toasts} onDismiss={notifications.dismissToast} />
    </div>
  );
}

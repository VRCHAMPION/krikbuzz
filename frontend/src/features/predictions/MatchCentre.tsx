import {
  Suspense,
  lazy,
  useCallback,
  useEffect,
  useRef,
  useState,
  type KeyboardEvent,
} from 'react';
import { Bell, Share2, WifiOff } from 'lucide-react';
import { useHeaderActions } from '@/app/HeaderActionsContext';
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
  HistoricalMatchView,
  IntelligenceHighlights,
  MatchRecapCard,
  useMatchIntelligence,
} from '@/features/intelligence/MatchIntelligencePanel';
import { CatchUpBanner } from '@/features/live/CatchUpBanner';
import { CommentaryFeed } from '@/features/live/CommentaryFeed';
import { CurrentPlayers } from '@/features/live/CurrentPlayers';
import { DeliveryTimeline } from '@/features/live/DeliveryTimeline';
import { FullScorecard } from '@/features/live/FullScorecard';
import { HeroScoreboard, type LiveEventFlash } from '@/features/live/HeroScoreboard';
import { CurrentPartnershipCard, MatchLeadersCard } from '@/features/live/MatchSidebarWidgets';
import { NotificationToasts } from '@/features/notifications/NotificationToasts';
import { useNotifications } from '@/features/notifications/useNotifications';
import type { ChatEvent } from '@/lib/api/chat';
import type { InningsSummaryEvent } from '@/lib/api/intelligence';
import { useAuth } from '@/lib/auth/useAuth';
import type { Ball, LiveView } from '@/lib/live/liveState';
import { useLiveMatch, type Connection } from '@/lib/live/useLiveMatch';
import {
  clearOfflineMatchData,
  formatSavedTime,
  isOfflineSavingDisabled,
  saveOfflineMatch,
  setOfflineSavingDisabled,
} from '@/lib/offline/offlineStore';
import { LeaderboardPanel } from './LeaderboardPanel';
import { PredictionHistoryPanel } from './PredictionHistoryPanel';
import { PredictionPanel } from './PredictionPanel';
import { useClearPrivatePredictionCache, useSettlementFeedback } from './usePredictions';

const MatchAnalytics = lazy(() =>
  import('@/features/live/MatchAnalytics').then((m) => ({ default: m.MatchAnalytics })),
);
const ShareScorecardDialog = lazy(() =>
  import('@/features/share/ShareScorecardDialog').then((m) => ({
    default: m.ShareScorecardDialog,
  })),
);
const NotificationSettingsDialog = lazy(() =>
  import('@/features/notifications/NotificationSettingsDialog').then((m) => ({
    default: m.NotificationSettingsDialog,
  })),
);

type DesktopTab = 'overview' | 'commentary' | 'scorecard' | 'stats' | 'predict' | 'chat' | 'ask';
type MobileTab = 'live' | 'scorecard' | 'predict' | 'chat' | 'ask';
type MobileLiveSub = 'pulse' | 'commentary' | 'stats';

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
 * Krikbuzz Live Match Centre — Broadcast × Precision Editorial.
 * One shared WebSocket powers live scoreboard, event choreography, catch-up summary, players,
 * timeline, commentary, scorecard, analytics charts, predictions, rankings, chat, and Ask the Match.
 */
export function MatchCentre({ matchId = 'demo' }: { matchId?: string }) {
  useClearPrivatePredictionCache(matchId);
  const { setActions } = useHeaderActions();
  const { user, token } = useAuth();
  const cycleRef = useRef<number | null>(null);
  const chatBridgeRef = useRef<FanChatBridge | null>(null);
  const heroWrapRef = useRef<HTMLDivElement>(null);
  const tabRefs = useRef<Array<HTMLButtonElement | null>>([]);
  const lastFlashedKeyRef = useRef<{ cycle: number; seq: number } | null>(null);
  const flashTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const feedback = useSettlementFeedback(matchId, cycleRef);
  const notifications = useNotifications({
    matchId,
    userId: user?.id ?? null,
    token,
  });

  const initialTab = (() => {
    if (typeof window === 'undefined') return 'overview' as DesktopTab;
    const t = new URLSearchParams(window.location.search).get('tab');
    if (
      t === 'scorecard' ||
      t === 'ask' ||
      t === 'predict' ||
      t === 'chat' ||
      t === 'stats' ||
      t === 'commentary'
    ) {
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
  const [mobileLiveSub, setMobileLiveSub] = useState<MobileLiveSub>(
    initialTab === 'commentary' ? 'commentary' : initialTab === 'stats' ? 'stats' : 'pulse',
  );
  const [showMiniBar, setShowMiniBar] = useState(false);
  const [missedHighlight, setMissedHighlight] = useState<number[] | undefined>(undefined);
  const [summaryEvent, setSummaryEvent] = useState<InningsSummaryEvent | null>(null);
  const [latestEvent, setLatestEvent] = useState<LiveEventFlash | null>(null);
  const [notifOpen, setNotifOpen] = useState(false);
  const [shareOpen, setShareOpen] = useState(false);
  const [offlineClearedMsg, setOfflineClearedMsg] = useState<string | null>(null);
  const [offlineSavingDisabled, setOfflineSavingDisabledState] = useState<boolean>(() =>
    typeof window !== 'undefined' ? isOfflineSavingDisabled(matchId) : false,
  );

  useEffect(() => {
    return () => {
      if (flashTimerRef.current) clearTimeout(flashTimerRef.current);
    };
  }, []);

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

  const clearEventFlash = useCallback(() => {
    if (flashTimerRef.current) {
      clearTimeout(flashTimerRef.current);
      flashTimerRef.current = null;
    }
    setLatestEvent(null);
  }, []);

  const onLiveBall = useCallback(
    (ball: Ball, nextView: LiveView, isReplay: boolean) => {
      notifications.notifyLiveBall(ball, {
        battingTeamName: nextView.battingTeam.name,
        isReplay,
      });
      if (isReplay) return;
      const prev = lastFlashedKeyRef.current;
      if (prev && prev.cycle > ball.cycle) return;
      if (prev && prev.cycle === ball.cycle && ball.seq <= prev.seq) return;
      lastFlashedKeyRef.current = { cycle: ball.cycle, seq: ball.seq };

      let flash: LiveEventFlash | null = null;
      if (ball.wicket) {
        flash = {
          cycle: ball.cycle,
          seq: ball.seq,
          kind: 'wicket',
          title: 'Wicket',
          detail: ball.wicket.playerOut?.name ?? undefined,
        };
      } else if (ball.boundary === 6) {
        flash = {
          cycle: ball.cycle,
          seq: ball.seq,
          kind: 'six',
          title: 'Six!',
          detail: ball.batter?.name ?? undefined,
        };
      } else if (ball.boundary === 4) {
        flash = {
          cycle: ball.cycle,
          seq: ball.seq,
          kind: 'four',
          title: 'Four',
          detail: ball.batter?.name ?? undefined,
        };
      }

      if (flash) {
        setLatestEvent(flash);
        if (flashTimerRef.current) clearTimeout(flashTimerRef.current);
        flashTimerRef.current = setTimeout(() => {
          setLatestEvent((curr) =>
            curr && curr.cycle === flash.cycle && curr.seq === flash.seq ? null : curr,
          );
        }, 2600);
      } else {
        // Any subsequent non-boundary, non-wicket authoritative delivery clears obsolete event badges.
        clearEventFlash();
      }
    },
    [clearEventFlash, notifications],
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
  const canShare = Boolean(view);

  // Mount Alerts & Share directly into the global sticky header (removes awkward floating toolbar).
  useEffect(() => {
    setActions(
      <div className="flex items-center gap-1 sm:gap-1.5">
        <button
          type="button"
          onClick={() => setNotifOpen(true)}
          aria-label="Match alerts and offline settings"
          title="Match alerts"
          className="inline-flex h-8 w-8 items-center justify-center gap-1.5 rounded-lg border border-line bg-surface-2 text-xs font-bold text-ink-2 transition hover:border-line-strong hover:text-ink sm:h-9 sm:w-auto sm:px-2.5"
        >
          <Bell className="h-3.5 w-3.5" aria-hidden="true" />
          <span className="hidden md:inline">Alerts</span>
        </button>
        <button
          type="button"
          disabled={!canShare}
          onClick={() => setShareOpen(true)}
          aria-label="Share scorecard"
          title="Share scorecard"
          className="inline-flex h-8 w-8 items-center justify-center gap-1.5 rounded-lg border border-line bg-surface-2 text-xs font-bold text-ink-2 transition hover:border-line-strong hover:text-ink disabled:cursor-not-allowed disabled:opacity-45 sm:h-9 sm:w-auto sm:px-2.5"
        >
          <Share2 className="h-3.5 w-3.5" aria-hidden="true" />
          <span className="hidden md:inline">Share</span>
        </button>
      </div>,
    );
    return () => setActions(null);
  }, [canShare, setActions]);

  const handleClearOffline = async () => {
    setOfflineSavingDisabled(matchId, true);
    setOfflineSavingDisabledState(true);
    await clearOfflineMatchData(matchId);
    setOfflineClearedMsg('Saved offline match data removed. Offline saving is paused.');
    setTimeout(() => setOfflineClearedMsg(null), 4000);
  };

  const handleResumeOffline = () => {
    setOfflineSavingDisabled(matchId, false);
    setOfflineSavingDisabledState(false);
    if (view && effectiveConnection !== 'offline') {
      void saveOfflineMatch(matchId, view);
    }
    setOfflineClearedMsg('Offline saving resumed for this match.');
    setTimeout(() => setOfflineClearedMsg(null), 3000);
  };

  const effectiveConnection: Connection = isOfflineSnapshot ? 'offline' : connection;
  const isPredictionLive = effectiveConnection === 'live';

  // Keep event flash key synced on match transitions without synchronous setState in effects.
  useEffect(() => {
    const prevCycle = cycleRef.current;
    if (view) {
      if (prevCycle !== null && view.cycle !== prevCycle) {
        lastFlashedKeyRef.current = null;
        if (flashTimerRef.current) {
          clearTimeout(flashTimerRef.current);
          flashTimerRef.current = null;
        }
      }
      cycleRef.current = view.cycle;
    }
  }, [view]);

  const visibleEvent =
    effectiveConnection === 'live' && view && latestEvent && latestEvent.cycle === view.cycle
      ? latestEvent
      : null;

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
    if (intel.selectedCycle !== null && tab !== 'overview') {
      intel.setSelectedCycle(null);
    }
    if (tab === 'overview') {
      setMobileTab('live');
      setMobileLiveSub('pulse');
    } else if (tab === 'commentary') {
      setMobileTab('live');
      setMobileLiveSub('commentary');
    } else if (tab === 'stats') {
      setMobileTab('live');
      setMobileLiveSub('stats');
    } else {
      setMobileTab(tab);
    }
    if (tab === 'scorecard' || tab === 'stats') refreshSnapshot();
  };

  const selectMobileTab = (tab: MobileTab) => {
    setMobileTab(tab);
    if (intel.selectedCycle !== null && tab !== 'live') {
      intel.setSelectedCycle(null);
    }
    if (tab === 'live') {
      setDesktopTab(
        mobileLiveSub === 'commentary'
          ? 'commentary'
          : mobileLiveSub === 'stats'
            ? 'stats'
            : 'overview',
      );
    } else {
      setDesktopTab(tab);
    }
    if (tab === 'scorecard') refreshSnapshot();
  };

  const selectMobileSub = (sub: MobileLiveSub) => {
    setMobileLiveSub(sub);
    setDesktopTab(sub === 'commentary' ? 'commentary' : sub === 'stats' ? 'stats' : 'overview');
    if (sub === 'stats') refreshSnapshot();
  };

  const handleTabKeyDown = (e: KeyboardEvent<HTMLButtonElement>) => {
    const idx = DESKTOP_TABS.findIndex((t) => t.id === desktopTab);
    if (idx < 0) return;
    let nextIdx = -1;
    if (e.key === 'ArrowRight') nextIdx = (idx + 1) % DESKTOP_TABS.length;
    else if (e.key === 'ArrowLeft') nextIdx = (idx - 1 + DESKTOP_TABS.length) % DESKTOP_TABS.length;
    else if (e.key === 'Home') nextIdx = 0;
    else if (e.key === 'End') nextIdx = DESKTOP_TABS.length - 1;
    if (nextIdx >= 0) {
      e.preventDefault();
      selectDesktopTab(DESKTOP_TABS[nextIdx]!.id);
      tabRefs.current[nextIdx]?.focus();
    }
  };

  const goToPredict = () => {
    intel.setSelectedCycle(null);
    setDesktopTab('predict');
    setMobileTab('predict');
  };

  const viewMissedBalls = () => {
    if (catchUp) {
      intel.setSelectedCycle(null);
      setMissedHighlight(catchUp.missedSeqs);
      setDesktopTab('commentary');
      setMobileTab('live');
      setMobileLiveSub('commentary');
    }
  };

  const jumpToSeqs = (seqs: number[]) => {
    intel.setSelectedCycle(null);
    setMissedHighlight(seqs);
    setDesktopTab('commentary');
    setMobileTab('live');
    setMobileLiveSub('commentary');
  };

  const visClass = (showMobile: boolean, showDesktop: boolean) =>
    showMobile ? (showDesktop ? 'block' : 'lg:hidden') : showDesktop ? 'hidden lg:block' : 'hidden';

  const isViewingHistory = intel.selectedCycle !== null;
  const isOverviewDesktop = desktopTab === 'overview';
  const isCommentaryDesktop = desktopTab === 'commentary';
  const isScorecardDesktop = desktopTab === 'scorecard';
  const isStatsDesktop = desktopTab === 'stats';
  const isPredictDesktop = desktopTab === 'predict';
  const isChatDesktop = desktopTab === 'chat';
  const isAskDesktop = desktopTab === 'ask';

  const showSideColumn =
    !isViewingHistory && (isOverviewDesktop || isPredictDesktop || isChatDesktop || isAskDesktop);
  const mainColSpan = showSideColumn ? 'lg:col-span-8' : 'lg:col-span-12';

  const activeInnCard = view?.scorecard?.innings.find((i) => i.number === view.innings);
  const activeOverByOver = activeInnCard?.overByOver;
  const showOfflineBanner = connection === 'offline' || isOfflineSnapshot;

  return (
    <div className="mx-auto max-w-[1380px] scroll-pb-28 px-3 pt-2.5 pb-28 sm:px-5 sm:pt-3.5 lg:px-6 lg:pb-12">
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
            <span className="rounded border border-white/20 bg-white/8 px-1 py-px text-[9px] font-semibold text-hero-ink">
              Simulated
            </span>
            <span
              className={`h-2 w-2 rounded-full ${MINI_DOT[effectiveConnection]}`}
              aria-hidden="true"
            />
            {effectiveConnection === 'live' ? 'Live' : effectiveConnection}
          </span>
        </div>
      )}

      {/* Full-width Broadcast Hero Scoreboard (compact bar on secondary tabs) */}
      <div ref={heroWrapRef}>
        <HeroScoreboard
          view={view}
          connection={effectiveConnection}
          error={error}
          latestEvent={visibleEvent}
          showOfflineNote={false}
          compact={desktopTab !== 'overview' && !isViewingHistory}
        />
      </div>

      {/* Offline confirmation pill (single source of offline messaging on MatchCentre) */}
      {showOfflineBanner && (
        <div
          role="status"
          aria-live="polite"
          className="mt-2.5 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-warn/45 bg-warn/10 px-3.5 py-2 text-xs text-ink"
        >
          <div className="flex items-center gap-2 font-semibold">
            <WifiOff className="h-4 w-4 shrink-0 text-warn" aria-hidden="true" />
            <span>
              {view
                ? `Offline · last updated ${offlineSavedAt ? formatSavedTime(offlineSavedAt) : 'recently'} (${view.overs} ov)`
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

      {offlineClearedMsg && (
        <p
          role="status"
          className="mt-2 rounded-lg border border-ok/35 bg-ok/10 px-3 py-1.5 text-xs font-semibold text-ok"
        >
          {offlineClearedMsg}
        </p>
      )}

      {/* Deterministic "While you were away" reconnection catch-up banner */}
      {catchUp && (
        <div className="mt-3">
          <CatchUpBanner
            summary={catchUp}
            onDismiss={dismissCatchUp}
            onViewMissed={viewMissedBalls}
          />
        </div>
      )}

      {/* Unified Desktop Primary Navigation Rail */}
      <nav aria-label="Match sections" className="mt-3.5 hidden border-b border-line lg:block">
        <div role="tablist" aria-label="Match view" className="flex flex-wrap items-center gap-0.5">
          {DESKTOP_TABS.map((t, idx) => {
            const active = desktopTab === t.id && !isViewingHistory;
            return (
              <button
                key={t.id}
                ref={(el) => {
                  tabRefs.current[idx] = el;
                }}
                type="button"
                role="tab"
                aria-selected={active}
                tabIndex={active || (idx === 0 && isViewingHistory) ? 0 : -1}
                onClick={() => selectDesktopTab(t.id)}
                onKeyDown={handleTabKeyDown}
                className={`relative inline-flex min-h-11 items-center gap-2 px-4 text-sm font-bold transition ${
                  active ? 'text-accent' : 'text-ink-2 hover:text-ink'
                }`}
              >
                {t.renderIcon()}
                <span>{t.label}</span>
                {active && (
                  <span
                    className="absolute inset-x-2 bottom-0 h-[3px] rounded-t-full bg-accent transition-all duration-200"
                    aria-hidden="true"
                  />
                )}
              </button>
            );
          })}
        </div>
      </nav>

      {/* Mobile Live Sub-Navigation Pills (keeps Overview, Commentary, and Stats one tap away) */}
      {mobileTab === 'live' && !isViewingHistory && (
        <div
          role="tablist"
          aria-label="Live views"
          className="mt-3 flex gap-1 rounded-xl border border-line bg-surface p-1 shadow-xs lg:hidden"
        >
          {(
            [
              ['pulse', 'Overview'],
              ['commentary', 'Commentary'],
              ['stats', 'Stats'],
            ] as const
          ).map(([id, label]) => {
            const active = mobileLiveSub === id;
            return (
              <button
                key={id}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => selectMobileSub(id)}
                className={`min-h-8 flex-1 rounded-lg text-xs font-bold transition ${
                  active ? 'bg-hero text-lime shadow-xs' : 'text-ink-2 hover:text-ink'
                }`}
              >
                {label}
              </button>
            );
          })}
        </div>
      )}

      {/* Main Responsive Content Grid */}
      <div className="mt-3.5 grid grid-cols-1 gap-4 lg:mt-4 lg:grid-cols-12 lg:items-start lg:gap-5">
        <div className={`min-w-0 space-y-4 ${mainColSpan}`}>
          {/* Isolated Archived Match View (never mixes Cycle 1 summaries above Cycle 2 players/charts!) */}
          {isViewingHistory && (
            <HistoricalMatchView intel={intel} liveCycle={view?.cycle ?? null} />
          )}

          {/* Current Players (Overview + Commentary only when NOT viewing history) */}
          {!isViewingHistory && (
            <div
              className={visClass(
                mobileTab === 'live' && mobileLiveSub === 'pulse',
                isOverviewDesktop || isCommentaryDesktop,
              )}
            >
              {view && <CurrentPlayers view={view} />}
            </div>
          )}

          {/* Auto-following Over-by-over Delivery Timeline */}
          {!isViewingHistory && (
            <div
              className={visClass(
                mobileTab === 'live' && mobileLiveSub !== 'stats',
                isOverviewDesktop || isCommentaryDesktop,
              )}
            >
              <DeliveryTimeline
                recent={view?.recent ?? []}
                overByOver={activeOverByOver}
                activeInnings={view?.innings}
              />
            </div>
          )}

          {/* Mobile Recap Card positioned high on Overview */}
          {!isViewingHistory && (
            <div className={visClass(mobileTab === 'live' && mobileLiveSub === 'pulse', false)}>
              <MatchRecapCard
                intel={intel}
                liveOvers={view?.overs}
                liveSeq={view?.lastApplied}
                compact
              />
            </div>
          )}

          {/* Overview: concise 5-ball Commentary preview (no 680px scroll wall!) */}
          {!isViewingHistory && (
            <div
              className={visClass(
                mobileTab === 'live' && mobileLiveSub === 'pulse',
                isOverviewDesktop,
              )}
            >
              <CommentaryFeed
                recent={view?.recent ?? []}
                overByOver={activeOverByOver}
                activeInnings={view?.innings}
                previewCount={5}
                onViewAll={() => selectDesktopTab('commentary')}
              />
            </div>
          )}

          {/* Full Commentary tab with filters, over selector & missed-ball highlighting */}
          {!isViewingHistory && (
            <div
              className={visClass(
                mobileTab === 'live' && mobileLiveSub === 'commentary',
                isCommentaryDesktop,
              )}
            >
              <CommentaryFeed
                recent={view?.recent ?? []}
                overByOver={activeOverByOver}
                activeInnings={view?.innings}
                compact
                highlightSeqs={missedHighlight}
                onClearHighlight={() => setMissedHighlight(undefined)}
              />
            </div>
          )}

          {/* Overview: compact top-4 Highlights preview */}
          {!isViewingHistory && (
            <div
              className={visClass(
                mobileTab === 'live' && mobileLiveSub === 'pulse',
                isOverviewDesktop,
              )}
            >
              <IntelligenceHighlights
                data={intel.data}
                onSelectSeq={jumpToSeqs}
                previewLimit={4}
                onViewAll={() => selectDesktopTab('stats')}
              />
            </div>
          )}

          {/* Full Scorecard */}
          {!isViewingHistory && (
            <div className={visClass(mobileTab === 'scorecard', isScorecardDesktop)}>
              <FullScorecard view={view} />
            </div>
          )}

          {/* Full Stats & Intelligence tab (keeps Recharts lazy-loaded & Overview tight!) */}
          {!isViewingHistory && (
            <div
              className={visClass(
                mobileTab === 'live' && mobileLiveSub === 'stats',
                isStatsDesktop,
              )}
            >
              <div className="space-y-4">
                <ChaseAndPhasesCard
                  data={intel.data}
                  liveOvers={view?.overs}
                  liveSeq={view?.lastApplied}
                  onRefresh={intel.reload}
                />
                <IntelligenceHighlights data={intel.data} onSelectSeq={jumpToSeqs} />
                <Suspense fallback={<AnalyticsFallback />}>
                  <MatchAnalytics
                    view={view}
                    showPhaseBreakdown={false}
                    onRefresh={refreshSnapshot}
                  />
                </Suspense>
              </div>
            </div>
          )}

          {/* Predictions & History */}
          {!isViewingHistory && (
            <>
              <div className={visClass(mobileTab === 'predict', isPredictDesktop)}>
                <PredictionPanel
                  matchId={matchId}
                  view={view}
                  connection={effectiveConnection}
                  onRefreshSnapshot={refreshSnapshot}
                  notice={feedback.notice}
                  onDismissNotice={feedback.dismissNotice}
                />
              </div>
              <div className={visClass(mobileTab === 'predict', isPredictDesktop)}>
                <PredictionHistoryPanel matchId={matchId} />
              </div>
            </>
          )}

          {/* Fan Chat — always mounted so WS bridge never drops messages */}
          <div
            className={visClass(
              !isViewingHistory && mobileTab === 'chat',
              !isViewingHistory && isChatDesktop,
            )}
          >
            <FanChatPanel
              matchId={matchId}
              connection={effectiveConnection}
              bridgeRef={chatBridgeRef}
            />
          </div>

          {/* Ask the Match — always mounted to retain session question history */}
          <div
            className={visClass(
              !isViewingHistory && mobileTab === 'ask',
              !isViewingHistory && isAskDesktop,
            )}
          >
            <AskMatchPanel
              matchId={matchId}
              view={view}
              offline={effectiveConnection === 'offline'}
            />
          </div>
        </div>

        {/* STICKY CONTEXTUAL RIGHT RAIL — zero dead void on desktop */}
        {showSideColumn && (
          <aside
            aria-label="Match companion panels"
            className="min-w-0 space-y-4 lg:sticky lg:top-[72px] lg:col-span-4"
          >
            {/* Desktop Overview right rail: Recap + Next Over CTA + Partnership + Leaders + Top 5 */}
            {isOverviewDesktop && (
              <div className="hidden lg:block">
                <MatchRecapCard
                  intel={intel}
                  liveOvers={view?.overs}
                  liveSeq={view?.lastApplied}
                  compact
                />
              </div>
            )}

            {isOverviewDesktop &&
              view &&
              view.predictionWindow?.nextOpenOver !== null &&
              view.predictionWindow?.nextOpenOver !== undefined &&
              (isPredictionLive ? (
                <div className="hidden items-center justify-between gap-3 rounded-2xl border border-predict/35 bg-predict-bg/55 p-4 shadow-xs lg:flex">
                  <div>
                    <p className="text-[11px] font-bold tracking-wider text-predict uppercase">
                      Next over open · +10 exact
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
              ) : (
                <div
                  role="status"
                  className="hidden items-center justify-between gap-3 rounded-2xl border border-line bg-surface-2 p-4 text-xs lg:flex"
                >
                  <div>
                    <p className="text-[11px] font-bold tracking-wider text-muted uppercase">
                      Predictions paused
                    </p>
                    <p className="mt-0.5 font-medium text-ink-2">
                      {effectiveConnection === 'offline'
                        ? 'Reconnect to check live prediction eligibility.'
                        : 'Reconnecting to verify the current over…'}
                    </p>
                  </div>
                </div>
              ))}

            {isOverviewDesktop && view && (
              <div className="hidden space-y-4 lg:block">
                <CurrentPartnershipCard view={view} />
                <MatchLeadersCard view={view} />
              </div>
            )}

            {/* Shared Leaderboard instance: compact Top-5 preview on Overview, full on Predictions */}
            <div
              className={visClass(mobileTab === 'predict', isOverviewDesktop || isPredictDesktop)}
            >
              <LeaderboardPanel
                matchId={matchId}
                onPredictClick={isOverviewDesktop && isPredictionLive ? goToPredict : undefined}
                previewLimit={isOverviewDesktop ? 5 : undefined}
                onViewAll={isOverviewDesktop ? goToPredict : undefined}
              />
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
      {shareOpen && (
        <Suspense fallback={null}>
          <ShareScorecardDialog
            open={shareOpen}
            onClose={() => setShareOpen(false)}
            liveView={view}
          />
        </Suspense>
      )}
      {notifOpen && (
        <Suspense fallback={null}>
          <NotificationSettingsDialog
            open={notifOpen}
            onClose={() => setNotifOpen(false)}
            controller={notifications}
            onClearOffline={handleClearOffline}
            offlineSavingDisabled={offlineSavingDisabled}
            onResumeOffline={handleResumeOffline}
          />
        </Suspense>
      )}
      <NotificationToasts toasts={notifications.toasts} onDismiss={notifications.dismissToast} />
    </div>
  );
}

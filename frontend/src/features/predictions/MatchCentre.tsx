import { useCallback, useEffect, useRef, useState } from 'react';
import {
  IconAsk,
  IconChat,
  IconLive,
  IconPredict,
  IconScorecard,
  IconTrophy,
} from '@/components/Icons';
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

type PrimaryTab = 'live' | 'scorecard';
type SideTab = 'predict' | 'chat' | 'ask' | 'board';
type MobileTab = 'live' | 'scorecard' | 'predict' | 'chat' | 'ask';

const MINI_DOT: Record<Connection, string> = {
  connecting: 'bg-muted',
  live: 'bg-accent kb-live-dot',
  reconnecting: 'bg-warn kb-live-dot',
  stale: 'bg-warn kb-live-dot',
  offline: 'bg-bad',
};

const MOBILE_NAV: ReadonlyArray<{
  id: MobileTab;
  label: string;
  renderIcon: () => React.ReactNode;
}> = [
  { id: 'live', label: 'Live', renderIcon: () => <IconLive /> },
  { id: 'scorecard', label: 'Scorecard', renderIcon: () => <IconScorecard /> },
  { id: 'predict', label: 'Predict', renderIcon: () => <IconPredict /> },
  { id: 'chat', label: 'Chat', renderIcon: () => <IconChat /> },
  { id: 'ask', label: 'Ask', renderIcon: () => <IconAsk /> },
];

const SIDE_TABS: ReadonlyArray<{ id: SideTab; label: string; renderIcon: () => React.ReactNode }> =
  [
    { id: 'predict', label: 'Predict', renderIcon: () => <IconPredict className="h-4 w-4" /> },
    { id: 'chat', label: 'Chat', renderIcon: () => <IconChat className="h-4 w-4" /> },
    { id: 'ask', label: 'Ask', renderIcon: () => <IconAsk className="h-4 w-4" /> },
    { id: 'board', label: 'Board', renderIcon: () => <IconTrophy className="h-4 w-4" /> },
  ];

import { AskMatchPanel } from '@/features/ask/AskMatchPanel';

/**
 * Broadcast-inspired Live Cricket Match Centre.
 * Connects ONE shared live WebSocket stream to the hero scoreboard, crease stats, timeline,
 * commentary, full scorecard, predictions, leaderboard, fan chat, and grounded Ask panel.
 */
export function MatchCentre({ matchId = 'demo' }: { matchId?: string }) {
  useClearPrivatePredictionCache(matchId);
  const cycleRef = useRef<number | null>(null);
  const chatBridgeRef = useRef<FanChatBridge | null>(null);
  const heroWrapRef = useRef<HTMLDivElement>(null);
  const feedback = useSettlementFeedback(matchId, cycleRef);

  const [primaryTab, setPrimaryTab] = useState<PrimaryTab>('live');
  const [sideTab, setSideTab] = useState<SideTab>('predict');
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
    if (view) {
      cycleRef.current = view.cycle;
    }
  }, [view]);

  // Show compact sticky mini-scorebar on mobile once the hero scoreboard scrolls out of view.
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

  const selectMobileTab = (tab: MobileTab) => {
    setMobileTab(tab);
    if (tab === 'live' || tab === 'scorecard') setPrimaryTab(tab);
    else setSideTab(tab);
  };

  const showLiveDesktop = primaryTab === 'live';
  const showScorecardDesktop = primaryTab === 'scorecard';
  const showPredictDesktop = sideTab === 'predict';
  const showPredictMobile = mobileTab === 'predict';
  const showBoardDesktop = sideTab === 'board';

  const predictOnlyClass = showPredictMobile
    ? showPredictDesktop
      ? 'block'
      : 'lg:hidden'
    : showPredictDesktop
      ? 'hidden lg:block'
      : 'hidden';

  const leaderboardClass = showPredictMobile
    ? showPredictDesktop || showBoardDesktop
      ? 'block'
      : 'lg:hidden'
    : showPredictDesktop || showBoardDesktop
      ? 'hidden lg:block'
      : 'hidden';

  return (
    <div className="mx-auto max-w-[1380px] px-3 pt-3 pb-24 sm:px-5 sm:pt-4 lg:px-6 lg:pb-10">
      {/* Mobile sticky mini-scorebar */}
      {showMiniBar && view && (
        <div
          aria-label="Live score summary"
          className="fixed inset-x-0 top-13 z-30 flex items-center justify-between border-b border-line-strong bg-elevated/95 px-4 py-2 text-xs backdrop-blur-md lg:hidden"
        >
          <span className="font-bold text-ink tabular-nums">
            {view.battingTeam.code}{' '}
            <span className="font-display text-base">
              {view.runs}/{view.wickets}
            </span>{' '}
            <span className="font-normal text-ink-2">({view.overs} ov)</span>
          </span>
          <span className="inline-flex items-center gap-1.5 font-semibold tracking-wider text-ink-2 uppercase">
            <span
              className={`h-1.5 w-1.5 rounded-full ${MINI_DOT[connection]}`}
              aria-hidden="true"
            />
            {connection === 'live' ? 'Live' : connection}
          </span>
        </div>
      )}

      {/* Full-width Hero Scoreboard */}
      <div ref={heroWrapRef}>
        <HeroScoreboard view={view} connection={connection} error={error} />
      </div>

      {/* Desktop balanced two-column layout (~65% primary / ~35% secondary) */}
      <div className="mt-4 grid grid-cols-1 gap-4 lg:mt-5 lg:grid-cols-12 lg:items-start lg:gap-5">
        {/* PRIMARY COLUMN */}
        <div
          className={`min-w-0 space-y-4 lg:col-span-8 lg:block ${
            mobileTab === 'live' || mobileTab === 'scorecard' ? 'block' : 'hidden'
          }`}
        >
          {/* Desktop primary tabs (Live / Scorecard) */}
          <div
            role="tablist"
            aria-label="Match view"
            className="hidden gap-1 rounded-xl border border-line bg-surface p-1 lg:inline-flex"
          >
            {(
              [
                ['live', 'Live Match', <IconLive key="l" className="h-4 w-4" />],
                ['scorecard', 'Full Scorecard', <IconScorecard key="s" className="h-4 w-4" />],
              ] as const
            ).map(([id, label, icon]) => {
              const active = primaryTab === id;
              return (
                <button
                  key={id}
                  type="button"
                  role="tab"
                  aria-selected={active}
                  onClick={() => {
                    setPrimaryTab(id);
                    setMobileTab(id);
                    if (id === 'scorecard') refreshSnapshot();
                  }}
                  className={`inline-flex min-h-9 items-center gap-2 rounded-lg px-4 text-xs font-bold transition ${
                    active
                      ? 'bg-elevated text-accent shadow-sm'
                      : 'text-ink-2 hover:bg-surface-2 hover:text-ink'
                  }`}
                >
                  {icon}
                  {label}
                </button>
              );
            })}
          </div>

          {/* LIVE VIEW */}
          <div
            className={`space-y-4 ${
              mobileTab === 'live' || (showLiveDesktop && mobileTab !== 'scorecard')
                ? showLiveDesktop
                  ? 'block'
                  : 'lg:hidden'
                : 'hidden'
            }`}
          >
            {view && <CurrentPlayers view={view} />}
            <DeliveryTimeline recent={view?.recent ?? []} />
            <CommentaryFeed recent={view?.recent ?? []} />
          </div>

          {/* SCORECARD VIEW */}
          <div
            className={
              mobileTab === 'scorecard'
                ? 'block'
                : showScorecardDesktop
                  ? 'hidden lg:block'
                  : 'hidden'
            }
          >
            <FullScorecard view={view} />
          </div>
        </div>

        {/* SECONDARY COLUMN */}
        <aside
          aria-label="Match interactions"
          className={`min-w-0 space-y-4 lg:col-span-4 lg:block ${
            mobileTab === 'predict' || mobileTab === 'chat' || mobileTab === 'ask'
              ? 'block'
              : 'hidden'
          }`}
        >
          {/* Desktop secondary tab rail */}
          <div
            role="tablist"
            aria-label="Interactive panels"
            className="hidden grid-cols-4 gap-1 rounded-xl border border-line bg-surface p-1 lg:grid"
          >
            {SIDE_TABS.map((t) => {
              const active = sideTab === t.id;
              return (
                <button
                  key={t.id}
                  type="button"
                  role="tab"
                  aria-selected={active}
                  onClick={() => setSideTab(t.id)}
                  className={`inline-flex min-h-9 items-center justify-center gap-1.5 rounded-lg px-2 text-xs font-bold transition ${
                    active
                      ? 'bg-elevated text-accent'
                      : 'text-ink-2 hover:bg-surface-2 hover:text-ink'
                  }`}
                >
                  {t.renderIcon()}
                  <span>{t.label}</span>
                </button>
              );
            })}
          </div>

          {/* Predictions + personal history + single shared Leaderboard instance */}
          <div className={predictOnlyClass}>
            <PredictionPanel
              matchId={matchId}
              view={view}
              connection={connection}
              onRefreshSnapshot={refreshSnapshot}
              notice={feedback.notice}
              onDismissNotice={feedback.dismissNotice}
            />
          </div>

          <div className={predictOnlyClass}>
            <PredictionHistoryPanel matchId={matchId} />
          </div>

          <div className={leaderboardClass}>
            <LeaderboardPanel matchId={matchId} />
          </div>

          {/* Fan Chat — always mounted so live WS messages never drop when switching tabs */}
          <div
            className={
              mobileTab === 'chat' ? 'block' : sideTab === 'chat' ? 'hidden lg:block' : 'hidden'
            }
          >
            <FanChatPanel matchId={matchId} connection={connection} bridgeRef={chatBridgeRef} />
          </div>

          {/* Ask the Match — always mounted so history & inputs persist when switching tabs */}
          <div
            className={
              mobileTab === 'ask' ? 'block' : sideTab === 'ask' ? 'hidden lg:block' : 'hidden'
            }
          >
            <AskMatchPanel matchId={matchId} view={view} />
          </div>
        </aside>
      </div>

      {/* Mobile bottom navigation bar */}
      <nav
        aria-label="Match centre navigation"
        className="pb-safe fixed inset-x-0 bottom-0 z-40 border-t border-line-strong bg-surface/96 backdrop-blur-md lg:hidden"
      >
        <div className="mx-auto grid max-w-lg grid-cols-5">
          {MOBILE_NAV.map((item) => {
            const active = mobileTab === item.id;
            return (
              <button
                key={item.id}
                type="button"
                aria-current={active ? 'page' : undefined}
                onClick={() => {
                  selectMobileTab(item.id);
                  if (item.id === 'scorecard') refreshSnapshot();
                }}
                className={`flex min-h-14 flex-col items-center justify-center gap-0.5 px-1 text-[10px] font-semibold transition ${
                  active ? 'text-accent' : 'text-ink-2 hover:text-ink'
                }`}
              >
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

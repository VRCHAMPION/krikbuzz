import { useCallback, useEffect, useRef } from 'react';
import { AskMatchPanel } from '@/features/ask/AskMatchPanel';
import { FanChatPanel, type FanChatBridge } from '@/features/chat/FanChatPanel';
import { LiveMatchView } from '@/features/live/LiveMatchPanel';
import type { ChatEvent } from '@/lib/api/chat';
import { useLiveMatch } from '@/lib/live/useLiveMatch';
import { LeaderboardPanel } from './LeaderboardPanel';
import { PredictionHistoryPanel } from './PredictionHistoryPanel';
import { PredictionPanel } from './PredictionPanel';
import { useClearPrivatePredictionCache, useSettlementFeedback } from './usePredictions';

/** Connects one shared live WebSocket stream to the scoreboard, predictions, rankings and chat. */
export function MatchCentre({ matchId = 'demo' }: { matchId?: string }) {
  useClearPrivatePredictionCache(matchId);
  const cycleRef = useRef<number | null>(null);
  const chatBridgeRef = useRef<FanChatBridge | null>(null);
  const feedback = useSettlementFeedback(matchId, cycleRef);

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

  return (
    <>
      <LiveMatchView view={view} connection={connection} error={error} />
      <PredictionPanel
        matchId={matchId}
        view={view}
        connection={connection}
        onRefreshSnapshot={refreshSnapshot}
        notice={feedback.notice}
        onDismissNotice={feedback.dismissNotice}
      />
      <FanChatPanel matchId={matchId} connection={connection} bridgeRef={chatBridgeRef} />
      <AskMatchPanel matchId={matchId} view={view} />
      <LeaderboardPanel matchId={matchId} />
      <PredictionHistoryPanel matchId={matchId} />
    </>
  );
}

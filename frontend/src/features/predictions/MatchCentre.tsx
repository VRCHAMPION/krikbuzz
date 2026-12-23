import { useCallback, useEffect, useRef } from 'react';
import { LiveMatchView } from '@/features/live/LiveMatchPanel';
import { useLiveMatch } from '@/lib/live/useLiveMatch';
import { LeaderboardPanel } from './LeaderboardPanel';
import { PredictionHistoryPanel } from './PredictionHistoryPanel';
import { PredictionPanel } from './PredictionPanel';
import { useClearPrivatePredictionCache, useSettlementFeedback } from './usePredictions';

/** Connects one shared live WebSocket stream to the scoreboard, predictions and rankings. */
export function MatchCentre({ matchId = 'demo' }: { matchId?: string }) {
  useClearPrivatePredictionCache(matchId);
  const cycleRef = useRef<number | null>(null);
  const feedback = useSettlementFeedback(matchId, cycleRef);

  const onOverSettled = useCallback(
    (event: Parameters<typeof feedback.handleOverSettled>[0]) => {
      void feedback.handleOverSettled(event);
    },
    [feedback],
  );

  const { view, connection, error, refreshSnapshot } = useLiveMatch(matchId, {
    onOverSettled,
    onLeaderboardUpdated: feedback.handleLeaderboardUpdated,
    onReconnected: feedback.handleReconnected,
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
      <LeaderboardPanel matchId={matchId} />
      <PredictionHistoryPanel matchId={matchId} />
    </>
  );
}

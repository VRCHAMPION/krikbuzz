import { useLiveMatch, type Connection } from '@/lib/live/useLiveMatch';
import type { LiveView } from '@/lib/live/liveState';
import { CommentaryFeed } from './CommentaryFeed';
import { CurrentPlayers } from './CurrentPlayers';
import { DeliveryTimeline } from './DeliveryTimeline';
import { HeroScoreboard } from './HeroScoreboard';

export interface LiveMatchViewProps {
  view: LiveView | null;
  connection: Connection;
  error: string | null;
}

/** Composed live scoreboard + crease + timeline + commentary (used by tests and standalone views). */
export function LiveMatchView({ view, connection, error }: LiveMatchViewProps) {
  return (
    <div className="space-y-4">
      <HeroScoreboard view={view} connection={connection} error={error} />
      {view && <CurrentPlayers view={view} />}
      {view && <DeliveryTimeline recent={view.recent} />}
      {view && <CommentaryFeed recent={view.recent} />}
    </div>
  );
}

/** Standalone live match panel that owns its own socket (kept for existing tests). */
export function LiveMatchPanel({ matchId = 'demo' }: { matchId?: string }) {
  const { view, connection, error } = useLiveMatch(matchId);
  return <LiveMatchView view={view} connection={connection} error={error} />;
}

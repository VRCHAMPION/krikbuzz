import { apiGet } from './client';

export type SummaryLanguage = 'en' | 'hi' | 'hinglish';

export interface SummaryHighlightItem {
  factKey: string;
  text: string;
}

export interface StoredSummaryView {
  matchId: string;
  cycle: number;
  summaryType: 'innings' | 'match' | 'live_recap';
  innings: number;
  status: 'pending' | 'in_progress' | 'ready' | 'fallback' | 'unavailable' | 'live_recap';
  sourceSeq: number;
  headline: string | null;
  summary: string | null;
  highlights: SummaryHighlightItem[];
  source: string;
  language?: SummaryLanguage;
  provider?: string | null;
  model?: string | null;
  winner?: string | null;
  resultText?: string | null;
  scores?: Record<string, unknown>;
  topBatter?: {
    id: string;
    name: string;
    runs: number;
    balls: number;
    fours: number;
    sixes: number;
    strikeRate: number | null;
    teamSharePct?: number;
  } | null;
  topBowler?: {
    id: string;
    name: string;
    wickets: number;
    runs: number;
    overs: string;
    economy: number | null;
  } | null;
  bestPartnership?: {
    runs: number;
    legalBalls: number;
    batters: Array<{ id: string; name: string; runs: number }>;
  } | null;
}

export interface HighlightEventView {
  id: string;
  cycle: number;
  innings: number;
  seq: number;
  label: string;
  kind: 'wicket' | 'boundary' | 'milestone' | 'partnership' | 'over' | 'result';
  importance: 'high' | 'medium' | 'low';
  title: string;
  description: string;
  scoreText: string;
  playerName?: string | null;
  evidenceSeqs: number[];
}

export interface TurningPointView {
  id: string;
  cycle: number;
  innings: number;
  fromSeq: number;
  toSeq: number;
  oversLabel: string;
  category: string;
  classification: string;
  title: string;
  description: string;
  reason: string;
  metricLabel: string;
}

export interface PhaseBreakdownView {
  name: string;
  overRange: string;
  status: 'completed' | 'active' | 'future';
  runs: number;
  wickets: number;
  legalBalls: number;
  overs: string;
  runRate: number | null;
  boundaries: number;
  dotBalls: number;
}

export interface ChaseIntelligenceView {
  status: 'not_started' | 'in_progress' | 'won' | 'tied' | 'all_out' | 'overs_exhausted';
  battingTeam: string;
  target: number;
  runs: number;
  wickets: number;
  runsRemaining: number;
  ballsRemaining: number;
  wicketsRemaining: number;
  overs: string;
  currentRunRate: number | null;
  requiredRunRate: number | null;
  runsPerBall: number | null;
  lastTwoOversRuns: number | null;
  lastTwoOversRate: number | null;
  rateDelta: number | null;
  crrProjectedScore: number | null;
  projectedNote: string | null;
  observation: string;
}

export interface MatchIntelligenceResponse {
  matchId: string;
  cycle: number;
  cycleStatus: string;
  innings: number;
  asOfSeq: number;
  language: SummaryLanguage;
  recap: StoredSummaryView;
  chase: ChaseIntelligenceView | null;
  phases: PhaseBreakdownView[];
  playerInsights: {
    topBatter: StoredSummaryView['topBatter'];
    topBowler: StoredSummaryView['topBowler'];
    mostEconomicalBowler: {
      id: string;
      name: string;
      economy: number | null;
      overs: string;
      runs: number;
      wickets: number;
      minLegalBalls: number;
    } | null;
    mostBoundaries: {
      id: string;
      name: string;
      fours: number;
      sixes: number;
      total: number;
    } | null;
  };
  bestPartnership: StoredSummaryView['bestPartnership'];
  highlights: HighlightEventView[];
  turningPoints: TurningPointView[];
  previousCompleted: StoredSummaryView | null;
  recentCompleted: StoredSummaryView[];
}

export interface CatchUpBlockView {
  innings: number;
  team: string;
  fromScore: string;
  toScore: string;
  runsAdded: number;
  wicketsLost: number;
  legalBalls: number;
  fours: number;
  sixes: number;
  fromSeq: number;
  toSeq: number;
  fromLabel?: string;
  toLabel?: string;
}

export interface CatchUpApiResponse {
  cycle: number;
  cycleChanged: boolean;
  previousCycle: number | null;
  previousResult: { cycle?: number; result?: { text?: string } } | null;
  rangeLabel: string;
  deliveries: number;
  blocks: CatchUpBlockView[];
  highlights: HighlightEventView[];
  narrative: string;
  language: SummaryLanguage;
  source: string;
  asOfSeq: number;
}

export interface InningsSummaryEvent {
  type: 'innings_summary';
  matchId: string;
  cycle: number;
  summaryType: 'innings' | 'match';
  innings: number;
  status: string;
  headline: string;
  highlights: SummaryHighlightItem[];
}

export async function fetchMatchIntelligence(
  matchId: string,
  opts: { cycle?: number; lang?: SummaryLanguage; signal?: AbortSignal } = {},
): Promise<MatchIntelligenceResponse> {
  const q = new URLSearchParams();
  if (opts.cycle) q.set('cycle', String(opts.cycle));
  if (opts.lang) q.set('lang', opts.lang);
  const qs = q.toString();
  return apiGet<MatchIntelligenceResponse>(
    `/api/matches/${matchId}/intelligence${qs ? `?${qs}` : ''}`,
    opts.signal,
  );
}

export async function fetchCatchUpReport(
  matchId: string,
  opts: {
    sinceSeq?: number;
    sinceCycle?: number;
    overs?: number;
    balls?: number;
    currentInnings?: boolean;
    lang?: SummaryLanguage;
    signal?: AbortSignal;
  } = {},
): Promise<CatchUpApiResponse> {
  const q = new URLSearchParams();
  if (opts.sinceSeq !== undefined) q.set('sinceSeq', String(opts.sinceSeq));
  if (opts.sinceCycle !== undefined) q.set('sinceCycle', String(opts.sinceCycle));
  if (opts.overs !== undefined) q.set('overs', String(opts.overs));
  if (opts.balls !== undefined) q.set('balls', String(opts.balls));
  if (opts.currentInnings) q.set('currentInnings', 'true');
  if (opts.lang) q.set('lang', opts.lang);
  const qs = q.toString();
  return apiGet<CatchUpApiResponse>(
    `/api/matches/${matchId}/catch-up${qs ? `?${qs}` : ''}`,
    opts.signal,
  );
}

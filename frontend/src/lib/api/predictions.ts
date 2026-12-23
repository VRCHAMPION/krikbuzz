import { apiRequest } from './client';

export type PredictionBucket = '0-5' | '6-10' | '11+';
export type PredictionStatus = 'pending' | 'settled' | 'void';
export type LeaderboardScope = 'all' | 'cycle';
export type HistoryScope = 'recent' | 'current' | 'pending' | 'settled' | 'void' | 'all';

export interface Prediction {
  id: number;
  matchId: string;
  cycle: number;
  innings: number;
  over: number;
  bucket: PredictionBucket;
  status: PredictionStatus;
  createdAt: string;
  truncated?: boolean;
  actualRuns?: number | null;
  actualBucket?: PredictionBucket | null;
  points?: number | null;
  voidReason?: string | null;
  settledAt?: string | null;
}

export interface PredictionStats {
  submitted: number;
  pending: number;
  settled: number;
  void: number;
  exact: number;
  adjacent: number;
  incorrect: number;
  points: number;
  accuracy: number;
  currentStreak: number;
  longestStreak: number;
  rank: number | null;
}

export interface SubmitPredictionInput {
  innings: number;
  over: number;
  bucket: PredictionBucket;
  cycle: number;
}

export interface SubmitPredictionResponse {
  prediction: Prediction;
}

export interface LeaderboardEntry {
  rank: number;
  userId: string;
  name: string;
  points: number;
  settled: number;
  exact: number;
  adjacent: number;
  incorrect: number;
  accuracy: number;
  currentStreak?: number;
  longestStreak?: number;
}

export interface LeaderboardResponse {
  leaderboard: LeaderboardEntry[];
  scope: LeaderboardScope;
  cycle: number;
  asOf: string;
  tiePolicy: string;
  me?: LeaderboardEntry | null;
}

export interface MyPredictionsResponse {
  predictions: Prediction[];
  stats: PredictionStats;
}

export function submitPrediction(
  matchId: string,
  input: SubmitPredictionInput,
  token: string,
  signal?: AbortSignal,
): Promise<SubmitPredictionResponse> {
  return apiRequest<SubmitPredictionResponse>(`/api/matches/${matchId}/predictions`, {
    method: 'POST',
    body: {
      innings: input.innings,
      over: input.over,
      bucket: input.bucket,
      cycle: input.cycle,
    },
    token,
    signal,
  });
}

export function fetchLeaderboard(
  matchId: string,
  options: {
    scope: LeaderboardScope;
    limit?: number;
    token?: string | null;
    signal?: AbortSignal;
  },
): Promise<LeaderboardResponse> {
  const limit = options.limit ?? 50;
  return apiRequest<LeaderboardResponse>(
    `/api/matches/${matchId}/leaderboard?scope=${options.scope}&limit=${limit}`,
    { token: options.token, signal: options.signal },
  );
}

export function fetchMyPredictions(
  matchId: string,
  options: {
    scope: HistoryScope;
    limit?: number;
    token: string;
    signal?: AbortSignal;
  },
): Promise<MyPredictionsResponse> {
  const limit = options.limit ?? 50;
  return apiRequest<MyPredictionsResponse>(
    `/api/matches/${matchId}/predictions/me?scope=${options.scope}&limit=${limit}`,
    { token: options.token, signal: options.signal },
  );
}

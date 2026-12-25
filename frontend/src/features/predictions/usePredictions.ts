import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useCallback, useEffect, useRef, useState } from 'react';
import { ApiError } from '@/lib/api/client';
import {
  fetchLeaderboard,
  fetchMyPredictions,
  submitPrediction,
  type HistoryScope,
  type LeaderboardScope,
  type Prediction,
  type PredictionBucket,
  type SubmitPredictionInput,
} from '@/lib/api/predictions';
import { useAuth } from '@/lib/auth/useAuth';
import type { OverSettledEvent } from '@/lib/live/useLiveMatch';

export const predictionKeys = {
  leaderboard: (matchId: string, scope: LeaderboardScope, userId: string) =>
    ['leaderboard', matchId, scope, userId] as const,
  leaderboardAll: (matchId: string) => ['leaderboard', matchId] as const,
  myPredictions: (matchId: string, scope: HistoryScope, userId: string) =>
    ['predictions', 'me', matchId, scope, userId] as const,
  myPredictionsAll: (matchId: string) => ['predictions', 'me', matchId] as const,
};

/** Removes cached private prediction data whenever the user signs out or switches accounts. */
export function useClearPrivatePredictionCache(matchId: string): void {
  const { user } = useAuth();
  const queryClient = useQueryClient();
  const prevUserRef = useRef<string | null>(null);

  useEffect(() => {
    const nextUser = user?.id ?? null;
    if (prevUserRef.current !== null && prevUserRef.current !== nextUser) {
      // Remove only the previous account's entries so the new account's in-flight query is not cancelled.
      queryClient.removeQueries({
        queryKey: predictionKeys.myPredictionsAll(matchId),
        predicate: (query) => query.queryKey[4] !== nextUser,
      });
      queryClient.removeQueries({
        queryKey: predictionKeys.leaderboardAll(matchId),
        predicate: (query) => query.queryKey[3] !== (nextUser ?? 'anon'),
      });
    }
    prevUserRef.current = nextUser;
  }, [user?.id, matchId, queryClient]);
}

export function useLeaderboard(matchId: string, scope: LeaderboardScope, limit = 50) {
  const { user, token, status } = useAuth();
  const userKey = status === 'authenticated' && user ? user.id : 'anon';
  return useQuery({
    queryKey: predictionKeys.leaderboard(matchId, scope, userKey),
    queryFn: ({ signal }) =>
      fetchLeaderboard(matchId, {
        scope,
        limit,
        token: status === 'authenticated' ? token : null,
        signal,
      }),
    staleTime: 2_000,
    retry: 1,
  });
}

export function useMyPredictions(matchId: string, scope: HistoryScope, limit = 50) {
  const { user, token, status } = useAuth();
  const enabled = status === 'authenticated' && Boolean(user && token);
  const userKey = user?.id ?? 'none';
  return useQuery({
    queryKey: predictionKeys.myPredictions(matchId, scope, userKey),
    queryFn: ({ signal }) =>
      fetchMyPredictions(matchId, {
        scope,
        limit,
        token: token!,
        signal,
      }),
    enabled,
    staleTime: 2_000,
    retry: 1,
  });
}

export type SubmitOutcome =
  | { kind: 'accepted'; prediction: Prediction }
  | { kind: 'exists'; prediction: Prediction }
  | { kind: 'closed'; message: string }
  | { kind: 'ambiguous'; prediction: Prediction | null; message: string }
  | { kind: 'error'; message: string; status: number; code: string };

export function useSubmitPrediction(matchId: string, onClosed?: () => void) {
  const { token, user } = useAuth();
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: async (input: SubmitPredictionInput): Promise<SubmitOutcome> => {
      if (!token || !user) {
        return {
          kind: 'error',
          status: 401,
          code: 'AUTHENTICATION_REQUIRED',
          message: 'Please sign in to submit a prediction.',
        };
      }
      try {
        const res = await submitPrediction(matchId, input, token);
        await queryClient.invalidateQueries({
          queryKey: predictionKeys.myPredictionsAll(matchId),
        });
        return { kind: 'accepted', prediction: res.prediction };
      } catch (err) {
        if (!(err instanceof ApiError)) {
          return { kind: 'error', status: 0, code: 'UNKNOWN', message: 'Could not submit.' };
        }
        if (err.status === 409 && err.code === 'PREDICTION_EXISTS') {
          const payload = err.data as { prediction?: Prediction } | undefined;
          if (payload?.prediction) {
            await queryClient.invalidateQueries({
              queryKey: predictionKeys.myPredictionsAll(matchId),
            });
            return { kind: 'exists', prediction: payload.prediction };
          }
        }
        if (err.status === 409 && err.code === 'PREDICTION_CLOSED') {
          onClosed?.();
          return {
            kind: 'closed',
            message: 'That over has already started. Window refreshed.',
          };
        }
        if (err.isNetworkError) {
          // Ambiguous outcome: never auto-retry POST. Check authoritative server state first.
          try {
            const state = await fetchMyPredictions(matchId, {
              scope: 'current',
              limit: 50,
              token,
            });
            const found = state.predictions.find(
              (p) =>
                p.cycle === input.cycle && p.innings === input.innings && p.over === input.over,
            );
            await queryClient.invalidateQueries({
              queryKey: predictionKeys.myPredictionsAll(matchId),
            });
            if (found) {
              return { kind: 'exists', prediction: found };
            }
            return {
              kind: 'ambiguous',
              prediction: null,
              message:
                'Connection dropped before confirmation. No saved prediction was found; you may retry.',
            };
          } catch {
            return {
              kind: 'ambiguous',
              prediction: null,
              message: 'Connection dropped. Check your prediction history before retrying.',
            };
          }
        }
        if (err.status === 400) {
          return {
            kind: 'error',
            status: 400,
            code: err.code,
            message: 'Please choose a valid innings, over, and runs bucket.',
          };
        }
        if (err.status === 401) {
          return {
            kind: 'error',
            status: 401,
            code: err.code,
            message: 'Your session expired. Please sign in again.',
          };
        }
        if (err.status === 404) {
          return {
            kind: 'error',
            status: 404,
            code: err.code,
            message: 'This match is currently unavailable.',
          };
        }
        if (err.status === 429) {
          return {
            kind: 'error',
            status: 429,
            code: err.code,
            message: 'Too many prediction attempts. Please wait a moment and try again.',
          };
        }
        if (err.status === 503) {
          return {
            kind: 'error',
            status: 503,
            code: err.code,
            message: 'Predictions are temporarily unavailable. Please try again shortly.',
          };
        }
        return {
          kind: 'error',
          status: err.status,
          code: err.code,
          message: 'Could not save your prediction. Please try again.',
        };
      }
    },
  });
}

export interface SettlementToast {
  key: string;
  userId: string;
  cycle: number;
  innings: number;
  over: number;
  bucket: PredictionBucket;
  actualBucket?: PredictionBucket | null;
  points?: number | null;
  truncated?: boolean;
  voided?: boolean;
  message: string;
}

export function formatSettlementMessage(prediction: Prediction): string {
  if (prediction.status === 'void') {
    return 'Prediction voided. No points changed.';
  }
  if (prediction.points === 10) return 'Correct prediction! +10 points';
  if (prediction.points === 3) return 'Close call! +3 points';
  return 'Prediction missed. 0 points';
}

export function useSettlementFeedback(
  matchId: string,
  currentCycleRef: { readonly current: number | null },
) {
  const { user, token, status } = useAuth();
  const queryClient = useQueryClient();
  const seenRef = useRef<Set<string>>(new Set());
  const [notice, setNotice] = useState<SettlementToast | null>(null);
  const debounceRef = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);

  // Clear deduplication set on logout or account switch.
  useEffect(() => {
    seenRef.current.clear();
  }, [user?.id]);

  useEffect(() => () => clearTimeout(debounceRef.current), []);

  const refreshLeaderboard = useCallback(() => {
    clearTimeout(debounceRef.current);
    debounceRef.current = setTimeout(() => {
      void queryClient.invalidateQueries({ queryKey: predictionKeys.leaderboardAll(matchId) });
    }, 150);
  }, [matchId, queryClient]);

  const handleOverSettled = useCallback(
    async (event: OverSettledEvent) => {
      const currentCycle = currentCycleRef.current;
      if (currentCycle !== null && event.cycle < currentCycle) return;
      await queryClient.invalidateQueries({ queryKey: predictionKeys.leaderboardAll(matchId) });
      if (status !== 'authenticated' || !token || !user) return;
      await queryClient.invalidateQueries({ queryKey: predictionKeys.myPredictionsAll(matchId) });

      try {
        const res = await fetchMyPredictions(matchId, { scope: 'recent', limit: 50, token });
        const match = res.predictions.find(
          (p) =>
            p.cycle === event.cycle &&
            p.innings === event.innings &&
            p.over === event.over &&
            (p.status === 'settled' || p.status === 'void'),
        );
        if (!match) return;
        const key = `${user.id}:${match.cycle}:${match.innings}:${match.over}:${match.status}`;
        if (seenRef.current.has(key)) return;
        seenRef.current.add(key);
        setNotice({
          key,
          userId: user.id,
          cycle: match.cycle,
          innings: match.innings,
          over: match.over,
          bucket: match.bucket,
          actualBucket: match.actualBucket,
          points: match.points,
          truncated: match.truncated,
          voided: match.status === 'void',
          message: formatSettlementMessage(match),
        });
      } catch {
        // Authoritative REST state will recover on next query/reconnect.
      }
    },
    [currentCycleRef, matchId, queryClient, status, token, user],
  );

  const handleReconnected = useCallback(() => {
    void queryClient.invalidateQueries({ queryKey: predictionKeys.leaderboardAll(matchId) });
    if (status === 'authenticated') {
      void queryClient.invalidateQueries({ queryKey: predictionKeys.myPredictionsAll(matchId) });
    }
  }, [matchId, queryClient, status]);

  const dismissNotice = useCallback(() => setNotice(null), []);
  const visibleNotice = notice && user && notice.userId === user.id ? notice : null;

  return {
    notice: visibleNotice,
    dismissNotice,
    handleOverSettled,
    handleLeaderboardUpdated: refreshLeaderboard,
    handleReconnected,
  };
}

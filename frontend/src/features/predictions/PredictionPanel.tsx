import { useState } from 'react';
import { useAuthModal } from '@/features/auth/AuthModalContext';
import type { Prediction, PredictionBucket } from '@/lib/api/predictions';
import { useAuth } from '@/lib/auth/useAuth';
import type { LiveView } from '@/lib/live/liveState';
import type { Connection } from '@/lib/live/useLiveMatch';
import { useMyPredictions, useSubmitPrediction, type SettlementToast } from './usePredictions';

const BUCKETS: ReadonlyArray<{ value: PredictionBucket; label: string }> = [
  { value: '0-5', label: '0–5 runs' },
  { value: '6-10', label: '6–10 runs' },
  { value: '11+', label: '11+ runs' },
];

interface PredictionPanelProps {
  matchId?: string;
  view: LiveView | null;
  connection: Connection;
  onRefreshSnapshot: () => void;
  notice: SettlementToast | null;
  onDismissNotice: () => void;
}

interface ScopedState<T> {
  key: string;
  value: T;
}

export function PredictionPanel({
  matchId = 'demo',
  view,
  connection,
  onRefreshSnapshot,
  notice,
  onDismissNotice,
}: PredictionPanelProps) {
  const { status: authStatus } = useAuth();
  const { openAuthModal } = useAuthModal();
  const isAuthenticated = authStatus === 'authenticated';
  const myQuery = useMyPredictions(matchId, 'current', 50);
  const submit = useSubmitPrediction(matchId, onRefreshSnapshot);

  const target = view?.predictionWindow ?? null;
  const targetInnings = target?.innings ?? null;
  const targetOver = target?.nextOpenOver ?? null;
  const cycle = view?.cycle ?? null;
  const windowKey = `${cycle ?? 'x'}:${targetInnings ?? 'x'}:${targetOver ?? 'x'}`;

  const [selectedState, setSelectedState] = useState<ScopedState<PredictionBucket> | null>(null);
  const [feedbackState, setFeedbackState] = useState<ScopedState<{
    tone: 'ok' | 'warn' | 'bad';
    text: string;
  }> | null>(null);
  const [acceptedState, setAcceptedState] = useState<ScopedState<Prediction> | null>(null);

  const selected = selectedState?.key === windowKey ? selectedState.value : null;
  const feedback = feedbackState?.key === windowKey ? feedbackState.value : null;
  const acceptedLocal = acceptedState?.key === windowKey ? acceptedState.value : null;

  const existingPrediction: Prediction | null =
    (acceptedLocal &&
    acceptedLocal.cycle === cycle &&
    acceptedLocal.innings === targetInnings &&
    acceptedLocal.over === targetOver
      ? acceptedLocal
      : null) ??
    myQuery.data?.predictions.find(
      (p) => p.cycle === cycle && p.innings === targetInnings && p.over === targetOver,
    ) ??
    null;

  const isClosed = target === null || targetOver === null;
  const isOffline = connection === 'offline';
  const canSubmit =
    isAuthenticated &&
    !isClosed &&
    !isOffline &&
    !existingPrediction &&
    selected !== null &&
    !submit.isPending &&
    cycle !== null &&
    targetInnings !== null &&
    targetOver !== null;

  async function onSubmit() {
    if (
      !canSubmit ||
      !selected ||
      cycle === null ||
      targetInnings === null ||
      targetOver === null
    ) {
      return;
    }
    setFeedbackState(null);
    const submitKey = windowKey;
    const outcome = await submit.mutateAsync({
      innings: targetInnings,
      over: targetOver,
      bucket: selected,
      cycle,
    });
    if (outcome.kind === 'accepted') {
      setAcceptedState({ key: submitKey, value: outcome.prediction });
      setFeedbackState({
        key: submitKey,
        value: {
          tone: 'ok',
          text: `Prediction locked: ${outcome.prediction.bucket} runs for innings ${outcome.prediction.innings}, over ${outcome.prediction.over}.`,
        },
      });
    } else if (outcome.kind === 'exists') {
      setAcceptedState({ key: submitKey, value: outcome.prediction });
      setFeedbackState({
        key: submitKey,
        value: {
          tone: 'warn',
          text: `You already predicted ${outcome.prediction.bucket} runs for over ${outcome.prediction.over}.`,
        },
      });
    } else if (outcome.kind === 'closed') {
      setFeedbackState({ key: submitKey, value: { tone: 'warn', text: outcome.message } });
    } else if (outcome.kind === 'ambiguous') {
      setFeedbackState({ key: submitKey, value: { tone: 'warn', text: outcome.message } });
    } else {
      setFeedbackState({ key: submitKey, value: { tone: 'bad', text: outcome.message } });
    }
  }

  return (
    <section
      aria-labelledby="predict-title"
      className="rounded-xl border border-line bg-surface p-4"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 id="predict-title" className="text-lg font-semibold">
          Over Prediction
        </h2>
        <span className="text-xs text-muted">Exact +10 · Adjacent +3 · Opposite 0</span>
      </div>

      {notice && (
        <div
          role="status"
          aria-live="polite"
          className={`mt-3 flex items-start justify-between gap-2 rounded-md border px-3 py-2 text-sm ${
            notice.voided
              ? 'border-line bg-bg text-muted'
              : notice.points === 10
                ? 'border-ok text-ok'
                : notice.points === 3
                  ? 'border-accent text-accent'
                  : 'border-bad text-bad'
          }`}
        >
          <div>
            <p className="font-semibold">{notice.message}</p>
            <p className="text-xs text-muted">
              Match {notice.cycle} · Inn {notice.innings} Over {notice.over} · Pick: {notice.bucket}
              {notice.actualBucket ? ` · Actual: ${notice.actualBucket}` : ''}
              {notice.truncated ? ' (truncated over)' : ''}
            </p>
          </div>
          <button
            type="button"
            onClick={onDismissNotice}
            className="text-xs underline"
            aria-label="Dismiss result notification"
          >
            Dismiss
          </button>
        </div>
      )}

      {!view && <p className="mt-3 text-sm text-muted">Loading prediction window…</p>}

      {view && isClosed && (
        <p className="mt-3 text-sm text-muted">
          No upcoming eligible over is open right now. Waiting for the next match cycle.
        </p>
      )}

      {view && !isClosed && targetInnings !== null && targetOver !== null && (
        <div className="mt-3 space-y-3">
          <div className="text-sm">
            <p className="font-medium">
              Match {view.cycle} · Innings {targetInnings} · Over {targetOver} ·{' '}
              <span className="text-muted">{view.battingTeam.name}</span>
            </p>
            <p className="mt-0.5 text-xs text-muted">Locks when over {targetOver} begins</p>
          </div>

          {isOffline && (
            <p role="status" className="text-xs text-warn">
              Currently disconnected. Reconnecting before accepting new predictions.
            </p>
          )}

          {existingPrediction ? (
            <div role="status" className="rounded-md border border-ok/50 bg-bg px-3 py-2 text-sm">
              <p className="font-semibold text-ok">
                {existingPrediction.status === 'settled'
                  ? `Settled: ${existingPrediction.points ?? 0} pts (picked ${existingPrediction.bucket}, actual ${existingPrediction.actualBucket})`
                  : existingPrediction.status === 'void'
                    ? `Voided (${existingPrediction.bucket})`
                    : `Accepted: ${existingPrediction.bucket} runs`}
              </p>
              <p className="text-xs text-muted">One immutable prediction per fan per over.</p>
            </div>
          ) : (
            <>
              <div
                role="radiogroup"
                aria-label={`Predicted runs for innings ${targetInnings}, over ${targetOver}`}
                className="grid grid-cols-3 gap-2"
              >
                {BUCKETS.map((bucket) => {
                  const isSelected = selected === bucket.value;
                  return (
                    <button
                      key={bucket.value}
                      type="button"
                      role="radio"
                      aria-checked={isSelected}
                      disabled={!isAuthenticated || submit.isPending || isOffline}
                      onClick={() => setSelectedState({ key: windowKey, value: bucket.value })}
                      className={`min-h-11 rounded-lg border px-2 text-sm font-bold tabular-nums transition focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus disabled:opacity-50 ${
                        isSelected
                          ? 'border-predict bg-predict text-predict-ink'
                          : 'border-line-strong bg-surface-2 text-ink hover:border-predict/70'
                      }`}
                    >
                      {bucket.label}
                    </button>
                  );
                })}
              </div>

              {!isAuthenticated ? (
                <div className="flex items-center justify-between gap-2 rounded-lg border border-line bg-surface-2 px-3 py-2">
                  <p className="text-xs text-ink-2">Sign in to submit your prediction.</p>
                  <button
                    type="button"
                    onClick={() => openAuthModal('login')}
                    className="shrink-0 rounded-lg border border-predict/60 bg-predict/12 px-2.5 py-1 text-xs font-bold text-predict hover:bg-predict/20"
                  >
                    Sign in
                  </button>
                </div>
              ) : (
                <button
                  type="button"
                  disabled={!canSubmit}
                  onClick={() => void onSubmit()}
                  className="min-h-11 w-full rounded-lg bg-predict px-4 text-sm font-bold text-predict-ink transition hover:brightness-105 disabled:opacity-50"
                >
                  {submit.isPending ? 'Submitting…' : 'Submit prediction'}
                </button>
              )}
            </>
          )}

          {feedback && !(existingPrediction && feedback.tone === 'ok') && (
            <p
              role={feedback.tone === 'bad' ? 'alert' : 'status'}
              className={`text-sm ${
                feedback.tone === 'ok'
                  ? 'text-ok'
                  : feedback.tone === 'warn'
                    ? 'text-warn'
                    : 'text-bad'
              }`}
            >
              {feedback.text}
            </p>
          )}
        </div>
      )}
    </section>
  );
}

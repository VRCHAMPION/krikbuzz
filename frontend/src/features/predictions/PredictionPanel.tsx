import { useState } from 'react';
import { Check, Lock } from 'lucide-react';
import { useAuthModal } from '@/features/auth/AuthModalContext';
import type { Prediction, PredictionBucket } from '@/lib/api/predictions';
import { useAuth } from '@/lib/auth/useAuth';
import type { LiveView } from '@/lib/live/liveState';
import type { Connection } from '@/lib/live/useLiveMatch';
import { useMyPredictions, useSubmitPrediction, type SettlementToast } from './usePredictions';

const BUCKETS: ReadonlyArray<{ value: PredictionBucket; label: string; hint: string }> = [
  { value: '0-5', label: '0–5 runs', hint: 'Quiet over' },
  { value: '6-10', label: '6–10 runs', hint: 'Steady over' },
  { value: '11+', label: '11+ runs', hint: 'Big over' },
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
  const isDisconnected = connection !== 'live';
  const canSubmit =
    isAuthenticated &&
    !isClosed &&
    !isDisconnected &&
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
    <section aria-labelledby="predict-title" className="ed-card overflow-hidden">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line bg-surface-2 px-4 py-3">
        <div>
          <h2 id="predict-title" className="text-sm font-bold tracking-tight text-ink">
            Over Prediction
          </h2>
          {view && !isClosed && !isDisconnected && targetOver !== null && (
            <p className="text-xs font-medium text-ink-2">How many runs in Over {targetOver}?</p>
          )}
          {view && isDisconnected && (
            <p className="text-xs font-medium text-warn">
              {connection === 'offline'
                ? 'Offline — predictions paused'
                : 'Reconnecting — checking live window'}
            </p>
          )}
        </div>
        <span className="rounded-full border border-predict/30 bg-predict-bg px-2.5 py-0.5 text-[11px] font-bold text-predict">
          +10 exact · +3 close
        </span>
      </div>

      <div className="space-y-3 p-4">
        {notice && (
          <div
            role="status"
            aria-live="polite"
            className={`flex items-start justify-between gap-2 rounded-xl border px-3 py-2.5 text-xs ${
              notice.voided
                ? 'border-line bg-surface-2 text-muted'
                : notice.points === 10
                  ? 'border-ok/40 bg-ok/10 text-ok'
                  : notice.points === 3
                    ? 'border-accent/40 bg-accent-soft text-accent'
                    : 'border-bad/40 bg-bad/10 text-bad'
            }`}
          >
            <div>
              <p className="text-sm font-bold">{notice.message}</p>
              <p className="mt-0.5 text-ink-2">
                Match {notice.cycle} · Inn {notice.innings} Over {notice.over} · Pick:{' '}
                {notice.bucket}
                {notice.actualBucket ? ` · Actual: ${notice.actualBucket}` : ''}
                {notice.truncated ? ' (truncated over)' : ''}
              </p>
            </div>
            <button
              type="button"
              onClick={onDismissNotice}
              className="shrink-0 text-xs font-semibold underline"
              aria-label="Dismiss result notification"
            >
              Dismiss
            </button>
          </div>
        )}

        {!view && isDisconnected && (
          <div
            role="status"
            className="rounded-xl border border-warn/40 bg-warn/10 px-3.5 py-3 text-xs text-ink"
          >
            <p className="font-bold text-warn">Live connection required</p>
            <p className="mt-0.5 text-ink-2">
              Reconnect to check whether an over prediction is currently open.
            </p>
          </div>
        )}

        {!view && !isDisconnected && (
          <p className="text-sm text-muted">Loading prediction window…</p>
        )}

        {view && isDisconnected && (
          <div
            role="status"
            aria-live="polite"
            className="rounded-xl border border-warn/40 bg-warn/10 px-3.5 py-3 text-xs text-ink"
          >
            <p className="font-bold text-warn">
              {connection === 'offline'
                ? 'Predictions unavailable while offline'
                : 'Reconnecting to verify eligibility…'}
            </p>
            <p className="mt-0.5 text-ink-2">
              A live connection is required to confirm whether an over is open and to submit a
              prediction. No picks are queued offline.
            </p>
          </div>
        )}

        {view && !isDisconnected && isClosed && (
          <div className="rounded-xl border border-line bg-surface-2 px-3.5 py-3 text-xs text-ink-2">
            <p className="font-semibold text-ink">No eligible over open right now</p>
            <p className="mt-0.5 text-muted">
              Predictions reopen automatically when the next innings or match cycle starts.
            </p>
          </div>
        )}

        {view && !isDisconnected && !isClosed && targetInnings !== null && targetOver !== null && (
          <>
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
              <p className="font-semibold text-ink">
                Innings {targetInnings} · Over {targetOver}{' '}
                <span className="font-normal text-muted">· {view.battingTeam.name}</span>
              </p>
              <span className="inline-flex items-center gap-1 text-[11px] font-medium text-muted">
                <Lock className="h-3 w-3" aria-hidden="true" />
                Locks when over {targetOver} begins
              </span>
            </div>

            {existingPrediction ? (
              <div
                role="status"
                className="flex items-start gap-2.5 rounded-xl border border-ok/40 bg-ok/10 px-3.5 py-3 text-sm"
              >
                <span className="mt-0.5 grid h-5 w-5 shrink-0 place-items-center rounded-full bg-ok text-white">
                  <Check className="h-3.5 w-3.5" aria-hidden="true" />
                </span>
                <div>
                  <p className="font-bold text-ok">
                    {existingPrediction.status === 'settled'
                      ? `Settled: ${existingPrediction.points ?? 0} pts (picked ${existingPrediction.bucket}, actual ${existingPrediction.actualBucket})`
                      : existingPrediction.status === 'void'
                        ? `Cancelled (${existingPrediction.bucket})`
                        : `Accepted: ${existingPrediction.bucket} runs`}
                  </p>
                  <p className="text-xs text-ink-2">Your prediction is locked in.</p>
                </div>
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
                        disabled={!isAuthenticated || submit.isPending || isDisconnected}
                        onClick={() => setSelectedState({ key: windowKey, value: bucket.value })}
                        className={`relative flex min-h-16 flex-col items-center justify-center rounded-xl border px-2 py-2.5 text-center transition disabled:cursor-not-allowed disabled:opacity-65 ${
                          isSelected
                            ? 'border-accent bg-accent text-accent-ink shadow-sm'
                            : 'border-line-strong bg-surface hover:border-accent/60 hover:bg-accent-soft/40'
                        }`}
                      >
                        <span className="text-sm font-extrabold tabular-nums">{bucket.label}</span>
                        <span
                          className={`mt-0.5 text-[11px] font-medium ${
                            isSelected ? 'text-white/85' : 'text-muted'
                          }`}
                        >
                          {bucket.hint}
                        </span>
                      </button>
                    );
                  })}
                </div>

                {!isAuthenticated ? (
                  <div className="flex items-center justify-between gap-2 rounded-xl border border-line bg-surface-2 px-3.5 py-2.5">
                    <p className="text-xs font-medium text-ink-2">
                      Sign in to submit your prediction.
                    </p>
                    <button
                      type="button"
                      onClick={() => openAuthModal('login')}
                      className="shrink-0 rounded-lg bg-accent px-3 py-1.5 text-xs font-bold text-accent-ink transition hover:brightness-105"
                    >
                      Sign in
                    </button>
                  </div>
                ) : (
                  <button
                    type="button"
                    disabled={!canSubmit}
                    onClick={() => void onSubmit()}
                    className="min-h-11 w-full rounded-xl bg-accent px-4 text-sm font-bold text-accent-ink shadow-xs transition hover:brightness-105 disabled:cursor-not-allowed disabled:opacity-45"
                  >
                    {submit.isPending ? 'Submitting…' : 'Submit prediction'}
                  </button>
                )}
              </>
            )}

            {feedback && !(existingPrediction && feedback.tone === 'ok') && (
              <p
                role={feedback.tone === 'bad' ? 'alert' : 'status'}
                className={`text-xs font-medium ${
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
          </>
        )}
      </div>
    </section>
  );
}

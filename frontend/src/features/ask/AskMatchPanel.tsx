import { useEffect, useId, useMemo, useRef, useState, type FormEvent } from 'react';
import { askMatch, type AskResponse } from '@/lib/api/ask';
import { ApiError } from '@/lib/api/client';
import { useAuth } from '@/lib/auth/useAuth';
import type { LiveView } from '@/lib/live/liveState';

const MAX_QUESTION_POINTS = 500;
const MAX_HISTORY = 20;

interface AskEntry {
  id: string;
  question: string;
  response: AskResponse;
}

function countCodePoints(text: string): number {
  return Array.from(text).length;
}

function suggestedQuestions(view: LiveView | null): string[] {
  if (!view) {
    return [
      'Who is the top scorer?',
      'What is the current run rate?',
      'Who has taken the most wickets?',
      'What is the current partnership?',
    ];
  }
  if (view.result) {
    return [
      'Who won?',
      'What was the winning margin?',
      'Who scored the most runs?',
      'Who had the best bowling figures?',
    ];
  }
  if (view.target !== null) {
    return [
      'How many runs are needed?',
      'What is the required run rate?',
      'Who is the top scorer?',
      'How many balls are left?',
    ];
  }
  return [
    'Who is the top scorer?',
    'Who has taken the most wickets?',
    'How many runs came in the last over?',
    'What is the current partnership?',
  ];
}

export interface AskMatchPanelProps {
  matchId?: string;
  view: LiveView | null;
}

/** Grounded Ask the Match analyst panel with expandable evidence and safe plain-text rendering. */
export function AskMatchPanel({ matchId = 'demo', view }: AskMatchPanelProps) {
  const { user, token } = useAuth();
  const userKey = user?.id ?? 'anonymous';
  return (
    <AskMatchPanelInner key={`${matchId}:${userKey}`} matchId={matchId} token={token} view={view} />
  );
}

function AskMatchPanelInner({
  matchId,
  token,
  view,
}: {
  matchId: string;
  token: string | null;
  view: LiveView | null;
}) {
  const inputId = useId();
  const titleId = useId();

  const [question, setQuestion] = useState('');
  const [entries, setEntries] = useState<AskEntry[]>([]);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [cooldownSeconds, setCooldownSeconds] = useState(0);
  const [openEvidenceIds, setOpenEvidenceIds] = useState<Record<string, boolean>>({});
  const [lastFailedQuestion, setLastFailedQuestion] = useState<string | null>(null);

  const composingRef = useRef(false);
  const requestEpochRef = useRef(0);
  const abortRef = useRef<AbortController | null>(null);
  const idCounterRef = useRef(0);

  useEffect(() => {
    return () => {
      abortRef.current?.abort();
    };
  }, []);

  useEffect(() => {
    if (cooldownSeconds <= 0) return;
    const timer = window.setInterval(() => {
      setCooldownSeconds((prev) => (prev <= 1 ? 0 : prev - 1));
    }, 1000);
    return () => window.clearInterval(timer);
  }, [cooldownSeconds]);

  const trimmed = question.trim();
  const codePoints = useMemo(() => countCodePoints(question), [question]);
  const tooLong = codePoints > MAX_QUESTION_POINTS;
  const suggestions = useMemo(() => suggestedQuestions(view), [view]);

  async function submitQuestion(rawText: string, { clearInput }: { clearInput: boolean }) {
    const clean = rawText.trim();
    if (!clean || countCodePoints(clean) > MAX_QUESTION_POINTS || pending || cooldownSeconds > 0) {
      return;
    }
    const epoch = requestEpochRef.current + 1;
    requestEpochRef.current = epoch;
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;

    setPending(true);
    setError(null);
    setLastFailedQuestion(null);

    try {
      const response = await askMatch(matchId, clean, token, controller.signal);
      if (requestEpochRef.current !== epoch) return;
      idCounterRef.current += 1;
      const entryId = `ask-${epoch}-${idCounterRef.current}`;
      setEntries((prev) =>
        [{ id: entryId, question: clean, response }, ...prev].slice(0, MAX_HISTORY),
      );
      if (clearInput) {
        setQuestion((curr) => (curr.trim() === clean ? '' : curr));
      }
    } catch (err) {
      if (controller.signal.aborted || requestEpochRef.current !== epoch) return;
      setLastFailedQuestion(clean);
      if (err instanceof ApiError) {
        if (err.status === 429) {
          const wait = err.retryAfterSeconds ?? 15;
          setCooldownSeconds(Math.max(1, wait));
          setError(`Too many questions right now. Try again in ${wait}s.`);
        } else if (err.status === 503) {
          setError('Ask the Match is temporarily unavailable. Your question has been kept.');
        } else if (err.status === 400) {
          setError(err.message || 'Please enter a valid question (1–500 characters).');
        } else if (err.status === 404) {
          setError('This match is currently unavailable.');
        } else {
          setError(err.message || 'Could not answer your question right now.');
        }
      } else {
        setError('Network error while asking the match. Check your connection and retry.');
      }
    } finally {
      if (requestEpochRef.current === epoch) {
        setPending(false);
        abortRef.current = null;
      }
    }
  }

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    void submitQuestion(question, { clearInput: true });
  }

  function toggleEvidence(id: string) {
    setOpenEvidenceIds((prev) => ({ ...prev, [id]: !prev[id] }));
  }

  function clearHistory() {
    setEntries([]);
    setOpenEvidenceIds({});
    setError(null);
  }

  return (
    <section aria-labelledby={titleId} className="rounded-xl border border-line bg-surface p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 id={titleId} className="text-lg font-semibold">
            Ask the Match
          </h2>
          <p className="text-xs text-muted">
            Answers come only from stored match data, with verifiable math.
          </p>
        </div>
        {entries.length > 0 && (
          <button
            type="button"
            onClick={clearHistory}
            className="rounded border border-line px-2.5 py-1 text-xs text-muted hover:text-ink focus-visible:outline-2 focus-visible:outline-accent"
          >
            Clear
          </button>
        )}
      </div>

      <div className="mt-3 flex flex-wrap gap-1.5" role="group" aria-label="Suggested questions">
        {suggestions.map((s) => (
          <button
            key={s}
            type="button"
            disabled={pending || cooldownSeconds > 0}
            onClick={() => void submitQuestion(s, { clearInput: false })}
            className="rounded-full border border-line px-3 py-1 text-xs text-ink transition hover:border-accent hover:text-accent disabled:cursor-not-allowed disabled:opacity-50 focus-visible:outline-2 focus-visible:outline-accent"
          >
            {s}
          </button>
        ))}
      </div>

      <form onSubmit={handleSubmit} className="mt-3 space-y-2">
        <label htmlFor={inputId} className="sr-only">
          Ask a question about the current match
        </label>
        <div className="flex flex-col gap-2 sm:flex-row">
          <input
            id={inputId}
            type="text"
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            onCompositionStart={() => {
              composingRef.current = true;
            }}
            onCompositionEnd={() => {
              composingRef.current = false;
            }}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && composingRef.current) {
                e.preventDefault();
              }
            }}
            placeholder="Ask about score, top scorer, run rate, or Hindi/Hinglish…"
            autoComplete="off"
            className="min-w-0 flex-1 rounded border border-line bg-bg px-3 py-2 text-sm text-ink placeholder:text-muted focus-visible:outline-2 focus-visible:outline-accent"
          />
          <button
            type="submit"
            disabled={pending || !trimmed || tooLong || cooldownSeconds > 0}
            className="rounded-lg bg-accent px-4 py-2 text-sm font-bold text-accent-ink transition hover:brightness-105 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {pending ? 'Asking…' : cooldownSeconds > 0 ? `Wait ${cooldownSeconds}s` : 'Ask'}
          </button>
        </div>
        <div className="flex items-center justify-between gap-2 text-xs text-muted">
          <span>English, Hindi & Hinglish · Grounded answers</span>
          <span className={tooLong ? 'text-bad' : undefined}>
            {codePoints}/{MAX_QUESTION_POINTS}
          </span>
        </div>
      </form>

      {error && (
        <div
          role="alert"
          className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded border border-bad/50 bg-bad/10 px-3 py-2 text-xs text-bad"
        >
          <span>{error}</span>
          {lastFailedQuestion && cooldownSeconds === 0 && !pending && (
            <button
              type="button"
              onClick={() => void submitQuestion(lastFailedQuestion, { clearInput: false })}
              className="rounded border border-bad/60 px-2 py-0.5 font-semibold hover:bg-bad/20 focus-visible:outline-2 focus-visible:outline-accent"
            >
              Retry
            </button>
          )}
        </div>
      )}

      <div aria-live="polite" className="sr-only">
        {pending ? 'Checking stored match data…' : (entries[0]?.response.answer ?? '')}
      </div>

      {entries.length > 0 && (
        <ol aria-label="Ask history" className="mt-4 space-y-3">
          {entries.map((entry) => {
            const { response } = entry;
            const isStale =
              view !== null &&
              (view.cycle !== response.asOf.cycle || view.lastApplied > response.asOfSeq);
            const hasEstimate = response.facts.some((f) => f.estimate);
            const evOpen = Boolean(openEvidenceIds[entry.id]);

            return (
              <li
                key={entry.id}
                className={`rounded-md border p-3 text-sm ${
                  response.kind === 'refusal'
                    ? 'border-warn/40 bg-bg/60'
                    : response.kind === 'clarification'
                      ? 'border-accent/40 bg-bg/60'
                      : 'border-line bg-bg/40'
                }`}
              >
                <p className="break-words text-xs font-medium text-muted">{entry.question}</p>
                <p className="mt-1 break-words leading-snug text-ink">{response.answer}</p>

                <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-muted">
                  <span>
                    As of match {response.asOf.cycle} · Inn {response.asOf.innings} ·{' '}
                    {response.asOf.overs} ov (#{response.asOfSeq})
                  </span>
                  {hasEstimate && (
                    <span className="rounded border border-accent/40 px-1.5 py-0.5 text-[10px] font-semibold text-accent uppercase">
                      Estimate
                    </span>
                  )}
                  {response.status === 'insufficient_data' && (
                    <span className="rounded border border-line px-1.5 py-0.5 text-[10px] uppercase">
                      Not yet available
                    </span>
                  )}
                  {response.kind === 'refusal' && (
                    <span className="rounded border border-warn/40 px-1.5 py-0.5 text-[10px] text-warn uppercase">
                      Out of scope
                    </span>
                  )}
                  {response.mode === 'template' && response.usedFallback && (
                    <span className="rounded border border-line-strong px-1.5 py-0.5 text-[10px] text-ink-2 uppercase">
                      Fallback data mode
                    </span>
                  )}
                  {isStale && <span className="text-warn">Score updated since this answer</span>}
                </div>

                {response.assumptions.length > 0 && (
                  <p className="mt-1 text-[11px] text-muted">{response.assumptions.join(' ')}</p>
                )}

                <div className="mt-2 flex flex-wrap items-center gap-2">
                  {response.evidence.length > 0 && (
                    <button
                      type="button"
                      aria-expanded={evOpen}
                      onClick={() => toggleEvidence(entry.id)}
                      className="rounded border border-line px-2 py-0.5 text-[11px] text-muted hover:text-ink focus-visible:outline-2 focus-visible:outline-accent"
                    >
                      {evOpen ? 'Hide match data' : 'How was this calculated?'}
                    </button>
                  )}
                  {isStale && response.kind === 'answer' && (
                    <button
                      type="button"
                      disabled={pending || cooldownSeconds > 0}
                      onClick={() => void submitQuestion(entry.question, { clearInput: false })}
                      className="rounded border border-line px-2 py-0.5 text-[11px] text-muted hover:border-accent hover:text-accent disabled:opacity-50 focus-visible:outline-2 focus-visible:outline-accent"
                    >
                      Refresh answer
                    </button>
                  )}
                </div>

                {evOpen && response.evidence.length > 0 && (
                  <dl className="mt-2 grid grid-cols-1 gap-1.5 rounded border border-line/70 bg-surface p-2.5 text-xs sm:grid-cols-2">
                    {response.evidence.map((row, idx) => (
                      <div key={`${row.label}-${idx}`} className="flex flex-col">
                        <dt className="text-[11px] text-muted">{row.label}</dt>
                        <dd className="break-words font-medium text-ink tabular-nums">
                          {row.value}
                          {row.detail ? (
                            <span className="ml-1 font-normal text-muted">({row.detail})</span>
                          ) : null}
                        </dd>
                      </div>
                    ))}
                  </dl>
                )}
              </li>
            );
          })}
        </ol>
      )}
    </section>
  );
}

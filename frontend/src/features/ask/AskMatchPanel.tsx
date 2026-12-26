import { useEffect, useId, useMemo, useRef, useState, type FormEvent } from 'react';
import {
  Award,
  Clock,
  Mic,
  MicOff,
  Square,
  Target,
  TrendingUp,
  Users,
  Volume2,
} from 'lucide-react';
import { AnalystEmblem } from '@/components/Illustrations';
import { IconChevron, IconChevronUp } from '@/components/Icons';
import { askMatch, type AskResponse } from '@/lib/api/ask';
import { ApiError } from '@/lib/api/client';
import { useAuth } from '@/lib/auth/useAuth';
import type { LiveView } from '@/lib/live/liveState';
import { useSpeechSynthesis } from '@/features/voice/speechSynthesis';
import { useVoiceInput, type VoiceLang } from '@/features/voice/useVoiceInput';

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

function suggestionIcon(q: string) {
  const lower = q.toLowerCase();
  if (lower.includes('scorer') || lower.includes('most runs') || lower.includes('won')) {
    return <Award className="h-3.5 w-3.5 shrink-0 text-predict" aria-hidden="true" />;
  }
  if (lower.includes('wicket') || lower.includes('bowling')) {
    return <Target className="h-3.5 w-3.5 shrink-0 text-wicket" aria-hidden="true" />;
  }
  if (lower.includes('run rate') || lower.includes('needed') || lower.includes('balls')) {
    return <TrendingUp className="h-3.5 w-3.5 shrink-0 text-accent" aria-hidden="true" />;
  }
  if (lower.includes('partnership')) {
    return <Users className="h-3.5 w-3.5 shrink-0 text-ok" aria-hidden="true" />;
  }
  return <Clock className="h-3.5 w-3.5 shrink-0 text-six" aria-hidden="true" />;
}

export interface AskMatchPanelProps {
  matchId?: string;
  view: LiveView | null;
  offline?: boolean;
}

/** Grounded Ask the Match analyst experience with structured answer highlights & evidence. */
export function AskMatchPanel({ matchId = 'demo', view, offline = false }: AskMatchPanelProps) {
  const { user, token } = useAuth();
  const userKey = user?.id ?? 'anonymous';
  return (
    <AskMatchPanelInner
      key={`${matchId}:${userKey}`}
      matchId={matchId}
      token={token}
      view={view}
      offline={offline}
    />
  );
}

function AskMatchPanelInner({
  matchId,
  token,
  view,
  offline,
}: {
  matchId: string;
  token: string | null;
  view: LiveView | null;
  offline: boolean;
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

  const voice = useVoiceInput({
    matchId,
    onTranscript: (text) => setQuestion(text),
  });
  const tts = useSpeechSynthesis(matchId);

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
    if (
      offline ||
      !clean ||
      countCodePoints(clean) > MAX_QUESTION_POINTS ||
      pending ||
      cooldownSeconds > 0
    ) {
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
    <section aria-labelledby={titleId} className="ed-card overflow-hidden">
      {/* Analyst branded header */}
      <div className="flex items-center justify-between gap-3 border-b border-line bg-surface-2 px-4 py-3">
        <div className="flex items-center gap-3">
          <AnalystEmblem className="h-9 w-9 shrink-0 shadow-xs" />
          <div>
            <h2 id={titleId} className="text-sm font-bold tracking-tight text-ink">
              Ask the Match
            </h2>
            <p className="text-[11px] text-muted">Ask anything about this match</p>
          </div>
        </div>
        {entries.length > 0 && (
          <button
            type="button"
            onClick={clearHistory}
            className="rounded-lg border border-line-strong bg-surface px-2.5 py-1 text-xs font-semibold text-ink-2 hover:text-ink"
          >
            Clear
          </button>
        )}
      </div>

      <div className="space-y-3 p-4">
        <p className="rounded-xl border border-line bg-surface-2/80 px-3 py-2 text-[11px] leading-relaxed text-ink-2">
          <strong className="text-ink">What I can answer:</strong> verified stats from this match —
          scores, batters, bowlers, run rates, partnerships, overs, wickets, and results. I cannot
          predict future outcomes or look up external cricket history.
        </p>

        {/* Interactive contextual suggestion cards */}
        <div
          className="grid grid-cols-1 gap-1.5 sm:grid-cols-2"
          role="group"
          aria-label="Suggested questions"
        >
          {suggestions.map((s) => (
            <button
              key={s}
              type="button"
              disabled={offline || pending || cooldownSeconds > 0}
              onClick={() => void submitQuestion(s, { clearInput: false })}
              className="flex items-center gap-2 rounded-xl border border-line bg-surface-2 px-3 py-2.5 text-left text-xs font-semibold text-ink transition hover:border-accent hover:bg-accent-soft/50 hover:text-accent disabled:cursor-not-allowed disabled:opacity-50"
            >
              {suggestionIcon(s)}
              <span>{s}</span>
            </button>
          ))}
        </div>

        {offline && (
          <p role="status" className="text-xs font-medium text-warn">
            Reconnect to ask a question. Your typed question is preserved.
          </p>
        )}

        <form onSubmit={handleSubmit} className="space-y-2">
          <label htmlFor={inputId} className="sr-only">
            Ask a question about the current match
          </label>
          <div className="flex flex-col gap-2 sm:flex-row">
            <div className="flex min-w-0 flex-1 gap-1.5">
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
                placeholder="Ask in English, Hindi, or Hinglish…"
                autoComplete="off"
                className="min-h-10 min-w-0 flex-1 rounded-xl border border-line-strong bg-bg px-3.5 text-sm text-ink placeholder:text-muted focus:border-accent"
              />
              <button
                type="button"
                aria-label={
                  !voice.supported
                    ? 'Voice input is not supported in this browser'
                    : voice.listening
                      ? 'Stop listening'
                      : 'Ask by voice'
                }
                title={
                  !voice.supported
                    ? 'Voice input is not supported in this browser'
                    : 'Ask a question using your voice (stops after 15 s)'
                }
                aria-pressed={voice.listening}
                disabled={offline || !voice.supported || voice.permissionDenied}
                onClick={voice.start}
                className={`grid h-10 w-10 shrink-0 place-items-center rounded-xl border transition disabled:cursor-not-allowed disabled:opacity-45 ${
                  voice.listening
                    ? 'border-bad bg-bad text-white'
                    : 'border-line-strong bg-surface-2 text-ink hover:border-accent hover:text-accent'
                }`}
              >
                {voice.listening ? (
                  <Square className="h-4 w-4" aria-hidden="true" />
                ) : voice.supported ? (
                  <Mic className="h-4 w-4" aria-hidden="true" />
                ) : (
                  <MicOff className="h-4 w-4" aria-hidden="true" />
                )}
              </button>
            </div>
            <button
              type="submit"
              disabled={offline || pending || !trimmed || tooLong || cooldownSeconds > 0}
              className="min-h-10 rounded-xl bg-hero px-4 text-sm font-bold text-lime transition hover:brightness-110 disabled:cursor-not-allowed disabled:opacity-45"
            >
              {pending ? 'Checking…' : cooldownSeconds > 0 ? `Wait ${cooldownSeconds}s` : 'Ask'}
            </button>
          </div>
          <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-muted">
            <div className="flex flex-wrap items-center gap-2">
              <span>English, Hindi &amp; Hinglish</span>
              {voice.supported && (
                <label className="inline-flex items-center gap-1">
                  <span className="sr-only">Voice recognition language</span>
                  <select
                    value={voice.lang}
                    onChange={(e) => voice.setLang(e.target.value as VoiceLang)}
                    aria-label="Voice recognition language"
                    className="rounded-md border border-line bg-surface px-1.5 py-0.5 text-[11px] text-ink-2"
                  >
                    <option value="en-IN">Voice: en-IN</option>
                    <option value="hi-IN">Voice: hi-IN</option>
                  </select>
                </label>
              )}
            </div>
            <span className={tooLong ? 'font-bold text-bad' : undefined}>
              {codePoints}/{MAX_QUESTION_POINTS}
            </span>
          </div>
          {voice.supported ? (
            <p className="text-[11px] text-muted">
              Review your transcript before sending. Some browsers process speech on remote servers;
              no audio is stored by Krikbuzz.
            </p>
          ) : (
            <p className="text-[11px] text-muted">
              Voice input is not supported in this browser; text input works normally.
            </p>
          )}
          {voice.listening && (
            <p role="status" aria-live="polite" className="text-xs font-semibold text-bad">
              Listening ({voice.lang})… speak your question or press stop (15 s max).
            </p>
          )}
          {voice.error && (
            <p role="alert" className="text-xs font-medium text-bad">
              {voice.error}
            </p>
          )}
        </form>

        {error && (
          <div
            role="alert"
            className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-bad/40 bg-bad/10 px-3 py-2 text-xs text-bad"
          >
            <span>{error}</span>
            {lastFailedQuestion && cooldownSeconds === 0 && !pending && (
              <button
                type="button"
                onClick={() => void submitQuestion(lastFailedQuestion, { clearInput: false })}
                className="rounded-lg border border-bad/60 px-2 py-0.5 font-semibold hover:bg-bad/15"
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
          <ol aria-label="Ask history" className="space-y-3 pt-1">
            {entries.map((entry) => {
              const { response } = entry;
              const isStale =
                view !== null &&
                (view.cycle !== response.asOf.cycle || view.lastApplied > response.asOfSeq);
              const hasEstimate = response.facts.some((f) => f.estimate);
              const evOpen = Boolean(openEvidenceIds[entry.id]);
              const topEvidence = response.evidence[0] ?? null;

              return (
                <li
                  key={entry.id}
                  className={`overflow-hidden rounded-xl border ${
                    response.kind === 'refusal'
                      ? 'border-warn/40 bg-warn/[0.06]'
                      : response.kind === 'clarification'
                        ? 'border-accent/40 bg-accent-soft/40'
                        : 'border-line bg-surface-2'
                  }`}
                >
                  <div className="p-3.5 text-sm">
                    <p className="break-words text-xs font-semibold text-muted">{entry.question}</p>

                    {/* Structured stat spotlight when evidence contains a primary figure */}
                    {response.kind === 'answer' && topEvidence && (
                      <div className="mt-2 flex flex-wrap items-baseline justify-between gap-2 rounded-lg border border-line bg-surface px-3 py-2">
                        <span className="text-xs font-semibold text-ink-2">
                          {topEvidence.label}
                        </span>
                        <span className="font-display text-2xl font-extrabold leading-none text-accent tabular-nums">
                          {topEvidence.value}
                        </span>
                      </div>
                    )}

                    <p className="mt-2 break-words text-sm font-medium leading-snug text-ink">
                      {response.answer}
                    </p>

                    <div className="mt-2 flex flex-wrap items-center gap-x-2.5 gap-y-1 text-[11px] text-muted">
                      <span>
                        Based on the score after {response.asOf.overs} ov (Inn{' '}
                        {response.asOf.innings})
                      </span>
                      {hasEstimate && (
                        <span className="rounded-full bg-accent-soft px-2 py-0.5 text-[10px] font-bold text-accent uppercase">
                          Estimate
                        </span>
                      )}
                      {response.status === 'insufficient_data' && (
                        <span className="rounded-full bg-line px-2 py-0.5 text-[10px] font-bold uppercase">
                          Not yet available
                        </span>
                      )}
                      {response.kind === 'refusal' && (
                        <span className="rounded-full bg-warn/15 px-2 py-0.5 text-[10px] font-bold text-warn uppercase">
                          Out of scope
                        </span>
                      )}
                      {response.mode === 'template' && response.usedFallback && (
                        <span
                          title="Answer computed directly from stored deliveries without an external AI phrasing call."
                          className="rounded-full border border-line-strong bg-surface px-2 py-0.5 text-[10px] font-semibold text-ink-2"
                        >
                          Calculated from match data
                        </span>
                      )}
                      {isStale && (
                        <span className="font-semibold text-warn">
                          Score updated since this answer
                        </span>
                      )}
                    </div>

                    {response.assumptions.length > 0 && (
                      <p className="mt-1 text-[11px] text-muted">
                        {response.assumptions.join(' ')}
                      </p>
                    )}

                    <div className="mt-2.5 flex flex-wrap items-center gap-2">
                      {tts.supported && (
                        <button
                          type="button"
                          onClick={() => tts.speak(entry.id, response.answer, voice.lang)}
                          aria-pressed={tts.speakingId === entry.id}
                          className="inline-flex items-center gap-1 rounded-lg border border-line-strong bg-surface px-2.5 py-1 text-[11px] font-semibold text-ink hover:border-accent hover:text-accent"
                        >
                          {tts.speakingId === entry.id ? (
                            <>
                              <Square className="h-3 w-3" aria-hidden="true" />
                              Stop
                            </>
                          ) : (
                            <>
                              <Volume2 className="h-3.5 w-3.5" aria-hidden="true" />
                              Listen
                            </>
                          )}
                        </button>
                      )}
                      {response.evidence.length > 0 && (
                        <button
                          type="button"
                          aria-expanded={evOpen}
                          onClick={() => toggleEvidence(entry.id)}
                          className="inline-flex items-center gap-1 rounded-lg border border-line-strong bg-surface px-2.5 py-1 text-[11px] font-semibold text-ink hover:border-accent hover:text-accent"
                        >
                          {evOpen ? 'Hide match data' : 'How was this calculated?'}
                          {evOpen ? <IconChevronUp /> : <IconChevron />}
                        </button>
                      )}
                      {isStale && response.kind === 'answer' && (
                        <button
                          type="button"
                          disabled={pending || cooldownSeconds > 0}
                          onClick={() => void submitQuestion(entry.question, { clearInput: false })}
                          className="rounded-lg border border-line-strong bg-surface px-2.5 py-1 text-[11px] font-semibold text-ink-2 hover:border-accent hover:text-accent disabled:opacity-50"
                        >
                          Refresh answer
                        </button>
                      )}
                    </div>

                    {evOpen && response.evidence.length > 0 && (
                      <dl className="mt-2.5 grid grid-cols-1 gap-2 rounded-lg border border-line bg-surface p-3 text-xs sm:grid-cols-2">
                        {response.evidence.map((row, idx) => (
                          <div key={`${row.label}-${idx}`} className="flex flex-col">
                            <dt className="text-[11px] font-medium text-muted">{row.label}</dt>
                            <dd className="break-words font-bold text-ink tabular-nums">
                              {row.value}
                              {row.detail ? (
                                <span className="ml-1 font-normal text-muted">({row.detail})</span>
                              ) : null}
                            </dd>
                          </div>
                        ))}
                      </dl>
                    )}
                  </div>
                </li>
              );
            })}
          </ol>
        )}
      </div>
    </section>
  );
}

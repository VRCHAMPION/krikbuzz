import { useCallback, useEffect, useRef, useState } from 'react';
import {
  Archive,
  ArrowLeft,
  ChevronRight,
  Radio,
  RefreshCw,
  Sparkles,
  Square,
  Trophy,
  Volume2,
  X,
} from 'lucide-react';
import { useSpeechSynthesis } from '@/features/voice/speechSynthesis';
import {
  fetchCatchUpReport,
  fetchMatchIntelligence,
  type CatchUpApiResponse,
  type HighlightEventView,
  type InningsSummaryEvent,
  type MatchIntelligenceResponse,
  type SummaryLanguage,
} from '@/lib/api/intelligence';
import type { LiveView } from '@/lib/live/liveState';
import { saveOfflineSummaries } from '@/lib/offline/offlineStore';

const LAST_SEEN_PREFIX = 'krikbuzz:lastSeen:';

interface LastSeen {
  cycle: number;
  seq: number;
}

function readLastSeen(matchId: string): LastSeen | null {
  try {
    const raw = window.localStorage.getItem(`${LAST_SEEN_PREFIX}${matchId}`);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<LastSeen>;
    if (
      typeof parsed.cycle === 'number' &&
      Number.isFinite(parsed.cycle) &&
      typeof parsed.seq === 'number' &&
      Number.isFinite(parsed.seq)
    ) {
      return { cycle: parsed.cycle, seq: parsed.seq };
    }
  } catch {
    // Ignore storage errors (private browsing / quota).
  }
  return null;
}

function writeLastSeen(matchId: string, val: LastSeen): void {
  try {
    window.localStorage.setItem(`${LAST_SEEN_PREFIX}${matchId}`, JSON.stringify(val));
  } catch {
    // Ignore storage errors.
  }
}

const LANG_OPTIONS: ReadonlyArray<{ id: SummaryLanguage; label: string }> = [
  { id: 'en', label: 'EN' },
  { id: 'hi', label: 'हिं' },
  { id: 'hinglish', label: 'Hinglish' },
];

const HIGHLIGHT_FILTERS: ReadonlyArray<{ id: string; label: string }> = [
  { id: 'all', label: 'All' },
  { id: 'wicket', label: 'Wickets' },
  { id: 'boundary', label: 'Boundaries' },
  { id: 'milestone', label: 'Milestones' },
  { id: 'over', label: 'Overs' },
];

type CatchUpRange = 'visit' | 'over1' | 'over3' | 'over5' | 'balls10' | 'innings';

const CATCH_UP_RANGES: ReadonlyArray<{ id: CatchUpRange; label: string }> = [
  { id: 'visit', label: 'Since last visit' },
  { id: 'over1', label: 'Last over' },
  { id: 'over3', label: 'Last 3 overs' },
  { id: 'over5', label: 'Last 5 overs' },
  { id: 'balls10', label: 'Last 10 balls' },
  { id: 'innings', label: 'Innings recap' },
];

function formatFreshness(
  data: MatchIntelligenceResponse | null,
  liveOvers?: string,
  liveSeq?: number,
): string {
  if (!data) return '';
  if (data.cycleStatus !== 'live') return `Final · Match ${data.cycle}`;
  if (liveSeq !== undefined && liveSeq === data.asOfSeq && liveOvers) {
    return `Through ${liveOvers} ov`;
  }
  const totalLegal = data.phases.reduce((acc, p) => acc + Math.max(0, p.legalBalls), 0);
  if (totalLegal > 0) {
    return `Through ${Math.floor(totalLegal / 6)}.${totalLegal % 6} ov`;
  }
  const ovMatch = (data.recap?.headline ?? '').match(/\((\d+\.\d)\)/);
  if (ovMatch?.[1]) {
    return `Through ${ovMatch[1]} ov`;
  }
  return `Ball ${data.asOfSeq}`;
}

function normalizeForDedup(text: string): string {
  return text
    .toLowerCase()
    .replace(/[^a-z0-9/]+/g, ' ')
    .trim();
}

function scoreSignature(text: string): string | null {
  const m = text.match(/\b\d+\/\d+\b/);
  return m ? m[0] : null;
}

function dedupeSentences(raw: string): string {
  const parts = raw
    .split(/(?<=[.!?])\s+/)
    .map((s) => s.trim())
    .filter(Boolean);
  const seen = new Set<string>();
  const kept: string[] = [];
  for (const part of parts) {
    const key = normalizeForDedup(part);
    if (!key || seen.has(key)) continue;
    seen.add(key);
    kept.push(part);
  }
  return kept.join(' ');
}

/** Filters redundant recap lines so the score or result isn't repeated verbatim across title, body, and bullet 1. */
function deduplicateRecap(
  headline: string,
  summary: string | null | undefined,
  highlights: Array<{ factKey: string; text: string }>,
) {
  const hlNorm = normalizeForDedup(headline);
  const hlScore = scoreSignature(headline);
  let cleanedSummary = summary ? dedupeSentences(summary) : '';
  if (cleanedSummary && hlNorm) {
    // Strip a leading sentence identical to the headline (e.g. "Indus Monsoons won by 7 runs. Indus Monsoons 121/5...")
    const sentences = cleanedSummary
      .split(/(?<=[.!?])\s+/)
      .map((s) => s.trim())
      .filter(Boolean);
    if (sentences.length > 1 && normalizeForDedup(sentences[0]!) === hlNorm) {
      cleanedSummary = sentences.slice(1).join(' ');
    }
  }
  const sumNorm = cleanedSummary ? normalizeForDedup(cleanedSummary) : '';
  const showSummary = Boolean(
    cleanedSummary &&
    sumNorm !== hlNorm &&
    !(hlScore && sumNorm.includes(hlScore) && cleanedSummary.length < headline.length + 34),
  );
  const filteredHighlights = highlights.filter((h, idx) => {
    if (h.factKey === 'innings_score' && hlScore && h.text.includes(hlScore)) return false;
    if (idx === 0 && hlScore && h.text.includes(hlScore) && h.text.length < 48) return false;
    const norm = normalizeForDedup(h.text);
    if (norm === hlNorm) return false;
    if (showSummary && (norm === sumNorm || sumNorm.includes(norm))) return false;
    if (hlNorm && norm.startsWith(hlNorm)) {
      const remainder = norm.slice(hlNorm.length).trim();
      if (!remainder) return false;
      if (showSummary && (sumNorm === remainder || sumNorm.includes(remainder))) return false;
    }
    return true;
  });
  return { showSummary, cleanedSummary, filteredHighlights };
}
export function useMatchIntelligence(
  matchId: string,
  view: LiveView | null,
  summaryEvent: InningsSummaryEvent | null,
) {
  const [lang, setLang] = useState<SummaryLanguage>('en');
  const [selectedCycle, setSelectedCycle] = useState<number | null>(null);
  const [data, setData] = useState<MatchIntelligenceResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [catchUpOpen, setCatchUpOpen] = useState(false);
  const [catchUpRange, setCatchUpRange] = useState<CatchUpRange>('over3');
  const [catchUpData, setCatchUpData] = useState<CatchUpApiResponse | null>(null);
  const [catchUpLoading, setCatchUpLoading] = useState(false);
  const [catchUpError, setCatchUpError] = useState<string | null>(null);

  // Capture initial last-seen BEFORE live updates overwrite it!
  const [visitBaseline] = useState<LastSeen | null>(() => readLastSeen(matchId));
  const abortRef = useRef<AbortController | null>(null);
  const catchAbortRef = useRef<AbortController | null>(null);
  const lastSeqFetchedRef = useRef<{ cycle: number; seq: number; lang: SummaryLanguage } | null>(
    null,
  );

  useEffect(() => {
    if (!view) return;
    // Save latest viewed position gently once live updates occur.
    const t = setTimeout(() => {
      writeLastSeen(matchId, { cycle: view.cycle, seq: view.lastApplied });
    }, 1500);
    return () => clearTimeout(t);
  }, [matchId, view]);

  const load = useCallback(
    async (opts: { cycle?: number | null; lang?: SummaryLanguage } = {}) => {
      const targetLang = opts.lang ?? lang;
      const targetCycle = opts.cycle === undefined ? selectedCycle : opts.cycle;
      abortRef.current?.abort();
      const ctrl = new AbortController();
      abortRef.current = ctrl;
      setLoading(true);
      setError(null);
      try {
        const res = await fetchMatchIntelligence(matchId, {
          cycle: targetCycle ?? undefined,
          lang: targetLang,
          signal: ctrl.signal,
        });
        if (ctrl.signal.aborted) return;
        // Reject stale responses for live mode (older cycle or older sequence in same cycle).
        if (targetCycle === null) {
          setData((prev) => {
            if (prev && prev.cycle > res.cycle) return prev;
            if (
              prev &&
              prev.cycle === res.cycle &&
              prev.asOfSeq > res.asOfSeq &&
              prev.language === res.language
            ) {
              return prev;
            }
            return res;
          });
          if (res.recentCompleted.length > 0) {
            void saveOfflineSummaries(
              matchId,
              res.recentCompleted.map((s) => ({
                cycle: s.cycle,
                headline: s.headline ?? '',
                summary: s.summary ?? '',
                resultText: s.resultText ?? null,
                source: s.source,
              })),
            );
          }
          lastSeqFetchedRef.current = { cycle: res.cycle, seq: res.asOfSeq, lang: res.language };
        } else {
          lastSeqFetchedRef.current = null;
          setData(res);
        }
      } catch {
        if (!ctrl.signal.aborted) setError('Match recap is temporarily unavailable.');
      } finally {
        if (!ctrl.signal.aborted) setLoading(false);
      }
    },
    [lang, matchId, selectedCycle],
  );

  // Refresh when cycle changes, language changes, completed summary arrives, or every ~3 balls.
  const viewCycle = view?.cycle ?? null;
  const viewSeq = view?.lastApplied ?? 0;
  useEffect(() => {
    if (selectedCycle !== null) return;
    const prev = lastSeqFetchedRef.current;
    const shouldFetch =
      prev === null ||
      prev.lang !== lang ||
      (viewCycle !== null && prev.cycle !== viewCycle) ||
      (viewCycle !== null && viewSeq - prev.seq >= 3);
    if (!shouldFetch) return;
    let active = true;
    queueMicrotask(() => {
      if (active) void load({ cycle: null, lang });
    });
    return () => {
      active = false;
    };
  }, [lang, load, selectedCycle, viewCycle, viewSeq]);

  useEffect(() => {
    if (!summaryEvent || selectedCycle !== null) return;
    let active = true;
    queueMicrotask(() => {
      if (active) void load({ cycle: null, lang });
    });
    return () => {
      active = false;
    };
  }, [lang, load, selectedCycle, summaryEvent]);

  useEffect(() => {
    if (selectedCycle === null) return;
    let active = true;
    queueMicrotask(() => {
      if (active) void load({ cycle: selectedCycle, lang });
    });
    return () => {
      active = false;
    };
  }, [lang, load, selectedCycle]);

  const loadCatchUp = useCallback(
    async (range: CatchUpRange, targetLang: SummaryLanguage = lang) => {
      catchAbortRef.current?.abort();
      const ctrl = new AbortController();
      catchAbortRef.current = ctrl;
      setCatchUpLoading(true);
      setCatchUpError(null);
      try {
        const base = visitBaseline;
        const opts =
          range === 'visit' && base
            ? { sinceSeq: base.seq, sinceCycle: base.cycle, lang: targetLang }
            : range === 'over1'
              ? { overs: 1, lang: targetLang }
              : range === 'over3'
                ? { overs: 3, lang: targetLang }
                : range === 'over5'
                  ? { overs: 5, lang: targetLang }
                  : range === 'balls10'
                    ? { balls: 10, lang: targetLang }
                    : { currentInnings: true, lang: targetLang };
        const res = await fetchCatchUpReport(matchId, { ...opts, signal: ctrl.signal });
        if (!ctrl.signal.aborted) setCatchUpData(res);
      } catch {
        if (!ctrl.signal.aborted) setCatchUpError('Could not build catch-up summary right now.');
      } finally {
        if (!ctrl.signal.aborted) setCatchUpLoading(false);
      }
    },
    [lang, matchId, visitBaseline],
  );

  const openCatchUp = useCallback(
    (range?: CatchUpRange) => {
      const next = range ?? (visitBaseline ? 'visit' : 'over3');
      setCatchUpRange(next);
      setCatchUpOpen(true);
      void loadCatchUp(next, lang);
    },
    [lang, loadCatchUp, visitBaseline],
  );

  const changeCatchUpRange = useCallback(
    (range: CatchUpRange) => {
      setCatchUpRange(range);
      void loadCatchUp(range, lang);
    },
    [lang, loadCatchUp],
  );

  const changeLang = useCallback(
    (next: SummaryLanguage) => {
      setLang(next);
      if (catchUpOpen) void loadCatchUp(catchUpRange, next);
    },
    [catchUpOpen, catchUpRange, loadCatchUp],
  );

  useEffect(() => {
    return () => {
      abortRef.current?.abort();
      catchAbortRef.current?.abort();
    };
  }, []);

  return {
    data,
    loading,
    error,
    lang,
    changeLang,
    selectedCycle,
    setSelectedCycle,
    reload: () => void load(),
    catchUpOpen,
    setCatchUpOpen,
    catchUpRange,
    changeCatchUpRange,
    catchUpData,
    catchUpLoading,
    catchUpError,
    openCatchUp,
    hasVisitBaseline: visitBaseline !== null,
  };
}

export function MatchRecapCard({
  intel,
  liveOvers,
  liveSeq,
  compact = false,
  hideBackLink = false,
}: {
  intel: ReturnType<typeof useMatchIntelligence>;
  liveOvers?: string;
  liveSeq?: number;
  compact?: boolean;
  hideBackLink?: boolean;
}) {
  const { data, loading, error, lang, changeLang, selectedCycle, setSelectedCycle, openCatchUp } =
    intel;
  const tts = useSpeechSynthesis(`recap-${data?.cycle ?? 'live'}`);
  const recap = data?.recap;
  const prevDone = data?.previousCompleted;
  const sourceLabel =
    recap?.source === 'ai' ? 'AI-phrased · Grounded' : 'Calculated from match data';
  const voiceLang = lang === 'hi' ? 'hi-IN' : 'en-IN';
  const freshness = formatFreshness(data, liveOvers, liveSeq);
  const isLagging = Boolean(
    selectedCycle === null && data && liveSeq !== undefined && liveSeq - data.asOfSeq >= 2,
  );
  const dedup = recap
    ? deduplicateRecap(recap.headline ?? '', recap.summary ?? null, recap.highlights)
    : { showSummary: false, cleanedSummary: '', filteredHighlights: [] };

  return (
    <section aria-label="Match recap and intelligence" className="ed-card overflow-hidden">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line bg-surface-2/85 px-4 py-2.5">
        <div className="flex min-w-0 items-center gap-2">
          <Sparkles className="h-4 w-4 shrink-0 text-accent" aria-hidden="true" />
          <h2 className="truncate text-sm font-bold tracking-tight text-ink">
            {selectedCycle !== null ? `Match ${selectedCycle} Summary` : 'Match Recap'}
          </h2>
          {recap && !compact && (
            <span className="hidden rounded-full border border-line-strong bg-surface px-2 py-0.5 text-[10px] font-semibold text-ink-2 sm:inline-flex">
              {sourceLabel}
            </span>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          <div
            role="group"
            aria-label="Summary language"
            className="flex rounded-lg border border-line bg-surface p-0.5"
          >
            {LANG_OPTIONS.map((opt) => (
              <button
                key={opt.id}
                type="button"
                aria-pressed={lang === opt.id}
                onClick={() => changeLang(opt.id)}
                className={`rounded-md px-2 py-1 text-[11px] font-bold transition ${
                  lang === opt.id ? 'bg-accent text-accent-ink' : 'text-ink-2 hover:text-ink'
                }`}
              >
                {opt.label}
              </button>
            ))}
          </div>
          <button
            type="button"
            onClick={() => openCatchUp()}
            className="inline-flex min-h-8 items-center gap-1.5 rounded-lg bg-accent px-2.5 py-1.5 text-xs font-bold text-accent-ink transition hover:brightness-105"
          >
            <Radio className="h-3.5 w-3.5" aria-hidden="true" />
            Catch Me Up
          </button>
        </div>
      </div>

      <div className="space-y-2.5 p-4">
        {loading && !recap && <p className="text-xs text-muted">Loading match recap…</p>}
        {error && !recap && (
          <div className="flex items-center justify-between gap-2 text-xs text-ink-2">
            <span>{error}</span>
            <button
              type="button"
              onClick={intel.reload}
              className="rounded-lg border border-line-strong px-2.5 py-1 font-semibold hover:text-accent"
            >
              Retry
            </button>
          </div>
        )}
        {recap && (
          <>
            <div className="flex flex-wrap items-start justify-between gap-2">
              <p className="font-display text-xl font-extrabold leading-tight tracking-tight text-ink">
                {recap.headline}
              </p>
              {tts.supported && (
                <button
                  type="button"
                  aria-pressed={tts.speakingId === 'recap'}
                  onClick={() =>
                    tts.speak('recap', `${recap.headline}. ${recap.summary ?? ''}`, voiceLang)
                  }
                  className="inline-flex shrink-0 items-center gap-1 rounded-lg border border-line-strong bg-surface-2 px-2 py-1 text-[11px] font-semibold text-ink hover:border-accent hover:text-accent"
                >
                  {tts.speakingId === 'recap' ? (
                    <>
                      <Square className="h-2.5 w-2.5" aria-hidden="true" />
                      Stop
                    </>
                  ) : (
                    <>
                      <Volume2 className="h-3 w-3" aria-hidden="true" />
                      Listen
                    </>
                  )}
                </button>
              )}
            </div>

            {dedup.showSummary && dedup.cleanedSummary && (
              <p className="text-xs leading-relaxed text-ink-2 sm:text-sm">
                {dedup.cleanedSummary}
              </p>
            )}

            {dedup.filteredHighlights.length > 0 && (
              <ul className="space-y-1.5 border-t border-line/80 pt-2.5 text-xs text-ink-2">
                {dedup.filteredHighlights.slice(0, compact ? 3 : 5).map((h) => (
                  <li key={h.factKey} className="flex items-start gap-2">
                    <span
                      className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-accent"
                      aria-hidden="true"
                    />
                    <span>{h.text}</span>
                  </li>
                ))}
              </ul>
            )}

            <div className="flex flex-wrap items-center justify-between gap-2 pt-0.5 text-[11px] text-muted">
              <span className="tabular-nums">
                {freshness}
                {compact ? ` · ${sourceLabel}` : ''}
              </span>
              {isLagging && (
                <button
                  type="button"
                  onClick={intel.reload}
                  className="inline-flex items-center gap-1 font-semibold text-accent hover:underline"
                >
                  <RefreshCw className="h-3 w-3" aria-hidden="true" />
                  Update recap
                </button>
              )}
            </div>
          </>
        )}

        {/* Previous completed match switcher (opens isolated archived view!) */}
        {((selectedCycle === null && prevDone) || (selectedCycle !== null && !hideBackLink)) && (
          <div className="flex flex-wrap items-center justify-between gap-2 border-t border-line pt-2.5 text-xs">
            {selectedCycle !== null ? (
              <button
                type="button"
                onClick={() => setSelectedCycle(null)}
                className="inline-flex items-center gap-1.5 font-bold text-accent hover:underline"
              >
                Back to live match
              </button>
            ) : (
              prevDone && (
                <div className="flex min-w-0 items-center gap-2 text-ink-2">
                  <Trophy className="h-3.5 w-3.5 shrink-0 text-predict" aria-hidden="true" />
                  <span className="truncate">
                    Prev: Match {prevDone.cycle} — {prevDone.resultText ?? prevDone.headline}
                  </span>
                </div>
              )
            )}
            {selectedCycle === null && prevDone && (
              <button
                type="button"
                onClick={() => setSelectedCycle(prevDone.cycle)}
                className="shrink-0 rounded-lg border border-line-strong bg-surface-2 px-2.5 py-1 font-bold text-ink hover:border-accent hover:text-accent"
              >
                View Match {prevDone.cycle}
              </button>
            )}
          </div>
        )}
      </div>
    </section>
  );
}

export function IntelligenceHighlights({
  data,
  onSelectSeq,
  previewLimit,
  onViewAll,
}: {
  data: MatchIntelligenceResponse | null;
  onSelectSeq: (seqs: number[]) => void;
  previewLimit?: number;
  onViewAll?: () => void;
}) {
  const [filter, setFilter] = useState<string>('all');
  const [tab, setTab] = useState<'highlights' | 'turning'>('highlights');
  if (!data) return null;

  const isPreview = typeof previewLimit === 'number' && previewLimit > 0;
  const filtered: HighlightEventView[] =
    filter === 'all' ? data.highlights : data.highlights.filter((h) => h.kind === filter);
  const shown = filtered
    .slice()
    .reverse()
    .slice(0, isPreview ? previewLimit : 12);

  return (
    <section aria-label="Highlights and turning points" className="ed-card overflow-hidden">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line bg-surface-2/85 px-4 py-2.5">
        <div role="tablist" aria-label="Key moments view" className="flex gap-1">
          <button
            type="button"
            role="tab"
            aria-selected={tab === 'highlights'}
            onClick={() => setTab('highlights')}
            className={`rounded-lg px-3 py-1.5 text-xs font-bold transition ${
              tab === 'highlights' ? 'bg-accent text-accent-ink' : 'text-ink-2 hover:text-ink'
            }`}
          >
            Highlights ({data.highlights.length})
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={tab === 'turning'}
            onClick={() => setTab('turning')}
            className={`rounded-lg px-3 py-1.5 text-xs font-bold transition ${
              tab === 'turning' ? 'bg-accent text-accent-ink' : 'text-ink-2 hover:text-ink'
            }`}
          >
            Turning Points ({data.turningPoints.length})
          </button>
        </div>
        {isPreview && onViewAll ? (
          <button
            type="button"
            onClick={onViewAll}
            className="inline-flex items-center gap-0.5 rounded-lg border border-line-strong bg-surface px-2.5 py-1 text-xs font-bold text-accent transition hover:border-accent"
          >
            All stats
            <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
          </button>
        ) : (
          tab === 'highlights' && (
            <div className="flex flex-wrap gap-1" role="group" aria-label="Filter highlights">
              {HIGHLIGHT_FILTERS.map((f) => (
                <button
                  key={f.id}
                  type="button"
                  aria-pressed={filter === f.id}
                  onClick={() => setFilter(f.id)}
                  className={`rounded-md border px-2 py-0.5 text-[11px] font-semibold ${
                    filter === f.id
                      ? 'border-accent bg-accent-soft text-accent'
                      : 'border-line text-ink-2 hover:text-ink'
                  }`}
                >
                  {f.label}
                </button>
              ))}
            </div>
          )
        )}
      </div>

      <div className="divide-y divide-line">
        {tab === 'highlights' ? (
          shown.length === 0 ? (
            <p className="p-4 text-xs text-muted">Key moments will appear as play progresses.</p>
          ) : (
            shown.map((h) => (
              <button
                key={h.id}
                type="button"
                onClick={() => onSelectSeq(h.evidenceSeqs.length ? h.evidenceSeqs : [h.seq])}
                className="flex w-full items-start justify-between gap-3 px-4 py-2.5 text-left transition hover:bg-surface-2"
              >
                <div className="flex min-w-0 items-start gap-2.5">
                  <span
                    aria-hidden="true"
                    className={`mt-1 h-2 w-2 shrink-0 rounded-full ${
                      h.kind === 'wicket'
                        ? 'bg-wicket'
                        : h.kind === 'boundary'
                          ? 'bg-four'
                          : h.kind === 'milestone'
                            ? 'bg-predict'
                            : 'bg-accent'
                    }`}
                  />
                  <div className="min-w-0">
                    <p className="text-xs font-bold text-ink">{h.title}</p>
                    <p className="mt-0.5 text-xs text-ink-2">{h.description}</p>
                  </div>
                </div>
                <span className="shrink-0 rounded-md bg-surface-2 px-2 py-0.5 text-[11px] font-bold text-muted tabular-nums">
                  {h.label}
                </span>
              </button>
            ))
          )
        ) : data.turningPoints.length === 0 ? (
          <p className="p-4 text-xs text-muted">
            Turning points appear as wicket clusters, big overs, or partnerships build.
          </p>
        ) : (
          data.turningPoints.slice(0, isPreview ? previewLimit : 10).map((tp) => (
            <div key={tp.id} className="space-y-1 px-4 py-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <p className="text-xs font-bold text-ink">{tp.title}</p>
                <span className="rounded-md border border-line bg-surface-2 px-2 py-0.5 text-[10px] font-semibold text-muted">
                  Analytical observation · {tp.metricLabel}
                </span>
              </div>
              <p className="text-xs text-ink-2">{tp.description}</p>
              <p className="text-[11px] text-muted">{tp.reason}</p>
            </div>
          ))
        )}
      </div>
    </section>
  );
}

export function ChaseAndPhasesCard({
  data,
  liveOvers,
  liveSeq,
  onRefresh,
}: {
  data: MatchIntelligenceResponse | null;
  liveOvers?: string;
  liveSeq?: number;
  onRefresh?: () => void;
}) {
  if (!data) return null;
  const { chase, phases, playerInsights } = data;
  const phasesFreshness = formatFreshness(data, liveOvers, liveSeq);
  const phasesLagging = Boolean(
    data.cycleStatus === 'live' && liveSeq !== undefined && liveSeq > data.asOfSeq,
  );
  return (
    <section aria-label="Chase pressure and match phases" className="ed-card space-y-4 p-4">
      {chase && (
        <div className="rounded-xl border border-line bg-surface-2 p-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-xs font-bold tracking-wider text-accent uppercase">
              Chase Intelligence
            </h3>
            {chase.status === 'in_progress' && chase.requiredRunRate !== null && (
              <span className="text-xs font-bold text-ink tabular-nums">
                RRR {chase.requiredRunRate.toFixed(2)}
                {chase.lastTwoOversRate !== null
                  ? ` vs L2 ${chase.lastTwoOversRate.toFixed(2)}`
                  : ''}
              </span>
            )}
          </div>
          <p className="mt-1 text-xs leading-relaxed text-ink-2">
            {chase.status !== 'in_progress' && data.recap?.resultText
              ? `${data.recap.resultText}. Target was ${chase.target} (${chase.battingTeam} finished on ${chase.runs}/${chase.wickets} in ${chase.overs} ov).`
              : chase.observation}
          </p>
          {chase.crrProjectedScore !== null && (
            <p className="mt-1 text-[11px] text-muted tabular-nums">
              Current-rate projection: {chase.crrProjectedScore} ({chase.projectedNote})
            </p>
          )}
        </div>
      )}

      <div>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-xs font-bold tracking-wider text-muted uppercase">
            Innings Phases (Innings {data.innings})
          </h3>
          <div className="flex items-center gap-2 text-[11px] font-medium tabular-nums">
            <span
              className={
                phasesLagging
                  ? 'rounded-md border border-warn/40 bg-warn/10 px-2 py-0.5 font-semibold text-ink'
                  : 'text-muted'
              }
            >
              {phasesFreshness}
              {phasesLagging && liveOvers ? ` · Live ${liveOvers} ov` : ''}
            </span>
            {phasesLagging && onRefresh && (
              <button
                type="button"
                onClick={onRefresh}
                className="rounded-md border border-line-strong bg-surface px-2 py-0.5 text-[11px] font-bold text-ink hover:border-accent hover:text-accent"
              >
                Update
              </button>
            )}
          </div>
        </div>
        <div className="mt-2 grid grid-cols-1 gap-2 sm:grid-cols-3">
          {phases.map((p) => {
            const isUpcoming =
              p.status === 'future' ||
              (p.status !== 'active' && p.status !== 'completed' && p.legalBalls === 0);
            return (
              <div
                key={p.name}
                className={`rounded-xl border p-3 text-xs tabular-nums ${
                  p.status === 'active'
                    ? 'border-accent/40 bg-accent-soft/35'
                    : isUpcoming
                      ? 'border-dashed border-line bg-surface-2/50'
                      : 'border-line bg-surface-2'
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-bold text-ink">{p.name}</span>
                  <span
                    className={`rounded-full px-1.5 py-0.5 text-[9px] font-bold tracking-wider uppercase ${
                      p.status === 'active'
                        ? 'bg-accent text-accent-ink'
                        : p.status === 'completed'
                          ? 'bg-ok/12 text-ok'
                          : 'bg-line text-muted'
                    }`}
                  >
                    {isUpcoming ? 'Upcoming' : p.status === 'active' ? 'In play' : 'Done'}
                  </span>
                </div>
                {isUpcoming ? (
                  <p className="mt-2 text-xs font-medium text-muted">Overs {p.overRange}</p>
                ) : (
                  <>
                    <p className="mt-1 font-display text-xl font-extrabold text-ink">
                      {p.runs}/{p.wickets}{' '}
                      <span className="font-sans text-xs font-semibold text-ink-2">
                        ({p.overs})
                      </span>
                    </p>
                    <p className="text-[11px] text-muted">
                      RR {p.runRate !== null ? p.runRate.toFixed(2) : '—'} · {p.boundaries} bdry ·{' '}
                      {p.dotBalls} dot
                    </p>
                  </>
                )}
              </div>
            );
          })}
        </div>
      </div>

      {(playerInsights.topBatter ||
        playerInsights.topBowler ||
        playerInsights.mostEconomicalBowler) && (
        <div className="grid grid-cols-1 gap-2 border-t border-line pt-3 sm:grid-cols-3 text-xs tabular-nums">
          {playerInsights.topBatter && (
            <div className="rounded-lg bg-surface-2 px-3 py-2">
              <p className="text-[10px] font-bold text-muted uppercase">Top Batter</p>
              <p className="truncate font-bold text-ink">{playerInsights.topBatter.name}</p>
              <p className="text-ink-2">
                {playerInsights.topBatter.runs} ({playerInsights.topBatter.balls}) ·{' '}
                {playerInsights.topBatter.teamSharePct ?? 0}% share
              </p>
            </div>
          )}
          {playerInsights.topBowler && (
            <div className="rounded-lg bg-surface-2 px-3 py-2">
              <p className="text-[10px] font-bold text-muted uppercase">Leading Bowler</p>
              <p className="truncate font-bold text-ink">{playerInsights.topBowler.name}</p>
              <p className="text-ink-2">
                {playerInsights.topBowler.wickets}/{playerInsights.topBowler.runs} (
                {playerInsights.topBowler.overs})
              </p>
            </div>
          )}
          {playerInsights.mostEconomicalBowler && (
            <div className="rounded-lg bg-surface-2 px-3 py-2">
              <p className="text-[10px] font-bold text-muted uppercase">Best Economy (≥1 ov)</p>
              <p className="truncate font-bold text-ink">
                {playerInsights.mostEconomicalBowler.name}
              </p>
              <p className="text-ink-2">
                Econ {playerInsights.mostEconomicalBowler.economy?.toFixed(2) ?? '—'} (
                {playerInsights.mostEconomicalBowler.overs})
              </p>
            </div>
          )}
        </div>
      )}
    </section>
  );
}

/**
 * Fully isolated view rendered whenever the fan opens a previous completed match cycle.
 * Prevents archived Match N summaries/phases from ever mixing above live Match M players or charts.
 */
export function HistoricalMatchView({
  intel,
  liveCycle,
}: {
  intel: ReturnType<typeof useMatchIntelligence>;
  liveCycle: number | null;
}) {
  const { data, selectedCycle, setSelectedCycle } = intel;
  if (selectedCycle === null) return null;

  return (
    <section aria-label={`Archived Match ${selectedCycle} summary`} className="kb-tab-in space-y-4">
      <div className="ed-card flex flex-wrap items-center justify-between gap-3 border-warn/40 bg-warn/[0.08] px-4 py-3">
        <div className="flex min-w-0 items-center gap-2.5">
          <span className="grid h-8 w-8 shrink-0 place-items-center rounded-lg bg-warn/15 text-warn">
            <Archive className="h-4 w-4" aria-hidden="true" />
          </span>
          <div className="min-w-0">
            <p className="text-xs font-bold tracking-wider text-warn uppercase">
              Archived Match · Read-only
            </p>
            <p className="truncate text-sm font-bold text-ink">
              Match {selectedCycle} — Completed summary
            </p>
          </div>
        </div>
        <button
          type="button"
          onClick={() => setSelectedCycle(null)}
          className="inline-flex min-h-9 shrink-0 items-center gap-1.5 rounded-xl bg-accent px-3.5 text-xs font-bold text-accent-ink shadow-xs transition hover:brightness-105"
        >
          <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
          {liveCycle !== null ? `Return to live Match ${liveCycle}` : 'Back to live match'}
        </button>
      </div>

      <MatchRecapCard intel={intel} hideBackLink />
      <ChaseAndPhasesCard data={data} />
      <IntelligenceHighlights data={data} onSelectSeq={() => setSelectedCycle(null)} />
    </section>
  );
}

export function CatchMeUpDialog({
  intel,
  onSelectSeq,
}: {
  intel: ReturnType<typeof useMatchIntelligence>;
  onSelectSeq: (seqs: number[]) => void;
}) {
  const closeBtnRef = useRef<HTMLButtonElement>(null);
  const {
    catchUpOpen,
    setCatchUpOpen,
    catchUpRange,
    changeCatchUpRange,
    catchUpData,
    catchUpLoading,
    catchUpError,
    lang,
    changeLang,
  } = intel;
  const tts = useSpeechSynthesis(`catchup-${catchUpData?.cycle ?? 'live'}`);
  const voiceLang = lang === 'hi' ? 'hi-IN' : 'en-IN';

  useEffect(() => {
    if (!catchUpOpen) return;
    closeBtnRef.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setCatchUpOpen(false);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [catchUpOpen, setCatchUpOpen]);

  if (!catchUpOpen) return null;

  return (
    <div className="fixed inset-0 z-50 flex items-end justify-center p-0 sm:items-center sm:p-4">
      <button
        type="button"
        aria-label="Close Catch Me Up overlay"
        onClick={() => setCatchUpOpen(false)}
        className="fixed inset-0 bg-black/50"
      />
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="catchup-title"
        className="relative z-10 max-h-[88vh] w-full max-w-lg overflow-y-auto rounded-t-2xl border border-line-strong bg-surface shadow-xl sm:rounded-2xl"
      >
        <div className="sticky top-0 flex items-center justify-between gap-2 border-b border-line bg-surface px-4 py-3">
          <div>
            <h2 id="catchup-title" className="text-base font-bold text-ink">
              Catch Me Up
            </h2>
            <p className="text-[11px] text-muted">Built directly from stored deliveries</p>
          </div>
          <button
            ref={closeBtnRef}
            type="button"
            onClick={() => setCatchUpOpen(false)}
            aria-label="Close Catch Me Up"
            className="grid h-8 w-8 place-items-center rounded-lg border border-line text-ink-2 hover:text-ink"
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </button>
        </div>

        <div className="space-y-3 p-4">
          <div className="flex flex-wrap gap-1.5" role="group" aria-label="Catch-up window">
            {CATCH_UP_RANGES.map((r) => (
              <button
                key={r.id}
                type="button"
                aria-pressed={catchUpRange === r.id}
                onClick={() => changeCatchUpRange(r.id)}
                className={`rounded-lg border px-2.5 py-1 text-xs font-semibold ${
                  catchUpRange === r.id
                    ? 'border-accent bg-accent text-accent-ink'
                    : 'border-line bg-surface-2 text-ink-2 hover:text-ink'
                }`}
              >
                {r.label}
              </button>
            ))}
          </div>

          <div className="flex gap-1" role="group" aria-label="Catch-up language">
            {LANG_OPTIONS.map((opt) => (
              <button
                key={opt.id}
                type="button"
                aria-pressed={lang === opt.id}
                onClick={() => changeLang(opt.id)}
                className={`rounded-md border px-2 py-0.5 text-[11px] font-bold ${
                  lang === opt.id
                    ? 'border-accent bg-accent-soft text-accent'
                    : 'border-line text-ink-2'
                }`}
              >
                {opt.label}
              </button>
            ))}
          </div>

          {catchUpLoading && <p className="text-xs text-muted">Building catch-up recap…</p>}
          {catchUpError && <p className="text-xs text-bad">{catchUpError}</p>}

          {catchUpData && !catchUpLoading && (
            <div className="space-y-3" aria-live="polite">
              <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] font-semibold text-muted">
                <span>{catchUpData.rangeLabel}</span>
                <span className="tabular-nums">
                  {(() => {
                    const totalLegal = catchUpData.blocks.reduce(
                      (acc, blk) => acc + blk.legalBalls,
                      0,
                    );
                    const first = catchUpData.blocks[0];
                    const last = catchUpData.blocks[catchUpData.blocks.length - 1];
                    const rangePart =
                      first?.fromLabel && last?.toLabel
                        ? first.innings === last.innings
                          ? `From ${first.fromLabel} to ${last.toLabel} ov · `
                          : `Inn ${first.innings} ${first.fromLabel} to Inn ${last.innings} ${last.toLabel} · `
                        : '';
                    return `${rangePart}${catchUpData.deliveries} deliver${catchUpData.deliveries === 1 ? 'y' : 'ies'} recorded (${totalLegal} legal)`;
                  })()}
                </span>
              </div>

              <p className="rounded-xl border border-accent/25 bg-accent-soft/40 p-3 text-sm leading-relaxed text-ink">
                {catchUpData.narrative}
              </p>

              {catchUpData.blocks.length > 0 && (
                <div className="space-y-2">
                  {catchUpData.blocks.map((blk) => (
                    <div
                      key={`${blk.innings}-${blk.fromSeq}`}
                      className="rounded-xl border border-line bg-surface-2 p-3 text-xs tabular-nums"
                    >
                      <div className="flex flex-wrap items-baseline justify-between gap-2">
                        <span className="font-bold text-ink">
                          Inn {blk.innings} · {blk.team}
                        </span>
                        <span className="font-display text-xl font-extrabold text-accent">
                          {blk.fromScore} → {blk.toScore}
                        </span>
                      </div>
                      <div className="mt-2 grid grid-cols-4 gap-1.5 text-center">
                        <div className="rounded-lg bg-surface px-2 py-1.5 border border-line">
                          <p className="font-display text-base font-extrabold text-ink">
                            +{blk.runsAdded}
                          </p>
                          <p className="text-[10px] font-semibold text-muted uppercase">Runs</p>
                        </div>
                        <div className="rounded-lg bg-surface px-2 py-1.5 border border-line">
                          <p className="font-display text-base font-extrabold text-wicket">
                            {blk.wicketsLost}
                          </p>
                          <p className="text-[10px] font-semibold text-muted uppercase">Wkts</p>
                        </div>
                        <div className="rounded-lg bg-surface px-2 py-1.5 border border-line">
                          <p className="font-display text-base font-extrabold text-four">
                            {blk.fours}
                          </p>
                          <p className="text-[10px] font-semibold text-muted uppercase">4s</p>
                        </div>
                        <div className="rounded-lg bg-surface px-2 py-1.5 border border-line">
                          <p className="font-display text-base font-extrabold text-six">
                            {blk.sixes}
                          </p>
                          <p className="text-[10px] font-semibold text-muted uppercase">6s</p>
                        </div>
                      </div>
                    </div>
                  ))}
                </div>
              )}

              {catchUpData.highlights.length > 0 && (
                <div className="divide-y divide-line rounded-xl border border-line">
                  {catchUpData.highlights.map((h) => (
                    <button
                      key={h.id}
                      type="button"
                      onClick={() => {
                        onSelectSeq(h.evidenceSeqs.length ? h.evidenceSeqs : [h.seq]);
                        setCatchUpOpen(false);
                      }}
                      className="flex w-full items-center justify-between gap-2 px-3 py-2 text-left text-xs hover:bg-surface-2"
                    >
                      <span className="truncate font-semibold text-ink">{h.title}</span>
                      <span className="shrink-0 text-muted tabular-nums">{h.label}</span>
                    </button>
                  ))}
                </div>
              )}
            </div>
          )}

          <div className="flex items-center justify-between gap-2 pt-1">
            {tts.supported && catchUpData?.narrative ? (
              <button
                type="button"
                aria-pressed={tts.speakingId === 'catchup'}
                onClick={() => tts.speak('catchup', catchUpData.narrative, voiceLang)}
                className="inline-flex items-center gap-1.5 rounded-xl border border-line-strong bg-surface-2 px-3 py-2 text-xs font-bold text-ink hover:border-accent hover:text-accent"
              >
                {tts.speakingId === 'catchup' ? (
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
            ) : (
              <span />
            )}
            <button
              type="button"
              onClick={() => {
                tts.stop();
                setCatchUpOpen(false);
              }}
              className="rounded-xl bg-accent px-4 py-2 text-xs font-bold text-accent-ink hover:brightness-105"
            >
              Return to live
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}

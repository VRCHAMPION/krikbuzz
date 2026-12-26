import { StadiumBackdrop } from '@/components/Illustrations';
import { TeamCrest, getTeamPalette } from '@/components/TeamCrest';
import type { LiveView, RecentBall } from '@/lib/live/liveState';
import type { Connection } from '@/lib/live/useLiveMatch';

const CONN_META: Record<Connection, { text: string; dot: string; tone: string; pulse: boolean }> = {
  connecting: { text: 'Connecting', dot: 'bg-hero-muted', tone: 'text-hero-muted', pulse: false },
  live: { text: 'Live', dot: 'bg-lime', tone: 'text-lime', pulse: true },
  reconnecting: { text: 'Reconnecting', dot: 'bg-[#FBBF24]', tone: 'text-[#FBBF24]', pulse: true },
  stale: { text: 'Catching up', dot: 'bg-[#FBBF24]', tone: 'text-[#FBBF24]', pulse: true },
  offline: { text: 'Offline', dot: 'bg-[#FF6B76]', tone: 'text-[#FF6B76]', pulse: false },
};

export interface LiveEventFlash {
  cycle: number;
  seq: number;
  kind: 'four' | 'six' | 'wicket';
  title: string;
  detail?: string;
}

export interface PhaseInfo {
  label: string;
  phaseBalls: number;
  phaseTotal: number;
  phasePct: number;
  inningsPct: number;
  overOfTwenty: number;
}

/**
 * Pure cricket phase & progress calculation from exact integer legal deliveries (never decimal overs).
 * Powerplay: 0–35 (ov 1–6, 36 balls) | Middle: 36–89 (ov 7–15, 54 balls) | Death: 90–119 (ov 16–20, 30 balls).
 */
export function computeInningsPhase(legalBalls: number): PhaseInfo {
  const clamped = Math.max(0, Math.min(120, Math.trunc(legalBalls)));
  const inningsPct = Math.round((clamped / 120) * 100);

  if (clamped >= 120) {
    return {
      label: 'Innings complete',
      phaseBalls: 30,
      phaseTotal: 30,
      phasePct: 100,
      inningsPct: 100,
      overOfTwenty: 20,
    };
  }
  if (clamped < 36) {
    return {
      label: 'Powerplay',
      phaseBalls: clamped,
      phaseTotal: 36,
      phasePct: Math.round((clamped / 36) * 100),
      inningsPct,
      overOfTwenty: Math.floor(clamped / 6) + 1,
    };
  }
  if (clamped < 90) {
    const pb = clamped - 36;
    return {
      label: 'Middle overs',
      phaseBalls: pb,
      phaseTotal: 54,
      phasePct: Math.round((pb / 54) * 100),
      inningsPct,
      overOfTwenty: Math.floor(clamped / 6) + 1,
    };
  }
  const pb = clamped - 90;
  return {
    label: 'Death overs',
    phaseBalls: pb,
    phaseTotal: 30,
    phasePct: Math.round((pb / 30) * 100),
    inningsPct,
    overOfTwenty: Math.floor(clamped / 6) + 1,
  };
}

function situationLine(view: LiveView): string {
  if (view.result) return view.result;
  if (view.target !== null && view.runsRequired !== undefined && view.runsRequired !== null) {
    const balls = view.ballsRemaining ?? Math.max(0, 120 - (view.legalBalls ?? 0));
    if (view.runsRequired <= 0) return `${view.battingTeam.name} have reached the target.`;
    return `${view.battingTeam.name} need ${view.runsRequired} run${view.runsRequired === 1 ? '' : 's'} from ${balls} ball${balls === 1 ? '' : 's'}`;
  }
  if (view.innings === 1 && (view.legalBalls ?? 0) === 0 && view.runs === 0) {
    return `${view.battingTeam.name} are ready to open the innings`;
  }
  return `${view.battingTeam.name} are batting first`;
}

function miniBubbleClass(ball: RecentBall): string {
  if (ball.wicket) return 'bg-[#DC293F] text-white border-[#DC293F]';
  if (ball.boundaryKind === 6 || ball.text === '6')
    return 'bg-[#7C3AED] text-white border-[#7C3AED]';
  if (ball.boundaryKind === 4 || ball.text === '4')
    return 'bg-[#246BFD] text-white border-[#246BFD]';
  if (ball.extraType === 'wide' || ball.extraType === 'no_ball' || /wd|nb/i.test(ball.text)) {
    return 'bg-[#F59E0B]/22 text-[#FDE68A] border-[#F59E0B]/60';
  }
  if (ball.text === '•') return 'bg-white/10 text-hero-muted border-white/15';
  return 'bg-white/18 text-white border-white/25';
}

const FLASH_STYLES: Record<
  LiveEventFlash['kind'],
  { sweep: string; pill: string; heroClass?: string }
> = {
  four: {
    sweep: 'linear-gradient(90deg, transparent, rgba(56, 189, 248, 0.7), transparent)',
    pill: 'border-[#38BDF8]/60 bg-[#1452E0]/90 text-white',
  },
  six: {
    sweep:
      'linear-gradient(90deg, transparent, rgba(167, 139, 250, 0.8), rgba(200, 245, 59, 0.8), transparent)',
    pill: 'border-lime/70 bg-[#5B21B6]/95 text-lime',
  },
  wicket: {
    sweep: 'linear-gradient(90deg, transparent, rgba(255, 107, 118, 0.85), transparent)',
    pill: 'border-[#FF8A93]/70 bg-[#C81E36]/95 text-white',
    heroClass: 'kb-wicket-flash',
  },
};

export interface HeroScoreboardProps {
  view: LiveView | null;
  connection: Connection;
  error: string | null;
  latestEvent?: LiveEventFlash | null;
  showOfflineNote?: boolean;
  /** Renders a sleek single-row contextual scoreboard on secondary desktop tabs (Chat, Ask, Scorecard, Stats, Predictions). */
  compact?: boolean;
}

/**
 * Broadcast-grade dark stadium hero scoreboard.
 * Separates Powerplay/Phase progress from total Innings progress (or Chase target progress),
 * with subtle non-blocking boundary/wicket accent sweeps when live balls arrive.
 */
export function HeroScoreboard({
  view,
  connection,
  error,
  latestEvent = null,
  showOfflineNote = true,
  compact = false,
}: HeroScoreboardProps) {
  const conn = CONN_META[connection];
  const batPalette = view ? getTeamPalette(view.battingTeam.id) : null;
  const opponentTeam = view
    ? (view.teams.find((t) => t.id !== view.battingTeam.id) ?? view.bowlingTeam ?? null)
    : null;
  const oppPalette = opponentTeam ? getTeamPalette(opponentTeam.id) : null;
  const prevInn = view?.previousInnings ?? null;

  const legalBalls = view?.legalBalls ?? 0;
  const phase = computeInningsPhase(legalBalls);
  const isChase = Boolean(view && view.target !== null && view.target > 0);
  const chasePct =
    isChase && view && view.target ? Math.min(100, Math.round((view.runs / view.target) * 100)) : 0;

  const currCard = view?.scorecard?.innings.find((i) => i.number === view.innings);
  const currentOverSummary =
    currCard?.overByOver && currCard.overByOver.length > 0
      ? currCard.overByOver[currCard.overByOver.length - 1]
      : null;

  const heroBalls = view
    ? view.recent.filter((b) => (b.innings ?? view.innings) === view.innings).slice(-6)
    : [];

  const flashMeta = latestEvent ? FLASH_STYLES[latestEvent.kind] : null;

  if (compact && view) {
    return (
      <section
        aria-labelledby="live-title"
        className={`ed-hero relative overflow-hidden text-hero-ink ${flashMeta?.heroClass ?? ''}`}
      >
        <StadiumBackdrop
          leftGlow={batPalette?.heroGlow ?? 'rgba(56, 189, 248, 0.22)'}
          rightGlow={oppPalette?.heroGlow ?? 'rgba(196, 181, 253, 0.22)'}
        />
        {latestEvent && flashMeta && (
          <div
            key={`sweep-c-${latestEvent.cycle}-${latestEvent.seq}`}
            aria-hidden="true"
            className="kb-sweep-bar pointer-events-none absolute inset-x-0 bottom-0 h-[3px]"
            style={{ background: flashMeta.sweep }}
          />
        )}
        <div className="relative flex flex-wrap items-center justify-between gap-3 px-4 py-3 sm:px-5">
          <div className="flex min-w-0 items-center gap-3">
            <h1 id="live-title" className="sr-only">
              T20 · {view.innings === 1 ? '1st Innings' : '2nd Innings'} · Match {view.cycle}
            </h1>
            <TeamCrest teamId={view.battingTeam.id} code={view.battingTeam.code} size={38} />
            <div className="flex flex-wrap items-baseline gap-x-2.5 gap-y-0.5">
              <span className="text-sm font-bold text-white">{view.battingTeam.code}</span>
              <p
                aria-label="Score"
                className="font-display text-3xl font-extrabold leading-none text-white tabular-nums"
              >
                {view.runs}/{view.wickets}
              </p>
              <span className="whitespace-nowrap text-xs font-medium text-hero-muted tabular-nums">
                ({view.overs} ov)
              </span>
              {opponentTeam && (
                <span className="hidden text-xs text-hero-muted xl:inline">
                  vs {opponentTeam.code}
                  {prevInn ? ` ${prevInn.runs}/${prevInn.wickets} (${prevInn.overs})` : ''}
                </span>
              )}
            </div>
          </div>

          <p className="hidden max-w-md truncate text-xs font-semibold text-white/90 lg:block">
            {situationLine(view)}
          </p>

          <div className="flex shrink-0 items-center gap-2.5 text-xs tabular-nums">
            <span className="hidden text-hero-muted sm:inline">
              CRR <strong className="text-white">{view.runRate?.toFixed(2) ?? '–'}</strong>
            </span>
            {view.target !== null && !view.result && (
              <span className="hidden text-hero-muted sm:inline">
                RRR <strong className="text-lime">{view.requiredRunRate?.toFixed(2) ?? '–'}</strong>
              </span>
            )}
            {latestEvent && flashMeta && (
              <span
                key={`pill-c-${latestEvent.cycle}-${latestEvent.seq}`}
                aria-live="polite"
                className={`kb-event-pill inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[10px] font-extrabold tracking-wider uppercase ${flashMeta.pill}`}
              >
                {latestEvent.title}
              </span>
            )}
            <span className="hidden rounded border border-white/20 bg-white/8 px-1.5 py-0.5 text-[10px] font-semibold text-hero-ink uppercase sm:inline">
              Simulated
            </span>
            <p
              role="status"
              className={`inline-flex items-center gap-1.5 rounded-full border border-white/10 bg-white/[0.06] px-2.5 py-0.5 text-[10px] font-bold tracking-wider uppercase ${conn.tone}`}
            >
              <span
                aria-hidden="true"
                className={`h-1.5 w-1.5 rounded-full ${conn.dot} ${conn.pulse ? 'kb-live-dot' : ''}`}
              />
              {conn.text}
            </p>
          </div>
        </div>
        <span className="sr-only" data-testid="latest-seq">
          {view.lastApplied}
        </span>
      </section>
    );
  }

  return (
    <section
      aria-labelledby="live-title"
      className={`ed-hero relative overflow-hidden text-hero-ink ${flashMeta?.heroClass ?? ''}`}
    >
      <StadiumBackdrop
        leftGlow={batPalette?.heroGlow ?? 'rgba(56, 189, 248, 0.22)'}
        rightGlow={oppPalette?.heroGlow ?? 'rgba(196, 181, 253, 0.22)'}
      />

      {/* Non-blocking boundary/wicket light sweep */}
      {latestEvent && flashMeta && (
        <div
          key={`sweep-${latestEvent.cycle}-${latestEvent.seq}`}
          aria-hidden="true"
          className="kb-sweep-bar pointer-events-none absolute inset-x-0 bottom-0 h-[3px]"
          style={{ background: flashMeta.sweep }}
        />
      )}

      {/* Top meta strip — single clear simulation disclosure */}
      <div className="relative flex items-center justify-between gap-2 border-b border-white/10 bg-black/22 px-3.5 py-2 text-[11px] sm:px-6">
        <div className="flex min-w-0 items-center gap-1.5 font-semibold tracking-wider text-hero-muted uppercase">
          <h1 id="live-title" className="truncate text-[11px] font-bold tracking-wider uppercase">
            <span className="hidden min-[380px]:inline">
              T20 · {view ? (view.innings === 1 ? '1st Innings' : '2nd Innings') : 'Live Match'}
            </span>
            <span className="min-[380px]:hidden">
              T20 · {view ? `Inn ${view.innings}` : 'Live'}
            </span>
          </h1>
          {view && (
            <>
              <span aria-hidden="true" className="text-white/25">
                ·
              </span>
              <span className="shrink-0">Match {view.cycle}</span>
            </>
          )}
          <span className="ml-1 hidden shrink-0 rounded border border-white/20 bg-white/8 px-1.5 py-0.5 text-[10px] font-semibold tracking-wide text-hero-ink uppercase sm:inline-flex">
            Simulated
          </span>
        </div>

        <div className="flex shrink-0 items-center gap-2">
          {latestEvent && flashMeta && (
            <span
              key={`pill-${latestEvent.cycle}-${latestEvent.seq}`}
              aria-live="polite"
              className={`kb-event-pill inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[10px] font-extrabold tracking-wider uppercase shadow-md ${flashMeta.pill}`}
            >
              <span>{latestEvent.title}</span>
              {latestEvent.detail && (
                <span className="hidden max-w-36 truncate font-semibold normal-case sm:inline">
                  · {latestEvent.detail}
                </span>
              )}
            </span>
          )}
          <p
            role="status"
            className={`inline-flex shrink-0 items-center gap-1.5 rounded-full border border-white/10 bg-white/[0.06] px-2.5 py-0.5 text-[10px] font-bold tracking-wider uppercase ${conn.tone}`}
          >
            <span
              aria-hidden="true"
              className={`h-1.5 w-1.5 rounded-full ${conn.dot} ${conn.pulse ? 'kb-live-dot' : ''}`}
            />
            {conn.text}
          </p>
        </div>
      </div>

      {/* Main scoreboard body */}
      <div className="relative px-3.5 py-3 sm:px-6 sm:py-5">
        {!view && !error && (
          <div className="py-5">
            <div className="h-7 w-44 animate-pulse rounded bg-white/12" />
            <div className="mt-3 h-12 w-56 animate-pulse rounded bg-white/12" />
            <p className="mt-3 text-xs text-hero-muted">Connecting to live match centre…</p>
          </div>
        )}

        {!view && error && (
          <div role="alert" className="py-5">
            <p className="text-base font-semibold text-[#FF8A93]">{error}</p>
            <p className="mt-1 text-xs text-hero-muted">
              Retrying the live match stream automatically…
            </p>
          </div>
        )}

        {view && (
          <>
            {/* DESKTOP: Balanced 3-zone broadcast composition */}
            <div className="hidden lg:grid lg:grid-cols-12 lg:items-center lg:gap-6">
              {/* LEFT: Batting team + big display score */}
              <div className="flex items-center gap-4 lg:col-span-4">
                <TeamCrest
                  teamId={view.battingTeam.id}
                  code={view.battingTeam.code}
                  size={70}
                  className="drop-shadow-lg"
                />
                <div className="min-w-0">
                  <div className="flex items-center gap-2">
                    <span className="truncate text-lg font-bold tracking-tight text-white">
                      {view.battingTeam.name}
                    </span>
                    {!view.result && (
                      <span
                        className="rounded-full border border-lime/35 px-2 py-0.5 text-[10px] font-bold tracking-wider uppercase"
                        style={{ backgroundColor: 'rgba(200,245,59,0.14)', color: '#C8F53B' }}
                      >
                        Batting
                      </span>
                    )}
                  </div>
                  <div
                    key={`${view.cycle}-${view.runs}-${view.wickets}-${view.overs}`}
                    className="kb-score-tick mt-0.5 flex flex-wrap items-baseline gap-x-2.5 gap-y-0.5 xl:flex-nowrap"
                  >
                    <p
                      aria-label="Score"
                      className="font-display text-[58px] font-extrabold leading-[0.92] tracking-tight text-white tabular-nums xl:text-[74px]"
                    >
                      <span className="sr-only">{view.battingTeam.code} </span>
                      {view.runs}/{view.wickets}
                    </p>
                    <span className="whitespace-nowrap text-sm font-semibold text-hero-muted tabular-nums xl:text-base">
                      ({view.overs} ov)
                    </span>
                  </div>
                </div>
              </div>

              {/* CENTRE: Situation, clear separated phase vs innings progress, and Last 6 deliveries */}
              <div className="flex flex-col items-center border-x border-white/10 px-6 text-center lg:col-span-4">
                <p
                  className={`text-sm font-bold tracking-tight ${
                    view.result ? 'text-lime' : 'text-white'
                  }`}
                >
                  {situationLine(view)}
                </p>

                <div className="mt-2.5 w-full max-w-xs">
                  <div className="mb-1 flex items-center justify-between gap-2 text-[11px] font-medium text-hero-muted tabular-nums">
                    <span>
                      {isChase
                        ? `Chase · Target ${view.target}`
                        : `${phase.label} · ${phase.phaseBalls}/${phase.phaseTotal} balls`}
                    </span>
                    <span>{isChase ? `${chasePct}%` : `Innings ${phase.inningsPct}%`}</span>
                  </div>
                  <div
                    role="progressbar"
                    aria-valuenow={isChase ? chasePct : phase.inningsPct}
                    aria-valuemin={0}
                    aria-valuemax={100}
                    aria-label={isChase ? 'Chase progress toward target' : 'Innings progress'}
                    className="h-1.5 w-full overflow-hidden rounded-full bg-white/14"
                  >
                    <div
                      className="h-full rounded-full transition-[width] duration-300"
                      style={{
                        width: `${isChase ? chasePct : phase.inningsPct}%`,
                        backgroundColor: isChase ? '#C8F53B' : (batPalette?.accent ?? '#38BDF8'),
                      }}
                    />
                  </div>
                </div>

                {heroBalls.length > 0 && (
                  <div className="mt-3 flex flex-col items-center gap-1.5">
                    <span className="text-[10px] font-semibold tracking-wider text-hero-muted uppercase">
                      Last {heroBalls.length} deliver{heroBalls.length === 1 ? 'y' : 'ies'}
                    </span>
                    <div className="flex items-center gap-1.5" aria-label="Last 6 deliveries">
                      {heroBalls.map((ball) => (
                        <span
                          key={ball.seq}
                          title={`Ball ${ball.label}`}
                          className={`grid h-6 min-w-6 place-items-center rounded-full border px-1 text-[10px] font-extrabold tabular-nums ${miniBubbleClass(ball)}`}
                        >
                          {ball.text}
                        </span>
                      ))}
                    </div>
                  </div>
                )}
              </div>

              {/* RIGHT: Opponent team + first innings score */}
              {opponentTeam && (
                <div className="flex items-center justify-end gap-4 text-right lg:col-span-4">
                  <div className="min-w-0">
                    <p className="truncate text-lg font-bold tracking-tight text-white/92">
                      {opponentTeam.name}
                    </p>
                    {prevInn ? (
                      <div className="mt-0.5 flex items-baseline justify-end gap-2">
                        <span className="text-sm font-medium text-hero-muted tabular-nums">
                          ({prevInn.overs} ov)
                        </span>
                        <span className="font-display text-[46px] font-bold leading-none text-white/92 tabular-nums">
                          {prevInn.runs}/{prevInn.wickets}
                        </span>
                      </div>
                    ) : (
                      <p className="mt-1 inline-flex items-center rounded-full border border-white/15 bg-white/8 px-2.5 py-0.5 text-xs font-semibold text-hero-muted">
                        Yet to bat
                      </p>
                    )}
                  </div>
                  <TeamCrest
                    teamId={opponentTeam.id}
                    code={opponentTeam.code}
                    size={60}
                    className="opacity-95 drop-shadow-md"
                  />
                </div>
              )}
            </div>

            {/* MOBILE & TABLET: Tight broadcast layout */}
            <div className="lg:hidden">
              <div className="flex items-center justify-between gap-2.5">
                <div className="flex min-w-0 items-center gap-2.5">
                  <TeamCrest teamId={view.battingTeam.id} code={view.battingTeam.code} size={44} />
                  <div className="min-w-0">
                    <p className="truncate text-[15px] font-bold leading-tight text-white">
                      {view.battingTeam.name}
                    </p>
                    <p className="flex items-center gap-1.5 text-[10px] font-bold tracking-wider text-lime uppercase">
                      <span>{view.result ? 'Completed' : 'Batting'}</span>
                      <span className="rounded border border-white/20 bg-white/8 px-1 py-px text-[9px] font-semibold text-hero-muted sm:hidden">
                        Simulated
                      </span>
                    </p>
                  </div>
                </div>
                <div
                  key={`m-${view.cycle}-${view.runs}-${view.wickets}-${view.overs}`}
                  className="kb-score-tick shrink-0 text-right"
                >
                  <p className="font-display text-[36px] font-extrabold leading-[0.9] tracking-tight text-white tabular-nums min-[380px]:text-[46px]">
                    {view.runs}/{view.wickets}
                  </p>
                  <p className="mt-0.5 whitespace-nowrap text-[11px] font-medium text-hero-muted tabular-nums">
                    ({view.overs} ov)
                  </p>
                </div>
              </div>

              {opponentTeam && (
                <div className="mt-2 flex items-center justify-between gap-3 border-t border-white/10 pt-2">
                  <div className="flex min-w-0 items-center gap-2">
                    <TeamCrest teamId={opponentTeam.id} code={opponentTeam.code} size={26} />
                    <p className="truncate text-xs font-semibold text-white/85">
                      {opponentTeam.name}
                    </p>
                  </div>
                  {prevInn ? (
                    <p className="shrink-0 font-display text-xl font-bold leading-none text-white/85 tabular-nums">
                      {prevInn.runs}/{prevInn.wickets}{' '}
                      <span className="font-sans text-[11px] font-normal text-hero-muted">
                        ({prevInn.overs})
                      </span>
                    </p>
                  ) : (
                    <span className="shrink-0 text-[11px] font-medium text-hero-muted">
                      Yet to bat
                    </span>
                  )}
                </div>
              )}

              {/* Compact progress bar with accurate phase wording */}
              <div className="mt-2">
                <div className="mb-1 flex items-center justify-between gap-2 text-[11px]">
                  <p
                    className={`truncate font-semibold ${view.result ? 'text-lime' : 'text-white'}`}
                  >
                    {situationLine(view)}
                  </p>
                  <span className="shrink-0 text-[10px] font-medium text-hero-muted tabular-nums">
                    {isChase
                      ? `${chasePct}%`
                      : `${phase.label} ${phase.phaseBalls}/${phase.phaseTotal}`}
                  </span>
                </div>
                <div className="h-1.5 w-full overflow-hidden rounded-full bg-white/14">
                  <div
                    className="h-full rounded-full transition-[width] duration-300"
                    style={{
                      width: `${isChase ? chasePct : phase.inningsPct}%`,
                      backgroundColor: isChase ? '#C8F53B' : (batPalette?.accent ?? '#38BDF8'),
                    }}
                  />
                </div>
              </div>
            </div>

            {/* Bottom contextual cricket metrics strip */}
            <dl className="mt-2.5 flex flex-wrap items-center gap-x-4 gap-y-1 border-t border-white/10 pt-2 text-[11px] tabular-nums sm:mt-4 sm:gap-x-7 sm:pt-3 sm:text-xs">
              <div className="flex items-baseline gap-1.5">
                <dt className="font-semibold tracking-wider text-hero-muted uppercase">CRR</dt>
                <dd className="text-sm font-bold text-white">{view.runRate?.toFixed(2) ?? '–'}</dd>
              </div>
              {view.target !== null && (
                <>
                  <div className="flex items-baseline gap-1.5">
                    <dt className="font-semibold tracking-wider text-hero-muted uppercase">
                      Target
                    </dt>
                    <dd className="text-sm font-bold text-white">{view.target}</dd>
                  </div>
                  {!view.result && (
                    <div className="flex items-baseline gap-1.5">
                      <dt className="font-semibold tracking-wider text-hero-muted uppercase">
                        RRR
                      </dt>
                      <dd className="text-sm font-bold text-lime">
                        {view.requiredRunRate?.toFixed(2) ?? '–'}
                      </dd>
                    </div>
                  )}
                </>
              )}
              {view.partnership && (
                <div className="flex items-baseline gap-1.5">
                  <dt className="font-semibold tracking-wider text-hero-muted uppercase">
                    <span className="hidden sm:inline">Partnership</span>
                    <span className="sm:hidden">P&apos;ship</span>
                  </dt>
                  <dd className="text-sm font-bold text-white">
                    {view.partnership.runs}{' '}
                    <span className="text-xs font-normal text-hero-muted">
                      ({view.partnership.balls})
                    </span>
                  </dd>
                </div>
              )}
              {currentOverSummary && (
                <div className="ml-auto flex items-baseline gap-1.5">
                  <dt className="font-semibold tracking-wider text-hero-muted uppercase">
                    Over {currentOverSummary.over}
                  </dt>
                  <dd className="text-sm font-bold text-white">
                    {currentOverSummary.runs} run{currentOverSummary.runs === 1 ? '' : 's'}
                    {currentOverSummary.wickets > 0 ? ` · ${currentOverSummary.wickets} wkt` : ''}
                  </dd>
                </div>
              )}
            </dl>

            <span className="sr-only" data-testid="latest-seq">
              {view.lastApplied}
            </span>
            {showOfflineNote && connection === 'offline' && (
              <p className="mt-2 text-xs font-medium text-[#FDE68A]">
                Showing last received score while offline.
              </p>
            )}
          </>
        )}
      </div>
    </section>
  );
}

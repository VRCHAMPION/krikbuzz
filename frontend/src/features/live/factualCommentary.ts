import type { RecentBall } from '@/lib/live/liveState';

export interface ResolvedCommentary {
  text: string;
  /** 'server' when backend commentary is ready; 'facts' when derived locally from delivery fields. */
  origin: 'server' | 'facts';
  /** Short honest badge text when displaying fallback or pending enrichment status. */
  note: string | null;
}

function lastName(fullName?: string | null): string | null {
  if (!fullName) return null;
  const trimmed = fullName.trim();
  if (!trimmed) return null;
  const parts = trimmed.split(/\s+/);
  return parts[parts.length - 1] ?? trimmed;
}

function parseRunsLabel(runs: number): string {
  if (runs === 1) return 'a single';
  if (runs === 2) return '2 runs';
  if (runs === 3) return '3 runs';
  return `${runs} runs`;
}

function formatWicketClause(ball: RecentBall): string {
  const out = lastName(ball.playerOutName) ?? lastName(ball.batterName);
  const bowler = lastName(ball.bowlerName);
  const kind = (ball.wicketKind ?? '').toLowerCase();
  const detail = ball.wicketText?.trim();

  if (kind === 'run_out' || (detail && /run out/i.test(detail))) {
    return out ? `WICKET! ${out} is run out.` : 'WICKET! Run out.';
  }
  if (kind === 'bowled' && out && bowler) {
    return `WICKET! ${out} is bowled by ${bowler}.`;
  }
  if (kind === 'lbw' && out && bowler) {
    return `WICKET! ${out} is lbw to ${bowler}.`;
  }
  if (kind === 'stumped' && out && bowler) {
    return `WICKET! ${out} is stumped off ${bowler}.`;
  }
  if (kind === 'caught' && out && bowler) {
    return `WICKET! ${out} is caught off ${bowler}.`;
  }
  if (detail && out) {
    return `WICKET! ${out} (${detail}).`;
  }
  if (detail) {
    return `WICKET! ${detail}.`;
  }
  if (out && bowler) {
    return `WICKET! ${out} dismissed by ${bowler}.`;
  }
  return 'WICKET!';
}

/**
 * Generates an immediate, concise, strictly factual description solely from authoritative fields
 * on a committed delivery. Never invents shot directions, field positions, speeds, or emotions.
 */
export function formatFactualCommentary(ball: RecentBall): string {
  const batter = lastName(ball.batterName);
  const bowler = lastName(ball.bowlerName);
  const extra = (ball.extraType ?? 'none').toLowerCase();
  const total = typeof ball.totalRuns === 'number' ? ball.totalRuns : null;
  const batRuns = typeof ball.runsOffBat === 'number' ? ball.runsOffBat : null;
  const parts: string[] = [];

  if (ball.wicket) {
    parts.push(formatWicketClause(ball));
    if (extra === 'no_ball') {
      parts.push(total && total > 1 ? `No-ball (${total} runs added).` : 'No-ball.');
    } else if (extra === 'wide') {
      parts.push(total && total > 1 ? `Wide (${total} runs added).` : 'Wide.');
    } else if (total && total > 0) {
      parts.push(`${total} run${total === 1 ? '' : 's'} taken on the ball.`);
    }
  } else if (extra === 'no_ball') {
    if (ball.boundaryKind === 6 || batRuns === 6) {
      parts.push(
        batter ? `NO-BALL + SIX! ${batter} clears the rope off a no-ball.` : 'NO-BALL + SIX!',
      );
    } else if (ball.boundaryKind === 4 || batRuns === 4) {
      parts.push(batter ? `NO-BALL + FOUR! ${batter} hits four off a no-ball.` : 'NO-BALL + FOUR!');
    } else if (batRuns && batRuns > 0) {
      parts.push(
        batter
          ? `No-ball from ${bowler ?? 'the bowler'}; ${batter} adds ${batRuns} run${batRuns === 1 ? '' : 's'} off the bat.`
          : `No-ball; ${batRuns} run${batRuns === 1 ? '' : 's'} off the bat.`,
      );
    } else if (total && total > 1) {
      parts.push(
        bowler ? `No-ball from ${bowler} (${total} runs added).` : `No-ball (${total} runs added).`,
      );
    } else {
      parts.push(bowler ? `No-ball bowled by ${bowler}.` : 'No-ball.');
    }
  } else if (extra === 'wide') {
    if (total && total > 1) {
      parts.push(
        bowler ? `Wide from ${bowler}; ${total} runs added.` : `Wide; ${total} runs added.`,
      );
    } else {
      parts.push(bowler ? `Wide ball from ${bowler}.` : 'Wide ball.');
    }
  } else if (extra === 'leg_bye') {
    const n = total ?? (Number.parseInt(ball.text, 10) || 1);
    parts.push(`${n} leg-bye${n === 1 ? '' : 's'}.`);
  } else if (extra === 'bye') {
    const n = total ?? (Number.parseInt(ball.text, 10) || 1);
    parts.push(`${n} bye${n === 1 ? '' : 's'}.`);
  } else if (ball.boundaryKind === 6 || ball.text === '6') {
    parts.push(
      batter
        ? `SIX! ${batter} adds 6 runs${bowler ? ` off ${bowler}` : ''}.`
        : 'SIX! 6 runs added.',
    );
  } else if (ball.boundaryKind === 4 || ball.text === '4') {
    parts.push(
      batter
        ? `FOUR! ${batter} adds 4 runs${bowler ? ` off ${bowler}` : ''}.`
        : 'FOUR! 4 runs added.',
    );
  } else if (ball.text === '•' || total === 0) {
    if (bowler && batter) {
      parts.push(`Dot ball from ${bowler} to ${batter}.`);
    } else if (bowler) {
      parts.push(`Dot ball from ${bowler}.`);
    } else {
      parts.push('Dot ball.');
    }
  } else {
    const n = total ?? (Number.parseInt(ball.text, 10) || 0);
    if (n > 0) {
      parts.push(
        batter
          ? `${batter} takes ${parseRunsLabel(n)}${bowler ? ` off ${bowler}` : ''}.`
          : `${n} run${n === 1 ? '' : 's'} taken.`,
      );
    } else {
      parts.push('Delivery completed.');
    }
  }

  if (ball.scoreAfterText) {
    parts.push(`Score ${ball.scoreAfterText}.`);
  }
  if (ball.inningsEnd) {
    parts.push('Innings complete.');
  }

  return parts.join(' ');
}

/**
 * Resolves the best visible commentary text for a delivery without ever showing an empty
 * "Commentary pending…" placeholder. Server commentary replaces factual text cleanly in place.
 */
export function resolveCommentaryDisplay(ball: RecentBall): ResolvedCommentary {
  if (ball.commentaryStatus === 'ready' && ball.commentary && ball.commentary.trim()) {
    return { text: ball.commentary.trim(), origin: 'server', note: null };
  }
  const facts = formatFactualCommentary(ball);
  if (ball.commentaryStatus === 'delayed') {
    return { text: facts, origin: 'facts', note: 'Match data' };
  }
  if (ball.commentaryStatus === 'unavailable') {
    return { text: facts, origin: 'facts', note: 'Match data' };
  }
  return { text: facts, origin: 'facts', note: 'Live facts' };
}

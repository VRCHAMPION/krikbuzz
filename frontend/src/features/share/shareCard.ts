/**
 * Pure client-side HTML5 Canvas broadcast share-card generator (1200x630 & 1080x1080).
 * Uses ONLY explicitly allowlisted public match fields — zero private/account/internal data.
 */

import { getTeamPalette } from '@/components/TeamCrest';
import type { LiveView } from '@/lib/live/liveState';

export type ShareFormat = 'landscape' | 'square';

export interface ShareSnapshot {
  cycle: number;
  innings: number;
  battingTeamId: string;
  battingTeamName: string;
  battingTeamCode: string;
  opponentName: string;
  opponentCode: string;
  runs: number;
  wickets: number;
  overs: string;
  statusLine: string;
  resultText: string | null;
  topBatterLine: string | null;
  topBowlerLine: string | null;
  lastApplied: number;
  capturedAtLabel: string;
  domainLabel: string;
}

export function captureShareSnapshot(view: LiveView, domainLabel?: string): ShareSnapshot {
  const opp =
    view.teams.find((t) => t.id !== view.battingTeam.id) ?? view.bowlingTeam ?? view.battingTeam;
  let statusLine = `${view.battingTeam.name} batting first`;
  if (view.result) {
    statusLine = view.result;
  } else if (
    view.target !== null &&
    view.runsRequired !== undefined &&
    view.runsRequired !== null
  ) {
    const balls = view.ballsRemaining ?? Math.max(0, 120 - (view.legalBalls ?? 0));
    statusLine =
      view.runsRequired <= 0
        ? `${view.battingTeam.name} reached the target`
        : `${view.battingTeam.name} need ${view.runsRequired} from ${balls} ball${balls === 1 ? '' : 's'}`;
  } else if (view.previousInnings) {
    statusLine = `Target ${view.target ?? view.previousInnings.runs + 1}`;
  }

  const currCard = view.scorecard?.innings.find((i) => i.number === view.innings);
  const topBat = currCard?.batting
    ? [...currCard.batting].sort((a, b) => b.runs - a.runs)[0]
    : undefined;
  const topBowl = currCard?.bowling
    ? [...currCard.bowling].sort((a, b) => b.wickets - a.wickets || a.runs - b.runs)[0]
    : undefined;

  const host =
    domainLabel ||
    (typeof window !== 'undefined' &&
    window.location.hostname !== 'localhost' &&
    window.location.hostname !== '127.0.0.1'
      ? window.location.hostname
      : 'krikbuzz.krrishbhanushali.tech');

  return {
    cycle: view.cycle,
    innings: view.innings,
    battingTeamId: view.battingTeam.id,
    battingTeamName: view.battingTeam.name,
    battingTeamCode: view.battingTeam.code,
    opponentName: opp.name,
    opponentCode: opp.code,
    runs: view.runs,
    wickets: view.wickets,
    overs: view.overs,
    statusLine,
    resultText: view.result ?? null,
    topBatterLine: topBat ? `${topBat.name}  ${topBat.runs} (${topBat.balls})` : null,
    topBowlerLine:
      topBowl && (topBowl.wickets > 0 || topBowl.runs > 0)
        ? `${topBowl.name}  ${topBowl.wickets}/${topBowl.runs} (${topBowl.overs})`
        : null,
    lastApplied: view.lastApplied,
    capturedAtLabel: new Date().toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' }),
    domainLabel: host,
  };
}

export function buildShareText(snap: ShareSnapshot): string {
  const lines = [
    `${snap.battingTeamName} ${snap.runs}/${snap.wickets} (${snap.overs} ov) vs ${snap.opponentName}`,
    snap.statusLine,
  ];
  if (snap.topBatterLine) lines.push(`Top batter: ${snap.topBatterLine}`);
  if (snap.topBowlerLine) lines.push(`Bowling: ${snap.topBowlerLine}`);
  lines.push(`Simulated match #${snap.cycle} on Krikbuzz Live`);
  return lines.join('\n');
}

function fitText(ctx: CanvasRenderingContext2D, text: string, maxWidth: number): string {
  if (ctx.measureText(text).width <= maxWidth) return text;
  let cut = text;
  while (cut.length > 3 && ctx.measureText(`${cut}…`).width > maxWidth) {
    cut = cut.slice(0, -1);
  }
  return `${cut}…`;
}

function roundRect(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  w: number,
  h: number,
  r: number,
) {
  ctx.beginPath();
  ctx.moveTo(x + r, y);
  ctx.lineTo(x + w - r, y);
  ctx.quadraticCurveTo(x + w, y, x + w, y + r);
  ctx.lineTo(x + w, y + h - r);
  ctx.quadraticCurveTo(x + w, y + h, x + w - r, y + h);
  ctx.lineTo(x + r, y + h);
  ctx.quadraticCurveTo(x, y + h, x, y + h - r);
  ctx.lineTo(x, y + r);
  ctx.quadraticCurveTo(x, y, x + r, y);
  ctx.closePath();
}

export function renderShareCardCanvas(
  canvas: HTMLCanvasElement,
  snap: ShareSnapshot,
  format: ShareFormat,
): void {
  const width = format === 'landscape' ? 1200 : 1080;
  const height = format === 'landscape' ? 630 : 1080;
  canvas.width = width;
  canvas.height = height;
  const ctx = canvas.getContext('2d');
  if (!ctx) return;

  const palette = getTeamPalette(snap.battingTeamId);
  const pad = format === 'landscape' ? 56 : 64;

  // Broadcast dark stadium gradient background
  const bg = ctx.createLinearGradient(0, 0, width, height);
  bg.addColorStop(0, '#071128');
  bg.addColorStop(0.55, '#0B1736');
  bg.addColorStop(1, '#102247');
  ctx.fillStyle = bg;
  ctx.fillRect(0, 0, width, height);

  // Subtle team-color radial accent glow
  const glow = ctx.createRadialGradient(
    width * 0.2,
    height * 0.35,
    30,
    width * 0.2,
    height * 0.35,
    width * 0.55,
  );
  glow.addColorStop(0, palette.heroGlow);
  glow.addColorStop(1, 'rgba(11, 23, 54, 0)');
  ctx.fillStyle = glow;
  ctx.fillRect(0, 0, width, height);

  // Header brand + simulated badge
  roundRect(ctx, pad, pad, 50, 50, 12);
  ctx.fillStyle = '#152A54';
  ctx.fill();
  ctx.fillStyle = '#FFFFFF';
  ctx.font = '800 30px sans-serif';
  ctx.textBaseline = 'middle';
  ctx.fillText('K', pad + 15, pad + 26);
  ctx.beginPath();
  ctx.arc(pad + 37, pad + 14, 6, 0, Math.PI * 2);
  ctx.fillStyle = '#C8F53B';
  ctx.fill();

  ctx.fillStyle = '#FFFFFF';
  ctx.font = '800 28px sans-serif';
  ctx.fillText('KRIKBUZZ LIVE', pad + 66, pad + 26);

  const badgeText = 'SIMULATED MATCH';
  ctx.font = '700 16px sans-serif';
  const bw = ctx.measureText(badgeText).width + 28;
  roundRect(ctx, width - pad - bw, pad + 8, bw, 34, 17);
  ctx.fillStyle = 'rgba(200, 245, 59, 0.14)';
  ctx.fill();
  ctx.strokeStyle = 'rgba(200, 245, 59, 0.55)';
  ctx.lineWidth = 1.5;
  ctx.stroke();
  ctx.fillStyle = '#C8F53B';
  ctx.fillText(badgeText, width - pad - bw + 14, pad + 26);

  // Match title & score card block
  const cardY = pad + 88;
  const cardH = format === 'landscape' ? 320 : 520;
  roundRect(ctx, pad, cardY, width - pad * 2, cardH, 28);
  ctx.fillStyle = 'rgba(255, 255, 255, 0.05)';
  ctx.fill();
  ctx.strokeStyle = 'rgba(255, 255, 255, 0.14)';
  ctx.lineWidth = 2;
  ctx.stroke();

  // Team crest circle
  const crestX = pad + 44;
  const crestY = cardY + 52;
  ctx.beginPath();
  ctx.arc(crestX + 36, crestY + 36, 36, 0, Math.PI * 2);
  ctx.fillStyle = palette.primary;
  ctx.fill();
  ctx.strokeStyle = '#C8F53B';
  ctx.lineWidth = 3;
  ctx.stroke();
  ctx.fillStyle = '#FFFFFF';
  ctx.font = '800 24px sans-serif';
  ctx.textAlign = 'center';
  ctx.fillText(snap.battingTeamCode.slice(0, 3), crestX + 36, crestY + 37);
  ctx.textAlign = 'left';

  // Team name & vs opponent
  ctx.fillStyle = '#FFFFFF';
  ctx.font = '800 38px sans-serif';
  ctx.fillText(fitText(ctx, snap.battingTeamName, width - pad * 2 - 190), crestX + 94, crestY + 24);
  ctx.fillStyle = '#9FB1D4';
  ctx.font = '600 22px sans-serif';
  ctx.fillText(
    fitText(
      ctx,
      `vs ${snap.opponentName} · Match ${snap.cycle} · Inn ${snap.innings}`,
      width - pad * 2 - 190,
    ),
    crestX + 94,
    crestY + 58,
  );

  // Huge broadcast score
  const scoreY = format === 'landscape' ? cardY + 190 : cardY + 230;
  ctx.fillStyle = '#FFFFFF';
  ctx.font = format === 'landscape' ? '900 112px sans-serif' : '900 128px sans-serif';
  const scoreStr = `${snap.runs}/${snap.wickets}`;
  ctx.fillText(scoreStr, pad + 44, scoreY);
  const sw = ctx.measureText(scoreStr).width;
  ctx.fillStyle = '#C8F53B';
  ctx.font = '700 34px sans-serif';
  ctx.fillText(`(${snap.overs} ov)`, pad + 64 + sw, scoreY + 14);

  // Status / result line
  const statusY = format === 'landscape' ? cardY + 266 : cardY + 340;
  ctx.fillStyle = snap.resultText ? '#C8F53B' : '#DCE7FF';
  ctx.font = '700 26px sans-serif';
  ctx.fillText(fitText(ctx, snap.statusLine, width - pad * 2 - 88), pad + 44, statusY);

  // Performers strip (square has generous vertical room; landscape places below)
  if (format === 'square' && (snap.topBatterLine || snap.topBowlerLine)) {
    let py = cardY + 412;
    ctx.font = '600 24px sans-serif';
    if (snap.topBatterLine) {
      ctx.fillStyle = '#9FB1D4';
      ctx.fillText('TOP BATTER', pad + 44, py);
      ctx.fillStyle = '#FFFFFF';
      ctx.fillText(fitText(ctx, snap.topBatterLine, width - pad * 2 - 260), pad + 220, py);
      py += 46;
    }
    if (snap.topBowlerLine) {
      ctx.fillStyle = '#9FB1D4';
      ctx.fillText('BOWLING', pad + 44, py);
      ctx.fillStyle = '#FFFFFF';
      ctx.fillText(fitText(ctx, snap.topBowlerLine, width - pad * 2 - 260), pad + 220, py);
    }
  } else if (format === 'landscape' && (snap.topBatterLine || snap.topBowlerLine)) {
    const infoY = cardY + cardH + 46;
    ctx.font = '600 22px sans-serif';
    const pieces = [
      snap.topBatterLine ? `Bat: ${snap.topBatterLine}` : '',
      snap.topBowlerLine ? `Bowl: ${snap.topBowlerLine}` : '',
    ].filter(Boolean);
    ctx.fillStyle = '#DCE7FF';
    ctx.fillText(fitText(ctx, pieces.join('   •   '), width - pad * 2), pad, infoY);
  }

  // Footer: timestamp, ball ref, domain
  const footY = height - pad + 4;
  ctx.fillStyle = '#8FA3C8';
  ctx.font = '600 18px sans-serif';
  ctx.fillText(`Ball #${snap.lastApplied} · ${snap.capturedAtLabel}`, pad, footY);
  ctx.textAlign = 'right';
  ctx.fillStyle = '#C8F53B';
  ctx.fillText(snap.domainLabel, width - pad, footY);
  ctx.textAlign = 'left';
}

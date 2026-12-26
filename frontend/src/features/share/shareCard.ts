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
  opponentId: string;
  opponentName: string;
  opponentCode: string;
  runs: number;
  wickets: number;
  overs: string;
  statusLine: string;
  resultText: string | null;
  topBatterLine: string | null;
  topBowlerLine: string | null;
  runRateLine: string | null;
  contextLine: string | null;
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
    opponentId: opp.id,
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
    runRateLine: view.runRate !== null ? `CRR ${view.runRate.toFixed(2)}` : null,
    contextLine:
      view.target !== null
        ? `Target ${view.target}`
        : view.partnership
          ? `P'ship ${view.partnership.runs} (${view.partnership.balls})`
          : `Innings ${view.innings}`,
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
  const oppPalette = getTeamPalette(snap.opponentId);
  const pad = format === 'landscape' ? 56 : 64;

  // Broadcast dark stadium gradient background
  const bg = ctx.createLinearGradient(0, 0, width, height);
  bg.addColorStop(0, '#071026');
  bg.addColorStop(0.5, '#0B1736');
  bg.addColorStop(1, '#12264F');
  ctx.fillStyle = bg;
  ctx.fillRect(0, 0, width, height);

  // Dual team-color radial accent glows
  const glowL = ctx.createRadialGradient(
    width * 0.14,
    height * 0.36,
    24,
    width * 0.14,
    height * 0.36,
    width * 0.5,
  );
  glowL.addColorStop(0, palette.heroGlow);
  glowL.addColorStop(1, 'rgba(11, 23, 54, 0)');
  ctx.fillStyle = glowL;
  ctx.fillRect(0, 0, width, height);

  const glowR = ctx.createRadialGradient(
    width * 0.88,
    height * 0.34,
    24,
    width * 0.88,
    height * 0.34,
    width * 0.45,
  );
  glowR.addColorStop(0, oppPalette.heroGlow);
  glowR.addColorStop(1, 'rgba(11, 23, 54, 0)');
  ctx.fillStyle = glowR;
  ctx.fillRect(0, 0, width, height);

  // Subtle cricket oval & seam vector geometry
  ctx.save();
  ctx.strokeStyle = 'rgba(255, 255, 255, 0.05)';
  ctx.lineWidth = 1.5;
  ctx.beginPath();
  ctx.ellipse(width / 2, height * 0.92, width * 0.46, height * 0.44, 0, 0, Math.PI * 2);
  ctx.stroke();
  ctx.strokeStyle = 'rgba(200, 245, 59, 0.10)';
  ctx.setLineDash([8, 10]);
  ctx.beginPath();
  ctx.ellipse(width / 2, height * 0.92, width * 0.28, height * 0.26, 0, 0, Math.PI * 2);
  ctx.stroke();
  ctx.restore();

  // Header brand + simulated badge
  roundRect(ctx, pad, pad, 50, 50, 12);
  ctx.fillStyle = '#152A54';
  ctx.fill();
  ctx.strokeStyle = 'rgba(255,255,255,0.16)';
  ctx.lineWidth = 1.5;
  ctx.stroke();
  ctx.fillStyle = '#FFFFFF';
  ctx.font = '800 30px "Barlow Condensed", sans-serif';
  ctx.textBaseline = 'middle';
  ctx.fillText('K', pad + 17, pad + 26);
  ctx.beginPath();
  ctx.arc(pad + 37, pad + 14, 5.5, 0, Math.PI * 2);
  ctx.fillStyle = '#C8F53B';
  ctx.fill();

  ctx.fillStyle = '#FFFFFF';
  ctx.font = '800 32px "Barlow Condensed", sans-serif';
  ctx.fillText('KRIKBUZZ LIVE', pad + 66, pad + 26);

  const badgeText = 'SIMULATED MATCH';
  ctx.font = '700 15px "Plus Jakarta Sans Variable", sans-serif';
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
  const cardH = format === 'landscape' ? 326 : 520;
  roundRect(ctx, pad, cardY, width - pad * 2, cardH, 28);
  ctx.fillStyle = 'rgba(255, 255, 255, 0.055)';
  ctx.fill();
  ctx.strokeStyle = 'rgba(255, 255, 255, 0.14)';
  ctx.lineWidth = 2;
  ctx.stroke();

  // Authentic geometric team crest shields echoing TeamCrest.tsx motifs (zero external fetches).
  const drawShieldCrest = (
    cx: number,
    cy: number,
    r: number,
    teamId: string,
    color: string,
    accent: string,
    rim: string,
    code: string,
  ) => {
    ctx.save();
    ctx.beginPath();
    ctx.moveTo(cx, cy - r);
    ctx.lineTo(cx + r * 0.88, cy - r * 0.62);
    ctx.lineTo(cx + r * 0.78, cy + r * 0.12);
    ctx.quadraticCurveTo(cx + r * 0.6, cy + r * 0.72, cx, cy + r);
    ctx.quadraticCurveTo(cx - r * 0.6, cy + r * 0.72, cx - r * 0.78, cy + r * 0.12);
    ctx.lineTo(cx - r * 0.88, cy - r * 0.62);
    ctx.closePath();
    ctx.fillStyle = color;
    ctx.fill();
    ctx.strokeStyle = rim;
    ctx.lineWidth = 3;
    ctx.stroke();

    const s = r / 30;
    if (teamId === 'mon') {
      // Monsoon lightning + wave
      ctx.beginPath();
      ctx.moveTo(cx + 3 * s, cy - 16 * s);
      ctx.lineTo(cx - 8 * s, cy + 1 * s);
      ctx.lineTo(cx + 1 * s, cy + 1 * s);
      ctx.lineTo(cx - 3 * s, cy + 13 * s);
      ctx.lineTo(cx + 9 * s, cy - 4 * s);
      ctx.lineTo(cx + 1 * s, cy - 4 * s);
      ctx.closePath();
      ctx.fillStyle = accent;
      ctx.fill();
    } else if (teamId === 'fal') {
      // Falcon geometric wings
      ctx.beginPath();
      ctx.moveTo(cx - 16 * s, cy - 7 * s);
      ctx.lineTo(cx - 4 * s, cy - 2 * s);
      ctx.lineTo(cx, cy - 9 * s);
      ctx.lineTo(cx + 4 * s, cy - 2 * s);
      ctx.lineTo(cx + 16 * s, cy - 7 * s);
      ctx.lineTo(cx + 9 * s, cy + 3 * s);
      ctx.lineTo(cx, cy + 13 * s);
      ctx.lineTo(cx - 9 * s, cy + 3 * s);
      ctx.closePath();
      ctx.fillStyle = '#FFF7ED';
      ctx.fill();
    } else if (teamId === 'cap') {
      // Coastal strike chevrons
      ctx.strokeStyle = accent;
      ctx.lineWidth = 4 * s;
      ctx.lineCap = 'round';
      ctx.lineJoin = 'round';
      ctx.beginPath();
      ctx.moveTo(cx - 11 * s, cy - 4 * s);
      ctx.lineTo(cx, cy - 12 * s);
      ctx.lineTo(cx + 11 * s, cy - 4 * s);
      ctx.stroke();
      ctx.strokeStyle = '#FFFFFF';
      ctx.beginPath();
      ctx.moveTo(cx - 11 * s, cy + 6 * s);
      ctx.lineTo(cx, cy - 2 * s);
      ctx.lineTo(cx + 11 * s, cy + 6 * s);
      ctx.stroke();
    } else if (teamId === 'tha') {
      // Royal crown
      ctx.beginPath();
      ctx.moveTo(cx - 13 * s, cy + 8 * s);
      ctx.lineTo(cx - 11 * s, cy - 7 * s);
      ctx.lineTo(cx - 4 * s, cy - 1 * s);
      ctx.lineTo(cx, cy - 12 * s);
      ctx.lineTo(cx + 4 * s, cy - 1 * s);
      ctx.lineTo(cx + 11 * s, cy - 7 * s);
      ctx.lineTo(cx + 13 * s, cy + 8 * s);
      ctx.closePath();
      ctx.fillStyle = accent;
      ctx.fill();
      ctx.fillStyle = '#FFFBEB';
      ctx.fillRect(cx - 13 * s, cy + 10 * s, 26 * s, 3.5 * s);
    } else {
      ctx.fillStyle = '#FFFFFF';
      ctx.font = `800 ${Math.round(r * 0.56)}px "Barlow Condensed", sans-serif`;
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      ctx.fillText(code.slice(0, 3).toUpperCase(), cx, cy + 2);
    }
    ctx.restore();
  };

  // Batting crest + opponent crest paired neatly
  const crestCx = pad + 84;
  const crestCy = cardY + 90;
  drawShieldCrest(
    crestCx,
    crestCy,
    format === 'square' ? 46 : 40,
    snap.battingTeamId,
    palette.primary,
    palette.accent,
    '#C8F53B',
    snap.battingTeamCode,
  );
  if (snap.opponentCode !== snap.battingTeamCode || snap.opponentId !== snap.battingTeamId) {
    const oppCx = width - pad - 84;
    drawShieldCrest(
      oppCx,
      crestCy,
      format === 'square' ? 40 : 34,
      snap.opponentId,
      oppPalette.primary,
      oppPalette.accent,
      'rgba(255,255,255,0.65)',
      snap.opponentCode,
    );
  }

  // Team name & vs opponent
  ctx.fillStyle = '#FFFFFF';
  ctx.font =
    format === 'square'
      ? '800 40px "Plus Jakarta Sans Variable", sans-serif'
      : '800 36px "Plus Jakarta Sans Variable", sans-serif';
  ctx.fillText(fitText(ctx, snap.battingTeamName, width - pad * 2 - 295), pad + 150, cardY + 72);
  ctx.fillStyle = '#A8B9D6';
  ctx.font = '600 22px "Plus Jakarta Sans Variable", sans-serif';
  ctx.fillText(
    fitText(
      ctx,
      `vs ${snap.opponentName} · Match ${snap.cycle} · Inn ${snap.innings}`,
      width - pad * 2 - 295,
    ),
    pad + 150,
    cardY + 112,
  );

  // Huge broadcast score
  const scoreY = format === 'landscape' ? cardY + 206 : cardY + 286;
  ctx.fillStyle = '#FFFFFF';
  ctx.font =
    format === 'landscape'
      ? '800 132px "Barlow Condensed", sans-serif'
      : '800 192px "Barlow Condensed", sans-serif';
  const scoreStr = `${snap.runs}/${snap.wickets}`;
  ctx.fillText(scoreStr, pad + 44, scoreY);
  const sw = ctx.measureText(scoreStr).width;
  ctx.fillStyle = '#C8F53B';
  ctx.font =
    format === 'landscape'
      ? '700 38px "Barlow Condensed", sans-serif'
      : '700 48px "Barlow Condensed", sans-serif';
  ctx.fillText(`(${snap.overs} ov)`, pad + 64 + sw, scoreY + (format === 'square' ? 28 : 18));

  // Status / result banner pill inside square card or clean line on landscape
  if (format === 'square') {
    roundRect(ctx, pad + 44, cardY + 408, width - pad * 2 - 88, 64, 16);
    ctx.fillStyle = snap.resultText ? 'rgba(200, 245, 59, 0.14)' : 'rgba(255, 255, 255, 0.08)';
    ctx.fill();
    ctx.strokeStyle = snap.resultText ? 'rgba(200, 245, 59, 0.45)' : 'rgba(255, 255, 255, 0.16)';
    ctx.lineWidth = 1.5;
    ctx.stroke();
    ctx.fillStyle = snap.resultText ? '#C8F53B' : '#FFFFFF';
    ctx.font = '700 26px "Plus Jakarta Sans Variable", sans-serif';
    ctx.fillText(fitText(ctx, snap.statusLine, width - pad * 2 - 132), pad + 68, cardY + 441);

    // Balanced 2×2 stat cards filling the lower half of the 1080×1080 square card cleanly!
    const gridY = cardY + cardH + 28;
    const gap = 20;
    const cellW = (width - pad * 2 - gap) / 2;
    const cellH = 122;
    const tiles = [
      { label: 'TOP BATTER', value: snap.topBatterLine ?? 'Innings underway' },
      { label: 'TOP BOWLER', value: snap.topBowlerLine ?? 'Awaiting wicket' },
      { label: 'SCORING RATE', value: snap.runRateLine ?? 'CRR –' },
      { label: 'MATCH CONTEXT', value: snap.contextLine ?? `Match #${snap.cycle}` },
    ];
    tiles.forEach((tile, i) => {
      const col = i % 2;
      const row = Math.floor(i / 2);
      const tx = pad + col * (cellW + gap);
      const ty = gridY + row * (cellH + gap);
      roundRect(ctx, tx, ty, cellW, cellH, 20);
      ctx.fillStyle = 'rgba(255, 255, 255, 0.05)';
      ctx.fill();
      ctx.strokeStyle = 'rgba(255, 255, 255, 0.12)';
      ctx.lineWidth = 1.5;
      ctx.stroke();

      ctx.fillStyle = '#8FA3C8';
      ctx.font = '700 16px "Plus Jakarta Sans Variable", sans-serif';
      ctx.fillText(tile.label, tx + 26, ty + 38);

      ctx.fillStyle = i === 2 ? '#C8F53B' : '#FFFFFF';
      ctx.font = '700 26px "Plus Jakarta Sans Variable", sans-serif';
      ctx.fillText(fitText(ctx, tile.value, cellW - 52), tx + 26, ty + 82);
    });
  } else {
    const statusY = cardY + 278;
    ctx.fillStyle = snap.resultText ? '#C8F53B' : '#DCE7FF';
    ctx.font = '700 25px "Plus Jakarta Sans Variable", sans-serif';
    ctx.fillText(fitText(ctx, snap.statusLine, width - pad * 2 - 88), pad + 44, statusY);

    if (snap.topBatterLine || snap.topBowlerLine) {
      const infoY = cardY + cardH + 46;
      ctx.font = '600 22px "Plus Jakarta Sans Variable", sans-serif';
      const pieces = [
        snap.topBatterLine ? `Bat: ${snap.topBatterLine}` : '',
        snap.topBowlerLine ? `Bowl: ${snap.topBowlerLine}` : '',
      ].filter(Boolean);
      ctx.fillStyle = '#DCE7FF';
      ctx.fillText(fitText(ctx, pieces.join('   •   '), width - pad * 2), pad, infoY);
    }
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

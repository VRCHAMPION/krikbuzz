import type { Ball, Snapshot } from '@/lib/live/liveState';

const MON = { id: 'mon', code: 'MON', name: 'Indus Monsoons' };
const CAP = { id: 'cap', code: 'CAP', name: 'Cape Strikers' };
const bat = (id: string, name: string, runs: number, balls: number) => ({ id, name, runs, balls });

export function snapshot(over: Partial<Snapshot> = {}): Snapshot {
  return {
    matchId: 'demo',
    simulated: true,
    status: 'live',
    cycle: { no: 4, teams: [MON, CAP] },
    latestSeq: 10,
    scoreboard: {
      innings: 1,
      battingTeam: MON,
      runs: 50,
      wickets: 1,
      overs: '5.4',
      legalBalls: 34,
      runRate: 8.82,
      target: null,
      striker: bat('mon-01', 'Arjun Rao', 22, 14),
      nonStriker: bat('mon-02', 'Dev Iyer', 9, 11),
      bowler: { id: 'cap-09', name: 'Ruan Smit', overs: '1.4', runs: 14, wickets: 1 },
    },
    recent: [
      {
        seq: 9,
        label: '5.3',
        extraType: 'none',
        totalRuns: 1,
        runsOffBat: 1,
        boundary: null,
        wicket: false,
      },
      {
        seq: 10,
        label: '5.4',
        extraType: 'none',
        totalRuns: 4,
        runsOffBat: 4,
        boundary: 4,
        wicket: false,
      },
    ],
    result: null,
    ...over,
  };
}

export function ball(seq: number, over: Partial<Ball> = {}): Ball & { type: string; v: number } {
  const runs = 50 + (seq - 10) * 2;
  return {
    type: 'ball',
    v: 1,
    seq,
    cycle: 4,
    innings: 1,
    label: `5.${seq - 6}`,
    isLegal: true,
    battingTeam: MON,
    bowler: { id: 'cap-09', name: 'Ruan Smit' },
    runsOffBat: 2,
    extras: { type: 'none', runs: 0 },
    totalRuns: 2,
    boundary: null,
    wicket: null,
    scoreAfter: { runs, wickets: 1, legalBalls: 34 + (seq - 10), overs: '5.5' },
    crease: {
      striker: bat('mon-01', 'Arjun Rao', 24, 15),
      nonStriker: bat('mon-02', 'Dev Iyer', 9, 11),
    },
    bowlerFigures: { id: 'cap-09', legalBalls: 11, runs: 16, wickets: 1 },
    target: null,
    inningsEnd: null,
    result: null,
    timestamp: '2026-12-23T10:00:00.000Z',
    ...over,
  };
}

export const sync = (latestSeq = 10, extra: Record<string, unknown> = {}) => ({
  type: 'sync',
  v: 1,
  matchId: 'demo',
  latestSeq,
  cycle: 4,
  cycleStartSeq: 1,
  sinceAhead: false,
  ...extra,
});

export const replayComplete = {
  type: 'replay_complete',
  v: 1,
  fromSeq: null,
  toSeq: null,
  count: 0,
};

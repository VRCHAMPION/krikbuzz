import { describe, expect, it } from 'vitest';
import {
  applyBall,
  applyCommentaryUpdate,
  mergeSnapshot,
  viewFromSnapshot,
} from '@/lib/live/liveState';
import { ball, snapshot } from '@/test/liveFixtures';

describe('live commentary state correctness', () => {
  it('applies commentary after ball, ignores duplicates, and never lets pending overwrite ready', () => {
    let view = viewFromSnapshot(snapshot());
    const b1 = ball(11, { commentary: null, commentaryStatus: 'pending' });
    view = applyBall(view, b1).view;

    view = applyCommentaryUpdate(view, {
      cycle: view.cycle,
      ballSeq: 11,
      status: 'ready',
      commentary: 'Wetherby keeps Joshi scoreless.',
    });
    expect(view.recent[view.recent.length - 1]?.commentary).toBe('Wetherby keeps Joshi scoreless.');
    expect(view.recent[view.recent.length - 1]?.commentaryStatus).toBe('ready');

    // Stale pending/delayed update MUST NOT overwrite ready commentary.
    const downgraded = applyCommentaryUpdate(view, {
      cycle: view.cycle,
      ballSeq: 11,
      status: 'delayed',
      commentary: null,
    });
    expect(downgraded).toBe(view);

    // Wrong cycle update MUST be ignored.
    const wrongCycle = applyCommentaryUpdate(view, {
      cycle: view.cycle - 1,
      ballSeq: 11,
      status: 'ready',
      commentary: 'Wrong cycle text',
    });
    expect(wrongCycle).toBe(view);
  });

  it('buffers commentary arriving before its ball and applies it when the ball arrives', () => {
    let view = viewFromSnapshot(snapshot());
    const nextSeq = view.lastApplied + 1;

    view = applyCommentaryUpdate(view, {
      cycle: view.cycle,
      ballSeq: nextSeq,
      status: 'ready',
      commentary: 'Arrived early!',
    });
    expect(view.pendingCommentary?.[nextSeq]?.commentary).toBe('Arrived early!');

    const applied = applyBall(
      view,
      ball(nextSeq, { commentary: null, commentaryStatus: 'pending' }),
    );
    expect(applied.outcome).toBe('applied');
    expect(applied.view.recent[applied.view.recent.length - 1]?.commentary).toBe('Arrived early!');
    expect(applied.view.recent[applied.view.recent.length - 1]?.commentaryStatus).toBe('ready');
    expect(applied.view.pendingCommentary).toBeUndefined();
  });

  it('preserves ready commentary when a newer snapshot still reports pending for an earlier ball', () => {
    let view = viewFromSnapshot(snapshot());
    const targetSeq = view.recent[view.recent.length - 1]!.seq;
    view = applyCommentaryUpdate(view, {
      cycle: view.cycle,
      ballSeq: targetSeq,
      status: 'ready',
      commentary: 'Confirmed live line.',
    });

    const staleSnap = snapshot({
      latestSeq: view.lastApplied + 1,
      recent: [
        ...snapshot().recent.map((r) =>
          r.seq === targetSeq
            ? { ...r, commentary: null, commentaryStatus: 'pending' as const }
            : r,
        ),
        {
          seq: view.lastApplied + 1,
          label: '7.1',
          extraType: 'none',
          totalRuns: 1,
          runsOffBat: 1,
          boundary: null,
          wicket: false,
          commentary: null,
          commentaryStatus: 'pending',
        },
      ],
    });
    const merged = mergeSnapshot(view, staleSnap).view;
    const kept = merged.recent.find((r) => r.seq === targetSeq);
    expect(kept?.commentaryStatus).toBe('ready');
    expect(kept?.commentary).toBe('Confirmed live line.');
  });
});

import fs from 'node:fs';
import path from 'node:path';
import { act, render, renderHook, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { NotificationSettingsDialog } from '@/features/notifications/NotificationSettingsDialog';
import { useNotifications } from '@/features/notifications/useNotifications';
import { ShareScorecardDialog } from '@/features/share/ShareScorecardDialog';
import { buildShareText, captureShareSnapshot } from '@/features/share/shareCard';
import { formatCricketForSpeech } from '@/features/voice/speechSynthesis';
import { useVoiceInput } from '@/features/voice/useVoiceInput';
import type { Ball, LiveView } from '@/lib/live/liveState';
import { loadOfflineMatch, sanitizePublicView, saveOfflineMatch } from '@/lib/offline/offlineStore';

const sampleView: LiveView = {
  matchId: 'demo',
  simulated: true,
  status: 'live',
  cycle: 2,
  innings: 2,
  lastApplied: 45,
  teams: [
    { id: 'ind', code: 'IND', name: 'Indus Monsoons' },
    { id: 'tha', code: 'THA', name: 'Thames Royals' },
  ],
  battingTeam: { id: 'ind', code: 'IND', name: 'Indus Monsoons' },
  bowlingTeam: { id: 'tha', code: 'THA', name: 'Thames Royals' },
  runs: 72,
  wickets: 2,
  overs: '8.3',
  legalBalls: 51,
  runRate: 8.47,
  target: 145,
  runsRequired: 73,
  ballsRemaining: 69,
  requiredRunRate: 6.35,
  result: null,
  previousInnings: {
    number: 1,
    team: { id: 'tha', code: 'THA', name: 'Thames Royals' },
    runs: 144,
    wickets: 6,
    overs: '20.0',
  },
  recent: Array.from({ length: 30 }, (_, i) => ({
    seq: i + 16,
    label: `4.${(i % 6) + 1}`,
    text: '1',
    runs: 1,
    wicket: false,
    innings: 2,
  })),
} as unknown as LiveView;

describe('Phase 15 PWA, offline, voice, notifications, and sharing', () => {
  beforeEach(() => {
    window.localStorage.clear();
  });
  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it('ships a valid web app manifest and all required PNG icons', () => {
    const manifestPath = path.resolve(process.cwd(), 'public/manifest.webmanifest');
    const manifest = JSON.parse(fs.readFileSync(manifestPath, 'utf8'));
    expect(manifest.name).toBe('Krikbuzz Live');
    expect(manifest.display).toBe('standalone');
    expect(manifest.start_url).toBe('/');
    expect(manifest.icons.length).toBeGreaterThanOrEqual(4);
    for (const file of [
      'icon-16.png',
      'icon-32.png',
      'icon-180.png',
      'icon-192.png',
      'icon-512.png',
      'maskable-192.png',
      'maskable-512.png',
    ]) {
      const iconPath = path.resolve(process.cwd(), 'public/icons', file);
      expect(fs.existsSync(iconPath), file).toBe(true);
      expect(fs.statSync(iconPath).size).toBeGreaterThan(200);
    }
  });

  it('bounds offline public snapshots and handles missing IndexedDB gracefully', async () => {
    const sanitized = sanitizePublicView(sampleView);
    expect(sanitized.recent.length).toBe(24);
    expect(sanitized.runs).toBe(72);

    // jsdom has no IndexedDB by default — store must fail safely without throwing.
    expect(await saveOfflineMatch('demo', sampleView)).toBe(false);
    expect(await loadOfflineMatch('demo')).toBeNull();
  });

  it('formats cricket notation cleanly for speech synthesis and strips metadata', () => {
    expect(formatCricketForSpeech('IND 152/4 in 17.3 overs (RRR 9.50), need 24 from 12')).toBe(
      'IND 152 runs for 4 wickets in 17 overs and 3 balls (Required run rate, 9 point 5 runs per over), need 24 runs from 12 balls',
    );
    expect(formatCricketForSpeech('Check https://evil.test {raw} 1/1 in 1.1 ov')).toBe(
      'Check raw 1 run for 1 wicket in 1 over and 1 ball',
    );
  });

  it('handles voice recognition mocked results, permission denial, and cleanup without auto-submitting', () => {
    const onTranscript = vi.fn();
    let instance: {
      lang: string;
      start: () => void;
      abort: () => void;
      onresult: ((e: unknown) => void) | null;
      onerror: ((e: unknown) => void) | null;
      onend: (() => void) | null;
    } | null = null;

    class FakeSpeechRecognition {
      lang = 'en-IN';
      continuous = false;
      interimResults = false;
      maxAlternatives = 1;
      onresult: ((e: unknown) => void) | null = null;
      onerror: ((e: unknown) => void) | null = null;
      onend: (() => void) | null = null;
      constructor() {
        // eslint-disable-next-line @typescript-eslint/no-this-alias
        instance = this;
      }
      start() {}
      stop() {}
      abort() {}
    }

    vi.stubGlobal('SpeechRecognition', FakeSpeechRecognition);
    const { result, unmount } = renderHook(() => useVoiceInput({ matchId: 'demo', onTranscript }));
    expect(result.current.supported).toBe(true);
    expect(result.current.lang).toBe('en-IN');

    act(() => result.current.start());
    expect(result.current.listening).toBe(true);
    act(() => {
      instance?.onresult?.({ results: [[{ transcript: 'Who is the top scorer?' }]] });
    });
    expect(onTranscript).toHaveBeenCalledWith('Who is the top scorer?');

    act(() => {
      instance?.onerror?.({ error: 'not-allowed' });
    });
    expect(result.current.permissionDenied).toBe(true);
    expect(result.current.listening).toBe(false);
    unmount();
  });

  it('keeps notifications off by default, suppresses historical replays, and deduplicates wickets', () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(JSON.stringify({ enabled: false, publicKey: null, defaults: {} }), {
        status: 200,
      }),
    );
    const { result } = renderHook(() =>
      useNotifications({ matchId: 'demo', userId: null, token: null }),
    );
    expect(result.current.settings.inAppEnabled).toBe(false);
    expect(result.current.settings.browserEnabled).toBe(false);

    const wicketBall = {
      type: 'ball',
      cycle: 2,
      seq: 50,
      innings: 2,
      wicket: { playerOut: 'Aarav Khanna', kind: 'bowled' },
      scoreAfter: { runs: 75, wickets: 3 },
    } as unknown as Ball;

    // Replay MUST never trigger a toast.
    act(() => {
      result.current.updateSettings({ inAppEnabled: true });
    });
    act(() => {
      result.current.notifyLiveBall(wicketBall, {
        battingTeamName: 'Indus Monsoons',
        isReplay: true,
      });
    });
    expect(result.current.toasts).toHaveLength(0);

    // First live wicket creates 1 toast; duplicate seq creates 0 more.
    act(() => {
      result.current.notifyLiveBall(wicketBall, {
        battingTeamName: 'Indus Monsoons',
        isReplay: false,
      });
      result.current.notifyLiveBall(wicketBall, {
        battingTeamName: 'Indus Monsoons',
        isReplay: false,
      });
    });
    expect(result.current.toasts).toHaveLength(1);
    expect(result.current.toasts[0]?.title).toContain('Aarav Khanna');
  });

  it('renders notification settings simulation warning cleanly', async () => {
    const user = userEvent.setup();
    const onClose = vi.fn();
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(JSON.stringify({ enabled: false, publicKey: null, defaults: {} }), {
        status: 200,
      }),
    );
    function Wrapper() {
      const ctrl = useNotifications({ matchId: 'demo', userId: null, token: null });
      return (
        <NotificationSettingsDialog
          open
          onClose={onClose}
          controller={ctrl}
          onClearOffline={async () => undefined}
        />
      );
    }
    render(<Wrapper />);
    expect(screen.getByText(/frequent wickets/i)).toBeInTheDocument();
    await user.keyboard('{Escape}');
    expect(onClose).toHaveBeenCalled();
  });

  it('freezes share scorecard snapshot and never leaks private fields', () => {
    const snap = captureShareSnapshot(sampleView, 'krikbuzz.krrishbhanushali.tech');
    const txt = buildShareText(snap);
    expect(txt).toContain('Indus Monsoons 72/2 (8.3 ov)');
    expect(txt).toContain('Simulated match #2');
    expect(txt.toLowerCase()).not.toContain('token');
    expect(txt.toLowerCase()).not.toContain('@');

    render(<ShareScorecardDialog open onClose={vi.fn()} liveView={sampleView} />);
    expect(screen.getByRole('dialog')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Download PNG' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Square (1080×1080)' })).toBeInTheDocument();
  });
});

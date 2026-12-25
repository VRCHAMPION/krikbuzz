import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { TeamCrest } from '@/components/TeamCrest';
import { AuthModal } from '@/features/auth/AuthModal';
import { DeliveryTimeline } from '@/features/live/DeliveryTimeline';
import { FullScorecard } from '@/features/live/FullScorecard';
import { AuthContext, type AuthContextValue } from '@/lib/auth/AuthContext';
import { viewFromSnapshot } from '@/lib/live/liveState';
import { snapshot } from '@/test/liveFixtures';

const ANON_AUTH: AuthContextValue = {
  status: 'anonymous',
  user: null,
  token: null,
  signup: vi.fn(),
  login: vi.fn(),
  logout: vi.fn(),
};

describe('Phase 10A redesigned components', () => {
  it('renders all four original team crests cleanly', () => {
    const { container } = render(
      <div>
        <TeamCrest teamId="mon" code="MON" />
        <TeamCrest teamId="fal" code="FAL" />
        <TeamCrest teamId="cap" code="CAP" />
        <TeamCrest teamId="tha" code="THA" />
      </div>,
    );
    expect(container.querySelectorAll('svg')).toHaveLength(4);
  });

  it('reveals factual delivery details and commentary when a timeline ball is selected', async () => {
    const user = userEvent.setup();
    render(
      <DeliveryTimeline
        recent={[
          {
            seq: 12,
            label: '1.2',
            text: '6',
            boundary: true,
            boundaryKind: 6,
            wicket: false,
            bowlerName: 'Sam Wetherby',
            batterName: 'Aarav Khanna',
            scoreAfterText: '14/0',
            commentary: 'Khanna launches Wetherby for a six!',
            commentaryStatus: 'ready',
          },
        ]}
      />,
    );
    const btn = screen.getByRole('button', { name: /Ball 1\.2: Six/i });
    await user.click(btn);
    expect(btn).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByText('Khanna launches Wetherby for a six!')).toBeInTheDocument();
  });

  it('renders full semantic batting & bowling tables and switches innings', async () => {
    const user = userEvent.setup();
    const base = snapshot();
    const view = viewFromSnapshot({
      ...base,
      scorecard: {
        innings: [
          {
            number: 1,
            battingTeam: { id: 'mon', code: 'MON', name: 'Indus Monsoons' },
            bowlingTeam: { id: 'cap', code: 'CAP', name: 'Cape Strikers' },
            runs: 165,
            wickets: 6,
            overs: '20.0',
            legalBalls: 120,
            runRate: 8.25,
            target: null,
            ended: 'overs_complete',
            batting: [
              {
                id: 'mon-01',
                name: 'Aarav Khanna',
                status: 'out',
                dismissal: 'b Zulu',
                runs: 58,
                balls: 39,
                fours: 6,
                sixes: 2,
                strikeRate: 148.7,
              },
            ],
            yetToBat: [],
            extras: { wides: 4, noBalls: 1, byes: 0, legByes: 2, total: 7 },
            fallOfWickets: [{ wicket: 1, runs: 22, overs: '2.4', batter: 'Aarav Khanna' }],
            bowling: [
              {
                id: 'cap-09',
                name: 'Anele Zulu',
                overs: '4.0',
                maidens: 0,
                runs: 28,
                wickets: 2,
                economy: 7.0,
              },
            ],
          },
          {
            number: 2,
            battingTeam: { id: 'cap', code: 'CAP', name: 'Cape Strikers' },
            bowlingTeam: { id: 'mon', code: 'MON', name: 'Indus Monsoons' },
            runs: 42,
            wickets: 1,
            overs: '5.0',
            legalBalls: 30,
            runRate: 8.4,
            target: 166,
            ended: null,
            batting: [
              {
                id: 'cap-01',
                name: 'Ruan Delport',
                status: 'at_crease',
                dismissal: null,
                runs: 24,
                balls: 16,
                fours: 3,
                sixes: 1,
                strikeRate: 150.0,
              },
            ],
            yetToBat: [{ id: 'cap-03', name: 'Kobus Brandt' }],
            extras: { wides: 1, noBalls: 0, byes: 0, legByes: 0, total: 1 },
            fallOfWickets: [],
            bowling: [
              {
                id: 'mon-09',
                name: 'Yash Rathore',
                overs: '2.0',
                maidens: 0,
                runs: 15,
                wickets: 1,
                economy: 7.5,
              },
            ],
          },
        ],
      },
    });

    render(<FullScorecard view={view} />);
    expect(screen.getByText('Ruan Delport')).toBeInTheDocument();
    expect(screen.getByText('Kobus Brandt')).toBeInTheDocument();

    await user.click(screen.getByRole('tab', { name: 'MON Inn 1' }));
    expect(screen.getByText('Aarav Khanna')).toBeInTheDocument();
    expect(screen.getByText('b Zulu')).toBeInTheDocument();
  });

  it('supports Escape dismissal and password visibility toggle in AuthModal', async () => {
    const user = userEvent.setup();
    const onClose = vi.fn();
    render(
      <AuthContext.Provider value={ANON_AUTH}>
        <AuthModal open onClose={onClose} />
      </AuthContext.Provider>,
    );
    expect(screen.getByRole('dialog')).toBeInTheDocument();
    const pw = screen.getByLabelText('Password');
    expect(pw).toHaveAttribute('type', 'password');
    await user.click(screen.getByRole('button', { name: 'Show password' }));
    expect(pw).toHaveAttribute('type', 'text');
    await user.keyboard('{Escape}');
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});

import { useId } from 'react';

export interface TeamPalette {
  primary: string;
  secondary: string;
  accent: string;
  tint: string;
  heroGlow: string;
  onPrimary: string;
}

const PALETTES: Record<string, TeamPalette> = {
  mon: {
    primary: '#0284C7',
    secondary: '#0369A1',
    accent: '#38BDF8',
    tint: 'rgba(2, 132, 199, 0.14)',
    heroGlow: 'rgba(56, 189, 248, 0.24)',
    onPrimary: '#FFFFFF',
  },
  fal: {
    primary: '#EA580C',
    secondary: '#B45309',
    accent: '#FBBF24',
    tint: 'rgba(234, 88, 12, 0.14)',
    heroGlow: 'rgba(251, 191, 36, 0.22)',
    onPrimary: '#FFFFFF',
  },
  cap: {
    primary: '#059669',
    secondary: '#0F766E',
    accent: '#34D399',
    tint: 'rgba(5, 150, 105, 0.14)',
    heroGlow: 'rgba(52, 211, 153, 0.22)',
    onPrimary: '#FFFFFF',
  },
  tha: {
    primary: '#6D28D9',
    secondary: '#4C1D95',
    accent: '#F5B84B',
    tint: 'rgba(109, 40, 217, 0.14)',
    heroGlow: 'rgba(196, 181, 253, 0.24)',
    onPrimary: '#FFFFFF',
  },
};

const DEFAULT_PALETTE: TeamPalette = {
  primary: '#334155',
  secondary: '#1E293B',
  accent: '#94A3B8',
  tint: 'rgba(148, 163, 184, 0.14)',
  heroGlow: 'rgba(148, 163, 184, 0.18)',
  onPrimary: '#FFFFFF',
};

export function getTeamPalette(teamId: string): TeamPalette {
  return PALETTES[teamId] ?? DEFAULT_PALETTE;
}

/**
 * Original franchise-grade SVG crests for the four fictional T20 teams.
 * Detailed layered artwork at hero sizes (>=44px), clean geometric silhouette at compact sizes.
 */
export function TeamCrest({
  teamId,
  code,
  size = 44,
  className = '',
}: {
  teamId: string;
  code: string;
  size?: number;
  className?: string;
}) {
  const uid = useId().replace(/:/g, '');
  const p = getTeamPalette(teamId);
  const detailed = size >= 40;

  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 64 64"
      fill="none"
      role="img"
      aria-label={`${code} crest`}
      className={`shrink-0 ${className}`}
    >
      <defs>
        <linearGradient
          id={`bg-${uid}`}
          x1="8"
          y1="4"
          x2="56"
          y2="60"
          gradientUnits="userSpaceOnUse"
        >
          <stop offset="0%" stopColor={p.primary} />
          <stop offset="100%" stopColor={p.secondary} />
        </linearGradient>
        <linearGradient
          id={`rim-${uid}`}
          x1="12"
          y1="6"
          x2="52"
          y2="58"
          gradientUnits="userSpaceOnUse"
        >
          <stop offset="0%" stopColor={p.accent} />
          <stop offset="100%" stopColor="rgba(255,255,255,0.45)" />
        </linearGradient>
      </defs>

      {teamId === 'mon' && (
        <>
          <path
            d="M32 4 54 12v19.5c0 14-9.5 23.8-22 28.5C19.5 55.3 10 45.5 10 31.5V12L32 4Z"
            fill={`url(#bg-${uid})`}
            stroke={`url(#rim-${uid})`}
            strokeWidth={detailed ? 2.5 : 3}
          />
          {detailed && (
            <path
              d="M32 9 49.5 15.4v16c0 11.2-7.3 19.2-17.5 23.4C21.8 50.6 14.5 42.6 14.5 31.4v-16L32 9Z"
              stroke="rgba(255,255,255,0.22)"
              strokeWidth="1.2"
            />
          )}
          {/* Monsoon lightning & layered wave */}
          <path
            d="M35 15 24 31h8l-3 12 12-16h-8l2-12Z"
            fill={p.accent}
            stroke="#FFFFFF"
            strokeWidth="1.4"
            strokeLinejoin="round"
          />
          <path
            d="M17 42c4.2-3.5 8.2-3.5 12.2 0 4 3.5 8.1 3.5 12.3 0 2.5-2 4.8-2 6 0"
            stroke="#FFFFFF"
            strokeWidth="2.8"
            strokeLinecap="round"
            fill="none"
          />
        </>
      )}

      {teamId === 'fal' && (
        <>
          <path
            d="M32 4 55 15l-4 24L32 60 13 39 9 15 32 4Z"
            fill={`url(#bg-${uid})`}
            stroke={`url(#rim-${uid})`}
            strokeWidth={detailed ? 2.5 : 3}
            strokeLinejoin="round"
          />
          {detailed && (
            <path
              d="M32 9.5 50 18.2 46.8 37 32 53.6 17.2 37 14 18.2 32 9.5Z"
              stroke="rgba(255,255,255,0.22)"
              strokeWidth="1.2"
            />
          )}
          {/* Soaring falcon geometric wings */}
          <path d="M15 23l13 5 4-6 4 6 13-5-6 9-7 1-4 12-4-12-7-1-6-9Z" fill="#FFF7ED" />
          <path d="M27.5 29h9l-4.5 9-4.5-9Z" fill={p.accent} />
        </>
      )}

      {teamId === 'cap' && (
        <>
          <path
            d="M10 10h44v21c0 14.5-9.5 24-22 29-12.5-5-22-14.5-22-29V10Z"
            fill={`url(#bg-${uid})`}
            stroke={`url(#rim-${uid})`}
            strokeWidth={detailed ? 2.5 : 3}
            strokeLinejoin="round"
          />
          {detailed && (
            <path
              d="M15 15h34v16c0 11.2-7.2 18.6-17 23-9.8-4.4-17-11.8-17-23V15Z"
              stroke="rgba(255,255,255,0.22)"
              strokeWidth="1.2"
            />
          )}
          {/* Coastal strike chevrons */}
          <path d="M19 25l13-8 13 8-5 4.5-8-4.8-8 4.8L19 25Z" fill={p.accent} />
          <path d="M19 36l13-8 13 8-5 4.5-8-4.8-8 4.8L19 36Z" fill="#FFFFFF" />
          <path
            d="M26 44l6 4 6-4"
            stroke={p.accent}
            strokeWidth="2.8"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </>
      )}

      {teamId === 'tha' && (
        <>
          <path
            d="M32 4 54 11v20c0 14.5-9.2 24.5-22 29C19.2 55.5 10 45.5 10 31V11L32 4Z"
            fill={`url(#bg-${uid})`}
            stroke={`url(#rim-${uid})`}
            strokeWidth={detailed ? 2.5 : 3}
          />
          {detailed && (
            <path
              d="M32 9.2 49 14.6v16.4c0 11.4-7.1 19.4-17 23.4-9.9-4-17-12-17-23.4V14.6L32 9.2Z"
              stroke="rgba(245,184,75,0.4)"
              strokeWidth="1.2"
            />
          )}
          {/* Royal three-peak crown */}
          <path
            d="M17 40l2.8-15.5L27 31l5-12 5 12 7.2-6.5L47 40H17Z"
            fill={p.accent}
            stroke="#FFFBEB"
            strokeWidth="1.2"
            strokeLinejoin="round"
          />
          <rect x="17" y="42" width="30" height="4" rx="2" fill="#FFFBEB" />
          <circle cx="32" cy="17.5" r="2.2" fill="#FFFBEB" />
        </>
      )}

      {!PALETTES[teamId] && (
        <>
          <rect
            x="6"
            y="6"
            width="52"
            height="52"
            rx="16"
            fill={`url(#bg-${uid})`}
            stroke={`url(#rim-${uid})`}
            strokeWidth="2.5"
          />
          <text
            x="32"
            y="38"
            textAnchor="middle"
            fill="#FFFFFF"
            fontSize="18"
            fontWeight="800"
            fontFamily="sans-serif"
          >
            {code.slice(0, 3)}
          </text>
        </>
      )}
    </svg>
  );
}

/** Original geometric SVG crests for the four Krikbuzz Live fictional T20 teams. */

export interface TeamPalette {
  accent: string;
  soft: string;
  label: string;
}

const TEAM_PALETTES: Record<string, TeamPalette> = {
  mon: { accent: '#38BDF8', soft: 'rgba(56,189,248,0.16)', label: 'Indus Monsoons' },
  fal: { accent: '#F59E0B', soft: 'rgba(245,158,11,0.16)', label: 'Outback Falcons' },
  cap: { accent: '#2DD4BF', soft: 'rgba(45,212,191,0.16)', label: 'Cape Strikers' },
  tha: { accent: '#A78BFA', soft: 'rgba(167,139,250,0.16)', label: 'Thames Royals' },
};

export function getTeamPalette(teamId: string): TeamPalette {
  return (
    TEAM_PALETTES[teamId.toLowerCase()] ?? {
      accent: '#39E5AA',
      soft: 'rgba(57,229,170,0.14)',
      label: teamId,
    }
  );
}

export function TeamCrest({
  teamId,
  code,
  size = 36,
  className = '',
}: {
  teamId: string;
  code: string;
  size?: number;
  className?: string;
}) {
  const id = teamId.toLowerCase();
  const palette = getTeamPalette(id);

  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 40 40"
      fill="none"
      aria-hidden="true"
      className={`shrink-0 ${className}`}
    >
      <path
        d="M20 2.5L35 8.5V20.5C35 29 28.5 34.8 20 37.5C11.5 34.8 5 29 5 20.5V8.5L20 2.5Z"
        fill="#162235"
        stroke={palette.accent}
        strokeWidth="2"
      />
      <path
        d="M20 5.5L32 10.3V20.2C32 27.2 26.8 32 20 34.4C13.2 32 8 27.2 8 20.2V10.3L20 5.5Z"
        fill={palette.soft}
      />

      {id === 'mon' && (
        <>
          <path
            d="M12.5 23C15.5 19.5 18 19.5 20 22C22 24.5 24.5 24.5 27.5 21"
            stroke="#38BDF8"
            strokeWidth="2.4"
            strokeLinecap="round"
          />
          <path
            d="M14 16.5L16.5 12.5M20 16.5L22.5 12.5M24.5 17L26.5 13.5"
            stroke="#7DD3FC"
            strokeWidth="2"
            strokeLinecap="round"
          />
        </>
      )}

      {id === 'fal' && (
        <>
          <path
            d="M11 17L20 11.5L29 17L23.5 19.5L20 28L16.5 19.5L11 17Z"
            fill="#F59E0B"
            fillOpacity="0.88"
          />
          <path d="M16 17.2L20 14.5L24 17.2" stroke="#101A29" strokeWidth="1.6" />
        </>
      )}

      {id === 'cap' && (
        <>
          <path
            d="M13 24.5L21 11L19.5 18.5H27L18 29L19.8 21.8H13V24.5Z"
            fill="#2DD4BF"
            fillOpacity="0.92"
          />
          <path
            d="M12.5 27.5H27.5"
            stroke="#39E5AA"
            strokeWidth="1.8"
            strokeLinecap="round"
            opacity="0.7"
          />
        </>
      )}

      {id === 'tha' && (
        <>
          <path
            d="M11.5 24.5L13 14.5L17.5 19L20 12.5L22.5 19L27 14.5L28.5 24.5H11.5Z"
            fill="#A78BFA"
            fillOpacity="0.9"
          />
          <rect x="12.5" y="26.2" width="15" height="2.4" rx="1.2" fill="#C4B5FD" />
        </>
      )}

      {!['mon', 'fal', 'cap', 'tha'].includes(id) && (
        <text
          x="20"
          y="24"
          textAnchor="middle"
          fill={palette.accent}
          fontSize="11"
          fontWeight="700"
        >
          {code.slice(0, 3)}
        </text>
      )}
    </svg>
  );
}

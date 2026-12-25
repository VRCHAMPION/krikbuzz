/** Original lightweight SVG artwork for broadcast scoreboard atmosphere and empty states. */

export function StadiumBackdrop({
  leftGlow = 'rgba(56, 189, 248, 0.22)',
  rightGlow = 'rgba(196, 181, 253, 0.22)',
}: {
  leftGlow?: string;
  rightGlow?: string;
}) {
  return (
    <svg
      viewBox="0 0 1200 260"
      preserveAspectRatio="xMidYMid slice"
      fill="none"
      aria-hidden="true"
      className="pointer-events-none absolute inset-0 h-full w-full"
    >
      <defs>
        <radialGradient id="kb-glow-l" cx="10%" cy="40%" r="48%">
          <stop offset="0%" stopColor={leftGlow} />
          <stop offset="100%" stopColor="rgba(11,23,54,0)" />
        </radialGradient>
        <radialGradient id="kb-glow-r" cx="90%" cy="40%" r="48%">
          <stop offset="0%" stopColor={rightGlow} />
          <stop offset="100%" stopColor="rgba(11,23,54,0)" />
        </radialGradient>
        <radialGradient id="kb-flood" cx="50%" cy="0%" r="60%">
          <stop offset="0%" stopColor="rgba(200,245,59,0.10)" />
          <stop offset="100%" stopColor="rgba(11,23,54,0)" />
        </radialGradient>
      </defs>

      <rect width="1200" height="260" fill="url(#kb-glow-l)" />
      <rect width="1200" height="260" fill="url(#kb-glow-r)" />
      <rect width="1200" height="260" fill="url(#kb-flood)" />

      {/* Subtle top-down cricket oval, stitched seam & 30-yard circle geometry */}
      <ellipse
        cx="600"
        cy="248"
        rx="490"
        ry="215"
        stroke="rgba(255,255,255,0.065)"
        strokeWidth="1.2"
      />
      <ellipse
        cx="600"
        cy="248"
        rx="296"
        ry="130"
        stroke="rgba(200,245,59,0.11)"
        strokeWidth="1"
        strokeDasharray="6 8"
      />
      <path
        d="M120 220 C360 150 840 150 1080 220"
        stroke="rgba(255,255,255,0.045)"
        strokeWidth="1.2"
        strokeDasharray="4 6"
      />
      {/* Pitch strip & creases */}
      <rect
        x="580"
        y="174"
        width="40"
        height="78"
        rx="3"
        stroke="rgba(255,255,255,0.05)"
        strokeWidth="1"
      />
      <line x1="572" y1="186" x2="628" y2="186" stroke="rgba(255,255,255,0.06)" strokeWidth="1" />
      <line x1="572" y1="240" x2="628" y2="240" stroke="rgba(255,255,255,0.06)" strokeWidth="1" />
      {/* Stadium light beams */}
      <path d="M120 -10 290 260" stroke="rgba(255,255,255,0.025)" strokeWidth="48" />
      <path d="M1080 -10 910 260" stroke="rgba(255,255,255,0.025)" strokeWidth="48" />
    </svg>
  );
}

export function TrophyIllustration({ className = 'h-16 w-16' }: { className?: string }) {
  return (
    <svg viewBox="0 0 80 80" fill="none" aria-hidden="true" className={className}>
      <circle cx="40" cy="40" r="34" fill="var(--kb-predict-bg)" />
      <path
        d="M27 22h26v14c0 7.5-5.8 13.5-13 13.5S27 43.5 27 36V22Z"
        fill="#F59E0B"
        stroke="#B45309"
        strokeWidth="2"
        strokeLinejoin="round"
      />
      <path
        d="M27 26h-6c0 6.5 2.5 11 6.5 12M53 26h6c0 6.5-2.5 11-6.5 12"
        stroke="#B45309"
        strokeWidth="2"
        strokeLinecap="round"
      />
      <path d="M35 49.5h10v6H35v-6Z" fill="#D97706" stroke="#B45309" strokeWidth="1.5" />
      <rect x="29" y="55.5" width="22" height="5" rx="2.5" fill="#0B1736" />
      <path
        d="M40 27l1.9 3.9 4.3.6-3.1 3 .7 4.2-3.8-2-3.8 2 .7-4.2-3.1-3 4.3-.6L40 27Z"
        fill="#FFFBEB"
      />
    </svg>
  );
}

export function ChatEmptyIllustration({ className = 'h-16 w-16' }: { className?: string }) {
  return (
    <svg viewBox="0 0 80 80" fill="none" aria-hidden="true" className={className}>
      <circle cx="40" cy="40" r="34" fill="var(--kb-accent-soft)" />
      <rect
        x="17"
        y="21"
        width="32"
        height="22"
        rx="7"
        fill="#FFFFFF"
        stroke="#1457E6"
        strokeWidth="2"
      />
      <path
        d="M25 43v6l7-6"
        fill="#FFFFFF"
        stroke="#1457E6"
        strokeWidth="2"
        strokeLinejoin="round"
      />
      <line
        x1="24"
        y1="29"
        x2="42"
        y2="29"
        stroke="#CBD5E1"
        strokeWidth="2.5"
        strokeLinecap="round"
      />
      <line
        x1="24"
        y1="35"
        x2="36"
        y2="35"
        stroke="#1457E6"
        strokeWidth="2.5"
        strokeLinecap="round"
      />
      <rect x="34" y="34" width="29" height="20" rx="7" fill="#0B1736" />
      <path d="M55 54v5l-6-5" fill="#0B1736" />
      <circle cx="43" cy="44" r="2.2" fill="#C8F53B" />
      <circle cx="49" cy="44" r="2.2" fill="#C8F53B" opacity="0.7" />
      <circle cx="55" cy="44" r="2.2" fill="#C8F53B" opacity="0.45" />
    </svg>
  );
}

export function AnalystEmblem({ className = 'h-10 w-10' }: { className?: string }) {
  return (
    <svg viewBox="0 0 44 44" fill="none" aria-hidden="true" className={className}>
      <rect width="44" height="44" rx="12" fill="#0B1736" />
      <path
        d="M22 10l2.8 7.6L32.4 20l-7.6 2.8L22 30.4l-2.8-7.6L11.6 20l7.6-2.4L22 10Z"
        fill="#C8F53B"
      />
      <circle cx="32.5" cy="12" r="2.2" fill="#38BDF8" />
    </svg>
  );
}

/**
 * Original Krikbuzz Live vector identity.
 * Combines a bold geometric K, stitched cricket-ball seam, speed arc, and electric lime live beacon.
 */
export function BrandMark({ size = 34, className = '' }: { size?: number; className?: string }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 40 40"
      fill="none"
      aria-hidden="true"
      className={className}
    >
      <rect width="40" height="40" rx="11" fill="#0B1736" />
      <rect
        x="1"
        y="1"
        width="38"
        height="38"
        rx="10"
        stroke="rgba(255,255,255,0.12)"
        strokeWidth="1"
      />
      {/* Speed arc / cricket seam */}
      <path
        d="M7 29.5c5.8 3.6 13.8 4.9 23.2 2.4"
        stroke="#C8F53B"
        strokeWidth="2"
        strokeLinecap="round"
        strokeDasharray="3.5 2.5"
      />
      {/* Bold geometric K */}
      <path
        d="M10.5 9h4.6v8.8L23.2 9h5.6l-9 10.1L29 30h-5.8l-6.8-8.3-1.3 1.5V30h-4.6V9Z"
        fill="#FFFFFF"
      />
      {/* Live beacon */}
      <circle cx="29.5" cy="10.5" r="4.2" fill="#C8F53B" />
      <circle cx="29.5" cy="10.5" r="1.6" fill="#0B1736" />
    </svg>
  );
}

export function BrandWordmark({ tone = 'light' }: { tone?: 'light' | 'dark' }) {
  const wordClass = tone === 'dark' ? 'text-hero-ink' : 'text-ink';
  const badgeClass = tone === 'dark' ? 'bg-lime text-lime-ink' : 'bg-hero text-lime';

  return (
    <span className="inline-flex items-center gap-1.5 select-none sm:gap-2.5">
      <BrandMark size={30} className="shrink-0 shadow-sm sm:h-[34px] sm:w-[34px]" />
      <span className="flex items-baseline gap-1.5 leading-none">
        <span
          className={`font-display text-[19px] font-extrabold tracking-tight uppercase sm:text-[22px] ${wordClass}`}
        >
          Krikbuzz
        </span>{' '}
        <span
          className={`hidden min-[440px]:inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[10px] font-extrabold tracking-[0.1em] uppercase ${badgeClass}`}
        >
          <span className="h-1.5 w-1.5 rounded-full bg-current" aria-hidden="true" />
          Live
        </span>
      </span>
    </span>
  );
}

/** Original Krikbuzz Live SVG mark combining a stylized K, seam arc, and live signal dot. */
export function BrandMark({ size = 28 }: { size?: number }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 32 32"
      fill="none"
      aria-hidden="true"
      className="shrink-0"
    >
      <rect
        x="1"
        y="1"
        width="30"
        height="30"
        rx="8"
        fill="#101A29"
        stroke="#23334B"
        strokeWidth="1.5"
      />
      <path
        d="M16.2 4.5C18.8 9.2 18.8 22.8 16.2 27.5"
        stroke="#39E5AA"
        strokeWidth="1.3"
        strokeDasharray="2 2.6"
        strokeLinecap="round"
        opacity="0.7"
      />
      <path
        d="M9.5 8V24M21.5 8L12.5 16L22.5 24"
        stroke="#F4F7FB"
        strokeWidth="2.8"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <circle cx="24" cy="8" r="2.6" fill="#39E5AA" />
    </svg>
  );
}

export function BrandWordmark() {
  return (
    <span className="inline-flex items-center gap-2.5 select-none">
      <BrandMark size={28} />
      <span className="flex items-baseline gap-1">
        <span className="font-display text-xl font-bold tracking-wide text-ink uppercase">
          Krikbuzz
        </span>
        <span className="text-[11px] font-bold tracking-[0.14em] text-accent uppercase">Live</span>
      </span>
    </span>
  );
}

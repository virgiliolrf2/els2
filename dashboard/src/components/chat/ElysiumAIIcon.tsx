interface Props {
  className?: string
  size?: number
}

/**
 * Custom Elysium AI icon — a stylized neural-network node
 * with radiating connections forming an "E" silhouette.
 * Uses currentColor so it inherits text color from parent.
 */
export default function ElysiumAIIcon({ className = '', size = 24 }: Props) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 32 32"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      className={className}
      aria-hidden="true"
    >
      {/* Outer ring — neural halo */}
      <circle cx="16" cy="16" r="14" stroke="currentColor" strokeWidth="1.5" strokeOpacity="0.3" />

      {/* Synaptic connections — 6 lines radiating from center */}
      <line x1="16" y1="16" x2="7" y2="8" stroke="currentColor" strokeWidth="1.2" strokeOpacity="0.5" strokeLinecap="round" />
      <line x1="16" y1="16" x2="25" y2="8" stroke="currentColor" strokeWidth="1.2" strokeOpacity="0.5" strokeLinecap="round" />
      <line x1="16" y1="16" x2="7" y2="24" stroke="currentColor" strokeWidth="1.2" strokeOpacity="0.5" strokeLinecap="round" />
      <line x1="16" y1="16" x2="25" y2="24" stroke="currentColor" strokeWidth="1.2" strokeOpacity="0.5" strokeLinecap="round" />
      <line x1="16" y1="16" x2="4" y2="16" stroke="currentColor" strokeWidth="1.2" strokeOpacity="0.5" strokeLinecap="round" />
      <line x1="16" y1="16" x2="28" y2="16" stroke="currentColor" strokeWidth="1.2" strokeOpacity="0.5" strokeLinecap="round" />

      {/* Outer nodes — small circles at connection endpoints */}
      <circle cx="7" cy="8" r="2" fill="currentColor" fillOpacity="0.6" />
      <circle cx="25" cy="8" r="2" fill="currentColor" fillOpacity="0.6" />
      <circle cx="4" cy="16" r="2" fill="currentColor" fillOpacity="0.6" />
      <circle cx="28" cy="16" r="2" fill="currentColor" fillOpacity="0.6" />
      <circle cx="7" cy="24" r="2" fill="currentColor" fillOpacity="0.6" />
      <circle cx="25" cy="24" r="2" fill="currentColor" fillOpacity="0.6" />

      {/* Core brain — central glowing node */}
      <circle cx="16" cy="16" r="5.5" fill="currentColor" fillOpacity="0.15" />
      <circle cx="16" cy="16" r="4" fill="currentColor" />

      {/* Inner detail — "AI" spark: two tiny arcs inside the core */}
      <path
        d="M14.2 14.5 L16 13 L17.8 14.5"
        stroke="white"
        strokeWidth="1.3"
        strokeLinecap="round"
        strokeLinejoin="round"
        fill="none"
      />
      <circle cx="16" cy="17.5" r="0.9" fill="white" />
    </svg>
  )
}

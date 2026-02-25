interface Props {
  className?: string
  size?: number
}

export default function ElysiumLogo({ className = '', size = 32 }: Props) {
  const id = `logo-${size}`
  return (
    <svg
      viewBox="0 0 32 32"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      width={size}
      height={size}
      className={className}
    >
      <defs>
        <linearGradient id={`${id}-grad`} x1="0%" y1="0%" x2="100%" y2="100%">
          <stop offset="0%" stopColor="#10B981" />
          <stop offset="100%" stopColor="#06B6D4" />
        </linearGradient>
        <filter id={`${id}-glow`} x="-50%" y="-50%" width="200%" height="200%">
          <feGaussianBlur in="SourceGraphic" stdDeviation="1.5" result="blur" />
          <feMerge>
            <feMergeNode in="blur" />
            <feMergeNode in="SourceGraphic" />
          </feMerge>
        </filter>
      </defs>
      {/* Outer ring with gradient */}
      <circle cx="16" cy="16" r="15" stroke={`url(#${id}-grad)`} strokeWidth="1.5" fill="none" opacity="0.3" />
      {/* Inner filled circle */}
      <circle cx="16" cy="16" r="13" fill={`url(#${id}-grad)`} />
      {/* Hexagonal crystal — outer */}
      <path
        d="M16 7L22.5 11.5V20.5L16 25L9.5 20.5V11.5L16 7Z"
        fill="white"
        fillOpacity="0.9"
        filter={`url(#${id}-glow)`}
      />
      {/* Hexagonal crystal — inner */}
      <path
        d="M16 11.5L19.5 13.75V18.25L16 20.5L12.5 18.25V13.75L16 11.5Z"
        fill={`url(#${id}-grad)`}
      />
      {/* Center node dot */}
      <circle cx="16" cy="16" r="1.5" fill="white" fillOpacity="0.9" />
    </svg>
  )
}

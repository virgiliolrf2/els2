interface Props {
  className?: string
  size?: number
}

export default function ElysiumLogo({ className = '', size = 32 }: Props) {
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
        <linearGradient id="logoGradient" x1="0%" y1="0%" x2="100%" y2="100%">
          <stop offset="0%" style={{ stopColor: '#10B981' }} />
          <stop offset="100%" style={{ stopColor: '#06B6D4' }} />
        </linearGradient>
      </defs>
      <circle cx="16" cy="16" r="14" fill="url(#logoGradient)" />
      <path d="M16 8L22 12V20L16 24L10 20V12L16 8Z" fill="white" fillOpacity="0.9" />
      <path d="M16 12L19 14V18L16 20L13 18V14L16 12Z" fill="url(#logoGradient)" />
    </svg>
  )
}

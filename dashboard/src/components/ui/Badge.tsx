import Tooltip from './Tooltip'

type BadgeVariant = 'default' | 'success' | 'warning' | 'error' | 'info' | 'purple'

interface BadgeProps {
  variant?: BadgeVariant
  dot?: boolean
  pulse?: boolean
  children: React.ReactNode
  className?: string
  tooltip?: string
}

const variantStyles: Record<BadgeVariant, string> = {
  default: 'bg-gray-100 text-gray-600',
  success: 'bg-emerald-50 text-emerald-700 border border-emerald-200/50',
  warning: 'bg-amber-50 text-amber-700 border border-amber-200/50',
  error: 'bg-red-50 text-red-700 border border-red-200/50',
  info: 'bg-blue-50 text-blue-700 border border-blue-200/50',
  purple: 'bg-brand-50 text-brand-700 border border-brand-200/50',
}

const dotStyles: Record<BadgeVariant, string> = {
  default: 'bg-gray-400',
  success: 'bg-emerald-500',
  warning: 'bg-amber-500',
  error: 'bg-red-500',
  info: 'bg-blue-500',
  purple: 'bg-brand-500',
}

export default function Badge({ variant = 'default', dot = false, pulse = false, children, className = '', tooltip }: BadgeProps) {
  const badge = (
    <span
      className={`
        inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-xs font-medium
        ${variantStyles[variant]} ${className}
      `}
    >
      {dot && (
        <span className={`w-1.5 h-1.5 rounded-full ${pulse ? 'animate-pulse-slow' : ''} ${dotStyles[variant]}`} />
      )}
      {children}
    </span>
  )

  if (tooltip) {
    return <Tooltip content={tooltip}>{badge}</Tooltip>
  }

  return badge
}

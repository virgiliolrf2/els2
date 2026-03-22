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
  default: 'bg-surface-4 text-text-secondary',
  success: 'bg-brand-500/8 text-brand-400 border border-brand-500/15',
  warning: 'bg-status-warning/8 text-status-warning border border-status-warning/15',
  error: 'bg-status-error/8 text-status-error border border-status-error/15',
  info: 'bg-status-info/8 text-status-info border border-status-info/15',
  purple: 'bg-brand-500/8 text-brand-400 border border-brand-500/15',
}

const dotStyles: Record<BadgeVariant, string> = {
  default: 'bg-text-tertiary',
  success: 'bg-brand-400',
  warning: 'bg-status-warning',
  error: 'bg-status-error',
  info: 'bg-status-info',
  purple: 'bg-brand-500',
}

export default function Badge({ variant = 'default', dot = false, pulse = false, children, className = '', tooltip }: BadgeProps) {
  const badge = (
    <span
      className={`
        inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-micro font-medium
        ${variantStyles[variant]} ${className}
      `}
    >
      {dot && (
        <span className={`w-1.5 h-1.5 rounded-full ${pulse ? 'animate-breathe' : ''} ${dotStyles[variant]}`} />
      )}
      {children}
    </span>
  )

  if (tooltip) {
    return <Tooltip content={tooltip}>{badge}</Tooltip>
  }

  return badge
}

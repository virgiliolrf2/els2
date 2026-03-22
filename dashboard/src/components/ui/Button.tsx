import { forwardRef } from 'react'
import { motion } from 'framer-motion'
import { Loader2 } from 'lucide-react'
import { buttonTap, springSnappy } from '@/lib/motion'

type Variant = 'primary' | 'secondary' | 'ghost' | 'danger'
type Size = 'sm' | 'md' | 'lg'

interface ButtonProps {
  variant?: Variant
  size?: Size
  loading?: boolean
  icon?: React.ReactNode
  children?: React.ReactNode
  className?: string
  disabled?: boolean
  type?: 'button' | 'submit' | 'reset'
  onClick?: (e: React.MouseEvent<HTMLButtonElement>) => void
}

const variantStyles: Record<Variant, string> = {
  primary:
    'bg-brand-gradient text-text-inverse shadow-glow-sm hover:shadow-glow-md hover:brightness-110 active:brightness-95',
  secondary:
    'glass text-text-primary hover:bg-surface-4 transition-colors',
  ghost: 'text-text-secondary hover:text-text-primary hover:bg-surface-4 transition-colors',
  danger: 'bg-status-error/10 text-status-error border border-status-error/20 hover:bg-status-error/20',
}

const sizeStyles: Record<Size, string> = {
  sm: 'px-3 py-1.5 text-body-sm rounded-lg gap-1.5',
  md: 'px-4 py-2 text-body rounded-lg gap-2',
  lg: 'px-6 py-3 text-body-lg rounded-lg gap-2.5',
}

const Button = forwardRef<HTMLButtonElement, ButtonProps>(
  ({ variant = 'primary', size = 'md', loading, icon, children, disabled, className = '', type = 'button', onClick }, ref) => {
    return (
      <motion.button
        ref={ref}
        type={type}
        whileTap={buttonTap}
        transition={springSnappy}
        className={`
          inline-flex items-center justify-center font-medium transition-all duration-200
          focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand-500/50 focus-visible:ring-offset-2 focus-visible:ring-offset-canvas
          disabled:opacity-50 disabled:pointer-events-none
          ${variantStyles[variant]} ${sizeStyles[size]} ${className}
        `}
        disabled={disabled || loading}
        aria-busy={loading || undefined}
        aria-disabled={disabled || loading || undefined}
        onClick={onClick}
      >
        {loading ? <Loader2 className="w-4 h-4 animate-spin" /> : icon}
        {children}
      </motion.button>
    )
  },
)

Button.displayName = 'Button'
export default Button

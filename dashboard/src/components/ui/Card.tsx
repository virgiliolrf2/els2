import { motion } from 'framer-motion'
import { cardHover, springDefault } from '@/lib/motion'

type CardVariant = 'default' | 'elevated' | 'ghost'

interface CardProps {
  variant?: CardVariant
  hover?: boolean
  padding?: 'none' | 'sm' | 'md' | 'lg'
  children?: React.ReactNode
  className?: string
  onClick?: () => void
}

const paddingStyles = {
  none: '',
  sm: 'p-4',
  md: 'p-6',
  lg: 'p-8',
}

const variantStyles: Record<CardVariant, string> = {
  default: 'glass shadow-glass',
  elevated: 'glass-elevated',
  ghost: 'bg-transparent border border-line-DEFAULT',
}

export default function Card({
  variant = 'default',
  hover = false,
  padding = 'md',
  children,
  className = '',
  onClick,
}: CardProps) {
  const interactive = !!onClick

  return (
    <motion.div
      whileHover={hover ? cardHover : undefined}
      transition={springDefault}
      onClick={onClick}
      onKeyDown={interactive ? (e: React.KeyboardEvent) => {
        if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onClick?.() }
      } : undefined}
      role={interactive ? 'button' : undefined}
      tabIndex={interactive ? 0 : undefined}
      className={`
        rounded-xl transition-all duration-200
        ${variantStyles[variant]}
        ${hover ? 'cursor-pointer hover:shadow-glass-hover hover:border-line-emphasis' : ''}
        ${interactive ? 'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand-500/50 focus-visible:ring-offset-2 focus-visible:ring-offset-canvas' : ''}
        ${paddingStyles[padding]} ${className}
      `}
    >
      {children}
    </motion.div>
  )
}

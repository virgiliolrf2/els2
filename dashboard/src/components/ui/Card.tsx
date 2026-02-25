import { motion } from 'framer-motion'

interface CardProps {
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

export default function Card({
  hover = false,
  padding = 'md',
  children,
  className = '',
  onClick,
}: CardProps) {
  const interactive = !!onClick

  return (
    <motion.div
      whileHover={
        hover
          ? {
              y: -2,
              boxShadow: '0 8px 24px -4px rgb(0 0 0 / 0.08), 0 0 0 1px rgb(16 185 129 / 0.1)',
            }
          : undefined
      }
      onClick={onClick}
      onKeyDown={interactive ? (e: React.KeyboardEvent) => {
        if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onClick?.() }
      } : undefined}
      role={interactive ? 'button' : undefined}
      tabIndex={interactive ? 0 : undefined}
      className={`
        bg-white rounded-2xl shadow-card border border-gray-100
        transition-colors duration-200
        ${hover ? 'cursor-pointer hover:border-brand-200/50' : ''}
        ${interactive ? 'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand-500 focus-visible:ring-offset-2' : ''}
        ${paddingStyles[padding]} ${className}
      `}
    >
      {children}
    </motion.div>
  )
}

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
  return (
    <motion.div
      whileHover={hover ? { y: -2, boxShadow: '0 8px 24px -4px rgb(0 0 0 / 0.08)' } : undefined}
      onClick={onClick}
      className={`
        bg-white rounded-2xl shadow-card border border-gray-100
        ${hover ? 'cursor-pointer' : ''}
        ${paddingStyles[padding]} ${className}
      `}
    >
      {children}
    </motion.div>
  )
}

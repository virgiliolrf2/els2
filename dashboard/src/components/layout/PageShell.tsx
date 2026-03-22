import { motion } from 'framer-motion'
import { springGentle } from '@/lib/motion'

interface PageShellProps {
  title: string
  subtitle?: string
  action?: React.ReactNode
  children: React.ReactNode
}

export default function PageShell({ title, subtitle, action, children }: PageShellProps) {
  return (
    <motion.div
      initial={{ opacity: 0, y: 12 }}
      animate={{ opacity: 1, y: 0 }}
      exit={{ opacity: 0, y: -8 }}
      transition={springGentle}
      className="max-w-6xl mx-auto relative z-10"
    >
      {/* Header */}
      <div className="flex items-start justify-between mb-12">
        <div>
          <h1 className="text-display font-display text-text-primary tracking-tight">
            {title}
          </h1>
          {subtitle && (
            <p className="mt-2 text-body text-text-tertiary">{subtitle}</p>
          )}
        </div>
        {action}
      </div>

      {/* Content */}
      {children}
    </motion.div>
  )
}

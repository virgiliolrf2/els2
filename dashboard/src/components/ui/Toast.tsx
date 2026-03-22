import { motion, AnimatePresence } from 'framer-motion'
import { CheckCircle, XCircle } from 'lucide-react'
import { springSnappy } from '@/lib/motion'
import type { Toast as ToastType } from '@/hooks/useToast'

interface Props {
  toast: ToastType | null
}

const accentColors: Record<string, string> = {
  success: 'bg-brand-500',
  error: 'bg-status-error',
  info: 'bg-status-info',
  warning: 'bg-status-warning',
}

export default function Toast({ toast }: Props) {
  return (
    <AnimatePresence>
      {toast && (
        <motion.div
          initial={{ opacity: 0, y: -16, scale: 0.95 }}
          animate={{ opacity: 1, y: 0, scale: 1 }}
          exit={{ opacity: 0, y: -16, scale: 0.95 }}
          transition={springSnappy}
          className="mb-8 glass-elevated rounded-xl overflow-hidden"
        >
          <div className="flex items-center gap-3 px-5 py-3.5 text-body font-medium text-text-primary">
            <div className={`w-[3px] self-stretch rounded-full ${accentColors[toast.type] || 'bg-brand-500'}`} />
            {toast.type === 'success' ? (
              <CheckCircle className="w-4 h-4 shrink-0 text-brand-400" />
            ) : (
              <XCircle className="w-4 h-4 shrink-0 text-status-error" />
            )}
            {toast.message}
          </div>
        </motion.div>
      )}
    </AnimatePresence>
  )
}

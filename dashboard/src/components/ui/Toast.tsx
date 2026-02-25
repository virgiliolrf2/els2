import { motion, AnimatePresence } from 'framer-motion'
import { CheckCircle, XCircle } from 'lucide-react'
import type { Toast as ToastType } from '@/hooks/useToast'

interface Props {
  toast: ToastType | null
}

export default function Toast({ toast }: Props) {
  return (
    <AnimatePresence>
      {toast && (
        <motion.div
          initial={{ opacity: 0, y: -12 }}
          animate={{ opacity: 1, y: 0 }}
          exit={{ opacity: 0, y: -12 }}
          className={`mb-8 flex items-center gap-3 rounded-xl px-5 py-3.5 text-sm font-medium backdrop-blur-sm ${
            toast.type === 'success'
              ? 'bg-emerald-50 text-emerald-700 border border-emerald-200/50 shadow-brand-sm'
              : 'bg-red-50 text-red-700 border border-red-200/50'
          }`}
        >
          {toast.type === 'success' ? (
            <CheckCircle className="w-4 h-4 shrink-0" />
          ) : (
            <XCircle className="w-4 h-4 shrink-0" />
          )}
          {toast.message}
        </motion.div>
      )}
    </AnimatePresence>
  )
}

import { createPortal } from 'react-dom'
import { motion, AnimatePresence } from 'framer-motion'
import { CheckCircle, XCircle, Info, AlertTriangle, X } from 'lucide-react'
import { springSnappy } from '@/lib/motion'
import { useToastStore, type ToastType } from '@/hooks/useToast'

const iconMap: Record<ToastType, React.ReactNode> = {
  success: <CheckCircle className="w-4 h-4 shrink-0 text-brand-400" />,
  error: <XCircle className="w-4 h-4 shrink-0 text-status-error" />,
  info: <Info className="w-4 h-4 shrink-0 text-status-info" />,
  warning: <AlertTriangle className="w-4 h-4 shrink-0 text-status-warning" />,
}

const accentMap: Record<ToastType, string> = {
  success: 'bg-brand-500',
  error: 'bg-status-error',
  info: 'bg-status-info',
  warning: 'bg-status-warning',
}

export default function ToastContainer() {
  const toasts = useToastStore((s) => s.toasts)
  const removeToast = useToastStore((s) => s.removeToast)

  return createPortal(
    <div
      aria-live="polite"
      aria-atomic="false"
      className="fixed top-4 right-4 z-[100] flex flex-col gap-2 w-96 max-w-[calc(100vw-2rem)] pointer-events-none"
    >
      <AnimatePresence>
        {toasts.map((toast) => (
          <motion.div
            key={toast.id}
            initial={{ opacity: 0, y: -16, scale: 0.95 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: -16, scale: 0.95 }}
            transition={springSnappy}
            className="pointer-events-auto glass-elevated rounded-xl overflow-hidden"
          >
            <div className="flex items-center gap-3 px-4 py-3 text-body font-medium text-text-primary">
              <div className={`w-[3px] self-stretch rounded-full shrink-0 ${accentMap[toast.type]}`} />
              {iconMap[toast.type]}
              <span className="flex-1 min-w-0">{toast.message}</span>
              {toast.action && (
                <button
                  onClick={toast.action.onClick}
                  className="shrink-0 text-micro font-semibold text-brand-400 underline underline-offset-2 hover:no-underline"
                >
                  {toast.action.label}
                </button>
              )}
              <button
                onClick={() => removeToast(toast.id)}
                className="shrink-0 p-0.5 rounded text-text-tertiary hover:text-text-secondary hover:bg-surface-4 transition-colors"
                aria-label="Dismiss"
              >
                <X className="w-3.5 h-3.5" />
              </button>
            </div>
          </motion.div>
        ))}
      </AnimatePresence>
    </div>,
    document.body,
  )
}

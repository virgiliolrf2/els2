import { AlertTriangle } from 'lucide-react'
import Modal from './Modal'
import Button from './Button'

interface ConfirmDialogProps {
  open: boolean
  onClose: () => void
  onConfirm: () => void
  title: string
  description: string
  confirmLabel?: string
  confirmVariant?: 'primary' | 'danger'
  loading?: boolean
  icon?: React.ReactNode
}

export default function ConfirmDialog({
  open,
  onClose,
  onConfirm,
  title,
  description,
  confirmLabel = 'Confirm',
  confirmVariant = 'danger',
  loading = false,
  icon,
}: ConfirmDialogProps) {
  return (
    <Modal open={open} onClose={onClose} title={title} size="sm">
      <div className="space-y-6 pt-1">
        <div className={`flex items-start gap-3.5 p-4 rounded-xl border ${
          confirmVariant === 'danger'
            ? 'bg-red-500/10 border-red-200/50'
            : 'bg-amber-500/10 border-amber-200/50'
        }`}>
          <div className="shrink-0 mt-0.5">
            {icon ?? <AlertTriangle className={`w-5 h-5 ${confirmVariant === 'danger' ? 'text-red-600' : 'text-amber-600'}`} />}
          </div>
          <p className={`text-[14px] leading-relaxed ${
            confirmVariant === 'danger' ? 'text-red-700' : 'text-amber-700'
          }`}>
            {description}
          </p>
        </div>
        <div className="flex gap-3">
          <Button variant="ghost" className="flex-1" onClick={onClose}>
            Cancel
          </Button>
          <Button
            variant={confirmVariant}
            className="flex-1"
            loading={loading}
            onClick={onConfirm}
          >
            {confirmLabel}
          </Button>
        </div>
      </div>
    </Modal>
  )
}

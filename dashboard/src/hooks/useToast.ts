import { create } from 'zustand'

export type ToastType = 'success' | 'error' | 'info' | 'warning'

export interface Toast {
  id: string
  type: ToastType
  message: string
  action?: { label: string; onClick: () => void }
}

interface ToastState {
  toasts: Toast[]
  addToast: (toast: Omit<Toast, 'id'>) => void
  removeToast: (id: string) => void
}

const MAX_TOASTS = 5

export const useToastStore = create<ToastState>((set) => ({
  toasts: [],
  addToast: (toast) => {
    const id = `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`
    set((s) => ({
      toasts: [...s.toasts, { ...toast, id }].slice(-MAX_TOASTS),
    }))
    setTimeout(() => {
      set((s) => ({ toasts: s.toasts.filter((t) => t.id !== id) }))
    }, 4000)
  },
  removeToast: (id) =>
    set((s) => ({ toasts: s.toasts.filter((t) => t.id !== id) })),
}))

/** Drop-in compatible hook — preserves old API + adds info/warning */
export function useToast() {
  const addToast = useToastStore((s) => s.addToast)

  return {
    toast: null as Toast | null, // backward-compat (unused by new ToastContainer)
    showSuccess: (message: string, action?: Toast['action']) =>
      addToast({ type: 'success', message, action }),
    showError: (message: string, action?: Toast['action']) =>
      addToast({ type: 'error', message, action }),
    showInfo: (message: string, action?: Toast['action']) =>
      addToast({ type: 'info', message, action }),
    showWarning: (message: string, action?: Toast['action']) =>
      addToast({ type: 'warning', message, action }),
    dismiss: () => {},
  }
}

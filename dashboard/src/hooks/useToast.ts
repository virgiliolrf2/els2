import { useState, useEffect, useCallback } from 'react'

export interface Toast {
  type: 'success' | 'error'
  message: string
}

export function useToast(duration = 4000) {
  const [toast, setToast] = useState<Toast | null>(null)

  useEffect(() => {
    if (toast) {
      const t = setTimeout(() => setToast(null), duration)
      return () => clearTimeout(t)
    }
  }, [toast, duration])

  const showSuccess = useCallback((message: string) => {
    setToast({ type: 'success', message })
  }, [])

  const showError = useCallback((message: string) => {
    setToast({ type: 'error', message })
  }, [])

  const dismiss = useCallback(() => {
    setToast(null)
  }, [])

  return { toast, showSuccess, showError, dismiss }
}

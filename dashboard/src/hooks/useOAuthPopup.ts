import { useEffect, useRef, useCallback } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { useToast } from '@/hooks/useToast'
import { getOAuthAuthorizeUrl } from '@/api/cloud-accounts'

type OAuthProvider = 'huggingface' | 'google'

interface OAuthMessage {
  type: 'oauth-success' | 'oauth-error'
  provider?: string
  account_id?: number
  error?: string
}

export function useOAuthPopup() {
  const qc = useQueryClient()
  const { showSuccess, showError } = useToast()
  const popupRef = useRef<Window | null>(null)

  const handleMessage = useCallback(
    (event: MessageEvent<OAuthMessage>) => {
      if (event.origin !== window.location.origin) return
      const { type, provider, error } = event.data ?? {}
      if (type === 'oauth-success') {
        qc.invalidateQueries({ queryKey: ['cloud-accounts'] })
        showSuccess(`${provider === 'huggingface' ? 'HuggingFace' : 'Google Cloud'} connected`)
      } else if (type === 'oauth-error') {
        showError(error || 'OAuth failed')
      }
    },
    [qc, showSuccess, showError],
  )

  useEffect(() => {
    window.addEventListener('message', handleMessage)
    return () => window.removeEventListener('message', handleMessage)
  }, [handleMessage])

  const openOAuth = useCallback(
    (provider: OAuthProvider) => {
      const url = getOAuthAuthorizeUrl(provider)
      const w = 600
      const h = 700
      const left = window.screenX + (window.outerWidth - w) / 2
      const top = window.screenY + (window.outerHeight - h) / 2
      popupRef.current = window.open(
        url,
        'elysium-oauth',
        `width=${w},height=${h},left=${left},top=${top},popup=yes`,
      )
    },
    [],
  )

  return { openOAuth }
}

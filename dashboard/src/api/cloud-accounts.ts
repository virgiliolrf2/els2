import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { api } from './client'
import { useAuthStore } from '@/store/auth'

export function getOAuthAuthorizeUrl(provider: 'huggingface' | 'google'): string {
  const token = useAuthStore.getState().token
  return `/api/oauth/authorize/${provider}?token=${token}`
}

export interface CloudAccount {
  id: number
  provider: 'huggingface' | 's3' | 'gcs'
  label: string
  status: 'active' | 'invalid' | 'validating'
  meta: Record<string, string>
  created_at: number
}

export interface BrowseItem {
  name: string
  type: 'file' | 'folder'
  size?: number
  last_modified?: string
}

export interface BrowseResult {
  items: BrowseItem[]
  prefix: string
  has_more: boolean
  error?: string
}

export function useCloudAccounts() {
  return useQuery({
    queryKey: ['cloud-accounts'],
    queryFn: async () => {
      const res = await api.get<{ accounts: CloudAccount[] } | CloudAccount[]>('/cloud-accounts')
      return Array.isArray(res) ? res : res?.accounts ?? []
    },
  })
}

export function useCreateCloudAccount() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (data: {
      provider: string
      label: string
      token?: string
      access_key_id?: string
      secret_access_key?: string
      region?: string
      bucket?: string
      service_account_json?: string
      project_id?: string
    }) => api.post<{ success: boolean; id: number; provider: string; label: string; status: string; meta: Record<string, string> }>('/cloud-accounts', data),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['cloud-accounts'] }),
  })
}

export function useDeleteCloudAccount() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (id: number) => api.delete(`/cloud-accounts/${id}`),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['cloud-accounts'] }),
  })
}

export function useValidateCloudAccount() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (id: number) =>
      api.post<{ valid: boolean; status: string; meta: Record<string, string> }>(`/cloud-accounts/${id}/validate`),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['cloud-accounts'] }),
  })
}

export function useBrowseCloudAccount(accountId: number | null, prefix: string, type: string) {
  return useQuery({
    queryKey: ['cloud-browse', accountId, prefix, type],
    queryFn: () => {
      const qs = new URLSearchParams()
      if (prefix) qs.set('prefix', prefix)
      if (type) qs.set('type', type)
      return api.get<BrowseResult>(`/cloud-accounts/${accountId}/browse?${qs.toString()}`)
    },
    enabled: !!accountId,
  })
}

export function useImportFromCloud() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ accountId, file_key }: { accountId: number; file_key: string }) =>
      api.post<{ success: boolean; filename: string; size: number; row_count?: number }>(`/cloud-accounts/${accountId}/import`, { file_key }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['datasets'] })
      qc.invalidateQueries({ queryKey: ['cloud-browse'] })
    },
  })
}

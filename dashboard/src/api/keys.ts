import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { api } from './client'

export interface ApiKey {
  id: string
  key_prefix: string
  key_value: string | null
  name: string
  created_at: number
  expires_at: string | null
}

interface CreateKeyResponse {
  api_key: string
  id: string
}

export function useApiKeys() {
  return useQuery({
    queryKey: ['api-keys'],
    queryFn: async () => {
      const res = await api.get<{ keys: ApiKey[] } | ApiKey[]>('/keys')
      return Array.isArray(res) ? res : res?.keys ?? []
    },
  })
}

export function useCreateApiKey() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (data: { name: string }) => api.post<CreateKeyResponse>('/keys/create', data),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['api-keys'] }),
  })
}

export function useDeleteApiKey() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (id: string) => api.delete(`/keys/${id}`),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['api-keys'] }),
  })
}

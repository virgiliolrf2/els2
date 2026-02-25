import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { api } from './client'

export interface Notification {
  id: number
  type: string
  title: string
  message: string
  read: boolean
  created_at: number
}

interface RawNotification {
  id: number
  type: string
  title: string
  message: string
  read: number | boolean
  created_at: number | string
}

function normalize(raw: RawNotification): Notification {
  return {
    ...raw,
    read: raw.read === 1 || raw.read === true,
    created_at: typeof raw.created_at === 'string' ? Date.parse(raw.created_at) : (raw.created_at > 1e12 ? raw.created_at : raw.created_at * 1000),
  }
}

export function useNotifications() {
  return useQuery({
    queryKey: ['notifications'],
    queryFn: async () => {
      try {
        const res = await api.get<{ notifications: RawNotification[]; unread_count: number } | RawNotification[]>('/notifications')
        const list = Array.isArray(res) ? res : res?.notifications ?? []
        return list.map(normalize)
      } catch {
        return []
      }
    },
    refetchInterval: 30_000,
    retry: false,
  })
}

export function useMarkRead() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (id: number) => api.post(`/notifications/${id}/read`),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['notifications'] }),
  })
}

export function useMarkAllRead() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: () => api.post('/notifications/read-all'),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['notifications'] }),
  })
}

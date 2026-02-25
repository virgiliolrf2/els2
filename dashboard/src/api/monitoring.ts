import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { api } from './client'

export interface Monitor {
  id: number
  model_id: number
  model_name: string
  status: 'active' | 'paused'
  baseline: Record<string, unknown>
  alert_threshold: number
  check_interval: number
  last_check?: number
  created_at: number
}

export interface MonitorAlert {
  id: number
  monitor_id: number
  alert_type: string
  severity: 'info' | 'warning' | 'critical'
  message: string
  details: Record<string, unknown>
  acknowledged: boolean
  created_at: number
}

export function useMonitors() {
  return useQuery({
    queryKey: ['monitors'],
    queryFn: async () => {
      const res = await api.get<Monitor[] | { monitors: Monitor[] }>('/client/monitors')
      return Array.isArray(res) ? res : res?.monitors ?? []
    },
    refetchInterval: 30_000,
  })
}

export function useMonitorAlerts() {
  return useQuery({
    queryKey: ['monitor-alerts'],
    queryFn: async () => {
      const res = await api.get<MonitorAlert[] | { alerts: MonitorAlert[] }>('/client/monitors/alerts')
      return Array.isArray(res) ? res : res?.alerts ?? []
    },
    refetchInterval: (query) => {
      const alerts = query.state.data
      if (alerts?.some((a) => !a.acknowledged)) return 15_000
      return 30_000
    },
  })
}

export function useCreateMonitor() {
  const qc = useQueryClient()
  return useMutation<
    { id: number; success: boolean },
    Error,
    { model_id: number; baseline?: Record<string, unknown>; alert_threshold?: number; check_interval?: number }
  >({
    mutationFn: (data) => api.post('/client/monitors', data),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['monitors'] }) },
  })
}

export function useUpdateMonitor() {
  const qc = useQueryClient()
  return useMutation<
    { success: boolean },
    Error,
    { id: number; status?: string; alert_threshold?: number; check_interval?: number }
  >({
    mutationFn: ({ id, ...data }) => api.put(`/client/monitors/${id}`, data),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['monitors'] }) },
  })
}

export function useAcknowledgeAlert() {
  const qc = useQueryClient()
  return useMutation<{ success: boolean }, Error, number>({
    mutationFn: (alertId) => api.post(`/client/monitors/alerts/${alertId}/ack`),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['monitor-alerts'] }) },
  })
}

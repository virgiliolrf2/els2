import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { api } from './client'

export interface ABTestMetrics {
  total_requests: number
  avg_latency: number
  success_rate: number
  error_rate: number
  total_tokens: number
}

export interface ABTest {
  id: number
  name: string
  model_a_id: number
  model_b_id: number
  model_a_name?: string
  model_b_name?: string
  traffic_split: number
  status: 'running' | 'completed' | 'stopped' | 'draft'
  metrics: { a?: ABTestMetrics; b?: ABTestMetrics }
  winner: string | null
  created_at: number
  completed_at?: number
}

export function useABTests() {
  return useQuery({
    queryKey: ['ab-tests'],
    queryFn: async () => {
      const res = await api.get<ABTest[] | { tests: ABTest[] }>('/client/ab-tests')
      return Array.isArray(res) ? res : res?.tests ?? []
    },
    refetchInterval: (query) => {
      const tests = query.state.data
      if (tests?.some((t) => t.status === 'running')) return 5000
      return false
    },
  })
}

export function useABTest(id: number) {
  return useQuery({
    queryKey: ['ab-test', id],
    queryFn: () => api.get<ABTest>(`/client/ab-tests/${id}`),
    enabled: !!id,
    refetchInterval: (query) => {
      return query.state.data?.status === 'running' ? 5000 : false
    },
  })
}

export function useCreateABTest() {
  const qc = useQueryClient()
  return useMutation<
    { id: number; success: boolean },
    Error,
    { name: string; model_a_id: number; model_b_id: number; traffic_split?: number }
  >({
    mutationFn: (data) => api.post('/client/ab-tests', data),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['ab-tests'] }) },
  })
}

export function useUpdateABTest() {
  const qc = useQueryClient()
  return useMutation<
    { success: boolean },
    Error,
    { id: number; traffic_split?: number; status?: string; winner?: string }
  >({
    mutationFn: ({ id, ...data }) => api.put(`/client/ab-tests/${id}`, data),
    onSuccess: (_d, vars) => {
      qc.invalidateQueries({ queryKey: ['ab-tests'] })
      qc.invalidateQueries({ queryKey: ['ab-test', vars.id] })
    },
  })
}

export function usePromoteABWinner() {
  const qc = useQueryClient()
  return useMutation<
    { success: boolean; promoted_model_id: number },
    Error,
    { id: number; winner: string }
  >({
    mutationFn: ({ id, winner }) => api.post(`/client/ab-tests/${id}/promote`, { winner }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['ab-tests'] })
      qc.invalidateQueries({ queryKey: ['registry-models'] })
    },
  })
}

import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { api } from './client'

export interface ExperimentMetric {
  step: number
  metrics: Record<string, number>
  created_at?: number
}

export interface Experiment {
  id: number
  name: string
  description: string
  status: string
  tags: string[]
  config: Record<string, unknown>
  metrics: Record<string, number>
  job_id?: string
  created_at: number
  updated_at: number
  metrics_history?: ExperimentMetric[]
}

export function useExperiments() {
  return useQuery({
    queryKey: ['experiments'],
    queryFn: async () => {
      const res = await api.get<Experiment[] | { experiments: Experiment[] }>('/client/experiments')
      return Array.isArray(res) ? res : res?.experiments ?? []
    },
    refetchInterval: (query) => {
      const exps = query.state.data
      if (exps?.some((e) => e.status === 'running')) return 5000
      return 30_000
    },
  })
}

export function useExperiment(id: number) {
  return useQuery({
    queryKey: ['experiment', id],
    queryFn: () => api.get<Experiment>(`/client/experiments/${id}`),
    enabled: !!id,
  })
}

export function useCreateExperiment() {
  const qc = useQueryClient()
  return useMutation<
    { id: number; success: boolean },
    Error,
    { name: string; description?: string; tags?: string[]; config?: Record<string, unknown>; job_id?: string }
  >({
    mutationFn: (data) => api.post('/client/experiments', data),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['experiments'] }) },
  })
}

export function useUpdateExperiment() {
  const qc = useQueryClient()
  return useMutation<
    { success: boolean },
    Error,
    { id: number } & Partial<Pick<Experiment, 'name' | 'description' | 'status' | 'tags' | 'metrics'>>
  >({
    mutationFn: ({ id, ...data }) => api.put(`/client/experiments/${id}`, data),
    onSuccess: (_d, vars) => {
      qc.invalidateQueries({ queryKey: ['experiments'] })
      qc.invalidateQueries({ queryKey: ['experiment', vars.id] })
    },
  })
}

export function useCompareExperiments() {
  return useMutation<Experiment[], Error, number[]>({
    mutationFn: (ids) => api.post('/client/experiments/compare', { ids }),
  })
}

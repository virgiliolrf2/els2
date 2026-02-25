import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { api } from './client'

export interface Trial {
  id: number
  trial_number: number
  params: Record<string, unknown>
  metrics: Record<string, number>
  status: string
  duration?: number
  created_at: number
}

export interface TuningJob {
  id: number
  name: string
  base_model: string
  dataset?: string
  strategy: string
  max_trials: number
  status: string
  best_trial: Trial | null
  search_space: Record<string, unknown>
  created_at: number
  completed_at?: number
  trials?: Trial[]
}

export function useTuningJobs() {
  return useQuery({
    queryKey: ['tuning-jobs'],
    queryFn: async () => {
      const res = await api.get<TuningJob[] | { jobs: TuningJob[] }>('/client/tuning')
      return Array.isArray(res) ? res : res?.jobs ?? []
    },
    refetchInterval: (query) => {
      const jobs = query.state.data
      if (jobs?.some((j) => j.status === 'running')) return 5000
      return false
    },
  })
}

export function useTuningJob(id: number) {
  return useQuery({
    queryKey: ['tuning-job', id],
    queryFn: () => api.get<TuningJob>(`/client/tuning/${id}`),
    enabled: !!id,
    refetchInterval: (query) => {
      const status = query.state.data?.status
      return status === 'running' ? 5000 : false
    },
  })
}

export function useCreateTuningJob() {
  const qc = useQueryClient()
  return useMutation<
    { id: number; success: boolean },
    Error,
    {
      name: string
      base_model: string
      dataset?: string
      strategy?: string
      max_trials?: number
      search_space?: Record<string, unknown>
    }
  >({
    mutationFn: (data) => api.post('/client/tuning', data),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['tuning-jobs'] }) },
  })
}

export function useUpdateTuningJob() {
  const qc = useQueryClient()
  return useMutation<
    { success: boolean },
    Error,
    { id: number; status?: string; best_trial?: unknown }
  >({
    mutationFn: ({ id, ...data }) => api.put(`/client/tuning/${id}`, data),
    onSuccess: (_d, vars) => {
      qc.invalidateQueries({ queryKey: ['tuning-jobs'] })
      qc.invalidateQueries({ queryKey: ['tuning-job', vars.id] })
    },
  })
}

import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { api } from './client'

export interface PipelineStep {
  id: string
  type: string
  label: string
  config?: Record<string, unknown>
}

export interface PipelineRun {
  id: number
  status: string
  step_results: Record<string, unknown>
  started_at: number
  completed_at?: number
}

export interface Pipeline {
  id: number
  name: string
  description: string
  template: string
  steps: PipelineStep[]
  schedule?: string
  status: string
  last_run?: number
  created_at: number
  runs?: PipelineRun[]
}

export interface PipelineTemplate {
  name: string
  description: string
  steps: PipelineStep[]
}

export function usePipelineTemplates() {
  return useQuery({
    queryKey: ['pipeline-templates'],
    queryFn: () => api.get<Record<string, PipelineTemplate>>('/client/pipelines/templates'),
  })
}

export function usePipelines() {
  return useQuery({
    queryKey: ['pipelines'],
    queryFn: async () => {
      const res = await api.get<Pipeline[] | { pipelines: Pipeline[] }>('/client/pipelines')
      return Array.isArray(res) ? res : res?.pipelines ?? []
    },
    refetchInterval: (query) => {
      const pipes = query.state.data
      if (pipes?.some((p) => p.status === 'active')) return 5000
      return 30_000
    },
  })
}

export function usePipeline(id: number) {
  return useQuery({
    queryKey: ['pipeline', id],
    queryFn: () => api.get<Pipeline>(`/client/pipelines/${id}`),
    enabled: !!id,
  })
}

export function useCreatePipeline() {
  const qc = useQueryClient()
  return useMutation<
    { id: number; success: boolean },
    Error,
    { name: string; description?: string; template?: string; steps?: PipelineStep[]; schedule?: string }
  >({
    mutationFn: (data) => api.post('/client/pipelines', data),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['pipelines'] }) },
  })
}

export function useUpdatePipeline() {
  const qc = useQueryClient()
  return useMutation<
    { success: boolean },
    Error,
    { id: number } & Partial<Pick<Pipeline, 'name' | 'description' | 'steps' | 'schedule' | 'status'>>
  >({
    mutationFn: ({ id, ...data }) => api.put(`/client/pipelines/${id}`, data),
    onSuccess: (_d, vars) => {
      qc.invalidateQueries({ queryKey: ['pipelines'] })
      qc.invalidateQueries({ queryKey: ['pipeline', vars.id] })
    },
  })
}

export function useDeletePipeline() {
  const qc = useQueryClient()
  return useMutation<{ success: boolean }, Error, number>({
    mutationFn: (id) => api.delete(`/client/pipelines/${id}`),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['pipelines'] }) },
  })
}

export function useRunPipeline() {
  const qc = useQueryClient()
  return useMutation<{ run_id: number; success: boolean }, Error, number>({
    mutationFn: (id) => api.post(`/client/pipelines/${id}/run`),
    onSuccess: (_d, id) => {
      qc.invalidateQueries({ queryKey: ['pipelines'] })
      qc.invalidateQueries({ queryKey: ['pipeline', id] })
    },
  })
}

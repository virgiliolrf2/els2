import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { api } from './client'

export interface RegistryModel {
  id: number
  name: string
  version: number
  description: string
  stage: 'draft' | 'staging' | 'production' | 'archived'
  job_id?: string
  model_path?: string
  metrics: Record<string, number>
  tags: string[]
  config: Record<string, unknown>
  created_at: number
  updated_at: number
  fairness_reports?: Array<{
    id: number
    report_data: Record<string, unknown>
    feature_importance: Record<string, number>
    created_at: number
  }>
}

export function useRegistryModels() {
  return useQuery({
    queryKey: ['registry-models'],
    queryFn: () => api.get<RegistryModel[]>('/client/registry'),
  })
}

export function useRegistryModel(id: number) {
  return useQuery({
    queryKey: ['registry-model', id],
    queryFn: () => api.get<RegistryModel>(`/client/registry/${id}`),
    enabled: !!id,
  })
}

export function useRegisterModel() {
  const qc = useQueryClient()
  return useMutation<
    { id: number; version: number; success: boolean },
    Error,
    {
      name: string
      description?: string
      job_id?: string
      model_path?: string
      metrics?: Record<string, number>
      tags?: string[]
      config?: Record<string, unknown>
    }
  >({
    mutationFn: (data) => api.post('/client/registry', data),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['registry-models'] }) },
  })
}

export function useUpdateRegistryModel() {
  const qc = useQueryClient()
  return useMutation<
    { success: boolean },
    Error,
    { id: number } & Partial<Pick<RegistryModel, 'name' | 'description' | 'stage' | 'tags' | 'metrics'>>
  >({
    mutationFn: ({ id, ...data }) => api.put(`/client/registry/${id}`, data),
    onSuccess: (_d, vars) => {
      qc.invalidateQueries({ queryKey: ['registry-models'] })
      qc.invalidateQueries({ queryKey: ['registry-model', vars.id] })
    },
  })
}

export function usePromoteModel() {
  const qc = useQueryClient()
  return useMutation<
    { success: boolean },
    Error,
    { id: number; stage: string }
  >({
    mutationFn: ({ id, stage }) => api.post(`/client/registry/${id}/promote`, { stage }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['registry-models'] }) },
  })
}

export function useDeleteRegistryModel() {
  const qc = useQueryClient()
  return useMutation<{ success: boolean }, Error, number>({
    mutationFn: (id) => api.delete(`/client/registry/${id}`),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['registry-models'] }) },
  })
}

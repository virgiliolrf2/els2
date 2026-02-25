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

export interface ModelVersion {
  id: number
  version: number
  stage: string
  metrics: Record<string, number>
  created_at: number
  description: string
}

export interface ModelCard {
  model_name: string
  version: number
  description: string
  stage: string
  created_at: number
  tags: string[]
  intended_use: string
  training_data: string
  training_method: string
  hyperparameters: Record<string, unknown>
  metrics: Record<string, number>
  limitations: string
  ethical_considerations: string
  fairness_summary?: {
    reports_count: number
    latest_report: Record<string, unknown>
  }
}

export interface DeploymentConfig {
  endpoint_name: string
  instance_type: string
  min_instances: number
  max_instances: number
  auto_scaling: boolean
  deployed_at: number
  model_id: number
  model_name: string
  model_version: number
}

export interface CompareResult {
  models: Array<{
    id: number
    name: string
    version: number
    stage: string
    metrics: Record<string, number>
    config: Record<string, unknown>
    tags: string[]
    created_at: number
  }>
  metric_keys: string[]
}

// ── Queries ──

export function useRegistryModels() {
  return useQuery({
    queryKey: ['registry-models'],
    queryFn: async () => {
      const res = await api.get<RegistryModel[] | { models: RegistryModel[] }>('/client/registry')
      return Array.isArray(res) ? res : res?.models ?? []
    },
  })
}

export function useRegistryModel(id: number) {
  return useQuery({
    queryKey: ['registry-model', id],
    queryFn: () => api.get<RegistryModel>(`/client/registry/${id}`),
    enabled: !!id,
  })
}

export function useModelVersions(id: number) {
  return useQuery({
    queryKey: ['model-versions', id],
    queryFn: () => api.get<{ name: string; versions: ModelVersion[] }>(`/client/registry/${id}/versions`),
    enabled: !!id,
  })
}

export function useModelCard(id: number) {
  return useQuery({
    queryKey: ['model-card', id],
    queryFn: () => api.get<ModelCard>(`/client/registry/${id}/card`),
    enabled: !!id,
  })
}

export function useSearchModels(params: { q?: string; stage?: string; tag?: string }) {
  return useQuery({
    queryKey: ['registry-search', params],
    queryFn: async () => {
      const qs = new URLSearchParams()
      if (params.q) qs.set('q', params.q)
      if (params.stage) qs.set('stage', params.stage)
      if (params.tag) qs.set('tag', params.tag)
      const res = await api.get<RegistryModel[] | { models: RegistryModel[] }>(`/client/registry/search?${qs.toString()}`)
      return Array.isArray(res) ? res : res?.models ?? []
    },
    enabled: !!(params.q || params.stage || params.tag),
  })
}

// ── Mutations ──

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

export function useDeployModel() {
  const qc = useQueryClient()
  return useMutation<
    { success: boolean; deployment: DeploymentConfig },
    Error,
    { id: number; endpoint_name?: string; instance_type?: string; min_instances?: number; max_instances?: number; auto_scaling?: boolean }
  >({
    mutationFn: ({ id, ...config }) => api.post(`/client/registry/${id}/deploy`, config),
    onSuccess: (_d, vars) => {
      qc.invalidateQueries({ queryKey: ['registry-models'] })
      qc.invalidateQueries({ queryKey: ['registry-model', vars.id] })
    },
  })
}

export function useExportModel() {
  return useMutation({
    mutationFn: (id: number) => api.download(`/client/registry/${id}/export`, `model-${id}.tar.gz`),
  })
}

export function useDuplicateModel() {
  const qc = useQueryClient()
  return useMutation<
    { success: boolean; id: number; name: string; version: number },
    Error,
    { id: number; name?: string }
  >({
    mutationFn: ({ id, name }) => api.post(`/client/registry/${id}/duplicate`, { name }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['registry-models'] }) },
  })
}

export function useCompareModels() {
  return useMutation<CompareResult, Error, number[]>({
    mutationFn: (model_ids) => api.post('/client/registry/compare', { model_ids }),
  })
}

export function useUpdateModelTags() {
  const qc = useQueryClient()
  return useMutation<
    { success: boolean; tags: string[] },
    Error,
    { id: number; tags: string[] }
  >({
    mutationFn: ({ id, tags }) => api.put(`/client/registry/${id}/tags`, { tags }),
    onSuccess: (_d, vars) => {
      qc.invalidateQueries({ queryKey: ['registry-models'] })
      qc.invalidateQueries({ queryKey: ['registry-model', vars.id] })
    },
  })
}

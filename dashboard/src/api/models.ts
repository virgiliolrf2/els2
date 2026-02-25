import { useMutation, useQueryClient } from '@tanstack/react-query'
import { api } from './client'

export interface ModelVerifyResult {
  valid: boolean
  model_id?: string
  pipeline_tag?: string
  library?: string
  parameters?: number | null
  vram_estimate_gb?: number | null
  downloads?: number
  likes?: number
  tags?: string[]
  private?: boolean
  error?: string
}

export function useVerifyModel() {
  return useMutation<ModelVerifyResult, Error, string>({
    mutationFn: (model_id) => api.post('/client/models/verify', { model_id }),
  })
}

export function useUploadModel() {
  const qc = useQueryClient()
  return useMutation<
    { success: boolean; model_path: string },
    Error,
    File
  >({
    mutationFn: (file) => {
      const form = new FormData()
      form.append('file', file)
      return api.upload('/client/registry/upload', form)
    },
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['registry-models'] }) },
  })
}

export function useImportModelURL() {
  const qc = useQueryClient()
  return useMutation<
    { success: boolean; model_path: string },
    Error,
    { url: string; name?: string }
  >({
    mutationFn: (data) => api.post('/client/registry/import-url', data),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['registry-models'] }) },
  })
}

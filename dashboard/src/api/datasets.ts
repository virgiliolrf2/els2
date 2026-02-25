import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { api } from './client'

export interface Dataset {
  filename: string
  format: string
  rows: number
  size: string
  uploaded_at: string
  tags?: string[]
}

export interface ColumnStat {
  name: string
  type: 'string' | 'numeric'
  total: number
  non_null: number
  null_count: number
  unique: number
  avg_length: number
  min_length: number
  max_length: number
  mean?: number
  min_val?: number
  max_val?: number
}

export interface DatasetStats {
  filename: string
  format: string
  columns: ColumnStat[]
  total_rows: number
  size_bytes: number
  detected_format?: string
  error?: string
}

export interface SplitResult {
  success: boolean
  splits: { filename: string; rows: number; split: string }[]
  seed: number
}

export interface PaginatedPreview {
  columns: string[]
  rows: Record<string, string>[]
  total_rows: number
  page: number
  page_size: number
  total_pages: number
}

// ── Queries ──

export function useDatasets() {
  return useQuery({
    queryKey: ['datasets'],
    queryFn: async () => {
      const res = await api.get<{ datasets: Dataset[] } | Dataset[]>('/v1/datasets')
      return Array.isArray(res) ? res : res?.datasets ?? []
    },
  })
}

export function useDatasetPreview(filename: string) {
  return useQuery({
    queryKey: ['dataset-preview', filename],
    queryFn: () => api.get<{ columns: string[]; rows: Record<string, string>[] }>(
      `/client/datasets/preview/${filename}`
    ),
    enabled: !!filename,
  })
}

export function useDatasetPreviewPaginated(
  filename: string,
  params: { page?: number; page_size?: number; sort_col?: string; sort_dir?: string; search?: string } = {},
) {
  return useQuery({
    queryKey: ['dataset-preview-paginated', filename, params],
    queryFn: () => {
      const qs = new URLSearchParams()
      if (params.page) qs.set('page', String(params.page))
      if (params.page_size) qs.set('page_size', String(params.page_size))
      if (params.sort_col) qs.set('sort_col', params.sort_col)
      if (params.sort_dir) qs.set('sort_dir', params.sort_dir)
      if (params.search) qs.set('search', params.search)
      return api.get<PaginatedPreview>(`/v1/datasets/${filename}/preview-paginated?${qs.toString()}`)
    },
    enabled: !!filename,
  })
}

export function useDatasetStats(filename: string) {
  return useQuery({
    queryKey: ['dataset-stats', filename],
    queryFn: () => api.get<DatasetStats>(`/v1/datasets/${filename}/stats`),
    enabled: !!filename,
  })
}

export function useDatasetTags(filename: string) {
  return useQuery({
    queryKey: ['dataset-tags', filename],
    queryFn: () => api.get<{ tags: string[] }>(`/v1/datasets/${filename}/tags`),
    enabled: !!filename,
  })
}

// ── Mutations ──

export function useUploadDataset() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (file: File) => {
      const form = new FormData()
      form.append('file', file)
      return api.upload<Dataset>('/v1/datasets/upload', form)
    },
    onSuccess: () => qc.invalidateQueries({ queryKey: ['datasets'] }),
  })
}

export function useSplitDataset() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (data: { filename: string; train_ratio?: number; val_ratio?: number; test_ratio?: number; seed?: number }) =>
      api.post<SplitResult>(`/v1/datasets/${data.filename}/split`, data),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['datasets'] }),
  })
}

export function useDeleteDataset() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (filename: string) => api.delete(`/v1/datasets/${filename}`),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['datasets'] }),
  })
}

export function useRenameDataset() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ filename, new_name }: { filename: string; new_name: string }) =>
      api.post<{ success: boolean; new_filename: string }>(`/v1/datasets/${filename}/rename`, { new_name }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['datasets'] }),
  })
}

export function useDownloadDataset() {
  return useMutation({
    mutationFn: (filename: string) => api.download(`/v1/datasets/${filename}/download`, filename),
  })
}

export function useConvertDataset() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ filename, target_format }: { filename: string; target_format: string }) =>
      api.post<{ success: boolean; new_filename: string; rows: number }>(`/v1/datasets/${filename}/convert`, { target_format }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['datasets'] }),
  })
}

export function useUpdateColumns() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ filename, rename, drop }: { filename: string; rename?: Record<string, string>; drop?: string[] }) =>
      api.put<{ success: boolean; columns: string[] }>(`/v1/datasets/${filename}/columns`, { rename, drop }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['datasets'] })
      qc.invalidateQueries({ queryKey: ['dataset-preview-paginated'] })
      qc.invalidateQueries({ queryKey: ['dataset-stats'] })
    },
  })
}

export function useFilterRows() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (data: { filename: string; column: string; operator: string; value: string; save_as: string }) =>
      api.post<{ success: boolean; new_filename: string; rows: number }>(`/v1/datasets/${data.filename}/filter`, data),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['datasets'] }),
  })
}

export function useDuplicateDataset() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ filename, new_name }: { filename: string; new_name?: string }) =>
      api.post<{ success: boolean; new_filename: string }>(`/v1/datasets/${filename}/duplicate`, { new_name }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['datasets'] }),
  })
}

export function useUpdateDatasetTags() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ filename, tags }: { filename: string; tags: string[] }) =>
      api.put<{ success: boolean }>(`/v1/datasets/${filename}/tags`, { tags }),
    onSuccess: (_d, vars) => {
      qc.invalidateQueries({ queryKey: ['datasets'] })
      qc.invalidateQueries({ queryKey: ['dataset-tags', vars.filename] })
    },
  })
}

export function useImportHFDataset() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (data: { dataset_id: string; split?: string; subset?: string }) =>
      api.post<{ success: boolean; filename: string; rows: number }>('/v1/datasets/import-hf', data),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['datasets'] }),
  })
}

export function useImportURLDataset() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (data: { url: string; filename?: string }) =>
      api.post<{ success: boolean; filename: string; size: number }>('/v1/datasets/import-url', data),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['datasets'] }),
  })
}

export function useBulkDeleteDatasets() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (filenames: string[]) =>
      api.post<{ success: boolean; deleted: number }>('/v1/datasets/bulk-delete', { filenames }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['datasets'] }),
  })
}

export interface HFDatasetResult {
  id: string
  description: string
  downloads: number
  likes: number
  tags: string[]
  last_modified: string
}

export function useSearchHFDatasets() {
  return useMutation<
    { results: HFDatasetResult[]; query: string; fallback_query?: string },
    Error,
    { query: string; limit?: number }
  >({
    mutationFn: ({ query, limit }) => {
      const qs = new URLSearchParams({ q: query })
      if (limit) qs.set('limit', String(limit))
      return api.get(`/v1/datasets/search-hf?${qs.toString()}`)
    },
  })
}

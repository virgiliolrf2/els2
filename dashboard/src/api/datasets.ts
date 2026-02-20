import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { api } from './client'

export interface Dataset {
  filename: string
  format: string
  rows: number
  size: string
  uploaded_at: string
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

export function useDatasets() {
  return useQuery({
    queryKey: ['datasets'],
    queryFn: async () => {
      const res = await api.get<{ datasets: Dataset[] } | Dataset[]>('/v1/datasets')
      return Array.isArray(res) ? res : res.datasets ?? []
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

export function useDatasetStats(filename: string) {
  return useQuery({
    queryKey: ['dataset-stats', filename],
    queryFn: () => api.get<DatasetStats>(`/v1/datasets/${filename}/stats`),
    enabled: !!filename,
  })
}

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

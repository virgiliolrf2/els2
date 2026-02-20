import { useEffect, useCallback, useRef } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { api } from './client'
import { useAuthStore } from '@/store/auth'

export interface Job {
  job_id: string
  model: string
  dataset: string
  status: 'PENDING' | 'QUEUED' | 'ACTIVE' | 'COMPLETED' | 'FAILED' | 'CANCELLED'
  progress: number
  current_loss: number | null
  current_lr: number | null
  tokens_per_sec: number | null
  step: number
  estimated_cost: number
  created_at: number
  training_method: string
  epochs: number
  batch_size: number
  learning_rate: number
}

export interface JobMetrics {
  loss: number[]
  lr: number[]
  steps: number[]
  timestamps: number[]
}

export interface LogEntry {
  timestamp: string | null
  level: 'info' | 'warn' | 'error'
  message: string
  source: string
}

interface CreateJobPayload {
  model_id: string
  dataset: string
  training_method?: string
  epochs?: number
  batch_size?: number
  learning_rate?: number
  lora_r?: number
  lora_alpha?: number
  scheduler?: string
  max_steps?: number
}

interface EstimateResponse {
  estimated_cost: number
  estimated_time: string
  gpu_hours: number
}

export function useJobs() {
  return useQuery({
    queryKey: ['jobs'],
    queryFn: async () => {
      const res = await api.get<{ jobs: Job[] } | Job[]>('/v1/jobs')
      return Array.isArray(res) ? res : res.jobs ?? []
    },
  })
}

export function useJob(id: string) {
  return useQuery({
    queryKey: ['job', id],
    queryFn: () => api.get<Job>(`/v1/jobs/${id}`),
    refetchInterval: (query) => {
      const status = query.state.data?.status
      return status === 'ACTIVE' || status === 'QUEUED' || status === 'PENDING' ? 5000 : false
    },
  })
}

export function useJobMetrics(id: string, enabled: boolean) {
  return useQuery({
    queryKey: ['job-metrics', id],
    queryFn: () => api.get<JobMetrics>(`/job/metrics?job_id=${id}`),
    refetchInterval: enabled ? 5000 : false,
    enabled,
  })
}

export function useJobLogs(id: string, level = '', enabled = true) {
  return useQuery({
    queryKey: ['job-logs', id, level],
    queryFn: () =>
      api.get<{ logs: LogEntry[]; total: number }>(
        `/v1/jobs/${id}/logs?level=${level}&limit=500`
      ),
    refetchInterval: enabled ? 5000 : false,
    enabled,
  })
}

/**
 * SSE hook for real-time job updates.
 * Falls back to polling if SSE unavailable.
 */
export function useJobSSE(jobId: string, onUpdate?: (data: Record<string, unknown>) => void) {
  const qc = useQueryClient()
  const token = useAuthStore((s) => s.token)
  const esRef = useRef<EventSource | null>(null)

  const connect = useCallback(() => {
    if (!jobId || !token) return

    const url = `/api/v1/jobs/${jobId}/stream?api_key=${encodeURIComponent(token)}`
    const es = new EventSource(url)
    esRef.current = es

    es.onmessage = (event) => {
      try {
        const data = JSON.parse(event.data)
        onUpdate?.(data)

        // Update React Query cache
        if (data.type === 'progress' || data.type === 'init') {
          qc.setQueryData(['job', jobId], (old: Job | undefined) => {
            if (!old) return old
            return {
              ...old,
              ...(data.status && { status: data.status }),
              ...(data.progress != null && { progress: data.progress }),
              ...(data.step != null && { step: data.step }),
              ...(data.current_loss != null && { current_loss: data.current_loss }),
              ...(data.current_lr != null && { current_lr: data.current_lr }),
            }
          })
        }

        if (data.status === 'COMPLETED' || data.status === 'FAILED') {
          qc.invalidateQueries({ queryKey: ['jobs'] })
          qc.invalidateQueries({ queryKey: ['job', jobId] })
        }
      } catch {
        // ignore parse errors
      }
    }

    es.onerror = () => {
      es.close()
      // Reconnect after 3 seconds
      setTimeout(connect, 3000)
    }
  }, [jobId, token, qc, onUpdate])

  useEffect(() => {
    connect()
    return () => {
      esRef.current?.close()
    }
  }, [connect])
}

export function useCreateJob() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (data: CreateJobPayload) => api.post<Job>('/v1/jobs', data),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['jobs'] }),
  })
}

export function useCancelJob() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (id: string) => api.post(`/v1/jobs/${id}/cancel`),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['jobs'] }),
  })
}

export function useEstimateCost() {
  return useMutation({
    mutationFn: (data: CreateJobPayload) => api.post<EstimateResponse>('/v1/jobs/estimate', data),
  })
}

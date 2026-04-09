import { useEffect, useCallback, useRef } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { api } from './client'
import { useAuthStore } from '@/store/auth'

export interface JobWorker {
  worker_id: string
  gpu: string
  vram_gb: number
  region: string
  status: string
  gpu_utilization?: number | null
}

export interface CostCheckpoint {
  step: number
  cost: number
}

export interface JobUsage {
  job_gpu_hours: number
  plan: string
  plan_name: string
  gpu_hours_included: number
  gpu_hours_used: number
  gpu_hours_remaining: number
  extra_hours: number
  extra_rate: number
  extra_cost: number
  price_monthly: number
}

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
  workers?: JobWorker[]
  cost_per_step?: number
  cost_checkpoints?: CostCheckpoint[]
  cost_interval?: number
  usage?: JobUsage
  lora_r?: number
  lora_alpha?: number
  max_steps?: number
  optimizer?: string
  precision?: string
  quantization?: string
  scheduler?: string
  // Pay-per-work billing
  pool_payout?: number
  worker_rate_per_step?: number
  total_steps_completed?: number
  cost_accrued?: number
  platform_margin?: number
  worker_contributions?: Record<string, number>
  // Execution mode & DiLoCo
  mode?: 'work_stealing' | 'diloco' | 'diloco_ws' | 'swarm_pipeline' | 'legacy'
  inner_steps?: number
  outer_lr?: number
  outer_momentum?: number
  galore_rank?: number
  galore_update_freq?: number
  diloco_min_workers?: number
  diloco_outer_step?: number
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
  model_type?: string
  optimizer?: string
  precision?: string
  quantization?: string
  lora_dropout?: number
  gradient_accumulation?: number
  max_seq_length?: number
  warmup_steps?: number
  gradient_clipping?: number
  seed?: number
  weight_decay?: number
  dpo_beta?: number
  max_prompt_length?: number
  privacy_level?: string
  hf_dataset_id?: string
  hf_dataset_config?: string
  preset?: string
  // Execution mode & DiLoCo
  mode?: 'work_stealing' | 'diloco' | 'diloco_ws' | 'swarm_pipeline'
  inner_steps?: number
  outer_lr?: number
  outer_momentum?: number
  galore_rank?: number
  galore_update_freq?: number
  min_workers?: number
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
      return Array.isArray(res) ? res : res?.jobs ?? []
    },
  })
}

export function useJob(id: string) {
  return useQuery({
    queryKey: ['job', id],
    queryFn: async () => {
      const res = await api.get<{ job: Job } | Job>(`/v1/jobs/${id}`)
      const job = res && 'job' in res ? res.job : res
      // Normalize backend field names
      if (job && !job.created_at && (job as unknown as Record<string, unknown>).created) {
        job.created_at = (job as unknown as Record<string, unknown>).created as number
      }
      if (job && !job.dataset && (job as unknown as Record<string, unknown>).hf_dataset_id) {
        job.dataset = (job as unknown as Record<string, unknown>).hf_dataset_id as string
      }
      if (job && !job.step) {
        job.step = (job as unknown as Record<string, unknown>).total_steps_completed as number ?? 0
      }
      return job
    },
    refetchInterval: (query) => {
      const status = query.state.data?.status
      if (status === 'ACTIVE') return 3000
      if (status === 'QUEUED' || status === 'PENDING') return 5000
      return false
    },
    enabled: !!id,
  })
}

export function useJobMetrics(id: string, enabled: boolean) {
  return useQuery({
    queryKey: ['job-metrics', id],
    queryFn: () => api.get<JobMetrics>(`/job/metrics?job_id=${id}`),
    refetchInterval: enabled ? 5000 : false,
    enabled: !!id && enabled,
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
    enabled: !!id && enabled,
  })
}

/**
 * SSE hook for real-time job updates.
 * Connects to /api/v1/jobs/{id}/stream for live progress.
 */
export function useJobSSE(jobId: string, onUpdate?: (data: Record<string, unknown>) => void) {
  const qc = useQueryClient()
  const token = useAuthStore((s) => s.token)
  const esRef = useRef<EventSource | null>(null)
  const retriesRef = useRef(0)

  const connect = useCallback(() => {
    if (!jobId || !token) return
    if (retriesRef.current >= 3) return

    const url = `/api/v1/jobs/${jobId}/stream?api_key=${encodeURIComponent(token)}`
    const es = new EventSource(url)
    esRef.current = es

    es.onmessage = (event) => {
      retriesRef.current = 0
      try {
        const data = JSON.parse(event.data)
        onUpdate?.(data)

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
              ...(data.tokens_per_sec != null && { tokens_per_sec: data.tokens_per_sec as number }),
              ...(data.cost_accrued != null && { cost_accrued: data.cost_accrued as number }),
              ...(data.total_steps_completed != null && { total_steps_completed: data.total_steps_completed as number }),
            }
          })
        }

        if (data.type === 'metrics') {
          qc.setQueryData(['job-metrics', jobId], (old: JobMetrics | undefined) => {
            if (!old) return old
            return {
              loss: [...old.loss, data.loss as number],
              lr: [...old.lr, data.lr as number],
              steps: [...old.steps, data.step as number],
              timestamps: [...old.timestamps, Date.now() / 1000],
            }
          })
          // Update tokens/sec and step in job data from metrics events
          qc.setQueryData(['job', jobId], (old: Job | undefined) => {
            if (!old) return old
            return {
              ...old,
              ...(data.tokens_per_sec != null && { tokens_per_sec: data.tokens_per_sec as number }),
              ...(data.step != null && { step: data.step as number }),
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
      retriesRef.current++
      if (retriesRef.current < 10) {
        const delay = Math.min(30000, 2000 * Math.pow(1.5, retriesRef.current))
        setTimeout(connect, delay)
      }
    }
  }, [jobId, token, qc, onUpdate])

  useEffect(() => {
    retriesRef.current = 0
    connect()
    return () => {
      esRef.current?.close()
    }
  }, [connect])
}

/**
 * SSE hook for the global jobs stream.
 * Invalidates the jobs list cache on any job update.
 */
export function useJobsSSE() {
  const qc = useQueryClient()
  const token = useAuthStore((s) => s.token)
  const esRef = useRef<EventSource | null>(null)
  const retriesRef = useRef(0)

  const connect = useCallback(() => {
    if (!token) return
    if (retriesRef.current >= 3) return

    const url = `/api/v1/jobs/stream?api_key=${encodeURIComponent(token)}`
    const es = new EventSource(url)
    esRef.current = es

    es.onmessage = (event) => {
      retriesRef.current = 0
      try {
        const data = JSON.parse(event.data)
        qc.invalidateQueries({ queryKey: ['jobs'] })
        if (data.job_id) {
          qc.invalidateQueries({ queryKey: ['job', data.job_id] })
        }
      } catch {
        // ignore parse errors
      }
    }

    es.onerror = () => {
      es.close()
      retriesRef.current++
      if (retriesRef.current < 10) {
        const delay = Math.min(30000, 2000 * Math.pow(1.5, retriesRef.current))
        setTimeout(connect, delay)
      }
    }
  }, [token, qc])

  useEffect(() => {
    retriesRef.current = 0
    connect()
    return () => {
      esRef.current?.close()
    }
  }, [connect])
}

export function useCreateJob() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async (data: CreateJobPayload) => {
      // Map model_id to 'model' field expected by the backend
      const { model_id, ...rest } = data
      const res = await api.post<{ job: Job } | Job>('/v1/jobs', { model: model_id, ...rest })
      return res && 'job' in res ? res.job : res
    },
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

export function useDeleteJob() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (id: string) => api.delete(`/v1/jobs/${id}`),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['jobs'] }),
  })
}

export function useEstimateCost() {
  return useMutation({
    mutationFn: (data: CreateJobPayload) => {
      const { model_id, ...rest } = data
      return api.post<EstimateResponse>('/v1/jobs/estimate', { model: model_id, ...rest })
    },
  })
}

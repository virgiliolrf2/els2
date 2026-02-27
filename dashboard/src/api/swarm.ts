import { useQuery, useMutation } from '@tanstack/react-query'
import { useAuthStore } from '@/store/auth'

const BASE = '/api'

async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  const token = useAuthStore.getState().token
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    ...(options.headers as Record<string, string>),
  }
  if (token) headers['X-API-Key'] = token
  const res = await fetch(`${BASE}${path}`, { ...options, headers })
  if (!res.ok) throw new Error(`API error: ${res.status}`)
  return res.json()
}

// --- Types ---

export interface Expert {
  expert_id: string
  domain: string
  base_model: string
  model_registry_id: string
  quality_score: number
  specialization_score: number
  status: string
  version: number
  training_hours_total: number
  assigned_workers: string[]
  last_trained: number
  created_at: number
  query_count: number
}

export interface SwarmStats {
  total_experts: number
  status_breakdown: Record<string, number>
  domains: string[]
  total_queries: number
  avg_quality: number
  router: {
    total_routings: number
    domains_tracked: number
    cascade_enabled: boolean
  }
  continuous_learning?: {
    total_retrains: number
    accepted_retrains: number
    acceptance_rate: number
  }
}

export interface RoutingResult {
  experts: string[]
  confidences: number[]
  strategy: string
  routing_time_ms?: number
}

// --- Hooks ---

export function useExperts(domain?: string, status?: string) {
  const params = new URLSearchParams()
  if (domain) params.set('domain', domain)
  if (status) params.set('status', status)
  const qs = params.toString()

  return useQuery({
    queryKey: ['swarm', 'experts', domain, status],
    queryFn: () => request<{ experts: Expert[]; total: number }>(
      `/swarm/experts${qs ? `?${qs}` : ''}`
    ),
    staleTime: 15_000,
  })
}

export function useExpert(expertId: string) {
  return useQuery({
    queryKey: ['swarm', 'expert', expertId],
    queryFn: () => request<Expert>(`/swarm/experts/${expertId}`),
    enabled: !!expertId,
  })
}

export function useCreateExpert() {
  return useMutation({
    mutationFn: (data: { domain: string; base_model?: string }) =>
      request<Expert>('/swarm/experts', {
        method: 'POST',
        body: JSON.stringify(data),
      }),
  })
}

export function useQuerySwarm() {
  return useMutation({
    mutationFn: (data: { prompt: string; domain?: string; cascade?: boolean }) =>
      request<RoutingResult>('/swarm/query', {
        method: 'POST',
        body: JSON.stringify(data),
      }),
  })
}

export function useSwarmStats() {
  return useQuery({
    queryKey: ['swarm', 'stats'],
    queryFn: () => request<SwarmStats>('/swarm/stats'),
    staleTime: 15_000,
  })
}

export function useSwarmDemand() {
  return useQuery({
    queryKey: ['swarm', 'demand'],
    queryFn: () => request<{
      unserved_domains: { domain: string; request_count: number }[]
      high_demand: { domain: string; request_count: number }[]
      underutilized: Expert[]
      stale_experts: { expert_id: string; domain: string; hours_since_train: number }[]
    }>('/swarm/demand'),
    staleTime: 30_000,
  })
}

export function useSubmitFeedback() {
  return useMutation({
    mutationFn: (data: { expert_id: string; domain: string; score: number }) =>
      request<{ status: string }>('/swarm/feedback', {
        method: 'POST',
        body: JSON.stringify(data),
      }),
  })
}

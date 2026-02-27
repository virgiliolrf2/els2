import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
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

export interface SkillVector {
  vector_id: string
  source_job_id: string
  source_model: string
  domain_tags: string[]
  quality_score: number
  usage_count: number
  description: string
  owner_wallet_id: string
  is_public: boolean
  similarity_score?: number
}

export interface KnowledgeBankStats {
  total_vectors: number
  unique_domains: number
  domain_tags: string[]
  supported_models: string[]
  total_usage: number
  avg_quality: number
}

// --- Hooks ---

export function useKnowledgeSearch(tags?: string[], baseModel?: string) {
  return useMutation({
    mutationFn: (params: { tags?: string[]; base_model?: string; top_k?: number }) =>
      request<{ results: SkillVector[]; total: number }>('/knowledge/search', {
        method: 'POST',
        body: JSON.stringify(params),
      }),
  })
}

export function useSkillVectors(baseModel?: string, domain?: string) {
  const params = new URLSearchParams()
  if (baseModel) params.set('base_model', baseModel)
  if (domain) params.set('domain', domain)
  const qs = params.toString()

  return useQuery({
    queryKey: ['knowledge', 'vectors', baseModel, domain],
    queryFn: () => request<{ vectors: SkillVector[]; total: number }>(
      `/knowledge/vectors${qs ? `?${qs}` : ''}`
    ),
    staleTime: 30_000,
  })
}

export function useSkillVector(vectorId: string) {
  return useQuery({
    queryKey: ['knowledge', 'vector', vectorId],
    queryFn: () => request<SkillVector>(`/knowledge/vectors/${vectorId}`),
    enabled: !!vectorId,
  })
}

export function useKnowledgeBankStats() {
  return useQuery({
    queryKey: ['knowledge', 'stats'],
    queryFn: () => request<KnowledgeBankStats>('/knowledge/stats'),
    staleTime: 60_000,
  })
}

export function useSkillMarketplace(domain?: string, sort?: string) {
  const params = new URLSearchParams()
  if (domain) params.set('domain', domain)
  if (sort) params.set('sort', sort)
  const qs = params.toString()

  return useQuery({
    queryKey: ['knowledge', 'marketplace', domain, sort],
    queryFn: () => request<{ marketplace: SkillVector[]; total: number }>(
      `/knowledge/marketplace${qs ? `?${qs}` : ''}`
    ),
    staleTime: 30_000,
  })
}

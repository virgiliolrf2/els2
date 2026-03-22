import { useQuery } from '@tanstack/react-query'
import { api } from './client'

// ── Types ────────────────────────────────────────────────────────────

export interface PricingTier {
  key: string
  label: string
  max_params_b: number | null
  input: number
  output: number
  cached_input: number
  examples: string
}

export interface VolumeDiscount {
  threshold_tokens: number
  discount: number
  label: string
}

export interface PricingInfo {
  tiers: PricingTier[]
  volume_discounts: VolumeDiscount[]
  worker_share: number
  currency: string
  unit: string
}

export interface CatalogModel {
  id: string
  tier: string
  tier_label: string
  input_price: number
  output_price: number
  cached_price: number
  workers: number
  status: string
  model_size_params: number
  quantization: string
  created_at: number
  owned_by: string
}

export interface UsageDailyPoint {
  day: string
  requests: number
  prompt_tokens: number
  completion_tokens: number
  cost: number
  avg_latency: number
  cache_hits: number
}

export interface ModelUsage {
  model_id: string
  requests: number
  tokens: number
  cost: number
  avg_latency: number
}

export interface UsageAnalytics {
  period_days: number
  total_requests: number
  total_tokens: number
  total_cost: number
  avg_latency: number
  cache_hit_rate: number
  by_model: ModelUsage[]
}

export interface ApiOverview {
  total_spend_30d: number
  total_tokens_30d: number
  total_requests_30d: number
  avg_latency: number
  requests_today: number
  active_models: number
  cache_hit_rate: number
  rate_limit: { plan: string; limit_per_minute: number }
  mesh_healthy: boolean
}

// ── Hooks ────────────────────────────────────────────────────────────

export function usePricing() {
  return useQuery({
    queryKey: ['inference-pricing'],
    queryFn: () => api.get<PricingInfo>('/inference/pricing'),
    staleTime: 5 * 60 * 1000,
  })
}

export function useModelCatalog() {
  return useQuery({
    queryKey: ['inference-catalog'],
    queryFn: async () => {
      const res = await api.get<{ models: CatalogModel[] }>('/inference/models/catalog')
      return res.models ?? []
    },
    refetchInterval: 30_000,
  })
}

export function useUsageDaily(days = 30) {
  return useQuery({
    queryKey: ['inference-usage-daily', days],
    queryFn: async () => {
      const res = await api.get<{ data: UsageDailyPoint[] }>(`/inference/usage/daily?days=${days}`)
      return res.data ?? []
    },
  })
}

export function useUsageAnalytics(periodDays = 30) {
  return useQuery({
    queryKey: ['inference-analytics', periodDays],
    queryFn: () => api.get<UsageAnalytics>(`/inference/usage/analytics?period=${periodDays}`),
  })
}

export function useApiOverview() {
  return useQuery({
    queryKey: ['inference-overview'],
    queryFn: () => api.get<ApiOverview>('/inference/api-overview'),
    refetchInterval: 30_000,
  })
}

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

export interface EnergyStats {
  workers_reporting: number
  avg_cost_gpu_hour: number
  min_cost_gpu_hour: number
  max_cost_gpu_hour: number
  avg_renewable_fraction: number
  avg_carbon_intensity: number
  cheapest_region: string
  greenest_workers: string[]
  region_breakdown: Record<string, number>
}

export interface EnergyCostEstimate {
  estimated_cost: number
  avg_cost_per_gpu_hour: number
  workers_selected: number
  energy_preference: string
}

export interface WorkerEnergyRanking {
  worker_id: string
  effective_cost_gpu_hr: number
}

// --- Hooks ---

export function useEnergyMap() {
  return useQuery({
    queryKey: ['energy', 'map'],
    queryFn: () => request<EnergyStats>('/energy/map'),
    staleTime: 30_000,
  })
}

export function useEnergyStats() {
  return useQuery({
    queryKey: ['energy', 'stats'],
    queryFn: () => request<EnergyStats>('/energy/stats'),
    staleTime: 30_000,
  })
}

export function useEstimateEnergyCost() {
  return useMutation({
    mutationFn: (data: { gpu_hours: number; energy_preference?: string }) =>
      request<EnergyCostEstimate>('/energy/estimate', {
        method: 'POST',
        body: JSON.stringify(data),
      }),
  })
}

export function useEnergyRankings(preferGreen: boolean = false) {
  return useQuery({
    queryKey: ['energy', 'rankings', preferGreen],
    queryFn: () => request<{ rankings: WorkerEnergyRanking[] }>(
      `/energy/rankings?green=${preferGreen}`
    ),
    staleTime: 30_000,
  })
}

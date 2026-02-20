import { useQuery, useMutation } from '@tanstack/react-query'
import { api } from './client'

interface Account {
  email: string
  wallet_id: string
  balance: number
  plan: string
  subscription_type: string
}

interface LoginPayload {
  email: string
  password: string
}

interface LoginResponse {
  api_key: string
  wallet_id: string
  email: string
  balance: number
  plan: string
}

export function useAccount() {
  return useQuery({
    queryKey: ['account'],
    queryFn: () => api.get<Account>('/v1/account'),
  })
}

export function useLogin() {
  return useMutation({
    mutationFn: (data: LoginPayload) => api.post<LoginResponse>('/client/login', data),
  })
}

export function useBuyCredits() {
  return useMutation({
    mutationFn: (data: { amount: number }) => api.post('/client/billing/credits', data),
  })
}

interface NetworkStats {
  network_capacity: string
  nodes_online: number
  jobs_completed: number
}

export function useNetworkStats() {
  return useQuery({
    queryKey: ['network-stats'],
    queryFn: () => api.get<NetworkStats>('/public/stats'),
    refetchInterval: 30_000,
  })
}

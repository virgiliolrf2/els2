import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { api } from './client'

export interface PaymentMethod {
  has_card: boolean
  brand: string
  last4: string
  exp_month: number
  exp_year: number
}

export interface Subscription {
  id: number
  plan_id: number
  stripe_customer_id: string | null
  stripe_subscription_id: string | null
  status: string
  gpu_hours_used: number
  gpu_hours_included: number
  current_period_start: number
  current_period_end: number
  created_at: string
  cancelled_at: string | null
}

export interface Transaction {
  id: number
  type: string
  amount: number
  description: string
  status: string
  created_at: number
}

export interface BillingOverview {
  balance: number
  plan: string
  subscription: Subscription | null
  plan_details: { name: string; gpu_hours_included: number; price_monthly: number } | null
  gpu_hours_used: number
  gpu_hours_included: number
  extra_hours: number
  extra_cost: number
  extra_rate: number
  transactions: Transaction[]
  spending_limit: number | null
  payment_method: PaymentMethod
  stripe_publishable_key: string
}

export function useBillingOverview() {
  return useQuery({
    queryKey: ['billing-overview'],
    queryFn: () => api.get<BillingOverview>('/client/billing/overview'),
    refetchInterval: 30_000,
  })
}

export function useSetupIntent() {
  return useMutation({
    mutationFn: () =>
      api.post<{ client_secret: string; customer_id: string }>('/client/billing/setup-intent'),
  })
}

export function useSavePaymentMethod() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (data: { payment_method_id: string }) =>
      api.post<{ success: boolean; card: PaymentMethod }>('/client/billing/save-payment-method', data),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['billing-overview'] })
    },
  })
}

export function useDeletePaymentMethod() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: () => api.delete<{ success: boolean }>('/client/billing/payment-method'),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['billing-overview'] })
    },
  })
}

export function useChargeCredits() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (data: { amount: number }) =>
      api.post<{ success: boolean; balance: number }>('/client/billing/charge', data),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['billing-overview'] })
      qc.invalidateQueries({ queryKey: ['account'] })
    },
  })
}

export function useSubscribe() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (data: { plan_id: string }) =>
      api.post<{ success: boolean; plan: string }>('/client/billing/subscribe', data),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['billing-overview'] })
      qc.invalidateQueries({ queryKey: ['account'] })
    },
  })
}

export function useCancelSubscription() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: () => api.post<{ success: boolean }>('/client/billing/cancel'),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['billing-overview'] })
      qc.invalidateQueries({ queryKey: ['account'] })
    },
  })
}

export function useSetSpendingLimit() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (data: { limit: number | null }) =>
      api.post<{ success: boolean; limit: number | null }>('/client/billing/spending-limit', data),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['billing-overview'] })
    },
  })
}

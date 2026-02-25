import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { api } from './client'

export interface FairnessReport {
  id: number
  model_id: number
  model_name?: string
  report_data: {
    demographic_parity?: number
    disparate_impact?: number
    equal_opportunity_difference?: number
    equalized_odds?: number
    statistical_parity_difference?: number
    theil_index?: number
    overall_accuracy?: number
    group_accuracies?: { unprotected: number; protected: number }
    group_positive_rates?: { unprotected: number; protected: number }
    group_true_positive_rates?: { unprotected: number; protected: number }
    group_false_positive_rates?: { unprotected: number; protected: number }
    group_sizes?: { unprotected: number; protected: number }
    total_samples?: number
    passes_four_fifths_rule?: boolean
    passes_demographic_parity?: boolean
    passes_equalized_odds?: boolean
    computed_at?: number
    error?: string
  }
  feature_importance: Record<string, number>
  created_at: number
}

export interface ModelCard {
  model_name: string
  version: number
  description: string
  stage: string
  training_config: Record<string, unknown>
  performance_metrics: Record<string, unknown>
  tags: string[]
  fairness_evaluation: FairnessReport['report_data'] | null
  feature_importance: Record<string, number>
  ethical_considerations: string[]
  limitations: string[]
  generated_at: number
}

export function useFairnessReports(modelId?: number) {
  return useQuery({
    queryKey: ['fairness-reports', modelId],
    queryFn: async () => {
      const path = modelId ? `/client/fairness?model_id=${modelId}` : '/client/fairness'
      const res = await api.get<FairnessReport[] | { reports: FairnessReport[] }>(path)
      return Array.isArray(res) ? res : res?.reports ?? []
    },
  })
}

export function useFairnessReport(id: number) {
  return useQuery({
    queryKey: ['fairness-report', id],
    queryFn: () => api.get<FairnessReport>(`/client/fairness/${id}`),
    enabled: !!id,
  })
}

export function useCreateFairnessReport() {
  const qc = useQueryClient()
  return useMutation<
    { id: number; success: boolean },
    Error,
    { model_id: number }
  >({
    mutationFn: (data) => api.post('/client/fairness', data),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['fairness-reports'] }) },
  })
}

export function useModelCard(reportId: number) {
  return useQuery({
    queryKey: ['model-card', reportId],
    queryFn: () => api.get<ModelCard>(`/client/fairness/${reportId}/model-card`),
    enabled: !!reportId,
  })
}

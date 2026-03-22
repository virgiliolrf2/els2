import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { api as client } from './client'

// ── Types ────────────────────────────────────────────────────────────

export interface PIIScanReport {
  total_rows: number
  rows_with_pii: number
  pii_by_type: Record<string, number>
  risk_level: 'none' | 'low' | 'medium' | 'high' | 'critical'
  sample_findings: Array<{ row: number; type: string; value: string }>
  scan_duration_seconds: number
}

export interface ProvenanceEvent {
  id: number
  event_type: string
  dataset_id: string
  job_id: string | null
  worker_id: string | null
  wallet_id: string
  timestamp: number
  details: string | null
  data_hash: string | null
  chain_hash: string | null
}

export interface RetentionPolicy {
  dataset_id: string
  retention_days: number
  require_deletion_proof: boolean
  auto_expire: boolean
}

export interface ComplianceSummary {
  datasets_with_pii_scan: number
  datasets_without_pii_scan: number
  active_retention_policies: number
  deletion_proofs_verified: number
  deletion_proofs_pending: number
  privacy_levels_used: Record<string, number>
  compliance_score: number
}

export interface SynthesisReport {
  method: string
  input_rows: number
  output_rows: number
  columns: string[]
  column_types: Record<string, string>
  privacy_epsilon: number | null
  duration_seconds: number
}

// ── Hooks ────────────────────────────────────────────────────────────

export function usePIIScan(filename: string) {
  return useQuery({
    queryKey: ['pii-report', filename],
    queryFn: () => client.get<PIIScanReport>(`/v1/datasets/${filename}/pii-report`),
    enabled: !!filename,
    retry: false,
  })
}

export function useRunPIIScan() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (filename: string) =>
      client.post<PIIScanReport>(`/v1/datasets/${filename}/pii-scan`, {}),
    onSuccess: (_, filename) => {
      qc.invalidateQueries({ queryKey: ['pii-report', filename] })
    },
  })
}

export function useRedactDataset() {
  return useMutation({
    mutationFn: ({ filename, method, salt }: {
      filename: string; method?: string; salt?: string
    }) =>
      client.post<{ original: string; redacted: string; method: string }>(
        `/v1/datasets/${filename}/redact`, { method, salt }
      ),
  })
}

export function useSynthesizeDataset() {
  return useMutation({
    mutationFn: ({ filename, method, num_rows, epsilon }: {
      filename: string; method?: string; num_rows?: number; epsilon?: number
    }) =>
      client.post<SynthesisReport>(
        `/v1/datasets/${filename}/synthesize`, { method, num_rows, epsilon }
      ),
  })
}

export function useProvenance(filename: string) {
  return useQuery({
    queryKey: ['provenance', filename],
    queryFn: () => client.get<{ dataset_id: string; events: ProvenanceEvent[] }>(
      `/v1/datasets/${filename}/provenance`
    ),
    enabled: !!filename,
  })
}

export function useRetentionPolicy(filename: string) {
  return useQuery({
    queryKey: ['retention', filename],
    queryFn: () => client.get<RetentionPolicy>(`/v1/datasets/${filename}/retention`),
    enabled: !!filename,
    retry: false,
  })
}

export function useSetRetentionPolicy() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ filename, policy }: { filename: string; policy: Partial<RetentionPolicy> }) =>
      client.post(`/v1/datasets/${filename}/retention`, policy),
    onSuccess: (_, { filename }) => {
      qc.invalidateQueries({ queryKey: ['retention', filename] })
    },
  })
}

export function usePrivacySummary() {
  return useQuery({
    queryKey: ['privacy-summary'],
    queryFn: () => client.get<ComplianceSummary>('/v1/privacy/summary'),
  })
}

export function useGDPRReport() {
  return useQuery({
    queryKey: ['compliance', 'gdpr'],
    queryFn: () => client.get('/v1/compliance/gdpr-report'),
    enabled: false, // manual trigger
  })
}

export function useDSAR() {
  return useQuery({
    queryKey: ['compliance', 'dsar'],
    queryFn: () => client.get('/v1/compliance/dsar'),
    enabled: false,
  })
}

export function useDPIA(jobId: string) {
  return useQuery({
    queryKey: ['compliance', 'dpia', jobId],
    queryFn: () => client.get(`/v1/compliance/dpia/${jobId}`),
    enabled: !!jobId,
  })
}

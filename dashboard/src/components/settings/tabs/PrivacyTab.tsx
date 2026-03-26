import { useState } from 'react'
import { Shield, AlertTriangle, Search, FileCheck, Lock, Globe, Fingerprint, Database, Download, Loader2 } from 'lucide-react'
import Button from '@/components/ui/Button'
import { useTranslation } from '@/i18n/translations'
import { usePrivacySummary, useGDPRReport, useDSAR, useDPIA } from '@/api/privacy'
import { useJobs } from '@/api/jobs'

function StatCard({ icon: Icon, label, value, color = 'brand' }: {
  icon: typeof Shield; label: string; value: string | number; color?: string
}) {
  const colorMap: Record<string, string> = {
    brand: 'text-brand-500 bg-brand-500/10',
    green: 'text-emerald-500 bg-emerald-500/10',
    yellow: 'text-amber-500 bg-amber-500/10',
    red: 'text-red-500 bg-red-500/10',
    blue: 'text-cyan-500 bg-cyan-500/10',
  }
  return (
    <div className="flex items-center gap-3 p-4 bg-white/[0.03] rounded-xl border border-white/[0.06]">
      <div className={`p-2 rounded-lg ${colorMap[color] || colorMap.brand}`}>
        <Icon className="w-4 h-4" />
      </div>
      <div>
        <p className="text-lg font-semibold text-white">{value}</p>
        <p className="text-xs text-gray-400">{label}</p>
      </div>
    </div>
  )
}

function downloadJSON(data: unknown, filename: string) {
  const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  document.body.appendChild(a)
  a.click()
  document.body.removeChild(a)
  URL.revokeObjectURL(url)
}

export default function PrivacyTab() {
  const t = useTranslation()
  const { data: summary } = usePrivacySummary()
  const { data: gdprData, refetch: refetchGDPR, isFetching: isGDPRLoading } = useGDPRReport()
  const { data: dsarData, refetch: refetchDSAR, isFetching: isDSARLoading } = useDSAR()
  const { data: jobs } = useJobs()
  const [dpiaJobId, setDpiaJobId] = useState('')
  const latestJobId = jobs?.[0]?.job_id ?? ''
  const dpiaTarget = dpiaJobId || latestJobId
  const { data: dpiaData, refetch: refetchDPIA, isFetching: isDPIALoading } = useDPIA(dpiaTarget)

  const handleGDPR = async () => {
    const result = await refetchGDPR()
    if (result.data) downloadJSON(result.data, `gdpr-report-${new Date().toISOString().slice(0, 10)}.json`)
  }
  const handleDSAR = async () => {
    const result = await refetchDSAR()
    if (result.data) downloadJSON(result.data, `dsar-export-${new Date().toISOString().slice(0, 10)}.json`)
  }
  const handleDPIA = async () => {
    if (!dpiaTarget) return
    const result = await refetchDPIA()
    if (result.data) downloadJSON(result.data, `dpia-${dpiaTarget}-${new Date().toISOString().slice(0, 10)}.json`)
  }

  const score = summary?.compliance_score ?? 0

  return (
    <div className="space-y-8">
      {/* Compliance Score */}
      <section>
        <h3 className="text-base font-semibold text-white mb-1">
          {t.privacy.complianceScore}
        </h3>
        <p className="text-sm text-gray-400 mb-4">
          {t.privacy.complianceScoreDesc}
        </p>

        <div className="flex items-center gap-4 p-5 bg-white/[0.03] rounded-xl border border-white/[0.06]">
          <div className="relative w-16 h-16">
            <svg className="w-16 h-16 -rotate-90" viewBox="0 0 36 36">
              <path className="text-white/10" stroke="currentColor" strokeWidth="3" fill="none"
                d="M18 2.0845a15.9155 15.9155 0 0 1 0 31.831a15.9155 15.9155 0 0 1 0-31.831" />
              <path className={score >= 70 ? 'text-emerald-500' : score >= 40 ? 'text-amber-500' : 'text-red-500'}
                stroke="currentColor" strokeWidth="3" fill="none" strokeLinecap="round"
                strokeDasharray={`${score}, 100`}
                d="M18 2.0845a15.9155 15.9155 0 0 1 0 31.831a15.9155 15.9155 0 0 1 0-31.831" />
            </svg>
            <span className="absolute inset-0 flex items-center justify-center text-sm font-bold text-white">
              {score}
            </span>
          </div>
          <div>
            <p className="text-sm font-medium text-white">
              {score >= 70 ? 'Good' : score >= 40 ? 'Fair' : 'Needs improvement'}
            </p>
            <p className="text-xs text-gray-400 mt-0.5">
              {t.privacy.complianceScoreDesc}
            </p>
          </div>
        </div>
      </section>

      {/* Stats Grid */}
      <section>
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
          <StatCard icon={Search} label={t.privacy.datasetsScanned}
            value={summary?.datasets_with_pii_scan ?? 0} color="green" />
          <StatCard icon={AlertTriangle} label={t.privacy.datasetsNotScanned}
            value={summary?.datasets_without_pii_scan ?? 0} color="yellow" />
          <StatCard icon={Database} label={t.privacy.retentionPolicies}
            value={summary?.active_retention_policies ?? 0} color="blue" />
          <StatCard icon={FileCheck} label={t.privacy.deletionProofs}
            value={summary?.deletion_proofs_verified ?? 0} color="green" />
        </div>
      </section>

      {/* PII Detection */}
      <section>
        <h3 className="text-base font-semibold text-white mb-1">
          {t.privacy.piiDetection}
        </h3>
        <p className="text-sm text-gray-400 mb-4">
          {t.privacy.piiDetectionDesc}
        </p>
        <div className="flex items-start gap-3 p-4 bg-white/[0.03] rounded-xl border border-white/[0.06]">
          <Fingerprint className="w-5 h-5 text-brand-500 mt-0.5 shrink-0" />
          <div>
            <p className="text-sm font-medium text-white">{t.privacy.piiDetection}</p>
            <p className="text-sm text-gray-400 mt-1">
              {t.privacy.piiDetectionDesc}
            </p>
            <ul className="text-xs text-gray-400 mt-2 space-y-1 list-disc list-inside">
              <li>Email, CPF/CNPJ, phone numbers, credit cards</li>
              <li>IP addresses, dates of birth, passport numbers</li>
              <li>Named entities (PERSON, ORG) via NER model</li>
            </ul>
          </div>
        </div>
      </section>

      {/* Encryption & Privacy Levels */}
      <section>
        <h3 className="text-base font-semibold text-white mb-1">
          {t.privacy.privacyLevels}
        </h3>
        <div className="space-y-3">
          {[
            { level: t.privacy.standard, desc: 'E2E encryption, sandbox isolation', color: 'bg-white/[0.06] text-gray-300' },
            { level: t.privacy.high, desc: 'PII redaction + tokenization + differential privacy (ε=8)', color: 'bg-amber-500/10 text-amber-300' },
            { level: t.privacy.maximum, desc: 'PII hashing + tokenization + DP (ε=4) + TEE-only workers + secure aggregation', color: 'bg-red-500/10 text-red-300' },
          ].map(({ level, desc, color }) => (
            <div key={level} className={`flex items-start gap-3 p-3 rounded-xl ${color}`}>
              <Lock className="w-4 h-4 mt-0.5 shrink-0" />
              <div>
                <p className="text-sm font-medium">{level}</p>
                <p className="text-xs mt-0.5 opacity-80">{desc}</p>
              </div>
            </div>
          ))}
        </div>
      </section>

      {/* Advanced Features */}
      <section>
        <h3 className="text-base font-semibold text-white mb-1">
          {t.privacy.federatedLearning}
        </h3>
        <div className="space-y-3">
          <div className="flex items-start gap-3 p-4 bg-white/[0.03] rounded-xl border border-white/[0.06]">
            <Globe className="w-5 h-5 text-cyan-500 mt-0.5 shrink-0" />
            <div>
              <p className="text-sm font-medium text-white">{t.privacy.federatedLearning}</p>
              <p className="text-sm text-gray-400 mt-1">
                {t.privacy.federatedLearningDesc}
              </p>
            </div>
          </div>

          <div className="flex items-start gap-3 p-4 bg-white/[0.03] rounded-xl border border-white/[0.06]">
            <Database className="w-5 h-5 text-brand-500 mt-0.5 shrink-0" />
            <div>
              <p className="text-sm font-medium text-white">{t.privacy.syntheticData}</p>
              <p className="text-sm text-gray-400 mt-1">
                {t.privacy.syntheticDataDesc}
              </p>
            </div>
          </div>
        </div>
      </section>

      {/* Compliance Reports */}
      <section>
        <h3 className="text-base font-semibold text-white mb-1">
          {t.privacy.gdprReport}
        </h3>
        <p className="text-sm text-gray-400 mb-4">
          Download GDPR Article 30 records, DSAR exports, and DPIA assessments.
        </p>
        <div className="flex flex-wrap gap-3">
          <Button variant="secondary" size="sm" onClick={handleGDPR} disabled={isGDPRLoading}>
            {isGDPRLoading
              ? <Loader2 className="w-4 h-4 mr-1.5 animate-spin" />
              : <Download className="w-4 h-4 mr-1.5" />}
            {t.privacy.gdprReport}
          </Button>
          <Button variant="secondary" size="sm" onClick={handleDSAR} disabled={isDSARLoading}>
            {isDSARLoading
              ? <Loader2 className="w-4 h-4 mr-1.5 animate-spin" />
              : <Download className="w-4 h-4 mr-1.5" />}
            {t.privacy.dsarReport}
          </Button>
          <div className="flex items-center gap-2">
            {jobs && jobs.length > 0 && (
              <select
                value={dpiaJobId}
                onChange={e => setDpiaJobId(e.target.value)}
                className="h-8 text-xs bg-white/[0.06] border border-white/[0.1] rounded-lg px-2 text-gray-300"
              >
                <option value="">Latest job</option>
                {jobs.slice(0, 20).map((j: { job_id: string; model?: string; status?: string }) => (
                  <option key={j.job_id} value={j.job_id}>
                    {j.job_id.slice(0, 8)}… ({j.model ?? 'unknown'})
                  </option>
                ))}
              </select>
            )}
            <Button variant="secondary" size="sm" onClick={handleDPIA} disabled={isDPIALoading || !dpiaTarget}>
              {isDPIALoading
                ? <Loader2 className="w-4 h-4 mr-1.5 animate-spin" />
                : <Download className="w-4 h-4 mr-1.5" />}
              {t.privacy.dpiaReport}
            </Button>
          </div>
        </div>
      </section>

      {/* Encryption Info */}
      <section>
        <div className="flex items-start gap-3 p-4 bg-white/[0.03] rounded-xl border border-white/[0.06]">
          <Shield className="w-5 h-5 text-brand-500 mt-0.5 shrink-0" />
          <div>
            <p className="text-sm font-medium text-white">{t.privacy.encryption}</p>
            <p className="text-sm text-gray-400 mt-1">
              {t.privacy.encryptionDesc}
            </p>
          </div>
        </div>
      </section>

      {/* Delete Account */}
      <section>
        <h3 className="text-base font-semibold text-white mb-1">{t.privacy.dangerZone}</h3>
        <p className="text-sm text-gray-400 mb-4">{t.privacy.dangerZoneDesc}</p>

        <div className="flex items-start gap-3 p-4 bg-red-500/10 rounded-xl border border-red-900/30">
          <AlertTriangle className="w-5 h-5 text-red-500 mt-0.5 shrink-0" />
          <div className="flex-1">
            <p className="text-sm font-medium text-red-300">{t.privacy.deleteAccount}</p>
            <p className="text-sm text-red-400 mt-1">
              {t.privacy.deleteAccountDesc}
            </p>
            <Button variant="danger" size="sm" className="mt-3" disabled>
              {t.privacy.deleteAccountBtn}
            </Button>
          </div>
        </div>
      </section>
    </div>
  )
}

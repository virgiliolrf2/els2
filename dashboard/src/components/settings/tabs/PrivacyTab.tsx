import { Shield, AlertTriangle, Search, FileCheck, Lock, Globe, Fingerprint, Database, Download } from 'lucide-react'
import Button from '@/components/ui/Button'
import { useTranslation } from '@/i18n/translations'
import { usePrivacySummary } from '@/api/privacy'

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
    <div className="flex items-center gap-3 p-4 bg-gray-50 dark:bg-surface-1 rounded-xl border border-gray-100 dark:border-surface-2">
      <div className={`p-2 rounded-lg ${colorMap[color] || colorMap.brand}`}>
        <Icon className="w-4 h-4" />
      </div>
      <div>
        <p className="text-lg font-semibold text-gray-900 dark:text-white">{value}</p>
        <p className="text-xs text-gray-500 dark:text-gray-400">{label}</p>
      </div>
    </div>
  )
}

export default function PrivacyTab() {
  const t = useTranslation()
  const { data: summary } = usePrivacySummary()

  const score = summary?.compliance_score ?? 0

  return (
    <div className="space-y-8">
      {/* Compliance Score */}
      <section>
        <h3 className="text-base font-semibold text-gray-900 dark:text-white mb-1">
          {t.privacy.complianceScore}
        </h3>
        <p className="text-sm text-gray-500 dark:text-gray-400 mb-4">
          {t.privacy.complianceScoreDesc}
        </p>

        <div className="flex items-center gap-4 p-5 bg-gray-50 dark:bg-surface-1 rounded-xl border border-gray-100 dark:border-surface-2">
          <div className="relative w-16 h-16">
            <svg className="w-16 h-16 -rotate-90" viewBox="0 0 36 36">
              <path className="text-gray-200 dark:text-surface-3" stroke="currentColor" strokeWidth="3" fill="none"
                d="M18 2.0845a15.9155 15.9155 0 0 1 0 31.831a15.9155 15.9155 0 0 1 0-31.831" />
              <path className={score >= 70 ? 'text-emerald-500' : score >= 40 ? 'text-amber-500' : 'text-red-500'}
                stroke="currentColor" strokeWidth="3" fill="none" strokeLinecap="round"
                strokeDasharray={`${score}, 100`}
                d="M18 2.0845a15.9155 15.9155 0 0 1 0 31.831a15.9155 15.9155 0 0 1 0-31.831" />
            </svg>
            <span className="absolute inset-0 flex items-center justify-center text-sm font-bold text-gray-900 dark:text-white">
              {score}
            </span>
          </div>
          <div>
            <p className="text-sm font-medium text-gray-900 dark:text-white">
              {score >= 70 ? 'Good' : score >= 40 ? 'Fair' : 'Needs improvement'}
            </p>
            <p className="text-xs text-gray-500 dark:text-gray-400 mt-0.5">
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
        <h3 className="text-base font-semibold text-gray-900 dark:text-white mb-1">
          {t.privacy.piiDetection}
        </h3>
        <p className="text-sm text-gray-500 dark:text-gray-400 mb-4">
          {t.privacy.piiDetectionDesc}
        </p>
        <div className="flex items-start gap-3 p-4 bg-gray-50 dark:bg-surface-1 rounded-xl border border-gray-100 dark:border-surface-2">
          <Fingerprint className="w-5 h-5 text-brand-500 mt-0.5 shrink-0" />
          <div>
            <p className="text-sm font-medium text-gray-900 dark:text-white">{t.privacy.piiDetection}</p>
            <p className="text-sm text-gray-500 dark:text-gray-400 mt-1">
              {t.privacy.piiDetectionDesc}
            </p>
            <ul className="text-xs text-gray-500 dark:text-gray-400 mt-2 space-y-1 list-disc list-inside">
              <li>Email, CPF/CNPJ, phone numbers, credit cards</li>
              <li>IP addresses, dates of birth, passport numbers</li>
              <li>Named entities (PERSON, ORG) via NER model</li>
            </ul>
          </div>
        </div>
      </section>

      {/* Encryption & Privacy Levels */}
      <section>
        <h3 className="text-base font-semibold text-gray-900 dark:text-white mb-1">
          {t.privacy.privacyLevels}
        </h3>
        <div className="space-y-3">
          {[
            { level: t.privacy.standard, desc: 'E2E encryption, sandbox isolation', color: 'bg-gray-100 dark:bg-surface-2 text-gray-700 dark:text-gray-300' },
            { level: t.privacy.high, desc: 'PII redaction + tokenization + differential privacy (ε=8)', color: 'bg-amber-50 dark:bg-amber-900/20 text-amber-800 dark:text-amber-300' },
            { level: t.privacy.maximum, desc: 'PII hashing + tokenization + DP (ε=4) + TEE-only workers + secure aggregation', color: 'bg-red-50 dark:bg-red-900/20 text-red-800 dark:text-red-300' },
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
        <h3 className="text-base font-semibold text-gray-900 dark:text-white mb-1">
          {t.privacy.federatedLearning}
        </h3>
        <div className="space-y-3">
          <div className="flex items-start gap-3 p-4 bg-gray-50 dark:bg-surface-1 rounded-xl border border-gray-100 dark:border-surface-2">
            <Globe className="w-5 h-5 text-cyan-500 mt-0.5 shrink-0" />
            <div>
              <p className="text-sm font-medium text-gray-900 dark:text-white">{t.privacy.federatedLearning}</p>
              <p className="text-sm text-gray-500 dark:text-gray-400 mt-1">
                {t.privacy.federatedLearningDesc}
              </p>
            </div>
          </div>

          <div className="flex items-start gap-3 p-4 bg-gray-50 dark:bg-surface-1 rounded-xl border border-gray-100 dark:border-surface-2">
            <Database className="w-5 h-5 text-brand-500 mt-0.5 shrink-0" />
            <div>
              <p className="text-sm font-medium text-gray-900 dark:text-white">{t.privacy.syntheticData}</p>
              <p className="text-sm text-gray-500 dark:text-gray-400 mt-1">
                {t.privacy.syntheticDataDesc}
              </p>
            </div>
          </div>
        </div>
      </section>

      {/* Compliance Reports */}
      <section>
        <h3 className="text-base font-semibold text-gray-900 dark:text-white mb-1">
          {t.privacy.gdprReport}
        </h3>
        <div className="flex flex-wrap gap-3">
          <Button variant="secondary" size="sm">
            <Download className="w-4 h-4 mr-1.5" />
            {t.privacy.gdprReport}
          </Button>
          <Button variant="secondary" size="sm">
            <Download className="w-4 h-4 mr-1.5" />
            {t.privacy.dsarReport}
          </Button>
          <Button variant="secondary" size="sm">
            <Download className="w-4 h-4 mr-1.5" />
            {t.privacy.dpiaReport}
          </Button>
        </div>
      </section>

      {/* Encryption Info */}
      <section>
        <div className="flex items-start gap-3 p-4 bg-gray-50 dark:bg-surface-1 rounded-xl border border-gray-100 dark:border-surface-2">
          <Shield className="w-5 h-5 text-brand-500 mt-0.5 shrink-0" />
          <div>
            <p className="text-sm font-medium text-gray-900 dark:text-white">{t.privacy.encryption}</p>
            <p className="text-sm text-gray-500 dark:text-gray-400 mt-1">
              {t.privacy.encryptionDesc}
            </p>
          </div>
        </div>
      </section>

      {/* Delete Account */}
      <section>
        <h3 className="text-base font-semibold text-gray-900 dark:text-white mb-1">{t.privacy.dangerZone}</h3>
        <p className="text-sm text-gray-500 dark:text-gray-400 mb-4">{t.privacy.dangerZoneDesc}</p>

        <div className="flex items-start gap-3 p-4 bg-red-50 dark:bg-red-900/20 rounded-xl border border-red-100 dark:border-red-900/30">
          <AlertTriangle className="w-5 h-5 text-red-500 mt-0.5 shrink-0" />
          <div className="flex-1">
            <p className="text-sm font-medium text-red-900 dark:text-red-300">{t.privacy.deleteAccount}</p>
            <p className="text-sm text-red-600 dark:text-red-400 mt-1">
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

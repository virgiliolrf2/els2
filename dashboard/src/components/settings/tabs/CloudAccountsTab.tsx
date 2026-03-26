import { useState } from 'react'
import { Plus, Trash2, CheckCircle2, XCircle, Loader2, ChevronDown, ChevronUp, ExternalLink, Shield } from 'lucide-react'
import Input from '@/components/ui/Input'
import Select from '@/components/ui/Select'
import Button from '@/components/ui/Button'
import SourceIcon from '@/components/ui/SourceIcon'
import {
  useCloudAccounts,
  useCreateCloudAccount,
  useDeleteCloudAccount,
  useValidateCloudAccount,
  type CloudAccount,
} from '@/api/cloud-accounts'
import { useTranslation } from '@/i18n/translations'
import { useOAuthPopup } from '@/hooks/useOAuthPopup'

const PROVIDER_STYLE: Record<string, { iconKey: string; border: string; bg: string; dot: string }> = {
  huggingface: { iconKey: 'huggingface', border: 'border-amber-500/30', bg: 'bg-amber-500/10', dot: 'bg-amber-400' },
  s3:          { iconKey: 's3',          border: 'border-orange-500/30', bg: 'bg-orange-500/10', dot: 'bg-orange-400' },
  gcs:         { iconKey: 'gcs',         border: 'border-blue-500/30',   bg: 'bg-blue-500/10',   dot: 'bg-blue-400' },
}

const AWS_REGIONS = [
  { value: 'us-east-1', label: 'US East (N. Virginia)' },
  { value: 'us-east-2', label: 'US East (Ohio)' },
  { value: 'us-west-1', label: 'US West (N. California)' },
  { value: 'us-west-2', label: 'US West (Oregon)' },
  { value: 'eu-west-1', label: 'EU (Ireland)' },
  { value: 'eu-west-2', label: 'EU (London)' },
  { value: 'eu-central-1', label: 'EU (Frankfurt)' },
  { value: 'ap-southeast-1', label: 'Asia Pacific (Singapore)' },
  { value: 'ap-northeast-1', label: 'Asia Pacific (Tokyo)' },
  { value: 'sa-east-1', label: 'South America (São Paulo)' },
]

function AccountCard({ account, t }: { account: CloudAccount; t: ReturnType<typeof useTranslation> }) {
  const deleteAccount = useDeleteCloudAccount()
  const validateAccount = useValidateCloudAccount()
  const style = PROVIDER_STYLE[account.provider] || { iconKey: 's3', border: 'border-gray-600/50', bg: 'bg-gray-800/30', dot: 'bg-gray-400' }

  const providerLabel =
    account.provider === 'huggingface' ? t.cloudAccounts.providerHF :
    account.provider === 's3' ? t.cloudAccounts.providerS3 :
    t.cloudAccounts.providerGCS

  const metaEntries = Object.entries(account.meta || {}).filter(([k]) => k !== 'error')

  return (
    <div className={`group relative flex items-center gap-4 p-4 rounded-xl border ${style.border} ${style.bg} transition-all hover:shadow-sm`}>
      {/* Provider icon */}
      <div className="w-10 h-10 rounded-xl bg-gray-800/50 border border-gray-600/50 flex items-center justify-center shrink-0">
        <SourceIcon source={style.iconKey} className="w-5 h-5" />
      </div>

      {/* Info */}
      <div className="flex-1 min-w-0">
        <div className="flex items-center gap-2 flex-wrap">
          <p className="text-sm font-semibold text-white">{account.label}</p>
          <span className="text-[11px] font-medium text-gray-400 bg-gray-700/50 px-1.5 py-0.5 rounded-md">{providerLabel}</span>
          {account.meta?.auth_method === 'oauth' && (
            <span className="inline-flex items-center gap-1 text-[10px] font-semibold text-violet-400 bg-violet-500/10 px-1.5 py-0.5 rounded-full border border-violet-500/20">
              <Shield className="w-2.5 h-2.5" />
              OAuth
            </span>
          )}
        </div>
        <div className="flex items-center gap-3 mt-1">
          {account.status === 'active' ? (
            <span className="inline-flex items-center gap-1 text-xs text-emerald-600">
              <span className="w-1.5 h-1.5 rounded-full bg-emerald-500 animate-pulse" />
              {t.cloudAccounts.statusActive}
            </span>
          ) : (
            <span className="inline-flex items-center gap-1 text-xs text-red-600">
              <span className="w-1.5 h-1.5 rounded-full bg-red-500" />
              {t.cloudAccounts.statusInvalid}
            </span>
          )}
          {metaEntries.length > 0 && (
            <span className="text-xs text-gray-400">
              {metaEntries.map(([k, v]) => `${k}: ${v}`).join(' · ')}
            </span>
          )}
        </div>
      </div>

      {/* Actions */}
      <div className="flex items-center gap-1 shrink-0 opacity-60 group-hover:opacity-100 transition-opacity">
        <button
          onClick={() => validateAccount.mutate(account.id)}
          disabled={validateAccount.isPending}
          className="p-2 rounded-lg text-gray-400 hover:text-brand-600 hover:bg-gray-700/50 transition-colors"
          title="Re-validate"
        >
          {validateAccount.isPending ? (
            <Loader2 className="w-4 h-4 animate-spin" />
          ) : (
            <CheckCircle2 className="w-4 h-4" />
          )}
        </button>
        <button
          onClick={() => {
            if (window.confirm(t.cloudAccounts.deleteConfirm)) {
              deleteAccount.mutate(account.id)
            }
          }}
          className="p-2 rounded-lg text-gray-400 hover:text-red-500 hover:bg-red-500/10 transition-colors"
          title="Remove"
        >
          <Trash2 className="w-4 h-4" />
        </button>
      </div>
    </div>
  )
}

type Provider = 'huggingface' | 's3' | 'gcs'

function AddAccountForm({ t }: { t: ReturnType<typeof useTranslation> }) {
  const createAccount = useCreateCloudAccount()
  const { openOAuth } = useOAuthPopup()
  const [expanded, setExpanded] = useState<Provider | null>(null)

  // HF fields
  const [hfToken, setHfToken] = useState('')
  const [hfLabel, setHfLabel] = useState('')

  // S3 fields
  const [s3Key, setS3Key] = useState('')
  const [s3Secret, setS3Secret] = useState('')
  const [s3Region, setS3Region] = useState('us-east-1')
  const [s3Bucket, setS3Bucket] = useState('')
  const [s3Label, setS3Label] = useState('')

  // GCS fields
  const [gcsJson, setGcsJson] = useState('')
  const [gcsProject, setGcsProject] = useState('')
  const [gcsBucket, setGcsBucket] = useState('')
  const [gcsLabel, setGcsLabel] = useState('')

  const resetAll = () => {
    setHfToken(''); setHfLabel('')
    setS3Key(''); setS3Secret(''); setS3Region('us-east-1'); setS3Bucket(''); setS3Label('')
    setGcsJson(''); setGcsProject(''); setGcsBucket(''); setGcsLabel('')
  }

  const handleSubmitHF = () => {
    createAccount.mutate(
      { provider: 'huggingface', label: hfLabel.trim(), token: hfToken.trim() },
      { onSuccess: () => { resetAll(); setExpanded(null) } },
    )
  }

  const handleSubmitS3 = () => {
    createAccount.mutate(
      {
        provider: 's3',
        label: s3Label.trim(),
        access_key_id: s3Key.trim(),
        secret_access_key: s3Secret.trim(),
        region: s3Region,
        bucket: s3Bucket.trim(),
      },
      { onSuccess: () => { resetAll(); setExpanded(null) } },
    )
  }

  const handleSubmitGCS = () => {
    createAccount.mutate(
      {
        provider: 'gcs',
        label: gcsLabel.trim(),
        service_account_json: gcsJson.trim(),
        project_id: gcsProject.trim(),
        bucket: gcsBucket.trim(),
      },
      { onSuccess: () => { resetAll(); setExpanded(null) } },
    )
  }

  const providers: { key: Provider; label: string; iconKey: string }[] = [
    { key: 'huggingface', label: t.cloudAccounts.providerHF, iconKey: 'huggingface' },
    { key: 's3', label: t.cloudAccounts.providerS3, iconKey: 's3' },
    { key: 'gcs', label: t.cloudAccounts.providerGCS, iconKey: 'gcs' },
  ]

  return (
    <div className="space-y-4">
      {/* OAuth quick-connect — branded buttons */}
      <div className="grid grid-cols-2 gap-3">
        <button
          type="button"
          onClick={() => openOAuth('huggingface')}
          className="flex items-center gap-3 px-4 py-3 rounded-xl border-2 border-amber-500/30 bg-gradient-to-br from-amber-900/20 to-yellow-900/20 text-sm font-semibold text-amber-300 hover:border-amber-400/50 hover:shadow-md hover:shadow-amber-900/20 transition-all group"
        >
          <div className="w-8 h-8 rounded-lg bg-amber-900/30 border border-amber-500/30 flex items-center justify-center group-hover:scale-105 transition-transform">
            <SourceIcon source="huggingface" className="w-5 h-5" />
          </div>
          <div className="flex-1 text-left">
            <div className="text-sm font-semibold">{t.cloudAccounts.connectHF}</div>
            <div className="text-[11px] text-amber-400/70 font-normal">Datasets & Models</div>
          </div>
          <ExternalLink className="w-3.5 h-3.5 text-amber-400 opacity-0 group-hover:opacity-100 transition-opacity" />
        </button>

        <button
          type="button"
          onClick={() => openOAuth('google')}
          className="flex items-center gap-3 px-4 py-3 rounded-xl border-2 border-blue-500/30 bg-gradient-to-br from-blue-900/20 to-sky-900/20 text-sm font-semibold text-blue-300 hover:border-blue-400/50 hover:shadow-md hover:shadow-blue-900/20 transition-all group"
        >
          <div className="w-8 h-8 rounded-lg bg-blue-900/30 border border-blue-500/30 flex items-center justify-center group-hover:scale-105 transition-transform">
            <SourceIcon source="google" className="w-5 h-5" />
          </div>
          <div className="flex-1 text-left">
            <div className="text-sm font-semibold">{t.cloudAccounts.connectGoogle}</div>
            <div className="text-[11px] text-blue-400/70 font-normal">Cloud Storage</div>
          </div>
          <ExternalLink className="w-3.5 h-3.5 text-blue-400 opacity-0 group-hover:opacity-100 transition-opacity" />
        </button>
      </div>

      {/* Divider */}
      <div className="flex items-center gap-3 py-1">
        <div className="flex-1 h-px bg-gray-700/50" />
        <span className="text-xs font-medium text-gray-400 uppercase tracking-wider">{t.cloudAccounts.orManual}</span>
        <div className="flex-1 h-px bg-gray-700/50" />
      </div>

      {/* Manual accordion forms */}
      <div className="space-y-2">
        {providers.map(({ key, label, iconKey }) => {
          const isOpen = expanded === key
          return (
            <div key={key} className={`border rounded-xl overflow-hidden transition-colors ${isOpen ? 'border-brand-500/30 bg-brand-500/5' : 'border-gray-600/50 hover:border-gray-500'}`}>
              <button
                onClick={() => setExpanded(isOpen ? null : key)}
                className="w-full flex items-center gap-3 px-4 py-3.5 text-left transition-colors"
              >
                <div className="w-7 h-7 rounded-lg bg-gray-800/50 border border-gray-600/50 flex items-center justify-center shadow-sm">
                  <SourceIcon source={iconKey} className="w-4 h-4" />
                </div>
                <span className="text-sm font-semibold text-white flex-1">{label}</span>
                <div className={`p-0.5 rounded-md transition-colors ${isOpen ? 'bg-brand-500/20 text-brand-400' : 'text-gray-400'}`}>
                  {isOpen ? (
                    <ChevronUp className="w-4 h-4" />
                  ) : (
                    <ChevronDown className="w-4 h-4" />
                  )}
                </div>
              </button>

              {isOpen && (
                <div className="px-4 pb-4 space-y-3 border-t border-gray-700/50 pt-4">
                  {createAccount.isError && (
                    <div className="flex items-center gap-2 p-3 rounded-lg bg-red-900/20 border border-red-500/30 text-sm text-red-400">
                      <XCircle className="w-4 h-4 shrink-0" />
                      {createAccount.error instanceof Error ? createAccount.error.message : 'Failed'}
                    </div>
                  )}

                  {key === 'huggingface' && (
                    <>
                      <Input
                        label={t.cloudAccounts.labelField}
                        placeholder="My HuggingFace"
                        value={hfLabel}
                        onChange={(e) => setHfLabel(e.target.value)}
                      />
                      <Input
                        label={t.cloudAccounts.tokenField}
                        type="password"
                        placeholder="hf_..."
                        value={hfToken}
                        onChange={(e) => setHfToken(e.target.value)}
                        hint="Generate a token at huggingface.co/settings/tokens"
                      />
                      <div className="flex justify-end pt-1">
                        <Button
                          size="sm"
                          icon={<Plus className="w-4 h-4" />}
                          loading={createAccount.isPending}
                          disabled={!hfToken.trim() || !hfLabel.trim()}
                          onClick={handleSubmitHF}
                        >
                          {createAccount.isPending ? t.cloudAccounts.validating : t.cloudAccounts.validateSave}
                        </Button>
                      </div>
                    </>
                  )}

                  {key === 's3' && (
                    <>
                      <Input
                        label={t.cloudAccounts.labelField}
                        placeholder="My S3 Bucket"
                        value={s3Label}
                        onChange={(e) => setS3Label(e.target.value)}
                      />
                      <Input
                        label={t.cloudAccounts.accessKeyField}
                        placeholder="AKIA..."
                        value={s3Key}
                        onChange={(e) => setS3Key(e.target.value)}
                      />
                      <Input
                        label={t.cloudAccounts.secretKeyField}
                        type="password"
                        placeholder="Secret access key"
                        value={s3Secret}
                        onChange={(e) => setS3Secret(e.target.value)}
                      />
                      <Select
                        label={t.cloudAccounts.regionField}
                        options={AWS_REGIONS}
                        value={s3Region}
                        onChange={(e) => setS3Region(e.target.value)}
                      />
                      <Input
                        label={t.cloudAccounts.bucketField}
                        placeholder="my-dataset-bucket"
                        value={s3Bucket}
                        onChange={(e) => setS3Bucket(e.target.value)}
                      />
                      <div className="flex justify-end pt-1">
                        <Button
                          size="sm"
                          icon={<Plus className="w-4 h-4" />}
                          loading={createAccount.isPending}
                          disabled={!s3Key.trim() || !s3Secret.trim() || !s3Label.trim()}
                          onClick={handleSubmitS3}
                        >
                          {createAccount.isPending ? t.cloudAccounts.validating : t.cloudAccounts.validateSave}
                        </Button>
                      </div>
                    </>
                  )}

                  {key === 'gcs' && (
                    <>
                      <Input
                        label={t.cloudAccounts.labelField}
                        placeholder="My GCS Bucket"
                        value={gcsLabel}
                        onChange={(e) => setGcsLabel(e.target.value)}
                      />
                      <div>
                        <label className="block text-sm font-medium text-gray-300 mb-1">
                          {t.cloudAccounts.serviceAccountField}
                        </label>
                        <textarea
                          className="w-full rounded-xl border border-gray-600/50 bg-gray-800/50 text-white px-3 py-2 text-sm font-mono resize-y min-h-[80px] focus:outline-none focus:ring-2 focus:ring-brand-500/20 focus:border-brand-500 placeholder:text-gray-500"
                          placeholder='{"type": "service_account", ...}'
                          value={gcsJson}
                          onChange={(e) => setGcsJson(e.target.value)}
                          rows={4}
                        />
                      </div>
                      <Input
                        label={t.cloudAccounts.projectIdField}
                        placeholder="my-project-123"
                        value={gcsProject}
                        onChange={(e) => setGcsProject(e.target.value)}
                      />
                      <Input
                        label={t.cloudAccounts.bucketField}
                        placeholder="my-gcs-bucket"
                        value={gcsBucket}
                        onChange={(e) => setGcsBucket(e.target.value)}
                      />
                      <div className="flex justify-end pt-1">
                        <Button
                          size="sm"
                          icon={<Plus className="w-4 h-4" />}
                          loading={createAccount.isPending}
                          disabled={!gcsJson.trim() || !gcsLabel.trim()}
                          onClick={handleSubmitGCS}
                        >
                          {createAccount.isPending ? t.cloudAccounts.validating : t.cloudAccounts.validateSave}
                        </Button>
                      </div>
                    </>
                  )}
                </div>
              )}
            </div>
          )
        })}
      </div>
    </div>
  )
}

export default function CloudAccountsTab() {
  const { data: accounts, isLoading } = useCloudAccounts()
  const t = useTranslation()

  return (
    <div className="space-y-8">
      {/* Connected accounts */}
      <section>
        <h3 className="text-base font-semibold text-white mb-1">{t.cloudAccounts.title}</h3>
        <p className="text-sm text-gray-500 mb-5">{t.cloudAccounts.desc}</p>

        {isLoading ? (
          <div className="flex items-center justify-center py-8">
            <Loader2 className="w-5 h-5 animate-spin text-gray-400" />
          </div>
        ) : accounts && accounts.length > 0 ? (
          <div className="space-y-3 mb-6">
            {accounts.map((account) => (
              <AccountCard key={account.id} account={account} t={t} />
            ))}
          </div>
        ) : (
          <div className="flex flex-col items-center py-8 mb-6 rounded-xl border-2 border-dashed border-gray-600/50 bg-gray-800/20">
            <div className="flex items-center gap-2 mb-2">
              <SourceIcon source="s3" className="w-5 h-5 opacity-40" />
              <SourceIcon source="gcs" className="w-5 h-5 opacity-40" />
              <SourceIcon source="huggingface" className="w-5 h-5 opacity-40" />
            </div>
            <p className="text-sm font-medium text-gray-500">{t.cloudAccounts.noAccounts}</p>
            <p className="text-xs text-gray-400 mt-0.5">Connect a provider below to get started</p>
          </div>
        )}
      </section>

      {/* Add account */}
      <section>
        <h3 className="text-base font-semibold text-white mb-4">{t.cloudAccounts.addTitle}</h3>
        <AddAccountForm t={t} />
      </section>
    </div>
  )
}

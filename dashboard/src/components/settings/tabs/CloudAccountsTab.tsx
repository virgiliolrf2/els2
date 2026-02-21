import { useState } from 'react'
import { Plus, Trash2, CheckCircle2, XCircle, Loader2, ChevronDown, ChevronUp } from 'lucide-react'
import Input from '@/components/ui/Input'
import Select from '@/components/ui/Select'
import Button from '@/components/ui/Button'
import {
  useCloudAccounts,
  useCreateCloudAccount,
  useDeleteCloudAccount,
  useValidateCloudAccount,
  type CloudAccount,
} from '@/api/cloud-accounts'
import { useTranslation } from '@/i18n/translations'
import { useOAuthPopup } from '@/hooks/useOAuthPopup'

const PROVIDER_INFO: Record<string, { icon: string; color: string }> = {
  huggingface: { icon: '🤗', color: 'bg-yellow-50 border-yellow-200' },
  s3: { icon: '☁️', color: 'bg-orange-50 border-orange-200' },
  gcs: { icon: '🔵', color: 'bg-blue-50 border-blue-200' },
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
  const info = PROVIDER_INFO[account.provider] || { icon: '☁️', color: 'bg-gray-50 border-gray-200' }

  const providerLabel =
    account.provider === 'huggingface' ? t.cloudAccounts.providerHF :
    account.provider === 's3' ? t.cloudAccounts.providerS3 :
    t.cloudAccounts.providerGCS

  const metaEntries = Object.entries(account.meta || {}).filter(([k]) => k !== 'error')

  return (
    <div className={`flex items-start gap-3 p-4 rounded-xl border ${info.color}`}>
      <span className="text-xl mt-0.5">{info.icon}</span>
      <div className="flex-1 min-w-0">
        <div className="flex items-center gap-2">
          <p className="text-sm font-semibold text-gray-900">{account.label}</p>
          <span className="text-xs text-gray-500">{providerLabel}</span>
          {account.meta?.auth_method === 'oauth' && (
            <span className="text-[10px] font-medium text-violet-600 bg-violet-50 px-1.5 py-0.5 rounded-full">
              OAuth
            </span>
          )}
          {account.status === 'active' ? (
            <span className="inline-flex items-center gap-1 text-xs text-emerald-600">
              <span className="w-1.5 h-1.5 rounded-full bg-emerald-500" />
              {t.cloudAccounts.statusActive}
            </span>
          ) : (
            <span className="inline-flex items-center gap-1 text-xs text-red-600">
              <span className="w-1.5 h-1.5 rounded-full bg-red-500" />
              {t.cloudAccounts.statusInvalid}
            </span>
          )}
        </div>
        {metaEntries.length > 0 && (
          <p className="text-xs text-gray-500 mt-1">
            {metaEntries.map(([k, v]) => `${k}: ${v}`).join(' · ')}
          </p>
        )}
      </div>
      <div className="flex items-center gap-1 shrink-0">
        <button
          onClick={() => validateAccount.mutate(account.id)}
          disabled={validateAccount.isPending}
          className="p-1.5 rounded-lg text-gray-400 hover:text-brand-500 hover:bg-brand-50 transition-colors"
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
          className="p-1.5 rounded-lg text-gray-400 hover:text-red-500 hover:bg-red-50 transition-colors"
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

  const providers: { key: Provider; label: string; icon: string }[] = [
    { key: 'huggingface', label: t.cloudAccounts.providerHF, icon: '🤗' },
    { key: 's3', label: t.cloudAccounts.providerS3, icon: '☁️' },
    { key: 'gcs', label: t.cloudAccounts.providerGCS, icon: '🔵' },
  ]

  return (
    <div className="space-y-3">
      {/* OAuth quick-connect buttons */}
      <div className="flex flex-col gap-2">
        <button
          type="button"
          onClick={() => openOAuth('huggingface')}
          className="w-full flex items-center justify-center gap-2 px-4 py-2.5 rounded-xl border border-yellow-300 bg-yellow-50 text-sm font-medium text-yellow-800 hover:bg-yellow-100 transition-colors"
        >
          <span className="text-lg">🤗</span>
          {t.cloudAccounts.connectHF}
        </button>
        <button
          type="button"
          onClick={() => openOAuth('google')}
          className="w-full flex items-center justify-center gap-2 px-4 py-2.5 rounded-xl border border-blue-300 bg-blue-50 text-sm font-medium text-blue-800 hover:bg-blue-100 transition-colors"
        >
          <span className="text-lg">🔵</span>
          {t.cloudAccounts.connectGoogle}
        </button>
      </div>

      {/* Divider */}
      <div className="flex items-center gap-3">
        <div className="flex-1 h-px bg-gray-200" />
        <span className="text-xs text-gray-400">{t.cloudAccounts.orManual}</span>
        <div className="flex-1 h-px bg-gray-200" />
      </div>

      {/* Manual accordion forms */}
      {providers.map(({ key, label, icon }) => (
        <div key={key} className="border border-gray-200 rounded-xl overflow-hidden">
          <button
            onClick={() => setExpanded(expanded === key ? null : key)}
            className="w-full flex items-center gap-3 px-4 py-3 text-left hover:bg-gray-50 transition-colors"
          >
            <span className="text-lg">{icon}</span>
            <span className="text-sm font-medium text-gray-900 flex-1">{label}</span>
            {expanded === key ? (
              <ChevronUp className="w-4 h-4 text-gray-400" />
            ) : (
              <ChevronDown className="w-4 h-4 text-gray-400" />
            )}
          </button>

          {expanded === key && (
            <div className="px-4 pb-4 space-y-3 border-t border-gray-100 pt-3">
              {createAccount.isError && (
                <div className="flex items-center gap-2 p-2 rounded-lg bg-red-50 text-sm text-red-700">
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
                    <label className="block text-sm font-medium text-gray-700 mb-1">
                      {t.cloudAccounts.serviceAccountField}
                    </label>
                    <textarea
                      className="w-full rounded-xl border border-gray-200 px-3 py-2 text-sm font-mono resize-y min-h-[80px] focus:outline-none focus:ring-2 focus:ring-brand-500/20 focus:border-brand-500"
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
      ))}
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
        <h3 className="text-base font-semibold text-gray-900 mb-1">{t.cloudAccounts.title}</h3>
        <p className="text-sm text-gray-500 mb-5">{t.cloudAccounts.desc}</p>

        {isLoading ? (
          <div className="flex items-center justify-center py-8">
            <Loader2 className="w-5 h-5 animate-spin text-gray-400" />
          </div>
        ) : accounts && accounts.length > 0 ? (
          <div className="space-y-2 mb-6">
            {accounts.map((account) => (
              <AccountCard key={account.id} account={account} t={t} />
            ))}
          </div>
        ) : (
          <p className="text-sm text-gray-400 mb-6">{t.cloudAccounts.noAccounts}</p>
        )}
      </section>

      {/* Add account */}
      <section>
        <h3 className="text-base font-semibold text-gray-900 mb-3">{t.cloudAccounts.addTitle}</h3>
        <AddAccountForm t={t} />
      </section>
    </div>
  )
}

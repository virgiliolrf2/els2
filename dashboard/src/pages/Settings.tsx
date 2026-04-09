import { useState, useEffect } from 'react'
import { motion } from 'framer-motion'
import {
  Key, Wallet, Cpu, Bell,
  Plus, Trash2, Copy, CheckCircle,
  AlertTriangle, Eye, EyeOff,
} from 'lucide-react'
import PageShell from '@/components/layout/PageShell'
import Card from '@/components/ui/Card'
import Button from '@/components/ui/Button'
import Input from '@/components/ui/Input'
import Tabs from '@/components/ui/Tabs'
import Slider from '@/components/ui/Slider'
import Toggle from '@/components/ui/Toggle'
import ConfirmDialog from '@/components/ui/ConfirmDialog'
import { SkeletonList } from '@/components/ui/Skeleton'
import Badge from '@/components/ui/Badge'
import { useApiKeys, useCreateApiKey, useDeleteApiKey } from '@/api/keys'
import { api } from '@/api/client'
import { useAuthStore } from '@/store/auth'
import { useToast } from '@/hooks/useToast'
import { fadeUp } from '@/utils/animations'

/* ─── Types ──────────────────────────────────────────────────────── */

interface NotificationPrefs {
  earnings: boolean
  job_complete: boolean
  job_failed: boolean
  milestone: boolean
  daily_summary: boolean
}

const NOTIFICATION_OPTIONS: { key: keyof NotificationPrefs; label: string; description: string }[] = [
  { key: 'earnings', label: 'Earnings Updates', description: 'Get notified when you earn from compute jobs' },
  { key: 'job_complete', label: 'Job Completions', description: 'Notify when training jobs finish successfully' },
  { key: 'job_failed', label: 'Job Failures', description: 'Alert when a job fails or encounters errors' },
  { key: 'milestone', label: 'Earnings Milestones', description: 'Celebrate when you hit earnings milestones ($1, $10, $100...)' },
  { key: 'daily_summary', label: 'Daily Summary', description: 'Receive a daily summary of earnings and jobs' },
]

const DEFAULT_NOTIFICATIONS: NotificationPrefs = {
  earnings: true,
  job_complete: true,
  job_failed: true,
  milestone: true,
  daily_summary: false,
}

/* ─── Helpers ────────────────────────────────────────────────────── */

function loadProviderSettings() {
  try {
    const raw = localStorage.getItem('elysium_provider_settings')
    if (raw) return JSON.parse(raw) as { maxGpuPercent: number; idleThreshold: number }
  } catch { /* ignore */ }
  return { maxGpuPercent: 95, idleThreshold: 15 }
}

function loadNotificationPrefs(): NotificationPrefs {
  try {
    const raw = localStorage.getItem('elysium_notifications')
    if (raw) return { ...DEFAULT_NOTIFICATIONS, ...JSON.parse(raw) }
  } catch { /* ignore */ }
  return DEFAULT_NOTIFICATIONS
}

/* ─── Settings Page ──────────────────────────────────────────────── */

export default function Settings() {
  const user = useAuthStore((s) => s.user)
  const { showSuccess, showError } = useToast()

  /* ── Tab state ── */
  const [activeTab, setActiveTab] = useState('api-keys')

  /* ── API Keys ── */
  const { data: apiKeys, isLoading: loadingKeys } = useApiKeys()
  const createKey = useCreateApiKey()
  const deleteKey = useDeleteApiKey()
  const [newKeyName, setNewKeyName] = useState('')
  const [newKeyValue, setNewKeyValue] = useState<string | null>(null)
  const [deleteTarget, setDeleteTarget] = useState<string | null>(null)
  const [copiedId, setCopiedId] = useState<string | null>(null)

  /* ── Wallet ── */
  const [walletAddress, setWalletAddress] = useState('')
  const [savingAddress, setSavingAddress] = useState(false)
  const balance = user?.balance ?? 0

  /* ── Provider settings ── */
  const [maxGpuPercent, setMaxGpuPercent] = useState(95)
  const [idleThreshold, setIdleThreshold] = useState(15)

  /* ── Notification prefs ── */
  const [notifications, setNotifications] = useState<NotificationPrefs>(DEFAULT_NOTIFICATIONS)

  /* ── Load persisted settings ── */
  useEffect(() => {
    const ps = loadProviderSettings()
    setMaxGpuPercent(ps.maxGpuPercent)
    setIdleThreshold(ps.idleThreshold)
    setNotifications(loadNotificationPrefs())
    // Load payout address from backend
    api.get('/client/billing/payout-address').then((r: any) => {
      if (r.data?.address) setWalletAddress(r.data.address)
    }).catch(() => {})
  }, [])

  /* ── Handlers ── */

  function handleCreateKey() {
    if (!newKeyName.trim()) return
    createKey.mutate(
      { name: newKeyName.trim() },
      {
        onSuccess: (data) => {
          setNewKeyValue(data.api_key)
          setNewKeyName('')
          showSuccess('API key created')
        },
        onError: (err) => showError(err instanceof Error ? err.message : 'Failed to create key'),
      },
    )
  }

  function handleDeleteKey() {
    if (!deleteTarget) return
    deleteKey.mutate(deleteTarget, {
      onSuccess: () => {
        setDeleteTarget(null)
        showSuccess('API key deleted')
      },
      onError: (err) => showError(err instanceof Error ? err.message : 'Failed to delete key'),
    })
  }

  function handleCopyKey(text: string, id: string) {
    navigator.clipboard.writeText(text).then(() => {
      setCopiedId(id)
      setTimeout(() => setCopiedId(null), 2000)
    })
  }

  function saveProviderSetting(gpu: number, idle: number) {
    setMaxGpuPercent(gpu)
    setIdleThreshold(idle)
    localStorage.setItem('elysium_provider_settings', JSON.stringify({
      maxGpuPercent: gpu,
      idleThreshold: idle,
    }))
  }

  function toggleNotification(key: keyof NotificationPrefs) {
    const updated = { ...notifications, [key]: !notifications[key] }
    setNotifications(updated)
    localStorage.setItem('elysium_notifications', JSON.stringify(updated))
  }

  /* ── Tab definitions ── */

  const tabs = [
    { key: 'api-keys', label: 'API Keys', icon: <Key className="w-4 h-4" /> },
    { key: 'wallet', label: 'Wallet', icon: <Wallet className="w-4 h-4" /> },
    { key: 'provider', label: 'Provider', icon: <Cpu className="w-4 h-4" /> },
    { key: 'notifications', label: 'Notifications', icon: <Bell className="w-4 h-4" /> },
  ]

  return (
    <PageShell title="Settings" subtitle="Manage API keys, wallet, provider config, and notifications">
      {/* Tab Navigation */}
      <Tabs tabs={tabs} activeTab={activeTab} onChange={setActiveTab} className="mb-8" />

      {/* ── API Keys Tab ── */}
      {activeTab === 'api-keys' && (
        <div className="space-y-6">
          {/* Create Key */}
          <motion.div {...fadeUp(0)}>
            <Card>
              <h2 className="text-lg font-display font-semibold text-white mb-1">Create New API Key</h2>
              <p className="text-sm text-gray-500 mb-4">
                API keys authenticate requests to the Elysium API. Keep them secret.
              </p>
              <div className="flex gap-3">
                <div className="flex-1">
                  <Input
                    placeholder="Key name (e.g., production, testing)"
                    value={newKeyName}
                    onChange={(e) => setNewKeyName(e.target.value)}
                    onKeyDown={(e) => e.key === 'Enter' && handleCreateKey()}
                    icon={<Key className="w-4 h-4" />}
                  />
                </div>
                <Button
                  onClick={handleCreateKey}
                  loading={createKey.isPending}
                  disabled={!newKeyName.trim()}
                  icon={<Plus className="w-4 h-4" />}
                >
                  Create Key
                </Button>
              </div>

              {/* New key reveal */}
              {newKeyValue && (
                <motion.div
                  initial={{ opacity: 0, height: 0 }}
                  animate={{ opacity: 1, height: 'auto' }}
                  className="mt-4 p-4 bg-emerald-500/10 border border-emerald-500/20 rounded-xl"
                >
                  <div className="flex items-start gap-3">
                    <CheckCircle className="w-5 h-5 text-emerald-400 shrink-0 mt-0.5" />
                    <div className="flex-1 min-w-0">
                      <p className="text-sm font-medium text-emerald-300 mb-1">
                        Key created! Copy it now — it won't be shown again.
                      </p>
                      <div className="flex items-center gap-2">
                        <code className="text-sm font-mono text-emerald-200 bg-emerald-500/15 px-3 py-1.5 rounded-lg break-all select-all flex-1">
                          {newKeyValue}
                        </code>
                        <Button
                          size="sm"
                          variant="ghost"
                          icon={copiedId === 'new-key' ? <CheckCircle className="w-4 h-4 text-emerald-500" /> : <Copy className="w-4 h-4" />}
                          onClick={() => handleCopyKey(newKeyValue, 'new-key')}
                        >
                          {copiedId === 'new-key' ? 'Copied' : 'Copy'}
                        </Button>
                      </div>
                    </div>
                  </div>
                </motion.div>
              )}
            </Card>
          </motion.div>

          {/* Existing Keys */}
          <motion.div {...fadeUp(0.08)}>
            <Card>
              <h2 className="text-lg font-display font-semibold text-white mb-4">Your API Keys</h2>
              {loadingKeys ? (
                <SkeletonList rows={3} />
              ) : !apiKeys || apiKeys.length === 0 ? (
                <div className="text-center py-10">
                  <Key className="w-8 h-8 text-gray-300 mx-auto mb-3" />
                  <p className="text-sm text-gray-500">No API keys yet. Create one above to get started.</p>
                </div>
              ) : (
                <div className="divide-y divide-white/[0.06]">
                  {apiKeys.map((key) => (
                    <div key={key.id} className="flex items-center justify-between py-3.5 first:pt-0 last:pb-0">
                      <div className="flex items-center gap-3 min-w-0">
                        <div className="w-9 h-9 rounded-xl bg-white/[0.06] flex items-center justify-center shrink-0">
                          <Key className="w-4 h-4 text-gray-500" />
                        </div>
                        <div className="min-w-0">
                          <div className="flex items-center gap-2">
                            <span className="text-sm font-medium text-white">{key.name}</span>
                            <Badge variant="default">{key.key_prefix}...</Badge>
                          </div>
                          <p className="text-xs text-gray-400 mt-0.5">
                            Created {new Date(key.created_at * 1000).toLocaleDateString()}
                            {key.expires_at && ` · Expires ${new Date(key.expires_at).toLocaleDateString()}`}
                          </p>
                        </div>
                      </div>
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() => setDeleteTarget(key.id)}
                        icon={<Trash2 className="w-4 h-4" />}
                        className="text-gray-400 hover:!text-red-500 hover:!bg-red-500/10"
                      >
                        Delete
                      </Button>
                    </div>
                  ))}
                </div>
              )}
            </Card>
          </motion.div>
        </div>
      )}

      {/* ── Wallet Tab ── */}
      {activeTab === 'wallet' && (
        <div className="space-y-6">
          <motion.div {...fadeUp(0)}>
            <Card>
              <h2 className="text-lg font-display font-semibold text-white mb-4">Wallet Overview</h2>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 mb-6">
                <div className="bg-brand-gradient-subtle rounded-xl p-5">
                  <p className="text-[11px] font-semibold text-gray-400 uppercase tracking-[0.12em] mb-1">Balance</p>
                  <p className="text-3xl font-bold text-white font-mono tracking-tight">
                    ${balance.toFixed(4)}
                  </p>
                </div>
                <div className="bg-white/[0.03] rounded-xl p-5 border border-white/[0.06]">
                  <p className="text-[11px] font-semibold text-gray-400 uppercase tracking-[0.12em] mb-1">Status</p>
                  <div className="flex items-center gap-2 mt-1">
                    <Badge variant="success" dot>Active</Badge>
                  </div>
                </div>
              </div>
              <Input
                label="Withdrawal Address (USDT / ERC-20)"
                placeholder="0x..."
                value={walletAddress}
                onChange={(e) => setWalletAddress(e.target.value)}
                icon={<Wallet className="w-4 h-4" />}
                hint="Enter an ERC-20 compatible wallet address for automatic payouts"
              />
              <div className="mt-4 flex justify-end">
                <Button
                  variant="secondary"
                  size="sm"
                  disabled={!walletAddress.trim() || savingAddress}
                  loading={savingAddress}
                  onClick={async () => {
                    setSavingAddress(true)
                    try {
                      await api.post('/client/billing/payout-address', { address: walletAddress.trim() })
                      showSuccess('Wallet address saved')
                    } catch {
                      showError('Failed to save address')
                    } finally {
                      setSavingAddress(false)
                    }
                  }}
                >
                  Save Address
                </Button>
              </div>
            </Card>
          </motion.div>
        </div>
      )}

      {/* ── Provider Settings Tab ── */}
      {activeTab === 'provider' && (
        <div className="space-y-6">
          <motion.div {...fadeUp(0)}>
            <Card>
              <div className="flex items-center gap-3 mb-1">
                <h2 className="text-lg font-display font-semibold text-white">GPU Resource Limits</h2>
                <Badge variant="purple">Provider</Badge>
              </div>
              <p className="text-sm text-gray-500 mb-6">
                Control how much GPU Elysium uses when your machine is idle. Lower values free resources for gaming or other workloads.
              </p>

              <div className="space-y-8">
                <Slider
                  label={`Max GPU Usage — ${maxGpuPercent}%`}
                  value={maxGpuPercent}
                  onChange={(val) => saveProviderSetting(val, idleThreshold)}
                  min={10}
                  max={100}
                  step={5}
                  hint="Maximum percentage of GPU that Elysium can allocate to training jobs"
                />

                <Slider
                  label={`Idle Detection Threshold — ${idleThreshold}%`}
                  value={idleThreshold}
                  onChange={(val) => saveProviderSetting(maxGpuPercent, val)}
                  min={5}
                  max={50}
                  step={5}
                  hint="Pauses all training when external GPU usage exceeds this threshold (e.g., when you start gaming)"
                />
              </div>
            </Card>
          </motion.div>

          {/* Quick presets */}
          <motion.div {...fadeUp(0.08)}>
            <Card>
              <h2 className="text-lg font-display font-semibold text-white mb-4">Quick Presets</h2>
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                {[
                  { label: 'Maximum Earnings', desc: '100% GPU, 5% idle threshold', gpu: 100, idle: 5 },
                  { label: 'Balanced', desc: '80% GPU, 15% idle threshold', gpu: 80, idle: 15 },
                  { label: 'Background Only', desc: '40% GPU, 30% idle threshold', gpu: 40, idle: 30 },
                ].map((preset) => {
                  const isActive = maxGpuPercent === preset.gpu && idleThreshold === preset.idle
                  return (
                    <button
                      key={preset.label}
                      onClick={() => saveProviderSetting(preset.gpu, preset.idle)}
                      className={`text-left p-4 rounded-xl border-2 transition-all duration-200 ${
                        isActive
                          ? 'border-brand-500 bg-brand-500/10'
                          : 'border-white/10 bg-surface-2 hover:border-white/20 hover:shadow-card'
                      }`}
                    >
                      <p className={`text-sm font-semibold ${isActive ? 'text-brand-400' : 'text-white'}`}>
                        {preset.label}
                      </p>
                      <p className="text-xs text-gray-500 mt-0.5">{preset.desc}</p>
                    </button>
                  )
                })}
              </div>
            </Card>
          </motion.div>
        </div>
      )}

      {/* ── Notifications Tab ── */}
      {activeTab === 'notifications' && (
        <div className="space-y-6">
          <motion.div {...fadeUp(0)}>
            <Card>
              <h2 className="text-lg font-display font-semibold text-white mb-1">Notification Preferences</h2>
              <p className="text-sm text-gray-500 mb-6">
                Choose which events trigger notifications in the desktop app and dashboard.
              </p>
              <div className="divide-y divide-white/[0.06]">
                {NOTIFICATION_OPTIONS.map(({ key, label, description }) => (
                  <div key={key} className="flex items-center justify-between py-4 first:pt-0 last:pb-0">
                    <div className="pr-4">
                      <p className="text-sm font-medium text-white">{label}</p>
                      <p className="text-xs text-gray-500 mt-0.5">{description}</p>
                    </div>
                    <Toggle
                      enabled={notifications[key]}
                      onChange={() => toggleNotification(key)}
                    />
                  </div>
                ))}
              </div>
            </Card>
          </motion.div>
        </div>
      )}

      {/* ── Delete Key Confirm Dialog ── */}
      <ConfirmDialog
        open={deleteTarget !== null}
        onClose={() => setDeleteTarget(null)}
        onConfirm={handleDeleteKey}
        title="Delete API Key"
        description="This key will be permanently revoked. Any services using it will lose access immediately."
        confirmLabel="Delete Key"
        confirmVariant="danger"
        loading={deleteKey.isPending}
      />
    </PageShell>
  )
}

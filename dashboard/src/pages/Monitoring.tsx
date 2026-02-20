import { useState } from 'react'
import {
  Activity, Plus, Bell, AlertTriangle, CheckCircle, XCircle,
  Pause, Play, Clock, Shield,
} from 'lucide-react'
import { motion } from 'framer-motion'
import PageShell from '@/components/layout/PageShell'
import Card from '@/components/ui/Card'
import Button from '@/components/ui/Button'
import Modal from '@/components/ui/Modal'
import Input from '@/components/ui/Input'
import Badge from '@/components/ui/Badge'
import Spinner from '@/components/ui/Spinner'
import EmptyState from '@/components/ui/EmptyState'
import Toast from '@/components/ui/Toast'
import DriftGauge from '@/components/monitoring/DriftGauge'
import AlertTimeline from '@/components/monitoring/AlertTimeline'
import { useToast } from '@/hooks/useToast'
import { slideIn } from '@/utils/animations'
import {
  useMonitors, useMonitorAlerts, useCreateMonitor,
  useUpdateMonitor, useAcknowledgeAlert, type Monitor,
} from '@/api/monitoring'
import { useRegistryModels } from '@/api/registry'

export default function Monitoring() {
  const { data: monitors = [], isLoading } = useMonitors()
  const { data: alerts = [] } = useMonitorAlerts()
  const { data: registryModels = [] } = useRegistryModels()
  const createMonitor = useCreateMonitor()
  const updateMonitor = useUpdateMonitor()
  const ackAlert = useAcknowledgeAlert()
  const { toast, showSuccess, showError } = useToast()

  const [showCreate, setShowCreate] = useState(false)
  const [selectedModel, setSelectedModel] = useState<number | null>(null)
  const [threshold, setThreshold] = useState('0.1')

  const handleCreate = () => {
    if (!selectedModel) return
    createMonitor.mutate(
      { model_id: selectedModel, alert_threshold: parseFloat(threshold) || 0.1 },
      {
        onSuccess: () => {
          setShowCreate(false)
          setSelectedModel(null)
          showSuccess('Monitor created')
        },
        onError: (err) => showError(err.message),
      },
    )
  }

  const handleToggleMonitor = (monitor: Monitor) => {
    const newStatus = monitor.status === 'active' ? 'paused' : 'active'
    updateMonitor.mutate(
      { id: monitor.id, status: newStatus },
      {
        onSuccess: () => showSuccess(`Monitor ${newStatus}`),
        onError: (err) => showError(err.message),
      },
    )
  }

  const handleAckAlert = (alertId: number) => {
    ackAlert.mutate(alertId, {
      onSuccess: () => showSuccess('Alert dismissed'),
      onError: (err) => showError(err.message),
    })
  }

  const handleDismissAll = () => {
    const unacked = alerts.filter((a) => !a.acknowledged)
    unacked.forEach((a) => ackAlert.mutate(a.id))
  }

  const activeMonitors = monitors.filter((m) => m.status === 'active').length
  const unacked = alerts.filter((a) => !a.acknowledged)
  const criticalAlerts = alerts.filter((a) => a.severity === 'critical' && !a.acknowledged).length

  // Compute avg drift from baselines
  const avgDrift = monitors.reduce((sum, m) => {
    const drift = m.baseline?.drift_score as number | undefined
    return sum + (drift ?? 0)
  }, 0) / Math.max(monitors.length, 1)

  if (isLoading) {
    return (
      <PageShell title="Model Monitoring" subtitle="Track drift, quality, and get alerted when models degrade.">
        <div className="flex items-center justify-center py-32"><Spinner size="lg" /></div>
      </PageShell>
    )
  }

  return (
    <PageShell
      title="Model Monitoring"
      subtitle="Track drift, quality, and get alerted when models degrade."
      action={
        <Button icon={<Plus className="w-4 h-4" />} onClick={() => setShowCreate(true)}>
          New Monitor
        </Button>
      }
    >
      <Toast toast={toast} />

      {monitors.length === 0 && unacked.length === 0 ? (
        <EmptyState
          icon={<Activity className="w-7 h-7" />}
          title="No monitors set up"
          description="Add a monitor to watch for drift and quality degradation in deployed models."
          action={{ label: 'New Monitor', onClick: () => setShowCreate(true) }}
        />
      ) : (
        <div className="flex flex-col lg:flex-row gap-6">
          {/* Left Column - Main Content */}
          <div className="flex-1 space-y-6">
            {/* Status Cards 2x2 */}
            <motion.div {...slideIn(0)} className="grid grid-cols-2 gap-4">
              <Card className="!p-4">
                <div className="flex items-center gap-3">
                  <div className="relative">
                    <div className="w-10 h-10 rounded-xl bg-emerald-50 flex items-center justify-center">
                      <Shield className="w-5 h-5 text-emerald-600" />
                    </div>
                    {activeMonitors > 0 && (
                      <span className="absolute -top-0.5 -right-0.5 w-2.5 h-2.5 bg-emerald-500 rounded-full animate-ping" />
                    )}
                  </div>
                  <div>
                    <p className="text-[10px] font-semibold text-gray-400 uppercase">Active</p>
                    <p className="text-xl font-bold text-gray-900">{activeMonitors}</p>
                  </div>
                </div>
              </Card>
              <Card className="!p-4">
                <div className="flex items-center gap-3">
                  <div className="w-10 h-10 rounded-xl bg-amber-50 flex items-center justify-center">
                    <Bell className="w-5 h-5 text-amber-600" />
                  </div>
                  <div>
                    <p className="text-[10px] font-semibold text-gray-400 uppercase">Alerts</p>
                    <p className="text-xl font-bold text-gray-900">{unacked.length}</p>
                  </div>
                </div>
              </Card>
              <Card className="!p-4">
                <div className="flex items-center gap-3">
                  <div className={`w-10 h-10 rounded-xl flex items-center justify-center ${criticalAlerts > 0 ? 'bg-red-50' : 'bg-gray-50'}`}>
                    <AlertTriangle className={`w-5 h-5 ${criticalAlerts > 0 ? 'text-red-600' : 'text-gray-400'}`} />
                  </div>
                  <div>
                    <p className="text-[10px] font-semibold text-gray-400 uppercase">Critical</p>
                    <p className={`text-xl font-bold ${criticalAlerts > 0 ? 'text-red-600' : 'text-gray-900'}`}>{criticalAlerts}</p>
                  </div>
                </div>
              </Card>
              <Card className="!p-4">
                <div className="flex items-center gap-3">
                  <div className="w-10 h-10 rounded-xl bg-brand-50 flex items-center justify-center">
                    <Activity className="w-5 h-5 text-brand-600" />
                  </div>
                  <div>
                    <p className="text-[10px] font-semibold text-gray-400 uppercase">Avg Drift</p>
                    <p className="text-xl font-bold text-gray-900">{avgDrift.toFixed(3)}</p>
                  </div>
                </div>
              </Card>
            </motion.div>

            {/* Monitor Cards (stacked) */}
            <motion.div {...slideIn(0.05)} className="space-y-4">
              {monitors.map((m) => {
                const driftScore = (m.baseline?.drift_score as number) ?? 0
                return (
                  <Card key={m.id} className="!p-5">
                    <div className="flex items-center justify-between mb-4">
                      <div className="flex items-center gap-3">
                        <div className={`w-2 h-2 rounded-full ${m.status === 'active' ? 'bg-emerald-500 animate-pulse' : 'bg-gray-400'}`} />
                        <h4 className="text-sm font-semibold text-gray-900">{m.model_name}</h4>
                        <Badge variant={m.status === 'active' ? 'success' : 'default'}>{m.status}</Badge>
                      </div>
                      <Button
                        size="sm"
                        variant="ghost"
                        icon={m.status === 'active' ? <Pause className="w-3.5 h-3.5" /> : <Play className="w-3.5 h-3.5" />}
                        onClick={() => handleToggleMonitor(m)}
                      >
                        {m.status === 'active' ? 'Pause' : 'Resume'}
                      </Button>
                    </div>

                    {/* Drift Gauge */}
                    <DriftGauge
                      score={driftScore}
                      threshold={m.alert_threshold}
                      label="Drift Score"
                    />

                    {/* Footer info */}
                    <div className="flex items-center gap-4 mt-3 text-xs text-gray-400">
                      <span>Threshold: {m.alert_threshold}</span>
                      <span>Interval: {Math.round(m.check_interval / 60)}min</span>
                      {m.last_check && (
                        <span className="flex items-center gap-1">
                          <Clock className="w-3 h-3" />
                          {new Date(m.last_check * 1000).toLocaleTimeString()}
                        </span>
                      )}
                    </div>
                  </Card>
                )
              })}
            </motion.div>
          </div>

          {/* Right Column - Alert Timeline */}
          <motion.div {...slideIn(0.1)} className="lg:w-80 shrink-0">
            <Card className="!p-5 sticky top-6">
              <h3 className="text-sm font-semibold text-gray-900 mb-4 flex items-center gap-2">
                <Bell className="w-4 h-4" /> Alert Timeline
              </h3>
              <AlertTimeline
                alerts={unacked.slice(0, 10)}
                onDismiss={handleAckAlert}
                onDismissAll={unacked.length > 1 ? handleDismissAll : undefined}
              />
            </Card>
          </motion.div>
        </div>
      )}

      {/* Create Modal */}
      <Modal open={showCreate} onClose={() => setShowCreate(false)} title="New Monitor" size="sm">
        <div className="space-y-5 pt-1">
          <div>
            <label className="block text-[13px] font-semibold text-gray-700 mb-2">Select Model</label>
            {registryModels.length === 0 ? (
              <p className="text-sm text-gray-400">No models in registry. Register a model first.</p>
            ) : (
              <div className="space-y-2 max-h-48 overflow-y-auto">
                {registryModels.filter((m) => m.stage === 'production' || m.stage === 'staging').map((model) => (
                  <button
                    key={model.id}
                    onClick={() => setSelectedModel(model.id)}
                    className={`w-full text-left px-4 py-3 rounded-xl border-2 transition-all ${
                      selectedModel === model.id
                        ? 'border-brand-500 bg-brand-50'
                        : 'border-gray-200 hover:border-gray-300'
                    }`}
                  >
                    <span className="text-sm font-medium text-gray-900">{model.name}</span>
                    <span className="text-xs text-gray-400 ml-2">v{model.version} &middot; {model.stage}</span>
                  </button>
                ))}
              </div>
            )}
          </div>
          <Input label="Alert Threshold" type="number" step="0.01" value={threshold} onChange={(e) => setThreshold(e.target.value)} />
          <Button onClick={handleCreate} className="w-full" loading={createMonitor.isPending} disabled={!selectedModel} icon={<Activity className="w-4 h-4" />}>
            Create Monitor
          </Button>
        </div>
      </Modal>
    </PageShell>
  )
}

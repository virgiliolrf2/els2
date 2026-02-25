import { useState } from 'react'
import {
  Activity, Plus, Bell, AlertTriangle, Shield, Radio,
  Pause, Play, Clock, Eye,
} from 'lucide-react'
import { motion } from 'framer-motion'
import PageShell from '@/components/layout/PageShell'
import Card from '@/components/ui/Card'
import Button from '@/components/ui/Button'
import Modal from '@/components/ui/Modal'
import Input from '@/components/ui/Input'
import Badge from '@/components/ui/Badge'
import { SkeletonCard, SkeletonList } from '@/components/ui/Skeleton'
import QueryErrorState from '@/components/ui/QueryErrorState'
import EmptyState from '@/components/ui/EmptyState'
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
  const { data: monitors = [], isLoading, isError, error, refetch } = useMonitors()
  const { data: alerts = [] } = useMonitorAlerts()
  const { data: registryModels = [] } = useRegistryModels()
  const createMonitor = useCreateMonitor()
  const updateMonitor = useUpdateMonitor()
  const ackAlert = useAcknowledgeAlert()
  const { showSuccess, showError } = useToast()

  const [showCreate, setShowCreate] = useState(false)
  const [selectedModel, setSelectedModel] = useState<number | null>(null)
  const [threshold, setThreshold] = useState('0.1')

  const handleCreate = () => {
    if (!selectedModel) return
    createMonitor.mutate(
      { model_id: selectedModel, alert_threshold: parseFloat(threshold) || 0.1 },
      {
        onSuccess: () => { setShowCreate(false); setSelectedModel(null); showSuccess('Monitor created') },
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
  const avgDrift = monitors.reduce((sum, m) => {
    const drift = m.baseline?.drift_score as number | undefined
    return sum + (drift ?? 0)
  }, 0) / Math.max(monitors.length, 1)

  if (isError) {
    return (
      <PageShell title="Model Monitoring" subtitle="Track drift, quality, and get alerted when models degrade.">
        <QueryErrorState error={error} onRetry={refetch} />
      </PageShell>
    )
  }

  if (isLoading) {
    return (
      <PageShell title="Model Monitoring" subtitle="Track drift, quality, and get alerted when models degrade.">
        <SkeletonCard className="mb-6" />
        <SkeletonList rows={3} />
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
      {monitors.length === 0 && unacked.length === 0 ? (
        <EmptyState
          icon={<Activity className="w-7 h-7" />}
          title="No monitors set up"
          description="Add a monitor to watch for drift and quality degradation in deployed models."
          action={{ label: 'New Monitor', onClick: () => setShowCreate(true) }}
        />
      ) : (
        <>
          {/* Mission Control HUD — Dark Ops Theme */}
          <motion.div {...slideIn(0)} className="mb-6">
            <div className="relative overflow-hidden rounded-2xl border border-gray-700/50">
              <div className="absolute inset-0 bg-gradient-to-br from-gray-950 via-gray-900 to-slate-950" />
              <div className="absolute inset-0 bg-swarm opacity-15" />
              {/* Scanline effect */}
              <div className="absolute inset-0 bg-[repeating-linear-gradient(0deg,transparent,transparent_2px,rgba(255,255,255,0.01)_2px,rgba(255,255,255,0.01)_4px)]" />
              {/* Ambient glows */}
              {criticalAlerts > 0 && <div className="absolute top-0 right-1/4 w-48 h-48 bg-red-500/15 rounded-full blur-[80px] animate-pulse" />}
              {activeMonitors > 0 && <div className="absolute bottom-0 left-1/4 w-48 h-48 bg-emerald-500/10 rounded-full blur-[80px]" />}

              {/* LIVE badge */}
              <div className="relative">
                <div className="flex items-center gap-2 px-5 pt-3 pb-1">
                  <span className="relative flex h-2 w-2">
                    <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-emerald-400 opacity-75" />
                    <span className="relative inline-flex rounded-full h-2 w-2 bg-emerald-500" />
                  </span>
                  <span className="text-[10px] font-bold text-emerald-400 uppercase tracking-[0.2em]">Live Monitoring</span>
                  <span className="ml-auto text-[10px] font-mono text-gray-600">
                    {new Date().toLocaleTimeString()}
                  </span>
                </div>

                <div className="grid grid-cols-4 divide-x divide-white/5 px-1 pb-2">
                  {[
                    {
                      icon: Shield, label: 'Active Monitors', value: activeMonitors,
                      color: activeMonitors > 0 ? 'text-emerald-400' : 'text-gray-500',
                      pulse: activeMonitors > 0,
                      glow: 'shadow-emerald-500/20',
                    },
                    {
                      icon: Bell, label: 'Open Alerts', value: unacked.length,
                      color: unacked.length > 0 ? 'text-amber-400' : 'text-gray-500',
                      pulse: false,
                      glow: 'shadow-amber-500/20',
                    },
                    {
                      icon: AlertTriangle, label: 'Critical', value: criticalAlerts,
                      color: criticalAlerts > 0 ? 'text-red-400' : 'text-gray-500',
                      pulse: criticalAlerts > 0,
                      glow: 'shadow-red-500/20',
                    },
                    {
                      icon: Radio, label: 'Avg Drift', value: avgDrift.toFixed(3),
                      color: avgDrift > 0.1 ? 'text-amber-400' : 'text-emerald-400',
                      pulse: false,
                      glow: '',
                    },
                  ].map((stat) => (
                    <div key={stat.label} className="flex items-center gap-3 px-5 py-4">
                      <div className={`relative w-9 h-9 rounded-lg bg-white/5 flex items-center justify-center border border-white/10 ${stat.pulse ? stat.glow : ''}`}>
                        <stat.icon className={`w-4.5 h-4.5 ${stat.color}`} />
                        {stat.pulse && (
                          <span className={`absolute -top-0.5 -right-0.5 w-2 h-2 rounded-full ${
                            stat.color.includes('red') ? 'bg-red-400' : 'bg-emerald-400'
                          } animate-ping`} />
                        )}
                      </div>
                      <div>
                        <p className="text-[9px] font-bold text-gray-500 uppercase tracking-[0.1em]">{stat.label}</p>
                        <p className={`text-xl font-display font-bold ${stat.color}`}>{stat.value}</p>
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            </div>
          </motion.div>

          {/* Two-column layout */}
          <div className="flex flex-col lg:flex-row gap-6">
            {/* Left — Monitor cards */}
            <div className="flex-1 space-y-4">
              {monitors.map((m, idx) => {
                const driftScore = (m.baseline?.drift_score as number) ?? 0
                const isHealthy = driftScore < m.alert_threshold
                return (
                  <motion.div key={m.id} {...slideIn(0.05 + idx * 0.03)}>
                    <Card className="!p-5 relative overflow-hidden">
                      {/* Status accent line */}
                      <div className={`absolute top-0 left-0 right-0 h-[2px] ${
                        m.status !== 'active' ? 'bg-gray-300' :
                        isHealthy ? 'bg-brand-gradient' : 'bg-gradient-to-r from-red-500 to-amber-500'
                      }`} />

                      <div className="flex items-center justify-between mb-4">
                        <div className="flex items-center gap-3">
                          <div className={`w-2.5 h-2.5 rounded-full ${m.status === 'active' ? 'bg-emerald-500 animate-pulse' : 'bg-gray-400'}`} />
                          <h4 className="text-sm font-display font-semibold text-gray-900">{m.model_name}</h4>
                          <Badge variant={m.status === 'active' ? 'success' : 'default'}>{m.status}</Badge>
                        </div>
                        <Button
                          size="sm" variant="ghost"
                          icon={m.status === 'active' ? <Pause className="w-3.5 h-3.5" /> : <Play className="w-3.5 h-3.5" />}
                          onClick={() => handleToggleMonitor(m)}
                        >
                          {m.status === 'active' ? 'Pause' : 'Resume'}
                        </Button>
                      </div>

                      <DriftGauge score={driftScore} threshold={m.alert_threshold} label="Drift Score" />

                      <div className="flex items-center gap-4 mt-3 text-xs text-gray-400">
                        <span className="flex items-center gap-1">
                          <Eye className="w-3 h-3" />
                          Threshold: {m.alert_threshold}
                        </span>
                        <span>Interval: {Math.round(m.check_interval / 60)}min</span>
                        {m.last_check && (
                          <span className="flex items-center gap-1">
                            <Clock className="w-3 h-3" />
                            {new Date(m.last_check * 1000).toLocaleTimeString()}
                          </span>
                        )}
                      </div>
                    </Card>
                  </motion.div>
                )
              })}
            </div>

            {/* Right — Alert Timeline */}
            <motion.div {...slideIn(0.1)} className="lg:w-80 shrink-0">
              <Card className="!p-5 sticky top-6">
                <h3 className="text-sm font-display font-semibold text-gray-900 mb-4 flex items-center gap-2">
                  <Bell className="w-4 h-4 text-amber-500" />
                  Alert Timeline
                  {unacked.length > 0 && (
                    <span className="ml-auto text-xs font-mono bg-amber-100 text-amber-700 px-2 py-0.5 rounded-full">
                      {unacked.length}
                    </span>
                  )}
                </h3>
                <AlertTimeline
                  alerts={unacked.slice(0, 10)}
                  onDismiss={handleAckAlert}
                  onDismissAll={unacked.length > 1 ? handleDismissAll : undefined}
                />
              </Card>
            </motion.div>
          </div>
        </>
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
                      selectedModel === model.id ? 'border-brand-500 bg-brand-50' : 'border-gray-200 hover:border-gray-300'
                    }`}
                  >
                    <span className="text-sm font-medium text-gray-900">{model.name}</span>
                    <span className="text-xs text-gray-400 ml-2">v{model.version} &middot; {model.stage}</span>
                  </button>
                ))}
              </div>
            )}
          </div>
          <Input
            label="Alert Threshold"
            type="number"
            step="0.01"
            value={threshold}
            onChange={(e) => setThreshold(e.target.value)}
            required
            error={parseFloat(threshold) <= 0 ? 'Threshold must be a positive number' : undefined}
            hint="Drift score above this triggers an alert (e.g. 0.1)"
          />
          <Button onClick={handleCreate} className="w-full" loading={createMonitor.isPending} disabled={!selectedModel} icon={<Activity className="w-4 h-4" />}>
            Create Monitor
          </Button>
        </div>
      </Modal>
    </PageShell>
  )
}

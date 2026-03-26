import { useState, useRef, useEffect } from 'react'
import { useParams, useNavigate } from 'react-router-dom'
import { ArrowLeft, Download, XCircle, Trash2, Terminal, ChevronDown, Cpu, DollarSign, Clock, Zap, FlaskConical } from 'lucide-react'
import PageShell from '@/components/layout/PageShell'
import Card from '@/components/ui/Card'
import Badge from '@/components/ui/Badge'
import Button from '@/components/ui/Button'
import Spinner from '@/components/ui/Spinner'
import { SkeletonCard, SkeletonStatsRow } from '@/components/ui/Skeleton'
import ProgressRing from '@/components/ui/ProgressRing'
import MetricsPanel from '@/components/jobs/MetricsPanel'
import LossChart from '@/components/jobs/LossChart'
import Modal from '@/components/ui/Modal'
import { useToast } from '@/hooks/useToast'
import { useJob, useJobMetrics, useJobLogs, useJobSSE, useCancelJob, useDeleteJob } from '@/api/jobs'
import { api } from '@/api/client'

const STATUS_MAP: Record<string, { variant: 'success' | 'warning' | 'error' | 'info' | 'default' | 'purple'; label: string }> = {
  PENDING: { variant: 'default', label: 'Pending' },
  QUEUED: { variant: 'info', label: 'Queued' },
  ACTIVE: { variant: 'purple', label: 'Training' },
  COMPLETED: { variant: 'success', label: 'Completed' },
  FAILED: { variant: 'error', label: 'Failed' },
  CANCELLED: { variant: 'warning', label: 'Cancelled' },
}

const LOG_LEVEL_STYLES: Record<string, string> = {
  error: 'text-red-400',
  warn: 'text-amber-400',
  info: 'text-gray-400',
}

export default function JobDetail() {
  const { id = '' } = useParams<{ id: string }>()
  const navigate = useNavigate()
  const { data: job, isLoading } = useJob(id)
  const isActive = job?.status === 'ACTIVE'
  const { data: metrics, isLoading: metricsLoading } = useJobMetrics(id, isActive || job?.status === 'COMPLETED')
  const cancel = useCancelJob()
  const deleteJob = useDeleteJob()
  const { showSuccess, showError } = useToast()

  const [showLogs, setShowLogs] = useState(false)
  const [showConfirmDelete, setShowConfirmDelete] = useState(false)
  const [logLevel, setLogLevel] = useState('')
  const { data: logsData } = useJobLogs(id, logLevel, showLogs)
  const logContainerRef = useRef<HTMLDivElement>(null)
  const [canScrollDown, setCanScrollDown] = useState(false)

  useEffect(() => {
    const el = logContainerRef.current
    if (!el) return
    const check = () => setCanScrollDown(el.scrollHeight - el.scrollTop - el.clientHeight > 20)
    check()
    el.addEventListener('scroll', check)
    return () => el.removeEventListener('scroll', check)
  }, [logsData, showLogs])

  // SSE for real-time updates
  useJobSSE(isActive ? id : '')

  if (isLoading || !job) {
    return (
      <PageShell title="" subtitle="">
        <SkeletonCard className="mb-6" />
        <SkeletonStatsRow count={3} className="mb-6" />
        <SkeletonCard />
      </PageShell>
    )
  }

  const status = STATUS_MAP[job.status] ?? STATUS_MAP.PENDING

  return (
    <PageShell
      title={(job.model ?? '').split('/').pop() || job.model || 'Unknown Model'}
      subtitle={`Job ${job.job_id}`}
      action={
        <div className="flex gap-2">
          <Button variant="ghost" icon={<ArrowLeft className="w-4 h-4" />} onClick={() => navigate('/jobs')}>
            Back
          </Button>
          {isActive && (
            <Button
              variant="danger"
              icon={<XCircle className="w-4 h-4" />}
              loading={cancel.isPending}
              onClick={() => cancel.mutate(job.job_id, {
                onSuccess: () => showSuccess('Job cancelled'),
                onError: (err) => showError(err.message),
              })}
            >
              Stop
            </Button>
          )}
          {!isActive && (
            <Button
              variant="danger"
              icon={<Trash2 className="w-4 h-4" />}
              onClick={() => setShowConfirmDelete(true)}
            >
              Delete
            </Button>
          )}
          {job.status === 'COMPLETED' && (
            <>
              <Button
                variant="ghost"
                icon={<FlaskConical className="w-4 h-4" />}
                onClick={() => navigate(`/models/playground?model=${job.job_id}`)}
              >
                Test
              </Button>
              <Button
                icon={<Download className="w-4 h-4" />}
                onClick={() => api.download(`/v1/jobs/${job.job_id}/download`, `model_${job.job_id}.zip`)
                  .catch((err) => showError(err instanceof Error ? err.message : 'Download failed'))}
              >
                Download
              </Button>
            </>
          )}
        </div>
      }
    >
      {/* Progress + Status */}
      <Card className="flex flex-col sm:flex-row items-center gap-8 mb-6">
        <ProgressRing progress={job.progress} size={140} strokeWidth={10} />
        <div className="flex-1 space-y-3 text-center sm:text-left">
          <Badge variant={status.variant} dot className="text-sm">
            {status.label}
          </Badge>
          <div>
            <p className="text-sm text-gray-500">Step</p>
            <p className="text-2xl font-semibold text-white font-mono">{job.step}</p>
          </div>
          <div className="flex gap-6 justify-center sm:justify-start text-sm text-gray-500">
            <span>Method: <span className="font-medium text-gray-300">{job.training_method ?? 'lora'}</span></span>
            <span>Dataset: <span className="font-medium text-gray-300">{job.dataset}</span></span>
            <span>Cost: <span className="font-medium text-gray-300">${job.estimated_cost?.toFixed(2)}</span></span>
          </div>
        </div>
      </Card>

      {/* Metrics */}
      <div className="mb-6">
        <MetricsPanel job={job} />
      </div>

      {/* Loss chart */}
      <div className="mb-6">
        <LossChart metrics={metrics} loading={metricsLoading} />
      </div>

      {/* Cost Tracking + Workers side by side */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4 mb-6">
        {/* Cost Tracking */}
        <Card>
          <div className="flex items-center gap-2 mb-4">
            <DollarSign className="w-5 h-5 text-emerald-500" />
            <h3 className="text-sm font-semibold text-white">Training Cost</h3>
            {job.cost_interval && (
              <Badge variant="default">every {job.cost_interval} steps</Badge>
            )}
          </div>
          {job.cost_checkpoints?.length ? (
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead>
                  <tr className="text-left text-gray-500 border-b border-white/[0.06]">
                    <th className="pb-2 font-medium">Step</th>
                    <th className="pb-2 font-medium">Accumulated Cost</th>
                    <th className="pb-2 font-medium">Status</th>
                  </tr>
                </thead>
                <tbody className="font-mono">
                  {job.cost_checkpoints.map((cp) => {
                    const reached = job.step >= cp.step
                    return (
                      <tr key={cp.step} className={`border-b border-white/5 ${reached ? '' : 'text-gray-400'}`}>
                        <td className="py-1.5">{cp.step}</td>
                        <td className="py-1.5">${cp.cost.toFixed(4)}</td>
                        <td className="py-1.5">
                          {reached ? (
                            <span className="text-emerald-400 text-xs font-medium">Reached</span>
                          ) : (
                            <span className="text-gray-400 text-xs">Pending</span>
                          )}
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          ) : (
            <p className="text-sm text-gray-500">Cost tracking will appear during training.</p>
          )}
          {job.cost_per_step != null && (
            <p className="mt-3 text-xs text-gray-500">
              Cost per step: <span className="font-mono font-medium text-gray-300">${job.cost_per_step.toFixed(6)}</span>
              {' · '}Total estimate: <span className="font-mono font-medium text-gray-300">${job.estimated_cost?.toFixed(2)}</span>
            </p>
          )}
        </Card>

        {/* Workers / GPUs */}
        <Card>
          <div className="flex items-center gap-2 mb-4">
            <Cpu className="w-5 h-5 text-purple-500" />
            <h3 className="text-sm font-semibold text-white">GPUs Training</h3>
            {job.workers && (
              <Badge variant="purple">{job.workers.length} active</Badge>
            )}
          </div>
          {job.workers?.length ? (
            <div className="space-y-2">
              {job.workers.map((w, i) => (
                <div
                  key={w.worker_id || i}
                  className="flex flex-col p-3 rounded-xl bg-white/[0.03] border border-white/[0.06]"
                >
                  <div className="flex items-center justify-between">
                    <div className="flex items-center gap-3">
                      <div className="w-8 h-8 rounded-lg bg-purple-500/10 flex items-center justify-center">
                        <Cpu className="w-4 h-4 text-purple-400" />
                      </div>
                      <div>
                        <p className="text-sm font-medium text-white">{w.gpu}</p>
                        <p className="text-xs text-gray-500">
                          {w.vram_gb > 0 ? `${w.vram_gb} GB VRAM` : ''}{w.region ? ` · ${w.region.toUpperCase()}` : ''}
                        </p>
                      </div>
                    </div>
                    <div className="flex items-center gap-2">
                      <span className="inline-block w-2 h-2 rounded-full bg-emerald-500 animate-pulse" />
                      <span className="text-xs text-emerald-400 font-medium">{w.status}</span>
                    </div>
                  </div>
                  {w.gpu_utilization != null && (
                    <div className="mt-2 ml-11">
                      <div className="flex items-center justify-between text-xs mb-1">
                        <span className="text-gray-500">GPU Utilization</span>
                        <span className={`font-mono font-medium ${
                          w.gpu_utilization > 90 ? 'text-emerald-400' :
                          w.gpu_utilization > 50 ? 'text-amber-400' : 'text-gray-400'
                        }`}>{w.gpu_utilization}%</span>
                      </div>
                      <div className="h-1.5 bg-white/10 rounded-full overflow-hidden">
                        <div
                          className={`h-full rounded-full transition-all duration-500 ${
                            w.gpu_utilization > 90 ? 'bg-emerald-500' :
                            w.gpu_utilization > 50 ? 'bg-amber-500' : 'bg-gray-400'
                          }`}
                          style={{ width: `${Math.min(w.gpu_utilization, 100)}%` }}
                        />
                      </div>
                    </div>
                  )}
                </div>
              ))}
            </div>
          ) : (
            <div className="text-center py-6 text-gray-500">
              <Cpu className="w-8 h-8 mx-auto mb-2 text-gray-300" />
              <p className="text-sm">Waiting for GPU assignment...</p>
              <p className="text-xs mt-1">Workers will appear once training begins.</p>
            </div>
          )}
        </Card>
      </div>

      {/* Log Viewer */}
      <Card>
        <button
          onClick={() => setShowLogs(!showLogs)}
          className="flex items-center justify-between w-full"
        >
          <div className="flex items-center gap-2">
            <Terminal className="w-5 h-5 text-gray-400" />
            <h3 className="text-sm font-semibold text-white">Training Logs</h3>
            {logsData && (
              <Badge variant="default">{logsData.total}</Badge>
            )}
          </div>
          <ChevronDown className={`w-4 h-4 text-gray-400 transition-transform ${showLogs ? 'rotate-180' : ''}`} />
        </button>

        {showLogs && (
          <div className="mt-4">
            {/* Level filter */}
            <div className="flex gap-2 mb-3">
              {['', 'error', 'warn', 'info'].map((lvl) => (
                <button
                  key={lvl}
                  onClick={() => setLogLevel(lvl)}
                  className={`px-3 py-1 rounded-lg text-xs font-medium transition-colors ${
                    logLevel === lvl
                      ? 'bg-gray-900 text-white'
                      : 'bg-white/[0.06] text-gray-400 hover:bg-white/10'
                  }`}
                >
                  {lvl || 'All'}
                </button>
              ))}
            </div>

            {/* Log entries */}
            <div className="relative">
              <div
                ref={logContainerRef}
                className="bg-gray-950 rounded-xl p-4 max-h-80 overflow-y-auto font-mono text-xs leading-relaxed"
              >
                {!logsData?.logs.length ? (
                  <p className="text-gray-500">No logs available yet...</p>
                ) : (
                  logsData.logs.map((entry, i) => (
                    <div key={i} className="flex gap-2 hover:bg-gray-900/50 px-1 rounded">
                      {entry.timestamp && (
                        <span className="text-gray-600 shrink-0">
                          {new Date(entry.timestamp).toLocaleTimeString()}
                        </span>
                      )}
                      <span className={`shrink-0 uppercase w-12 ${LOG_LEVEL_STYLES[entry.level] ?? 'text-gray-500'}`}>
                        [{entry.level}]
                      </span>
                      <span className={`${entry.level === 'error' ? 'text-red-300' : 'text-gray-300'} break-all`}>
                        {entry.message}
                      </span>
                    </div>
                  ))
                )}
              </div>
              {canScrollDown && (
                <div className="absolute bottom-0 left-0 right-0 h-10 bg-gradient-to-t from-gray-950 to-transparent rounded-b-xl pointer-events-none flex items-end justify-center pb-1">
                  <ChevronDown className="w-4 h-4 text-gray-500 animate-bounce" />
                </div>
              )}
            </div>
          </div>
        )}
      </Card>
      {/* Confirm Delete Modal */}
      <Modal open={showConfirmDelete} onClose={() => setShowConfirmDelete(false)} title="Delete Job" size="sm">
        <div className="space-y-6 pt-1">
          <div className="flex items-start gap-3.5 p-4 bg-red-500/10 rounded-xl border border-red-500/20">
            <Trash2 className="w-5 h-5 text-red-400 shrink-0 mt-0.5" />
            <p className="text-[14px] text-red-300 leading-relaxed">
              This will permanently delete job <strong>{job.job_id?.slice(0, 16)}</strong> and all its artifacts.
            </p>
          </div>
          <div className="flex gap-3">
            <Button variant="ghost" className="flex-1" onClick={() => setShowConfirmDelete(false)}>Cancel</Button>
            <Button
              variant="danger"
              className="flex-1"
              loading={deleteJob.isPending}
              onClick={() => deleteJob.mutate(job.job_id, {
                onSuccess: () => { setShowConfirmDelete(false); navigate('/jobs') },
                onError: (err) => { setShowConfirmDelete(false); showError(err.message) },
              })}
            >
              Delete Job
            </Button>
          </div>
        </div>
      </Modal>
    </PageShell>
  )
}

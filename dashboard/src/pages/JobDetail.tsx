import { useState } from 'react'
import { useParams, useNavigate } from 'react-router-dom'
import { ArrowLeft, Download, XCircle, Terminal, ChevronDown } from 'lucide-react'
import PageShell from '@/components/layout/PageShell'
import Card from '@/components/ui/Card'
import Badge from '@/components/ui/Badge'
import Button from '@/components/ui/Button'
import Spinner from '@/components/ui/Spinner'
import ProgressRing from '@/components/ui/ProgressRing'
import MetricsPanel from '@/components/jobs/MetricsPanel'
import LossChart from '@/components/jobs/LossChart'
import { useJob, useJobMetrics, useJobLogs, useJobSSE, useCancelJob } from '@/api/jobs'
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
  const { id } = useParams<{ id: string }>()
  const navigate = useNavigate()
  const { data: job, isLoading } = useJob(id!)
  const isActive = job?.status === 'ACTIVE' || job?.status === 'QUEUED' || job?.status === 'PENDING'
  const { data: metrics, isLoading: metricsLoading } = useJobMetrics(id!, isActive || job?.status === 'COMPLETED')
  const cancel = useCancelJob()

  const [showLogs, setShowLogs] = useState(false)
  const [logLevel, setLogLevel] = useState('')
  const { data: logsData } = useJobLogs(id!, logLevel, showLogs)

  // SSE for real-time updates
  useJobSSE(isActive ? id! : '')

  if (isLoading || !job) {
    return (
      <div className="flex justify-center py-32">
        <Spinner size="lg" />
      </div>
    )
  }

  const status = STATUS_MAP[job.status] ?? STATUS_MAP.PENDING

  return (
    <PageShell
      title={job.model.split('/').pop() ?? job.model}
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
              onClick={() => cancel.mutate(job.job_id)}
            >
              Cancel
            </Button>
          )}
          {job.status === 'COMPLETED' && (
            <Button
              icon={<Download className="w-4 h-4" />}
              onClick={() => api.download(`/v1/jobs/${job.job_id}/download`, `model_${job.job_id}.zip`)}
            >
              Download Model
            </Button>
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
            <p className="text-2xl font-semibold text-gray-900 font-mono">{job.step}</p>
          </div>
          <div className="flex gap-6 justify-center sm:justify-start text-sm text-gray-500">
            <span>Method: <span className="font-medium text-gray-700">{job.training_method ?? 'lora'}</span></span>
            <span>Dataset: <span className="font-medium text-gray-700">{job.dataset}</span></span>
            <span>Cost: <span className="font-medium text-gray-700">${job.estimated_cost?.toFixed(2)}</span></span>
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

      {/* Log Viewer */}
      <Card>
        <button
          onClick={() => setShowLogs(!showLogs)}
          className="flex items-center justify-between w-full"
        >
          <div className="flex items-center gap-2">
            <Terminal className="w-5 h-5 text-gray-400" />
            <h3 className="text-sm font-semibold text-gray-900">Training Logs</h3>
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
                      : 'bg-gray-100 text-gray-600 hover:bg-gray-200'
                  }`}
                >
                  {lvl || 'All'}
                </button>
              ))}
            </div>

            {/* Log entries */}
            <div className="bg-gray-950 rounded-xl p-4 max-h-80 overflow-y-auto font-mono text-xs leading-relaxed">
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
          </div>
        )}
      </Card>
    </PageShell>
  )
}

import { useState } from 'react'
import {
  SlidersHorizontal, Plus, Trophy, CheckCircle, XCircle, Play,
} from 'lucide-react'
import { motion } from 'framer-motion'
import {
  ScatterChart, Scatter, XAxis, YAxis, CartesianGrid, Tooltip,
  ResponsiveContainer, Cell,
} from 'recharts'
import PageShell from '@/components/layout/PageShell'
import Card from '@/components/ui/Card'
import Button from '@/components/ui/Button'
import Modal from '@/components/ui/Modal'
import Input from '@/components/ui/Input'
import Badge from '@/components/ui/Badge'
import Spinner from '@/components/ui/Spinner'
import EmptyState from '@/components/ui/EmptyState'
import Toast from '@/components/ui/Toast'
import { useToast } from '@/hooks/useToast'
import { fadeScale } from '@/utils/animations'
import { useTuningJobs, useTuningJob, useCreateTuningJob } from '@/api/tuning'

const STRATEGY_LABELS: Record<string, string> = {
  bayesian: 'Bayesian',
  random: 'Random',
  grid: 'Grid',
}

export default function Tuning() {
  const { data: jobs = [], isLoading } = useTuningJobs()
  const createJob = useCreateTuningJob()
  const { toast, showSuccess, showError } = useToast()

  const [showCreate, setShowCreate] = useState(false)
  const [selectedJobId, setSelectedJobId] = useState<number | null>(null)
  const [name, setName] = useState('')
  const [baseModel, setBaseModel] = useState('')
  const [dataset, setDataset] = useState('')
  const [strategy, setStrategy] = useState('bayesian')
  const [maxTrials, setMaxTrials] = useState('20')

  // Auto-select first job if none selected
  const activeJobId = selectedJobId ?? (jobs.length > 0 ? jobs[0].id : null)
  const { data: detailJob } = useTuningJob(activeJobId || 0)
  const detail = detailJob || jobs.find((j) => j.id === activeJobId) || null

  const handleCreate = () => {
    if (!name.trim() || !baseModel.trim()) return
    createJob.mutate(
      { name, base_model: baseModel, dataset, strategy, max_trials: parseInt(maxTrials) || 20 },
      {
        onSuccess: () => {
          setShowCreate(false)
          setName('')
          setBaseModel('')
          setDataset('')
          showSuccess('Tuning job started')
        },
        onError: (err) => showError(err.message),
      },
    )
  }

  // Build scatter data from trials
  const scatterData = (detailJob?.trials ?? []).map((t) => ({
    trial: t.trial_number,
    loss: t.metrics?.loss != null ? Number(t.metrics.loss) : null,
    isBest: detail?.best_trial?.id === t.id,
    status: t.status,
  })).filter((d) => d.loss != null)

  const bestTrial = detail?.best_trial

  if (isLoading) {
    return (
      <PageShell title="Hyperparameter Tuning" subtitle="Automatically find the best hyperparameters for your models.">
        <div className="flex items-center justify-center py-32"><Spinner size="lg" /></div>
      </PageShell>
    )
  }

  return (
    <PageShell
      title="Hyperparameter Tuning"
      subtitle="Automatically find the best hyperparameters for your models."
      action={
        <Button icon={<Plus className="w-4 h-4" />} onClick={() => setShowCreate(true)}>
          New Tuning Job
        </Button>
      }
    >
      <Toast toast={toast} />

      {jobs.length === 0 ? (
        <EmptyState
          icon={<SlidersHorizontal className="w-7 h-7" />}
          title="No tuning jobs yet"
          description="Create a tuning job to automatically search for optimal hyperparameters."
          action={{ label: 'New Tuning Job', onClick: () => setShowCreate(true) }}
        />
      ) : (
        <>
          {/* Job tabs */}
          <motion.div {...fadeScale(0)} className="flex items-center gap-2 mb-6 overflow-x-auto pb-1">
            {jobs.map((job) => (
              <button
                key={job.id}
                onClick={() => setSelectedJobId(job.id)}
                className={`px-4 py-2 rounded-xl text-sm font-medium transition-all whitespace-nowrap ${
                  (activeJobId === job.id)
                    ? 'bg-brand-50 text-brand-700 border border-brand-200'
                    : 'bg-gray-100 text-gray-600 hover:bg-gray-200 border border-transparent'
                }`}
              >
                {job.name}
                <span className="ml-2 text-xs opacity-60">
                  {job.status === 'running' ? '...' : job.status === 'completed' ? '\u2713' : '\u2717'}
                </span>
              </button>
            ))}
          </motion.div>

          {detail && (
            <div className="space-y-6">
              {/* Scatter Chart Hero */}
              {scatterData.length > 0 && (
                <motion.div {...fadeScale(0.05)}>
                  <Card>
                    <h3 className="text-sm font-semibold text-gray-900 mb-4">Trial Results</h3>
                    <ResponsiveContainer width="100%" height={320}>
                      <ScatterChart margin={{ top: 10, right: 20, bottom: 20, left: 20 }}>
                        <CartesianGrid strokeDasharray="3 3" stroke="#f3f4f6" />
                        <XAxis
                          dataKey="trial"
                          name="Trial"
                          tick={{ fontSize: 11, fill: '#9ca3af' }}
                          axisLine={{ stroke: '#e5e7eb' }}
                          tickLine={false}
                          label={{ value: 'Trial', position: 'bottom', offset: 0, fontSize: 11, fill: '#9ca3af' }}
                        />
                        <YAxis
                          dataKey="loss"
                          name="Loss"
                          tick={{ fontSize: 11, fill: '#9ca3af' }}
                          axisLine={{ stroke: '#e5e7eb' }}
                          tickLine={false}
                          width={50}
                          label={{ value: 'Loss', angle: -90, position: 'insideLeft', offset: 10, fontSize: 11, fill: '#9ca3af' }}
                        />
                        <Tooltip
                          contentStyle={{
                            backgroundColor: 'white',
                            border: '1px solid #e5e7eb',
                            borderRadius: '12px',
                            fontSize: '12px',
                            boxShadow: '0 4px 12px rgba(0,0,0,0.05)',
                          }}
                          formatter={(value: number) => [value.toFixed(4), 'Loss']}
                        />
                        <Scatter data={scatterData}>
                          {scatterData.map((entry, i) => (
                            <Cell
                              key={i}
                              fill={entry.isBest ? '#f59e0b' : '#8b5cf6'}
                              r={entry.isBest ? 8 : 5}
                            />
                          ))}
                        </Scatter>
                      </ScatterChart>
                    </ResponsiveContainer>
                    <div className="flex items-center gap-4 mt-2 text-xs text-gray-500">
                      <span className="flex items-center gap-1.5">
                        <div className="w-2.5 h-2.5 rounded-full bg-amber-500" /> Best trial
                      </span>
                      <span className="flex items-center gap-1.5">
                        <div className="w-2 h-2 rounded-full bg-violet-500" /> Other trials
                      </span>
                    </div>
                  </Card>
                </motion.div>
              )}

              {/* Best Trial Banner */}
              {bestTrial && (
                <motion.div {...fadeScale(0.1)}>
                  <div className="bg-gradient-to-r from-amber-50 to-amber-100/50 border border-amber-200 rounded-xl p-5">
                    <div className="flex items-center gap-3 flex-wrap">
                      <Trophy className="w-5 h-5 text-amber-600" />
                      <span className="text-sm font-bold text-amber-800">Best Trial #{bestTrial.trial_number}</span>
                      <span className="text-xs text-amber-600 font-mono">
                        loss: {bestTrial.metrics?.loss != null ? Number(bestTrial.metrics.loss).toFixed(4) : '--'}
                      </span>
                      {Object.entries(bestTrial.params || {}).map(([k, v]) => (
                        <span key={k} className="text-xs text-amber-700">
                          {k}: <span className="font-mono font-semibold">{String(v)}</span>
                        </span>
                      ))}
                    </div>
                  </div>
                </motion.div>
              )}

              {/* Trials Table */}
              {detailJob?.trials && detailJob.trials.length > 0 && (
                <motion.div {...fadeScale(0.15)}>
                  <Card>
                    <h3 className="text-sm font-semibold text-gray-900 mb-4">All Trials</h3>
                    <div className="overflow-x-auto">
                      <table className="w-full text-sm">
                        <thead>
                          <tr className="border-b border-gray-200">
                            <th className="py-2 px-3 text-left text-xs font-semibold text-gray-500 uppercase">#</th>
                            <th className="py-2 px-3 text-left text-xs font-semibold text-gray-500 uppercase">Status</th>
                            <th className="py-2 px-3 text-right text-xs font-semibold text-gray-500 uppercase">Loss</th>
                            <th className="py-2 px-3 text-right text-xs font-semibold text-gray-500 uppercase">Accuracy</th>
                            <th className="py-2 px-3 text-right text-xs font-semibold text-gray-500 uppercase">Duration</th>
                            <th className="py-2 px-3 text-left text-xs font-semibold text-gray-500 uppercase">Params</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-gray-100">
                          {detailJob.trials.map((trial) => {
                            const isBest = bestTrial?.id === trial.id
                            return (
                              <tr key={trial.id} className={`hover:bg-gray-50 ${isBest ? 'bg-amber-50/40' : ''}`}>
                                <td className="py-2 px-3 font-mono text-gray-600">
                                  {trial.trial_number}
                                  {isBest && <span className="ml-1 text-amber-500">★</span>}
                                </td>
                                <td className="py-2 px-3">
                                  <Badge variant={trial.status === 'completed' ? 'success' : trial.status === 'cancelled' ? 'error' : 'default'}>
                                    {trial.status}
                                  </Badge>
                                </td>
                                <td className="py-2 px-3 text-right font-mono">{trial.metrics?.loss != null ? Number(trial.metrics.loss).toFixed(4) : '--'}</td>
                                <td className="py-2 px-3 text-right font-mono">{trial.metrics?.accuracy != null ? `${(Number(trial.metrics.accuracy) * 100).toFixed(1)}%` : '--'}</td>
                                <td className="py-2 px-3 text-right font-mono text-gray-500">{trial.duration ? `${Number(trial.duration).toFixed(1)}s` : '--'}</td>
                                <td className="py-2 px-3 text-xs text-gray-500 max-w-[200px] truncate">
                                  {Object.entries(trial.params || {}).map(([k, v]) => `${k}=${v}`).join(', ')}
                                </td>
                              </tr>
                            )
                          })}
                        </tbody>
                      </table>
                    </div>
                  </Card>
                </motion.div>
              )}
            </div>
          )}
        </>
      )}

      {/* Create Modal */}
      <Modal open={showCreate} onClose={() => setShowCreate(false)} title="New Tuning Job" size="sm">
        <div className="space-y-5 pt-1">
          <Input label="Name" value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. llama-lr-search" />
          <Input label="Base Model" value={baseModel} onChange={(e) => setBaseModel(e.target.value)} placeholder="e.g. meta-llama/Llama-3.2-1B" />
          <Input label="Dataset" value={dataset} onChange={(e) => setDataset(e.target.value)} placeholder="Dataset name or path" />
          <div>
            <label className="block text-[13px] font-semibold text-gray-700 mb-2">Strategy</label>
            <div className="grid grid-cols-3 gap-2">
              {(['bayesian', 'random', 'grid'] as const).map((s) => (
                <button
                  key={s}
                  onClick={() => setStrategy(s)}
                  className={`py-2.5 rounded-xl border-2 text-sm font-semibold transition-all ${
                    strategy === s ? 'border-brand-500 bg-brand-50 text-brand-700' : 'border-gray-200 text-gray-600 hover:border-gray-300'
                  }`}
                >
                  {STRATEGY_LABELS[s]}
                </button>
              ))}
            </div>
          </div>
          <Input label="Max Trials" type="number" value={maxTrials} onChange={(e) => setMaxTrials(e.target.value)} />
          <Button onClick={handleCreate} className="w-full" loading={createJob.isPending} icon={<SlidersHorizontal className="w-4 h-4" />}>
            Start Tuning
          </Button>
        </div>
      </Modal>
    </PageShell>
  )
}
